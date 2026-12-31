#!/usr/bin/env python3
"""Headless Nintendo DS screenshot / input harness built on a libretro melonDS core.

No GUI, no Qt, no OpenGL: loads melondsds_libretro.so (melonDS DS core, software
renderer incl. software 3D) with pure ctypes, runs frames, injects RetroPad,
touchscreen and lid inputs, and writes crisp dual-screen PNG screenshots.

Examples
--------
  # 2 seconds in, one 256x384 screenshot (top screen above bottom screen)
  python3 run_nds.py game.nds --frames 120 --shot out.png

  # scripted input: hold A for 10 frames starting at frame 30, tap touch at (128, 120)
  python3 run_nds.py game.nds --frames 180 --outdir shots \
      --press "A@30-40" --touch "60-65@128,120" --shot "120:title.png"

  # whole timeline from a JSON file (see --help / README.md)
  python3 run_nds.py game.nds --script seq.json --outdir shots
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CORES = [
    os.path.join(HERE, "cores", "melondsds_libretro.so"),
    os.path.join(HERE, "cores", "melonds_libretro.so"),
]

# ---------------------------------------------------------------------------
# libretro constants
# ---------------------------------------------------------------------------
# environment commands
RETRO_ENVIRONMENT_SET_ROTATION = 1
RETRO_ENVIRONMENT_GET_OVERSCAN = 2
RETRO_ENVIRONMENT_GET_CAN_DUPE = 3
RETRO_ENVIRONMENT_SET_MESSAGE = 6
RETRO_ENVIRONMENT_SHUTDOWN = 7
RETRO_ENVIRONMENT_SET_PERFORMANCE_LEVEL = 8
RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY = 9
RETRO_ENVIRONMENT_SET_PIXEL_FORMAT = 10
RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS = 11
RETRO_ENVIRONMENT_SET_KEYBOARD_CALLBACK = 12
RETRO_ENVIRONMENT_SET_DISK_CONTROL_INTERFACE = 13
RETRO_ENVIRONMENT_SET_HW_RENDER = 14
RETRO_ENVIRONMENT_GET_VARIABLE = 15
RETRO_ENVIRONMENT_SET_VARIABLES = 16
RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE = 17
RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME = 18
RETRO_ENVIRONMENT_GET_LIBRETRO_PATH = 19
RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE = 23
RETRO_ENVIRONMENT_GET_INPUT_DEVICE_CAPABILITIES = 24
RETRO_ENVIRONMENT_GET_LOG_INTERFACE = 27
RETRO_ENVIRONMENT_GET_CORE_ASSETS_DIRECTORY = 30
RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY = 31
RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO = 32
RETRO_ENVIRONMENT_SET_CONTROLLER_INFO = 35
RETRO_ENVIRONMENT_SET_GEOMETRY = 37
RETRO_ENVIRONMENT_GET_USERNAME = 38
RETRO_ENVIRONMENT_GET_LANGUAGE = 39
RETRO_ENVIRONMENT_SET_SUPPORT_ACHIEVEMENTS = 42
RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE = 43
RETRO_ENVIRONMENT_SET_SERIALIZATION_QUIRKS = 44
RETRO_ENVIRONMENT_GET_VFS_INTERFACE = 45
RETRO_ENVIRONMENT_GET_LED_INTERFACE = 46
RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE = 47
RETRO_ENVIRONMENT_GET_FASTFORWARDING = 49
RETRO_ENVIRONMENT_GET_TARGET_REFRESH_RATE = 50
RETRO_ENVIRONMENT_GET_INPUT_BITMASKS = 51
RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION = 52
RETRO_ENVIRONMENT_SET_CORE_OPTIONS = 53
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL = 54
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY = 55
RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER = 56
RETRO_ENVIRONMENT_GET_DISK_CONTROL_INTERFACE_VERSION = 57
RETRO_ENVIRONMENT_SET_DISK_CONTROL_EXT_INTERFACE = 58
RETRO_ENVIRONMENT_GET_MESSAGE_INTERFACE_VERSION = 59
RETRO_ENVIRONMENT_SET_MESSAGE_EXT = 60
RETRO_ENVIRONMENT_GET_INPUT_MAX_USERS = 61
RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK = 62
RETRO_ENVIRONMENT_SET_MINIMUM_AUDIO_LATENCY = 63
RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE = 64
RETRO_ENVIRONMENT_SET_CONTENT_INFO_OVERRIDE = 65
RETRO_ENVIRONMENT_GET_GAME_INFO_EXT = 66
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2 = 67
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL = 68
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK = 69
RETRO_ENVIRONMENT_SET_VARIABLE = 70
RETRO_ENVIRONMENT_GET_THROTTLE_STATE = 71

# pixel formats
RETRO_PIXEL_FORMAT_0RGB1555 = 0
RETRO_PIXEL_FORMAT_XRGB8888 = 1
RETRO_PIXEL_FORMAT_RGB565 = 2

# devices
RETRO_DEVICE_JOYPAD = 1
RETRO_DEVICE_MOUSE = 2
RETRO_DEVICE_KEYBOARD = 3
RETRO_DEVICE_POINTER = 6

# joypad ids
JOYPAD_B = 0
JOYPAD_Y = 1
JOYPAD_SELECT = 2
JOYPAD_START = 3
JOYPAD_UP = 4
JOYPAD_DOWN = 5
JOYPAD_LEFT = 6
JOYPAD_RIGHT = 7
JOYPAD_A = 8
JOYPAD_X = 9
JOYPAD_L = 10
JOYPAD_R = 11
JOYPAD_L2 = 12
JOYPAD_R2 = 13
JOYPAD_L3 = 14
JOYPAD_R3 = 15
JOYPAD_MASK_ID = 256  # RETRO_DEVICE_ID_JOYPAD_MASK

# pointer ids
POINTER_X = 0
POINTER_Y = 1
POINTER_PRESSED = 2

BUTTON_IDS = {
    "B": JOYPAD_B, "Y": JOYPAD_Y, "SELECT": JOYPAD_SELECT, "START": JOYPAD_START,
    "UP": JOYPAD_UP, "DOWN": JOYPAD_DOWN, "LEFT": JOYPAD_LEFT, "RIGHT": JOYPAD_RIGHT,
    "A": JOYPAD_A, "X": JOYPAD_X, "L": JOYPAD_L, "R": JOYPAD_R,
    "L2": JOYPAD_L2, "R2": JOYPAD_R2, "L3": JOYPAD_L3, "R3": JOYPAD_R3,
}


class RetroGameInfo(ctypes.Structure):
    _fields_ = [
        ("path", ctypes.c_char_p),
        ("data", ctypes.c_void_p),
        ("size", ctypes.c_size_t),
        ("meta", ctypes.c_char_p),
    ]


class RetroVariable(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("value", ctypes.c_char_p)]


class RetroGameGeometry(ctypes.Structure):
    _fields_ = [
        ("base_width", ctypes.c_uint), ("base_height", ctypes.c_uint),
        ("max_width", ctypes.c_uint), ("max_height", ctypes.c_uint),
        ("aspect_ratio", ctypes.c_float),
    ]


class RetroSystemTiming(ctypes.Structure):
    _fields_ = [("fps", ctypes.c_double), ("sample_rate", ctypes.c_double)]


class RetroSystemAVInfo(ctypes.Structure):
    _fields_ = [("geometry", RetroGameGeometry), ("timing", RetroSystemTiming)]


class RetroMessage(ctypes.Structure):
    _fields_ = [("msg", ctypes.c_char_p), ("frames", ctypes.c_uint)]


ENV_CB = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)
VIDEO_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t)
AUDIO_CB = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int16)
AUDIO_BATCH_CB = ctypes.CFUNCTYPE(ctypes.c_size_t, ctypes.POINTER(ctypes.c_int16), ctypes.c_size_t)
INPUT_POLL_CB = ctypes.CFUNCTYPE(None)
INPUT_STATE_CB = ctypes.CFUNCTYPE(ctypes.c_int16, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint)


class CoreOption:
    """Option value provider. keys map to the chosen value; unset keys use core defaults."""

    def __init__(self, values: dict[str, str]):
        self.values = dict(values)
        self._keep = []

    def get(self, key: str):
        if key in self.values:
            self._keep.append(ctypes.create_string_buffer(self.values[key].encode()))
            return self._keep[-1]
        return None


class Emulator:
    def __init__(self, rom_path: str, core_path: str | None = None,
                 options: dict[str, str] | None = None,
                 system_dir: str | None = None, save_dir: str | None = None,
                 verbose: bool = False):
        self.rom_path = os.path.abspath(rom_path)
        self.core_path = core_path or next((c for c in DEFAULT_CORES if os.path.exists(c)), None)
        if not self.core_path or not os.path.exists(self.core_path):
            raise FileNotFoundError(
                "No libretro melonDS core found. Run ./setup_core.sh or pass --core")
        self.verbose = verbose
        self._tmp = None
        if system_dir is None:
            self._tmp = tempfile.mkdtemp(prefix="aimelonds-")
            system_dir = os.path.join(self._tmp, "system")
        os.makedirs(system_dir, exist_ok=True)
        if save_dir is None:
            save_dir = os.path.join(self._tmp or HERE, "save")
        os.makedirs(save_dir, exist_ok=True)
        self.system_dir = os.path.abspath(system_dir)
        self.save_dir = os.path.abspath(save_dir)

        self.options = CoreOption(options or {})
        self.pixel_format = RETRO_PIXEL_FORMAT_0RGB1555
        self.geometry = None
        self.av_info = None
        self.messages: list[str] = []
        self.logs: list[str] = []

        # input state (frame-relative)
        self.held: set[int] = set()
        self.touch: tuple[int, int] | None = None  # pixel coords on the 256x192 touch screen
        self.touch_pressed = False
        self.lid_closed = False

        # frame capture
        self.frame = 0
        self._frame_copy: bytes | None = None
        self._frame_w = 0
        self._frame_h = 0
        self._frame_pitch = 0
        self._frame_fmt = 0
        self._capture_requested = False
        self._shutdown = False
        self._dir_keep: dict[int, ctypes.c_char_p] = {}
        self._paths_keep: list[bytes] = []

        self.lib = ctypes.CDLL(self.core_path)
        self._bind_api()
        self._register_callbacks()
        # keep callback objects alive
        self._cbs = [
            ENV_CB(self._cb_environment), VIDEO_CB(self._cb_video),
            AUDIO_CB(self._cb_audio), AUDIO_BATCH_CB(self._cb_audio_batch),
            INPUT_POLL_CB(self._cb_input_poll), INPUT_STATE_CB(self._cb_input_state),
        ]
        self.lib.retro_set_environment(self._cbs[0])
        self.lib.retro_set_video_refresh(self._cbs[1])
        self.lib.retro_set_audio_sample(self._cbs[2])
        self.lib.retro_set_audio_sample_batch(self._cbs[3])
        self.lib.retro_set_input_poll(self._cbs[4])
        self.lib.retro_set_input_state(self._cbs[5])

        self.lib.retro_init()
        self._loaded = False

    # ------------------------------------------------------------------ API
    def _bind_api(self):
        L = self.lib
        L.retro_api_version.restype = ctypes.c_uint
        L.retro_init.restype = None
        L.retro_deinit.restype = None
        L.retro_get_system_info.argtypes = [ctypes.c_void_p]
        L.retro_get_system_info.restype = None
        L.retro_get_system_av_info.argtypes = [ctypes.c_void_p]
        L.retro_get_system_av_info.restype = None
        L.retro_load_game.argtypes = [ctypes.POINTER(RetroGameInfo)]
        L.retro_load_game.restype = ctypes.c_bool
        L.retro_unload_game.restype = None
        L.retro_run.restype = None
        L.retro_reset.restype = None

    def _register_callbacks(self):
        L = self.lib
        L.retro_set_environment.argtypes = [ENV_CB]
        L.retro_set_video_refresh.argtypes = [VIDEO_CB]
        L.retro_set_audio_sample.argtypes = [AUDIO_CB]
        L.retro_set_audio_sample_batch.argtypes = [AUDIO_BATCH_CB]
        L.retro_set_input_poll.argtypes = [INPUT_POLL_CB]
        L.retro_set_input_state.argtypes = [INPUT_STATE_CB]

    def core_info(self) -> dict:
        class SysInfo(ctypes.Structure):
            _fields_ = [("library_name", ctypes.c_char_p), ("library_version", ctypes.c_char_p),
                        ("valid_extensions", ctypes.c_char_p), ("need_fullpath", ctypes.c_bool),
                        ("block_extract", ctypes.c_bool)]
        si = SysInfo()
        self.lib.retro_get_system_info(ctypes.byref(si))
        return {
            "core_path": self.core_path,
            "library_name": si.library_name.decode() if si.library_name else "?",
            "library_version": si.library_version.decode() if si.library_version else "?",
            "valid_extensions": si.valid_extensions.decode() if si.valid_extensions else "?",
            "need_fullpath": bool(si.need_fullpath),
        }

    # ------------------------------------------------------------ callbacks
    def _write_out(self, data: int, value, ctype):
        ctypes.cast(data, ctypes.POINTER(ctype))[0] = value

    def _give_dir(self, data: int, path: str, slot: int):
        keep = ctypes.create_string_buffer(path.encode())
        self._paths_keep.append(keep)
        ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(keep)

    def _cb_environment(self, cmd: int, data: int) -> bool:
        # strip RETRO_ENVIRONMENT_EXPERIMENTAL bit (0x10000)
        base = cmd & 0xFFFF
        try:
            if base == RETRO_ENVIRONMENT_GET_CAN_DUPE:
                self._write_out(data, True, ctypes.c_bool)
                return True
            if base == RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
                self._give_dir(data, self.system_dir, 9)
                return True
            if base == RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
                self._give_dir(data, self.save_dir, 31)
                return True
            if base == RETRO_ENVIRONMENT_GET_CORE_ASSETS_DIRECTORY:
                self._give_dir(data, self.system_dir, 30)
                return True
            if base == RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
                fmt = ctypes.cast(data, ctypes.POINTER(ctypes.c_int))[0]
                self.pixel_format = fmt
                return fmt in (0, 1, 2)
            if base == RETRO_ENVIRONMENT_GET_VARIABLE:
                var = ctypes.cast(data, ctypes.POINTER(RetroVariable)).contents
                key = var.key.decode() if var.key else ""
                buf = self.options.get(key)
                if buf is not None:
                    var.value = ctypes.cast(buf, ctypes.c_char_p)
                    return True
                var.value = None
                return False
            if base == RETRO_ENVIRONMENT_SET_VARIABLES:
                return True
            if base == RETRO_ENVIRONMENT_SET_VARIABLE:
                return True
            if base == RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
                self._write_out(data, False, ctypes.c_bool)
                return True
            if base == RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
                # leave log = NULL; core must handle that
                self._write_out(data, None, ctypes.c_void_p)
                return True
            if base == RETRO_ENVIRONMENT_GET_LANGUAGE:
                self._write_out(data, 0, ctypes.c_uint)  # English
                return True
            if base == RETRO_ENVIRONMENT_SET_GEOMETRY:
                g = ctypes.cast(data, ctypes.POINTER(RetroGameGeometry)).contents
                self.geometry = (g.base_width, g.base_height, g.max_width, g.max_height)
                return True
            if base == RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO:
                a = ctypes.cast(data, ctypes.POINTER(RetroSystemAVInfo)).contents
                g = a.geometry
                self.av_info = (g.base_width, g.base_height, a.timing.fps)
                self.geometry = (g.base_width, g.base_height, g.max_width, g.max_height)
                return True
            if base == RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS:
                return True
            if base == RETRO_ENVIRONMENT_SET_CONTROLLER_INFO:
                return True
            if base == RETRO_ENVIRONMENT_GET_INPUT_DEVICE_CAPABILITIES:
                self._write_out(data, (1 << RETRO_DEVICE_JOYPAD) | (1 << RETRO_DEVICE_POINTER),
                                ctypes.c_uint64)
                return True
            if base == RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
                return True
            if base == RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
                self._write_out(data, 3, ctypes.c_int)  # video + audio enabled
                return True
            if base == RETRO_ENVIRONMENT_GET_FASTFORWARDING:
                self._write_out(data, False, ctypes.c_bool)
                return True
            if base == RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
                self._write_out(data, 0, ctypes.c_uint)  # legacy variables interface
                return True
            if base == RETRO_ENVIRONMENT_GET_MESSAGE_INTERFACE_VERSION:
                self._write_out(data, 0, ctypes.c_uint)
                return True
            if base == RETRO_ENVIRONMENT_GET_INPUT_MAX_USERS:
                self._write_out(data, 1, ctypes.c_uint)
                return True
            if base == RETRO_ENVIRONMENT_SET_MESSAGE:
                m = ctypes.cast(data, ctypes.POINTER(RetroMessage)).contents
                if m.msg:
                    self.messages.append(m.msg.decode(errors="replace"))
                return True
            if base == RETRO_ENVIRONMENT_SET_MESSAGE_EXT:
                # struct retro_message_ext { const char *msg; unsigned duration; unsigned level; unsigned target; ... }
                p = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p)).contents.value
                if p:
                    try:
                        s = ctypes.string_at(p).decode(errors="replace")
                        self.messages.append(s)
                    except Exception:
                        pass
                return True
            if base == RETRO_ENVIRONMENT_SET_PERFORMANCE_LEVEL:
                return True
            if base == RETRO_ENVIRONMENT_GET_OVERSCAN:
                self._write_out(data, False, ctypes.c_bool)
                return True
            if base == RETRO_ENVIRONMENT_SET_SUPPORT_ACHIEVEMENTS:
                return True
            if base == RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME:
                return True
            if base == RETRO_ENVIRONMENT_SHUTDOWN:
                self._shutdown = True
                return True
            if base == RETRO_ENVIRONMENT_GET_LIBRETRO_PATH:
                b = os.path.abspath(self.core_path).encode()
                keep = ctypes.create_string_buffer(b)
                self._paths_keep.append(keep)
                ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(keep)
                return True
            if base == RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER:
                return False  # no OpenGL/GLES context: core falls back to software
            if base == RETRO_ENVIRONMENT_SET_HW_RENDER:
                return False
            if base == RETRO_ENVIRONMENT_GET_USERNAME:
                return False
            if base == RETRO_ENVIRONMENT_GET_TARGET_REFRESH_RATE:
                self._write_out(data, ctypes.c_float(60.0), ctypes.c_float)
                return True
            if base == RETRO_ENVIRONMENT_SET_SERIALIZATION_QUIRKS:
                return True
            if base == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
                return True
            if base == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
                return True
            if base == RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE:
                return True
            if base == RETRO_ENVIRONMENT_SET_CONTENT_INFO_OVERRIDE:
                return False
            if base in (RETRO_ENVIRONMENT_GET_VFS_INTERFACE, RETRO_ENVIRONMENT_GET_LED_INTERFACE,
                        RETRO_ENVIRONMENT_SET_MINIMUM_AUDIO_LATENCY,
                        RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK):
                return False
            if self.verbose:
                print(f"[env] unhandled cmd {cmd} (base {base})", file=sys.stderr)
            return False
        except Exception as e:  # never let an exception unwind into C
            print(f"[env] error on cmd {cmd}: {e}", file=sys.stderr)
            return False

    def _cb_video(self, data, width, height, pitch):
        if data and self._capture_requested:
            size = pitch * height
            self._frame_copy = ctypes.string_at(data, size)
            self._frame_w, self._frame_h, self._frame_pitch = width, height, pitch
            self._frame_fmt = self.pixel_format
        elif data and self._frame_copy is None:
            # keep latest frame dims so geometry is known
            self._frame_w, self._frame_h, self._frame_pitch = width, height, pitch
            self._frame_fmt = self.pixel_format

    def _cb_audio(self, left, right):
        pass

    def _cb_audio_batch(self, data, frames):
        return frames

    def _cb_input_poll(self):
        pass

    def _map_touch(self):
        """Convert touch pixel coords (256x192 bottom screen) to libretro pointer range."""
        if not self.touch_pressed or self.touch is None:
            return (-32768, -32768, False)
        px, py = self.touch
        # libretro pointer coordinates span the whole frame the core outputs.
        w = self.geometry[0] if self.geometry else 256
        h = self.geometry[1] if self.geometry else 384
        # Determine where the bottom screen sits inside the frame.
        # Layouts we configure: "top-bottom" -> bottom screen is lower 256x192.
        layout = self.options.values.get("melonds_screen_layout1", "top-bottom")
        if w == 256 and h == 384:
            if layout == "bottom-top":
                ox, oy = 0, 0
            else:
                ox, oy = 0, 192
        elif w == 512 and h == 192:
            if layout == "right-left":
                ox, oy = 0, 0
            else:
                ox, oy = 256, 0
        else:
            ox, oy = 0, h - 192
        fx = (ox + max(0, min(255, px))) / max(1, w)
        fy = (oy + max(0, min(191, py))) / max(1, h)
        x = int(round(fx * 65534 - 32768))
        y = int(round(fy * 65534 - 32768))
        return (x, y, True)

    def _cb_input_state(self, port, device, index, id_) -> int:
        if port != 0:
            return 0
        if device == RETRO_DEVICE_JOYPAD:
            if id_ == JOYPAD_MASK_ID:
                mask = 0
                for b in self.held:
                    mask |= 1 << b
                # L2/R2/L3/R3 map: DS lid close is R2/L2? melonDS DS uses R2 to toggle lid in some builds.
                return mask
            if id_ in self.held:
                return 1
            # DS lid close emulation through R2? No: keep button semantics clean.
            return 0
        if device == RETRO_DEVICE_POINTER:
            if index != 0:
                return 0
            x, y, pressed = self._map_touch()
            if id_ == POINTER_X:
                return x if pressed else 0
            if id_ == POINTER_Y:
                return y if pressed else 0
            if id_ == POINTER_PRESSED:
                return 1 if pressed else 0
            return 0
        return 0

    # ------------------------------------------------------------ lifecycle
    def load(self):
        if not os.path.exists(self.rom_path):
            raise FileNotFoundError(self.rom_path)
        info = RetroGameInfo()
        info.path = self.rom_path.encode()
        with open(self.rom_path, "rb") as fh:
            rom_bytes = fh.read()
        # libretro cores may want either the path (need_fullpath) or the loaded bytes.
        self._rom_buf = ctypes.create_string_buffer(rom_bytes, len(rom_bytes))
        info.data = ctypes.cast(self._rom_buf, ctypes.c_void_p)
        info.size = len(rom_bytes)
        info.meta = None
        ok = self.lib.retro_load_game(ctypes.byref(info))
        if not ok:
            raise RuntimeError("retro_load_game failed; core messages: " + " | ".join(self.messages))
        av = RetroSystemAVInfo()
        self.lib.retro_get_system_av_info(ctypes.byref(av))
        g = av.geometry
        self.av_info = (g.base_width, g.base_height, av.timing.fps)
        self.geometry = (g.base_width, g.base_height, g.max_width, g.max_height)
        self._loaded = True
        return ok

    def reset(self):
        self.lib.retro_reset()

    def run_frame(self) -> None:
        self.lib.retro_run()
        self.frame += 1

    def set_buttons(self, buttons):
        self.held = {BUTTON_IDS[b.upper()] for b in buttons}

    def screenshot(self, path: str):
        """Decode the last captured frame into a PNG."""
        if self._frame_copy is None:
            raise RuntimeError("no frame captured; call step_capture() first")
        from PIL import Image
        w, h, pitch = self._frame_w, self._frame_h, self._frame_pitch
        raw = self._frame_copy
        fmt = self._frame_fmt
        if fmt == RETRO_PIXEL_FORMAT_XRGB8888:
            img = Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", pitch, 1).copy()
        elif fmt == RETRO_PIXEL_FORMAT_RGB565:
            import numpy as np
            a = np.frombuffer(raw, dtype="<u2", count=h * pitch // 2).reshape(h, pitch // 2)[:, :w]
            r = ((a >> 11) & 0x1F) * 255 // 31
            g = ((a >> 5) & 0x3F) * 255 // 63
            b = (a & 0x1F) * 255 // 31
            rgb = np.dstack([r, g, b]).astype("uint8")
            img = Image.fromarray(rgb, "RGB")
        else:  # 0RGB1555
            import numpy as np
            a = np.frombuffer(raw, dtype="<u2", count=h * pitch // 2).reshape(h, pitch // 2)[:, :w]
            r = ((a >> 10) & 0x1F) * 255 // 31
            g = ((a >> 5) & 0x1F) * 255 // 31
            b = (a & 0x1F) * 255 // 31
            rgb = np.dstack([r, g, b]).astype("uint8")
            img = Image.fromarray(rgb, "RGB")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        img.save(path)
        return img.size

    def step(self, n: int = 1, buttons=None, touch=None):
        """Run n frames with optional held buttons / touch point (inclusive)."""
        if buttons is not None:
            self.set_buttons(buttons)
        if touch is not None:
            self.touch = touch
            self.touch_pressed = True
        elif touch is False:
            self.touch_pressed = False
        for _ in range(n):
            self.run_frame()

    def step_capture(self, n: int = 1, buttons=None, touch=None):
        """Run the last frame of the batch with frame capture enabled, returning the image."""
        if buttons is not None:
            self.set_buttons(buttons)
        if touch is not None:
            self.touch = touch
            self.touch_pressed = True
        elif touch is False:
            self.touch_pressed = False
        for i in range(n):
            self._capture_requested = (i == n - 1)
            self.run_frame()
        self._capture_requested = False
        return self._frame_copy

    def close(self):
        try:
            if self._loaded:
                self.lib.retro_unload_game()
                self._loaded = False
            self.lib.retro_deinit()
        finally:
            if self._tmp and os.path.isdir(self._tmp):
                shutil.rmtree(self._tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Timeline / script handling
# ---------------------------------------------------------------------------
class Timeline:
    """Frame-indexed button/touch/screenshot events.

    Frame f is the f-th retro_run call (0-based). Intervals are inclusive.
    """

    def __init__(self):
        # frame -> set(buttons)
        self.presses: list[tuple[int, int, str]] = []   # (start, end_incl, button)
        self.touches: list[tuple[int, int, int, int]] = []  # (start, end_incl, x, y)
        self.shots: dict[int, str] = {}
        self.total_frames = 0
        self.raw_frames = 0
        self.max_frame = 0

    def add_press(self, spec: str):
        # BUTTON@start-end   (end optional -> single frame end=start)
        btn, _, span = spec.partition("@")
        btn = btn.strip().upper()
        if btn not in BUTTON_IDS:
            raise ValueError(f"unknown button {btn!r} (use {', '.join(BUTTON_IDS)})")
        parts = span.strip().split("-")
        a = int(parts[0])
        b = int(parts[1]) if len(parts) > 1 and parts[1] != "" else a
        # allow multiple buttons per span: "A+B@10-20"
        for one in btn.split("+"):
            one = one.strip()
            if one not in BUTTON_IDS:
                raise ValueError(f"unknown button {one!r}")
            self.presses.append((a, b, one))
            self.max_frame = max(self.max_frame, b)

    def add_touch(self, spec: str):
        # Accepts both "X,Y@A-B" and "A-B@X,Y" (or single frame "X,Y@A" / "A@X,Y")
        left, _, right = spec.partition("@")
        if "," in left:
            xy, span = left, right
        else:
            span, xy = left, right
        x, y = [int(v) for v in xy.replace(" ", "").split(",")]
        parts = span.strip().split("-")
        a = int(parts[0])
        b = int(parts[1]) if len(parts) > 1 and parts[1] != "" else a
        self.touches.append((a, b, x, y))
        self.max_frame = max(self.max_frame, b)

    def add_shot(self, spec: str):
        # frame:path  OR  path (shot at total frames)
        left, sep, right = spec.partition(":")
        if sep and left.strip().isdigit() and right:
            f = int(left)
            self.shots[f] = right
            self.max_frame = max(self.max_frame, f)
            return
        self.shots[-1] = spec

    def buttons_at(self, f: int) -> set[str]:
        return {b for (a, z, b) in self.presses if a <= f <= z}

    def touch_at(self, f: int):
        for (a, z, x, y) in self.touches:
            if a <= f <= z:
                return (x, y)
        return None

    def shots_at(self, f: int) -> list[str]:
        return [p for fr, p in self.shots.items() if fr == f]


def resolve_shots(tl: Timeline, total_frames: int, outdir: str | None):
    """Resolve shot paths: frame numbers index the final state after that many frames run.

    Shot at frame F means: after running frames 0..F-1 (so F frames elapsed, first call index F-1).
    """
    out = {}
    for fr, p in tl.shots.items():
        f = total_frames if fr == -1 else fr
        if f < 1 or f > total_frames:
            raise ValueError(f"screenshot frame {f} outside 1..{total_frames}")
        if outdir and not os.path.isabs(p) and os.path.dirname(p) == "":
            p = os.path.join(outdir, p)
        out.setdefault(f, []).append(p)
    return out


def run_timeline(emu: Emulator, tl: Timeline, total_frames: int, outdir: str | None):
    shots = resolve_shots(tl, total_frames, outdir)
    done = []
    t0 = time.time()
    for f in range(total_frames):
        btns = tl.buttons_at(f)
        emu.set_buttons(btns)
        t = tl.touch_at(f)
        if t is not None:
            emu.touch = t
            emu.touch_pressed = True
        else:
            emu.touch_pressed = False
        want = (f + 1) in shots
        emu._capture_requested = want
        emu.run_frame()
        emu._capture_requested = False
        if want:
            for path in shots[f + 1]:
                size = emu.screenshot(path)
                done.append((f + 1, path, size))
                print(f"[shot] frame {f + 1}: {path} ({size[0]}x{size[1]})")
    dt = time.time() - t0
    return done, dt


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(
        description="Headless melonDS (libretro) DS runner: run frames, inject input, dump PNGs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="See README.md for the full option map and script format.")
    p.add_argument("rom", help="path to .nds ROM")
    p.add_argument("--core", default=None, help="path to libretro core .so")
    p.add_argument("--frames", type=int, default=None,
                   help="number of frames to run (default: max of script/shot frames, else 60)")
    p.add_argument("--shot", action="append", default=[], metavar="[FRAME:]PATH",
                   help="screenshot path, optionally prefixed by frame number (repeatable)")
    p.add_argument("--outdir", default=None,
                   help="directory for relative screenshot names and --interval dumps")
    p.add_argument("--interval", type=int, default=0,
                   help="also dump a PNG every N frames into --outdir")
    p.add_argument("--prefix", default="frame", help="filename prefix for --interval dumps")
    p.add_argument("--press", action="append", default=[], metavar="BTN[@A-B]",
                   help="hold button(s) from frame A to B inclusive (e.g. A@30-40, 'A+START@5-6')")
    p.add_argument("--touch", action="append", default=[], metavar="X,Y@A-B",
                   help="touch the bottom screen at pixel (X,Y) (0-255, 0-191) frames A..B inclusive")
    p.add_argument("--script", default=None, help="JSON timeline file")
    p.add_argument("--renderer", default="software", choices=["software", "threaded", "opengl", "compute"],
                   help="melonDS DS render mode (default: software; opengl/compute are NOT usable headless)")
    p.add_argument("--jit", action="store_true",
                   help="enable the x86 JIT (faster, but breaks boot on this host — off by default)")
    p.add_argument("--option", action="append", default=[], metavar="KEY=VALUE",
                   help="override/add a core variable (repeatable)")
    p.add_argument("--console", default=None, choices=["ds", "dsi", "auto"],
                   help="set melonds_console_mode")
    p.add_argument("--layout", default="top-bottom",
                   choices=["top-bottom", "bottom-top", "left-right", "right-left"],
                   help="screen layout (default top-bottom = 256x384)")
    p.add_argument("--save-dir", default=None,
                   help="directory for SRAM/save files (default: fresh temp dir, discarded)")
    p.add_argument("--system-dir", default=None, help="melonDS system dir (BIOS/firmware)")
    p.add_argument("--info", action="store_true", help="print core info and exit")
    p.add_argument("--verbose", action="store_true")
    return p


def parse_script_json(path: str, tl: Timeline):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    # top-level may be a list of events, or {"frames": N, "events":[...]}
    frames = None
    events = data
    if isinstance(data, dict):
        frames = data.get("frames")
        events = data.get("events", [])
    for ev in events:
        if "press" in ev or "button" in ev:
            btn = ev.get("press") or ev.get("button")
            if isinstance(btn, list):
                btn = "+".join(btn)
            a = int(ev.get("start", ev.get("frame", 0)))
            b = int(ev.get("end", a + int(ev.get("hold", 1)) - 1))
            tl.add_press(f"{btn}@{a}-{b}")
        if "touch" in ev:
            t = ev["touch"]
            if isinstance(t, str):
                xy = t
            else:
                xy = f"{int(t[0])},{int(t[1])}"
            a = int(ev.get("start", ev.get("frame", 0)))
            b = int(ev.get("end", a + int(ev.get("hold", 1)) - 1))
            tl.add_touch(f"{xy}@{a}-{b}")
            if ev.get("release", True):
                pass
        if "shot" in ev:
            s = ev["shot"]
            if isinstance(s, dict):
                tl.shots[int(s.get("at", s.get("frame", -1)))] = s["path"]
            else:
                at = int(ev.get("at", ev.get("frame", -1)))
                tl.shots[at] = s
    return frames


class _CoreLogCapture:
    """Redirect C-level stderr (the libretro core prints everything there) to a log file."""

    def __init__(self, path: str):
        self.path = path
        self.fh = None
        self.saved_fd = None

    def __enter__(self):
        sys.stdout.flush()
        sys.stderr.flush()
        self.saved_fd = os.dup(2)
        self.fh = open(self.path, "w+b")
        os.dup2(self.fh.fileno(), 2)
        return self

    def __exit__(self, *exc):
        sys.stdout.flush()
        os.dup2(self.saved_fd, 2)
        os.close(self.saved_fd)
        self.fh.close()
        return False

    def tail(self, n=20):
        try:
            with open(self.path, "r", errors="replace") as fh:
                lines = [l.rstrip() for l in fh if l.strip()]
            return lines[-n:]
        except OSError:
            return []


def main(argv=None):
    p = build_parser()
    args = p.parse_args(argv)
    import traceback
    log = None
    if not args.verbose:
        log = _CoreLogCapture(os.path.join(HERE, "last_core_log.txt"))
        log.__enter__()
    try:
        return _main(args, p)
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc(file=sys.stdout)
        if log is not None:
            print("[core-log] last lines:")
            for l in log.tail(15):
                print("   ", l)
        return 2
    finally:
        if log is not None:
            lines = len(log.tail(100000))
            log.__exit__(None, None, None)
            print(f"[core-log] {lines} lines suppressed -> {log.path} (pass --verbose to stream)")


def _main(args, p):

    tl = Timeline()
    script_frames = None
    if args.script:
        script_frames = parse_script_json(args.script, tl)
    for s in args.shot:
        tl.add_shot(s)
    for s in args.press:
        tl.add_press(s)
    for s in args.touch:
        tl.add_touch(s)

    total = args.frames if args.frames is not None else (script_frames or max(tl.max_frame + 1, 60))
    if total <= 0:
        p.error("--frames must be > 0")

    # core options
    opts = {
        "melonds_render_mode": args.renderer if args.renderer != "threaded" else "software",
        "melonds_threaded_renderer": "enabled" if args.renderer == "threaded" else "disabled",
        "melonds_screen_layout1": args.layout,
        "melonds_screen_gap": "0",
        "melonds_show_bios_warnings": "disabled",
        "melonds_show_cursor": "never",
        "melonds_show_lid_state": "disabled",
        "melonds_show_mic_state": "disabled",
        "melonds_show_camera_state": "disabled",
        "melonds_show_sensor_reading": "disabled",
        "melonds_show_unsupported_features": "disabled",
        "melonds_show_current_layout": "disabled",
        "melonds_touch_mode": "touch",
        # NOTE: melonDS's x86 JIT mis-emulates the FreeBIOS boot stub on this host
        # (undefined instruction / prefetch abort before the ROM starts). The
        # interpreter is ~200 fps headless, so keep JIT off by default.
        "melonds_jit_enable": "enabled" if args.jit else "disabled",
        "melonds_audio_bitdepth": "16bit",
        "melonds_mic_input": "silence",
    }
    if args.console:
        opts["melonds_console_mode"] = args.console
    for kv in args.option:
        k, _, v = kv.partition("=")
        opts[k] = v

    emu = Emulator(args.rom, core_path=args.core, options=opts,
                   system_dir=args.system_dir, save_dir=args.save_dir,
                   verbose=args.verbose)
    info = emu.core_info()
    print(f"[core] {info['library_name']} {info['library_version']}  ({os.path.basename(info['core_path'])})")
    if args.info:
        print(json.dumps(info, indent=2, ensure_ascii=False))
        emu.close()
        return 0
    try:
        emu.load()
        print(f"[core] loaded {os.path.basename(args.rom)} -> geometry {emu.geometry[0]}x{emu.geometry[1]} "
              f"@ {emu.av_info[2]:.2f} fps, pixel_format={emu.pixel_format}")
        # interval dumps become extra shots
        if args.interval > 0:
            os.makedirs(args.outdir or ".", exist_ok=True)
            for f in range(args.interval, total + 1, args.interval):
                path = os.path.join(args.outdir or ".", f"{args.prefix}_{f:05d}.png")
                tl.shots[f] = path
        done, dt = run_timeline(emu, tl, total, args.outdir)  # noqa: E305
        print(f"[done] {total} frames in {dt:.2f}s ({total / max(dt, 1e-6):.1f} fps), "
              f"{len(done)} screenshot(s)")
        if emu.messages:
            for m in emu.messages[:20]:
                print(f"[msg] {m}")
        return 0 if done or not tl.shots else 1
    finally:
        emu.close()


if __name__ == "__main__":
    sys.exit(main())
