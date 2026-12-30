# EchoBeacon Build Status

- **Workspace setup:** Complete (`backend/`, `fpga/existing_sha3/`, `fpga/rtl/`, `fpga/tb/`, `frontend/`, `shared/`)
- **SHA-3 import:** Copied v4 Slim Apex RTL & PolarFire constraints from `shubhi-sha3/` (note: `sha3_arty_top` / Arty A7 `.xdc` not found on machine; see `fpga/existing_sha3/PORT_MAP.md`)
- **Phase 1 — Backend (`backend/`):** Complete
  - Virtual environment created at `backend/.venv` (Python 3.10.12) with `numpy`, `scipy`, `fastapi`, `uvicorn`, `pydantic`, `pyserial`, `sounddevice`, `websockets`, `httpx`, `pytest`, `pytest-asyncio`
  - `app/dsp/`: deterministic 150 ms 2–6 kHz linear chirp (`N=7200`, tapered normalized `float32`), 2–6 kHz Butterworth bandpass filter, noise-floor/SNR estimator (dB), FFT cross-correlation with earliest-peak lock and 15 ms (720-sample) multipath lockout, PCM sample-based ranging + trend tracker (`CLOSER`, `FARTHER`, `STABLE`, `UNKNOWN`)
  - `app/victim/`: genuine `hmac` + `hashlib.sha3_256` truncated to 32 bits, 64-bit packet (`16-bit sample_gap | 32-bit HMAC-SHA3 tag | 16-bit CRC-16 parity`), async duty-cycled responder (200 ms listen / 800 ms sleep) with graceful cancellation
  - `app/hardware/` & `app/modes/`: non-blocking 921600-baud `pyserial` parser for 15-byte little-endian frame (`0xAA | dt12:u32 | dt13:u32 | dt14:u32 | sha3_pass:u8 | 0x55`) with resync, TDOA bearing solver (`0 <= deg < 360`), thread-safe `sounddevice` wrapper with graceful fallback, deterministic `SIM_FPGA` and `REPLAY_LOG` generators
  - `app/main.py` & `app/api/`: dual Uvicorn servers in one process sharing `AppState`/`VictimResponder` — port `8000` (`GET /health`, `GET /status`, `POST /mode`, `WS /ws` every 250 ms, strict non-NaN JSON) and port `5000` (`POST /sos` with `{"active": bool}`)
  - Verification: `pytest tests/ -v` passed (27/27 tests) and live dual-server smoke test verified `/health`, `/sos`, and `/ws`
- **Phase 1.5 — Pure-Acoustic Causal Two-Way Ranging (`backend/`):** Complete (Phase 3 Frontend paused; `fpga/` untouched)
  - `backend/app/dsp/fsk.py`: audio-band BFSK modem at `48 kHz` (`3000 Hz` = `0`, `4500 Hz` = `1`, `10 ms` / `480 samples/bit`, `0xAAAA` 16-bit preamble, `0x2DD4` 16-bit sync word, 64-bit payload = 96 bits / `46,080` samples) with non-coherent quadrature matched-filter demodulator
  - `backend/app/victim/packet.py` & `backend/app/victim/responder.py`: `VictimPacket.dt_v` alias and causal two-part victim reply (`Part 1` 150 ms 2–6 kHz anchor chirp, self-heard turnaround measurement `dt_v = t_v_self - t_v_rx`, `80 ms` guard gap, `Part 2` BFSK-modulated 64-bit packet with `HMAC-SHA3-256` tag + `CRC-16`)
  - `backend/app/dsp/ranging.py`: added `CausalRangeResult` and `analyze_causal_exchange()` detecting `t_r_tx`, applying self-echo blanking, detecting earliest peak `t_r_rx` of Victim Part 1 chirp, demodulating Part 2 BFSK, verifying `CRC-16` + `HMAC-SHA3-256`, and computing `distance_m = (343.0 / 2.0) * (((t_r_rx - t_r_tx) - dt_v) / 48000.0) - d_offset`
  - `backend/two_phone_test.py`: standalone CLI supporting `--mode offline-sim`, `--mode victim`, `--mode rescuer --true-distance 3.0`, and `--export-chirp-wav chirp_48k.wav`
  - Verification:
    - `backend/.venv/bin/python -m pytest tests/ -v` passed (**36/36** tests, including new `tests/test_fsk_and_causal_ranging.py`)
    - `backend/.venv/bin/python two_phone_test.py --mode offline-sim` passed (`3.000 m` true, `85.0 ms` OS jitter, wall reflection + noise → `3.0013 m` estimated, error `0.0013 m < 0.15 m`, `sync=0.992`, `CRC-16=True`, `HMAC-SHA3=True`)
- **Phase 2 — Frontend (`frontend/`):** Paused
- **Phase 2 — FPGA (`fpga/`):** Complete (`existing_sha3/` untouched)
  - `fpga/rtl/mic_array_rx.v`: synchronous 4-channel digital sample capture on `100 MHz` clk using `sample_valid` strobe (parameterized width, explicit reset, 0 DSP slices)
  - `fpga/rtl/xnor_correlator.v`: zero-DSP-slice 64-tap 1-bit sign XNOR matched filter (`2–6 kHz` chirp template `64'hFFE01FC07C0F87C3`) with programmable threshold and parameterized multipath lockout (`LOCKOUT_SAMPLES` default `720`)
  - `fpga/rtl/uart_tx.v`: `921,600` baud 8N1 UART TX at `100 MHz` (`CLKS_PER_BIT = 109`, ~0.46% error) emitting the exact 15-byte little-endian frame `0xAA | dt12 | dt13 | dt14 | sha3_pass | 0x55`
  - `fpga/rtl/sha3_tlul_adapter.sv`: synthesizable 64-bit TL-UL master FSM driving `sha3_slim_top` (`0x00`–`0x28` register map) for Vivado/Libero/Verilator
  - `fpga/rtl/sha3_auth_stub.v`: `iverilog 11.0`-compatible simulation stub with identical handshake ports (explicitly marked simulation-only; works around `keccak_core.sv:29` unpacked array literal limitation)
  - `fpga/rtl/tdoa_uart_top.v`: top-level `100 MHz` (`10 ns` resolution) timestamp capture, unsigned modular `dt12`/`dt13`/`dt14` calculation with missing-channel sentinel `0xFFFFFFFF`, `sha3_auth_valid` gating, and `uart_tx` dispatch
  - `fpga/Makefile` & `fpga/tb/test_echobeacon.py` (+ `fpga/tb/tb_waves.v`): `iverilog -g2012` syntax check clean; `make SIM=icarus` (`cocotb 1.9.2` + `iverilog 11.0`) passed **4/4** tests (`TESTS=4 PASS=4 FAIL=0`) with real bit-level UART decoding and `dump.vcd` generated:
    - 34° plane wave with noise + 1.5× stronger delayed wall reflection (`dt12=140`, `dt13=150`, `dt14=290`, `sha3_pass=1`)
    - `sha3_pass=0` gating verification
    - Missing-channel timeout reporting `dt14=0xFFFFFFFF`
    - Mid-run reset recovery

---

## PHASE 3 — FRONTEND IMPLEMENTATION

**Status:** Implemented & Build Verified (Live browser runtime integration NOT tested)

### 1. Implementation Summary
- Built the production React + Vite + Tailwind CSS frontend in `frontend/` using a Field Instrumentation design system (`#090C0B` / `#101513` / `#151C19` surfaces, `#B8F36B` signal green, `#70D69B` verified green, `#E9B45C` warning amber, `#F16B68` critical red, `Inter` + `IBM Plex Mono` typography with system fallbacks).
- Kept the architecture strictly compact with zero charting, state-management, icon, or animation library dependencies.
- Neither `backend/` nor `fpga/` was modified.

### 2. Files Created
- Configuration: `frontend/package.json`, `frontend/vite.config.js`, `frontend/postcss.config.js`, `frontend/tailwind.config.js`, `frontend/index.html`
- Source (`src/`):
  - `frontend/src/main.jsx` — React 18 entry point
  - `frontend/src/index.css` — Design tokens, tabular numeral utilities, focus rings, `prefers-reduced-motion` support
  - `frontend/src/hooks/useEchoBeacon.js` — Central WebSocket, staleness, reconnection, `POST /mode`, and `POST /sos` hook
  - `frontend/src/components/RadarHUD.jsx` — HTML5 Canvas acoustic localization radar + telemetry sidebar + correlation SVG chart + mode selector
  - `frontend/src/components/VictimSOS.jsx` — High-contrast emergency SOS interface + `LOCAL ONLY` fallback + pure-black `UI VISUAL STANDBY` overlay
  - `frontend/src/App.jsx` — Persistent operational header and two-tab view shell (`RESCUER RADAR HUD` | `VICTIM SOS`)

### 3. Backend Contracts Inspected (Read-Only)
Inspected `backend/app/api/main_app.py`, `backend/app/api/sos_app.py`, `backend/app/models.py`, `backend/app/config.py`, `backend/app/main.py`, and `backend/app/hardware/bearing.py`:
- **CORS discrepancy:** Neither `create_main_app` (port `8000`) nor `create_sos_app` (port `5000`) configures `CORSMiddleware`. Cross-origin browser `fetch()` calls from a separate Vite dev origin (e.g., `http://localhost:5173`) may be blocked by browser CORS policy unless CORS middleware or a reverse proxy is added outside Phase 3 scope.
- **`WS ws://localhost:8000/ws`:** Emits `TelemetryPacket` JSON every `250 ms` (`allow_nan=False`):
  - `mode`: `"SIM_FPGA" | "REPLAY_LOG" | "LIVE_AUDIO"` (required)
  - `victim_id`: `string | null`
  - `hmac_sha3_verified`: `boolean` (default `false`)
  - `distance_m`: `number | null` (finite only)
  - `trend`: `"CLOSER" | "FARTHER" | "STABLE" | "UNKNOWN"`
  - `bearing_deg`: `number | null` (finite only)
  - `snr_db`: `number | null` (finite only)
  - `corr_peaks`: `number[]` (finite floats rounded to 6 decimals)
- **`POST http://localhost:8000/mode`:** Request `{"mode": OperatingMode}` → Response `{"mode": OperatingMode, "previous_mode": OperatingMode}`
- **`POST http://localhost:5000/sos`:** Request `{"active": boolean}` → Response `{"active": boolean, "responder_running": boolean, "responder_state": string}`
- **Bearing convention (`bearing.py`):** Mathematical azimuth `atan2(u_y, u_x)` normalized to `[0, 360)` where `0° = +X` (right/East), `90° = +Y` (up/North), counter-clockwise positive. `RadarHUD.jsx` renders using this exact convention.

### 4. Integration & Safety Behavior
- **WebSocket lifecycle (`useEchoBeacon.js`):** Connects to `ws://localhost:8000/ws`, prevents duplicate sockets, parses JSON defensively against `TelemetryPacket`, cleans up on unmount, and reconnects with exponential backoff (`500 ms` initial, `2×` growth, `±25%` jitter, `15 s` cap, reset on open).
- **Stale telemetry detection:** Checks every `250 ms`; if no valid frame arrives for `> 1.5 s`, transitions to `STALE` while preserving last received values and displaying a visible warning banner. Distinct states: `CONNECTED` (shown as `LIVE`), `STALE`, `RECONNECTING`, `DISCONNECTED`.
- **Null-safe rendering:** Never coerces `null` to `0` and rejects `NaN`/`Infinity`. Renders `—` for unavailable numeric readouts, `NO LOCK` when distance/bearing is missing, and `BEARING N/A` when bearing is unavailable. Preserves `0°` as a valid bearing.
- **SHA-3 verification gating:** Strictly gated by `hmac_sha3_verified === true`. All other values (`false`, `null`, `undefined`, invalid) show `CRYPTOGRAPHIC VERIFICATION NOT CONFIRMED`.
- **Mode switching (`POST /mode`):** `5 s` timeout via `AbortController`, prevents duplicate concurrent requests, surfaces HTTP/network/timeout/payload errors, and only updates `confirmedMode` on confirmed backend response.
- **SOS control (`POST /sos`):** `5 s` timeout, prevents duplicate concurrent requests, distinguishes server-confirmed (`SOS ACTIVE — SERVER CONFIRMED` / `SOS INACTIVE — SERVER CONFIRMED`) from offline fallback (`SOS ACTIVE — LOCAL ONLY` / `SOS INACTIVE — LOCAL ONLY`), and never claims server receipt when offline.
- **UI Visual Standby (`VictimSOS.jsx`):** Pure `#000000` full-screen frontend overlay explicitly labeled `UI VISUAL STANDBY` with no claim of hardware OLED power management.

### 5. Build Verification
- **Command executed:** `cd frontend && npm install && npm run build`
- **Install result:** Passed (`129` packages added, `0` vulnerabilities)
- **Build result:** Passed (`vite v6.4.6`, `30` modules transformed, built in `732 ms`):
  - `dist/index.html` `0.84 kB` (`gzip: 0.47 kB`)
  - `dist/assets/index-CZ5D0W83.css` `19.61 kB` (`gzip: 4.65 kB`)
  - `dist/assets/index-BgBP8j2a.js` `175.50 kB` (`gzip: 55.47 kB`)

### 6. Verification Matrix
- **Implemented:** All Phase 3 frontend files and features above
- **Build verified:** `npm install` and `npm run build` succeeded with zero errors
- **Runtime verified:** Not tested (no browser E2E or live dual-server session executed in this phase)
- **Known limitations:**
  1. Live browser rendering across viewports (`1440×900`, `1280×800`, `1024×768`, mobile) and live WebSocket streaming against a running backend were not executed in this environment.

---

## PHASE 3.5 — LIVE TWO-WAY ACOUSTIC TRACKING & VICTIM PHONE NODE

**Status:** Complete & Verified (`fpga/` untouched)

### Changes Made
1. **FastAPI CORS (`backend/app/api/main_app.py`, `backend/app/api/sos_app.py`):**
   - Added `CORSMiddleware` with `allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"]`, `allow_methods=["*"]`, and `allow_headers=["*"]`.
2. **Active Periodic Ranging in `LIVE_AUDIO` (`backend/app/modes/live_audio.py`, `backend/app/state.py`):**
   - Note: actual module path is `backend/app/modes/live_audio.py` (no `backend/app/audio/` directory in repo).
   - Added background active ping loop (`2.5 s` interval) that plays the 48 kHz rescuer chirp (`blocksize=2048`), records `1.4 s` continuously (`blocksize=2048`), runs `analyze_causal_exchange()` (with calibrated `d_offset_m`, configurable via constructor or `ECHOBEACON_D_OFFSET_M`), and updates `distance_m`, `snr_db`, `corr_peaks`, `hmac_sha3_verified`, and `trend` (`CLOSER` if distance drops `> 0.12 m`, `FARTHER` if it rises `> 0.12 m`, `STABLE` otherwise).
   - Wired `AppState.set_mode()` and `AppState.shutdown()` to start/stop active ranging when entering/leaving `LIVE_AUDIO`.
3. **Range-Only Fallback Dot on Radar (`frontend/src/components/RadarHUD.jsx`):**
   - When `distance_m` is a valid finite non-negative number and `bearing_deg` is `null` (1-mic laptop mode without FPGA), renders the pulsing victim echo dot along the forward `0°` axis at its true scaled radius with a subtle dashed range ring, shows the `RANGE ONLY` status badge, and displays `BEARING N/A (1-MIC MODE)`.
4. **Standalone Phone Victim Responder (`frontend/public/victim-node.html`):**
   - Self-contained single-file HTML/JS responder using Web Audio API (`48 kHz`, AEC/NS/AGC disabled), pure-JS SHA3-256 / HMAC-SHA3-256 + CRC-16-CCITT (byte-for-byte verified against Python `VictimPacket.build`), and real-time matched-filter chirp detection that automatically transmits the two-part causal reply (`Part 1` 150 ms 2–6 kHz chirp + `80 ms` gap + `Part 2` 96-bit BFSK `dt_v` + `HMAC-SHA3-256` packet) hands-free.

### Verification
- **JS vs Python packet cross-check:** `buildVictimPacket(12345, "echobeacon-phase1-hmac-sha3-key!")` → `30399fc58ddd2d6c` (exact match in both Node.js and Python).
- **Backend tests:** `cd backend && .venv/bin/python -m pytest tests/ -v` passed (**37/37** passed in `1.06 s`).
- **Frontend build:** `cd frontend && npm run build` passed (`vite v6.4.6`, `dist/assets/index-CMfcmtg2.js` `176.01 kB`, built in `771 ms`).

