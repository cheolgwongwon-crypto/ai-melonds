# NewLeaf-DS Q 정책 실행기 (melonDS용)

`newleaf_q_policy.json` — 튀어나와요 피클의 숲 DS+ v1.1.0용 tabular
Q-learning 정책(상태 9,511개, 행동 7개) — 을 실제로 실행하는 프로그램이다.

```
상태키 ──▶ 이 실행기 (eps-greedy로 행동 선택) ──▶ 행동 + 유지 틱
                                                      │
                                          (선택) 키보드 입력 ──▶ melonDS
```

구성 파일:

| 파일 | 역할 |
|---|---|
| `auto_libretro.py` | **추천.** ai-melonds 헤드리스 자동 플레이 (RAM 메일박스 + 정책 + 프레임 단위 입력) |
| `auto_melonds.py` | GUI melonDS 자동 플레이 (GDB 추출 + 정책 + 키 입력) |
| `extract_state.py` | melonDS GDB 스텁으로 메일박스 상태키 읽기 |
| `ai_mailbox.h` | 게임 소스에 넣는 상태키 발행 헤더 |
| `run_q_policy.py` | 정책 실행기 (probe/stdin/watch/manual) |
| `newleaf_q_policy.json` | 학습된 Q 테이블 |
| `train/` | 정책 학습·시각화 파이프라인 (`train_newleaf_ai.py`, `newleaf_env.py`, `env_main.c`, `plot_training.py`, 학습 로그, `newleaf_ai_training_curve.png`) |

이 폴더는 `ai-melonds` 저장소의 `mailbox-newleaf-q/`에 들어 있다. `auto_libretro.py`는
기본적으로 이 폴더의 부모(`ai-melonds` 저장소 루트)에서 `run_nds.py`를 찾으므로,
저장소 루트에서 실행하면 `--harness-dir`를 생략해도 된다(아니면 `AI_MELONDS_DIR` 환경변수
또는 `--harness-dir 경로`).

## 먼저 알아둘 것

- **완전 자동 플레이**는 `auto_libretro.py`(헤드리스, 추천)나
  `auto_melonds.py`(GUI)가 한다. 게임이 상태키를 RAM
  메일박스(`ai_mailbox.h`)에 매 프레임 발행하고, 실행기가 그걸 읽어
  정책에 넣고 입력을 주입한다. 단, 메일박스를 넣고 **ROM을 다시
  빌드**해야 한다(아래 참고). ROM과 melonDS 자체는 포함되어 있지 않다.
- 메일박스 없이 쓰려면 상태키를 `stdin`/상태 파일로 공급하거나
  `manual` 모드에서 직접 입력하면 된다.
- **eps는 기본값 0.15를 써라.** 정책 파일의 평가 결과를 보면 순수 greedy
  (eps=0)는 평균 보상 -2.125, 타일 9.5개에서 루프에 빠지지만,
  eps=0.15 배포 정책은 평균 보상 28.813, 타일 48.75개,
  플래그 SOUND|CS02|TENT까지 간다. 그래서 실행기는 정책의
  `deploy_eps`를 기본값으로 쓴다.
- 행동 유지 시간은 정책의 `action_ticks`(방향 12프레임, A/B/WAIT 8프레임)를
  60fps 기준으로 환산한다.

## 빠른 시작

Python 3.9+만 있으면 된다. 키보드 입력까지 쓰려면 `pip install pynput`
(없으면 Windows는 내장 방식, Linux/X11은 xdotool, macOS는 osascript로
대체한다).

```bash
# 정책 요약
python3 run_q_policy.py info

# 상태 하나만 넣어 행동 확인 (타이틀 화면 -> A)
python3 run_q_policy.py probe --state 0

# 오버월드 상태 예시
python3 run_q_policy.py probe --state 5,0,14,1,0,0
```

## melonDS에 붙이기

1. melonDS에서 ROM을 열고, **Settings > Input**에서 키 배치를 확인한다.
   실행기 기본 매핑은 방향키 = 방향키, A 버튼 = `x`, B 버튼 = `z`다.
   다르면 `--key-a`, `--key-b`, `--key-up` 등으로 맞춘다.
2. 상태 추출기가 있으면 파이프로 연결한다:

```bash
python3 my_extractor.py | python3 run_q_policy.py stdin --keyboard --start-delay 3
```

   추출기는 한 줄에 상태 하나씩 출력하면 된다. 셋 다 받는다:

   ```
   {"state": [5, 0, 14, 1, 0, 0]}
   [5, 0, 14, 1, 0, 0]
   5,0,14,1,0,0
   ```

   실행기는 한 줄에 행동 하나씩 JSON으로 출력한다:

   ```json
   {"step": 1, "state": [0], "action": "A", "action_index": 4, "ticks": 8,
    "source": "greedy", "known_state": true, "q": [8.34, "..."]}
   ```

3. 추출기가 파일로 상태를 쓰는 방식이면:

```bash
python3 run_q_policy.py watch --state-file state.json --keyboard --start-delay 3
```

   파일이 다시 쓰일 때마다 한 번씩 행동한다. 같은 상태라도 파일이
   갱신되면 다시 행동하므로, 추출기는 행동이 끝날 때마다 파일을
   (원자적으로: 임시 파일 + rename) 다시 쓰면 된다.

4. 추출기 없이 손으로 상태를 넣으며 시험하려면:

```bash
python3 run_q_policy.py manual --keyboard --start-delay 3
```

`--start-delay 3`은 시작 전에 3초 기다려 melonDS 창을 클릭할 시간을 준다.
키 입력은 **포커스된 창**으로 들어가니 주의.

## 상태키 스키마 (정책 파일 기준)

| 첫 값 | 의미 | 형태 |
|---|---|---|
| 0 | 타이틀 | `(0,)` |
| 1 | 피커 | `(1, 0)` 색상 피커 / `(1, 1, picker_sel, has_text)` |
| 2 | 컷신 | `(2, 0)` 대기 / `(2, 1, is_choice, sel, text_shown)` |
| 3 | 대화 | `(3, has_choice, sel, text_shown)` |
| 4 | 하단 패널 | `(4, bot_mode)` |
| 5 | 오버월드 | `(5, zone, tx, ty, act_kind, act_arg)` + act_kind≠0이면 `story_flags` |

## 옵션

- `--eps 0.15` 탐색 확률 (기본: 정책의 deploy_eps)
- `--seed 7` 재현 가능한 실행
- `--max-steps 400` 결정 횟수 제한 (0 = 무제한, 기본 400 = 학습 horizon)
- `--unseen nearest|random` 테이블에 없는 상태 처리.
  기본 `nearest`는 오버월드에서 같은 타일(zone, tx, ty)의 알려진 행들을
  평균낸 Q를 쓰고, 모르는 타일이면 무작위다. `random`은 학습 때의
  q_init 동점 처리처럼 완전 무작위다.
- `--stuck-threshold 8` 같은 상태가 8번 연속이면 다른 행동을 강제한다
  (0 = 끔). greedy 루프 탈출용.
- `--log run.jsonl` 모든 결정을 JSONL로 기록
- `--tick-seconds`, `--gap-seconds` 에뮬레이터 배속에 맞춘 타이밍 조정.
  melonDS를 2배속으로 돌리면 `--tick-seconds 0.00833`처럼 줄인다.
- `--dry-run-keys` 키를 실제로 누르지 않고 출력만 한다 (점검용)

## 완전 자동 플레이 (메일박스 + ai-melonds / GDB 스텁)

### 1. 게임에 메일박스 넣고 다시 빌드

`ai_mailbox.h`를 게임 소스의 `source/`에 복사하고, `source/main.c`에
두 줄만 추가한다:

```c
#include "game.h"
#include "ai_mailbox.h"   // <- 추가
...
game_update(&game_data, &in);
ai_mailbox_publish(&game_data);   // <- 추가
```

메일박스는 64바이트 구조체로, 매직 워드(`PKAI`)·버전·시퀀스·상태키·
원본 flags·체크섬을 담는다. 추출기가 RAM에서 매직을 스캔해 찾으므로
**심볼 주소를 알 필요가 없고, 다시 빌드해도 그대로 동작한다.**

상태키 매핑은 게임 소스의 `game_update` 우선순위를 따랐다:
타이틀 → 피커(컷신 중 이름 입력 포함) → 컷신 → 대화 → 하단 패널 →
오버월드. 오버월드의 `story_flags`는 정책 테이블에 등장하는 비트
(CS02|TOOLS|TENT|INAUG|ORD_SET = `0x11E`)만 남긴 값이다. 학습 환경이
다른 마스크를 썼다면 메일박스의 원본 flags로 다시 계산할 수 있다:
`--story-mask 0x...`.

### 2. 헤드리스 실행 (추천): ai-melonds

[ai-melonds](https://github.com/cheolgwongwon-crypto/ai-melonds)는
libretro melonDS DS 코어를 ctypes로 돌리는 헤드리스 하네스다.
GUI·키보드 포커스·GDB 멈춤 없이 프레임 단위로 입력을 주입하고
스크린샷도 찍을 수 있어서, 정책 실행에는 이쪽이 훨씬 낫다.

```bash
# 저장소 루트에서. 코어가 없으면 먼저: bash setup_core.sh
python3 mailbox-newleaf-q/auto_libretro.py game.nds \
    --max-steps 400 --seed 7 \
    --shot-dir shots --shot-every 50 \
    --script-out replay.json --log run.jsonl
```

(다른 위치에 저장소를 받았으면 `--harness-dir ./ai-melonds`처럼 경로를 준다.)

- 상태키는 코어의 `retro_get_memory_data(SYSTEM_RAM)`에서 메일박스를
  스캔해 읽는다. 코어가 RAM을 노출하지 않으면 세이브스테이트
  (`retro_serialize`) 스캔으로 자동 폴백한다 (`--memory-mode`).
- 행동은 `action_ticks` 프레임만큼 버튼을 누르고, 1프레임 떼는
  간격을 둔다. 대화 넘기기가 keys_down(엣지) 트리거라 연속 A 입력이
  새 입력으로 등록되려면 이 간격이 필요하다 (`--gap-frames`).
- `--script-out`은 ai-melonds `--script` 형식 타임라인을 남긴다.
  같은 실행을 `run_nds.py game.nds --script replay.json`으로 재생할
  수 있다.
- 코어 옵션 기본값은 ai-melonds CLI와 같다 (소프트웨어 렌더러,
  JIT 끔 — FreeBIOS 부팅이 JIT에서 깨지는 호스트가 있다).

### 3. GUI 실행: melonDS GDB 스텁

헤드리스 코어를 못 쓰는 환경이면 GUI melonDS + GDB 스텁 경로도 있다.

- Config > Emu settings > Devtools > **Enable GDB stub** 체크,
  ARM9 포트 3333 (기본값).
- 포트가 안 열리면 JIT를 꺼본다. 일부 빌드는 JIT가 켜져 있으면
  GDB 스텁을 조용히 비활성화한다.
- ROM을 실행하고 타이틀 화면까지 가둔다.

### 4. GUI 자동 실행

```bash
python3 auto_melonds.py            # 400스텝, eps=0.15
python3 auto_melonds.py --max-steps 0 --log run.jsonl
```

3초 카운트다운 동안 melonDS 창을 클릭해 포커스를 준다. 이후 루프는
ARM9를 잠깐 멈춰 상태키를 읽고, 바로 재개한 뒤, 행동 틱만큼 키를
누른다. 게임의 60Hz 캐치업 시계가 멈춘 시간을 클램프하므로 사실상
스텝 동기화가 된다.

추출기만 따로 시험하려면:

```bash
python3 extract_state.py --count 5          # 상태키 5개 출력
python3 extract_state.py --ram-dump save.mln  # 세이브스테이트에서 스캔
```

## 학습 파이프라인 (`train/`)

`newleaf_q_policy.json`이 어떻게 만들어졌는지 재현하는 스크립트들이다.

| 파일 | 역할 |
|---|---|
| `train/env_main.c` | 원본 게임 C 코어(`world.c systems.c play.c cutscene.c render.c ui.c gfx.c`)를 수정 없이 감싸 stdin/stdout CSV 프로토콜로 돌리는 RL 브리지 (`env_bin`) |
| `train/newleaf_env.py` | `env_bin`을 subprocess로 다루는 얇은 Python 클라이언트 |
| `train/train_newleaf_ai.py` | 표 형식 Q-learning 학습 루프 (에피소드마다 타이틀에서 새 게임 시작) |
| `train/plot_training.py` | 학습 곡선 그림 생성 |
| `train/training_log.csv`, `train/eval_log.csv` | 4,000 에피소드 학습 로그 (실측값) |
| `train/newleaf_ai_training_curve.png` | 위 로그로 그린 학습 곡선 |

### 1) 브리지 빌드

게임 소스 디렉터리(`game.h`와 위 `.c` 파일들이 있는 곳)를 `GAME_SRC`로 두고:

```bash
GAME_SRC=/path/to/pickle-newleaf-ds/source
cc -O2 -std=c99 -I "$GAME_SRC" -o mailbox-newleaf-q/train/env_bin \
    mailbox-newleaf-q/train/env_main.c \
    "$GAME_SRC/world.c" "$GAME_SRC/systems.c" "$GAME_SRC/play.c" \
    "$GAME_SRC/cutscene.c" "$GAME_SRC/render.c" "$GAME_SRC/ui.c" "$GAME_SRC/gfx.c"
```

`env_bin`은 바이너리라 저장소에 넣지 않는다(gitignore).

### 2) 학습

```bash
python3 mailbox-newleaf-q/train/train_newleaf_ai.py \
    --episodes 4000 --horizon 400 --world-flags interact \
    --alpha 0.2 --alpha-end 0.03 --q-init 10 --eps-end 0.05 \
    --eval-eps 0.15 --eval-every 250 --seed 7 \
    --out mailbox-newleaf-q/train
```

기본값(`--out` 생략)은 스크립트가 있는 `train/` 폴더에 `newleaf_q_policy.json`,
`training_log.csv`, `eval_log.csv`를 쓴다. 실제 4,000 에피소드(160만 결정) 학습은
약 40초 걸렸다.

### 3) 학습 곡선

```bash
pip install matplotlib
python3 mailbox-newleaf-q/train/plot_training.py
```

`train/training_log.csv`와 `newleaf_q_policy.json`을 읽어
`train/newleaf_ai_training_curve.png`를 다시 그린다.

## 주의

- GDB 스텁으로 읽는 동안 ARM9가 멈추므로, 샘플링은 행동당 1회가
  적당하다. 이 실행기도 그렇게 동작한다.
- 키 입력은 포커스된 창으로 들어간다. 자동 실행 중 다른 창을
  클릭하면 그쪽으로 키가 간다.
- 정책은 본 마을(zone 0)만 학습했다. 상점가/섬에서는 테이블에 없는
  상태가 많아져 `nearest` 폴백과 무작위 탐색 비중이 커진다.
