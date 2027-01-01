#!/usr/bin/env python3
"""
Read the AI mailbox (ai_mailbox.h) out of a running melonDS.

The game publishes its Q-policy state key into a 64-byte mailbox in main
RAM every frame.  This extractor finds it by scanning RAM for the magic
word - no symbol addresses needed, so it survives rebuilds - and prints
one {"state": [...]} JSON line per sample, ready to pipe into
run_q_policy.py stdin.  auto_melonds.py uses the same code in-process.

Transport: melonDS's GDB stub (Config > Emu settings > Devtools >
"Enable GDB stub", ARM9 port 3333 by default).  Note the stub halts the
ARM9 while we read; we resume it immediately after each sample.  The
game's 60 Hz catch-up clock clamps the pause, so sampling once per
action is effectively a clean step-lock.

Also supports --ram-dump FILE to scan a savestate / RAM dump offline
(useful for checking the mailbox made it into your ROM build).
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import time
from dataclasses import dataclass
from typing import Optional

MAGIC = 0x504B4149  # "PKAI"
VERSION = 1
MAILBOX_SIZE = 64
RAM_BASE = 0x02000000  # DS main RAM


@dataclass
class Mailbox:
    address: Optional[int]  # DS address, or file offset for dumps
    seq: int
    key: tuple[int, ...]
    frames: int
    flags: int

    def state(self, story_mask: Optional[int] = None) -> tuple[int, ...]:
        key = list(self.key)
        if story_mask is not None and len(key) == 7 and key[0] == 5:
            key[6] = self.flags & story_mask
        return tuple(key)


def parse_mailbox(data: bytes, address: Optional[int] = None) -> Optional[Mailbox]:
    """Validate and decode one 64-byte mailbox image, or return None."""
    if len(data) < MAILBOX_SIZE:
        return None
    magic, version, seq, key_len = struct.unpack_from("<IIIi", data, 0)
    if magic != MAGIC or version != VERSION or not (1 <= key_len <= 8):
        return None
    key = struct.unpack_from("<8i", data, 16)
    frames, flags, checksum = struct.unpack_from("<iII", data, 48)
    total = (magic + version + seq + key_len + frames + flags
             + sum(key)) & 0xFFFFFFFF
    if checksum != (total ^ 0xA5A5A5A5):
        return None
    # Padding past key_len must be zero; rejects random magic lookalikes.
    if any(key[key_len:]):
        return None
    return Mailbox(address=address, seq=seq, key=tuple(key[:key_len]),
                   frames=frames, flags=flags)


def scan_bytes(data: bytes, base_address: int = 0) -> Optional[Mailbox]:
    """Find a valid mailbox in a RAM image (4-byte aligned)."""
    needle = struct.pack("<I", MAGIC)
    start = 0
    while True:
        idx = data.find(needle, start)
        if idx < 0:
            return None
        if idx % 4 == 0:
            mb = parse_mailbox(data[idx:idx + MAILBOX_SIZE],
                               address=base_address + idx)
            if mb is not None:
                return mb
        start = idx + 4


# --------------------------------------------------------------------------
# Minimal GDB Remote Serial Protocol client (just what we need)
# --------------------------------------------------------------------------

class GdbError(RuntimeError):
    pass


class GdbClient:
    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = b""
        self.halted = False

    def close(self) -> None:
        try:
            if self.halted:
                self._packet(b"D")  # detach; target resumes
        except Exception:
            pass
        self.sock.close()

    # -- wire -------------------------------------------------------------
    def _send_raw(self, data: bytes) -> None:
        self.sock.sendall(data)

    def _read_byte(self) -> bytes:
        while not self._buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise GdbError("GDB stub closed the connection")
            self._buf += chunk
        byte, self._buf = self._buf[:1], self._buf[1:]
        return byte

    def _packet(self, payload: bytes) -> bytes:
        """Send one packet, return the reply payload."""
        checksum = sum(payload) & 0xFF
        frame = b"$" + payload + b"#" + f"{checksum:02x}".encode()
        for _ in range(3):
            self._send_raw(frame)
            ack = self._read_byte()
            if ack == b"+":
                break
            if ack != b"-":
                raise GdbError(f"unexpected byte {ack!r} waiting for ack")
        else:
            raise GdbError("GDB stub kept NAK-ing our packet")
        return self._read_packet()

    def _read_packet(self) -> bytes:
        """Read one $-packet, skipping acks and %notifications."""
        while True:
            byte = self._read_byte()
            if byte in (b"+", b"-"):
                continue
            if byte == b"%":  # async notification: consume and ignore
                self._read_packet_body()
                continue
            if byte != b"$":
                raise GdbError(f"unexpected byte {byte!r} from GDB stub")
            return self._read_packet_body()

    def _read_packet_body(self) -> bytes:
        payload = bytearray()
        while True:
            byte = self._read_byte()
            if byte == b"#":
                break
            if byte == b"}":  # escaped byte
                payload += bytes([self._read_byte()[0] ^ 0x20])
            else:
                payload += byte
        given = int(self._read_byte() + self._read_byte(), 16)
        if given != (sum(payload) & 0xFF):
            self._send_raw(b"-")
            raise GdbError("checksum mismatch in GDB reply")
        self._send_raw(b"+")
        return bytes(payload)

    # -- operations -------------------------------------------------------
    def connect(self) -> None:
        # Negotiate, then ask why the target stopped.  melonDS halts the
        # core when a debugger attaches (unless break-on-startup, in
        # which case it is already halted).
        try:
            self._packet(b"qSupported:multiprocess+;swbreak+;hwbreak+")
        except GdbError:
            pass
        reply = self._packet(b"?")
        if not reply.startswith((b"S", b"T", b"W", b"X")):
            raise GdbError(f"unexpected halt reply {reply!r}")
        self.halted = True

    def read_memory(self, address: int, length: int) -> bytes:
        if not self.halted:
            raise GdbError("read_memory while target is running")
        out = bytearray()
        while length > 0:
            chunk = min(length, 0x1000)
            reply = self._packet(f"m{address:x},{chunk:x}".encode())
            if reply.startswith(b"E"):
                raise GdbError(f"memory read failed at {address:#x}: {reply!r}")
            data = bytes.fromhex(reply.decode())
            if len(data) != chunk:
                raise GdbError(f"short memory read at {address:#x}")
            out += data
            address += chunk
            length -= chunk
        return bytes(out)

    def resume(self) -> None:
        """Continue execution; returns immediately, target runs free."""
        if not self.halted:
            return
        payload = b"c"
        checksum = sum(payload) & 0xFF
        self._send_raw(b"$" + payload + b"#" + f"{checksum:02x}".encode())
        ack = self._read_byte()
        if ack != b"+":
            raise GdbError(f"unexpected byte {ack!r} resuming target")
        self.halted = False

    def halt(self) -> None:
        """Interrupt a running target and wait for the stop reply."""
        if self.halted:
            return
        self._send_raw(b"\x03")
        reply = self._read_packet()
        if not reply.startswith((b"S", b"T")):
            raise GdbError(f"unexpected stop reply {reply!r}")
        self.halted = True


class MailboxReader:
    """Halt -> read mailbox -> resume, with address caching."""

    def __init__(self, host: str = "127.0.0.1", port: int = 3333,
                 ram_mb: int = 4, address: Optional[int] = None):
        self.gdb = GdbClient(host, port)
        self.ram_size = ram_mb * 1024 * 1024
        self.address = address

    def __enter__(self) -> "MailboxReader":
        self.gdb.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.gdb.close()

    def _find_mailbox(self) -> int:
        """Scan main RAM for the mailbox.  Target must be halted."""
        chunk = 0x10000
        tail = b""
        for offset in range(0, self.ram_size, chunk):
            data = tail + self.gdb.read_memory(RAM_BASE + offset, chunk)
            mb = scan_bytes(data, base_address=RAM_BASE + offset - len(tail))
            if mb is not None and mb.address is not None:
                return mb.address
            tail = data[-(MAILBOX_SIZE - 4):]
        raise GdbError(
            "AI mailbox not found in RAM. Is this ROM built with "
            "ai_mailbox.h, and is the game past the title screen?")

    def sample(self) -> Mailbox:
        """Halt, read the mailbox, resume.  Returns the decoded mailbox."""
        self.gdb.halt()
        try:
            if self.address is None:
                self.address = self._find_mailbox()
            data = self.gdb.read_memory(self.address, MAILBOX_SIZE)
            mb = parse_mailbox(data, address=self.address)
            if mb is None:
                # Address went stale (ROM reset?): rescan once.
                self.address = self._find_mailbox()
                data = self.gdb.read_memory(self.address, MAILBOX_SIZE)
                mb = parse_mailbox(data, address=self.address)
            if mb is None:
                raise GdbError("mailbox failed validation after rescan")
            return mb
        finally:
            self.gdb.resume()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3333, help="ARM9 GDB port")
    ap.add_argument("--ram-mb", type=int, default=4,
                    help="main RAM to scan (4 = DS, 16 = DSi)")
    ap.add_argument("--address", type=lambda s: int(s, 0), default=None,
                    help="mailbox DS address, skips the RAM scan")
    ap.add_argument("--ram-dump", default=None,
                    help="scan this savestate/RAM dump file instead of melonDS")
    ap.add_argument("--story-mask", type=lambda s: int(s, 0), default=None,
                    help="recompute story_flags as flags & MASK")
    ap.add_argument("--count", type=int, default=1,
                    help="samples to print (0 = forever)")
    ap.add_argument("--interval", type=float, default=0.2,
                    help="seconds between samples")
    args = ap.parse_args(argv)

    if args.ram_dump:
        with open(args.ram_dump, "rb") as f:
            mb = scan_bytes(f.read())
        if mb is None:
            print("메일박스를 찾지 못했어. ai_mailbox.h를 넣고 빌드한 ROM 맞아?",
                  file=sys.stderr)
            return 1
        print(json.dumps({"state": list(mb.state(args.story_mask)),
                          "seq": mb.seq, "frames": mb.frames,
                          "flags": mb.flags, "offset": mb.address}))
        return 0

    try:
        with MailboxReader(args.host, args.port, args.ram_mb,
                           args.address) as reader:
            done = 0
            while args.count == 0 or done < args.count:
                mb = reader.sample()
                print(json.dumps({"state": list(mb.state(args.story_mask)),
                                  "seq": mb.seq, "frames": mb.frames,
                                  "flags": mb.flags,
                                  "address": hex(mb.address or 0)}),
                      flush=True)
                done += 1
                if args.count == 0 or done < args.count:
                    time.sleep(args.interval)
    except (OSError, GdbError) as e:
        print(f"추출 실패: {e}", file=sys.stderr)
        print("melonDS에서 Config > Emu settings > Devtools > "
              "Enable GDB stub를 켰는지, ARM9 포트가 맞는지 확인해.",
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
