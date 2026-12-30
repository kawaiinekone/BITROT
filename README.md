# BITROT

Acoustic rescue localization and authenticated two-way ranging platform combining a **FastAPI DSP backend**, **FPGA TDOA & SHA-3 RTL**, and a **React + Vite Radar HUD** with a standalone **victim phone responder**.

> Note: Internal module namespaces and earlier build logs refer to the project's working title, **EchoBeacon**. See [`BUILD_STATUS.md`](BUILD_STATUS.md) for the detailed phase-by-phase build log and verification results.

## Repository Layout

```text
BITROT/
├── backend/              # FastAPI dual-server backend, DSP, ranging, hardware bridge & tests
│   ├── app/
│   │   ├── api/          # Main API (:8000, WS /ws, POST /mode) & SOS API (:5000, POST /sos)
│   │   ├── dsp/          # 2–6 kHz linear chirp, Butterworth filter, FFT correlation, BFSK, ranging
│   │   ├── hardware/     # 921600-baud UART bridge & triangular-array TDOA bearing solver
│   │   ├── modes/        # SIM_FPGA, REPLAY_LOG, and LIVE_AUDIO operating modes
│   │   ├── victim/       # Duty-cycled responder & HMAC-SHA3-256 + CRC-16 packet handling
│   │   ├── config.py     # Shared acoustic, FSK, serial, and API constants
│   │   └── state.py      # Shared AppState coordinating APIs and active ranging
│   ├── tests/            # pytest suite (DSP, FSK/causal ranging, hardware, victim, API)
│   ├── live_range.py     # Live acoustic ranging CLI
│   ├── two_phone_test.py # Standalone causal two-way ranging CLI (offline-sim / victim / rescuer)
│   └── requirements.txt
├── fpga/                 # Verilog/SystemVerilog RTL & cocotb verification
│   ├── rtl/              # mic_array_rx, xnor_correlator, uart_tx, sha3_tlul_adapter, tdoa_uart_top
│   ├── existing_sha3/    # Imported SHA-3 v4 Slim Apex RTL & PolarFire constraints
│   ├── tb/               # cocotb testbench (test_echobeacon.py) & wave wrapper
│   └── Makefile
├── frontend/             # React 18 + Vite + Tailwind CSS Radar HUD & Victim SOS UI
│   ├── public/
│   │   └── victim-node.html  # Single-file Web Audio phone responder (pure-JS HMAC-SHA3-256)
│   └── src/
│       ├── components/   # RadarHUD.jsx, VictimSOS.jsx
│       └── hooks/        # useEchoBeacon.js (WebSocket, reconnect, staleness, API calls)
├── recordings/           # Sample 1m / 2m / 3m acoustic test WAV recordings
├── shared/               # Reserved for shared schemas/assets
└── BUILD_STATUS.md       # Detailed build status & verification matrix
```

## Quick Start

### 1. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run tests
pytest tests/ -v

# Start dual API servers (main API on :8000, SOS API on :5000)
python -m app.main
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev      # Local dev server (http://localhost:5173)
npm run build    # Production build
```

For the standalone phone victim responder, serve `frontend/public/victim-node.html` over HTTPS on your local network (Web Audio microphone capture on mobile browsers requires a secure context). Local TLS files (`*.pem`, `*.key`) are gitignored and should be generated locally when needed.

### 3. Offline Acoustic Simulation

```bash
cd backend
.venv/bin/python two_phone_test.py --mode offline-sim
```

### 4. FPGA Simulation (`cocotb` + Icarus Verilog)

```bash
cd fpga
make SIM=icarus
```

> `rtl/sha3_tlul_adapter.sv` targets Vivado/Libero/Verilator synthesis; the `iverilog 11.0` cocotb flow uses `rtl/sha3_auth_stub.v` for the SHA-3 handshake interface.

## API Overview

| Server | Endpoint | Description |
| :--- | :--- | :--- |
| Main (`:8000`) | `GET /health` | Service health check |
| Main (`:8000`) | `GET /status` | Current telemetry snapshot & mode |
| Main (`:8000`) | `POST /mode` | Switch mode (`SIM_FPGA`, `REPLAY_LOG`, `LIVE_AUDIO`) |
| Main (`:8000`) | `WS /ws` | Telemetry stream every `250 ms` |
| SOS (`:5000`) | `POST /sos` | Toggle victim responder (`{"active": true\|false}`) |

## Architecture Highlights

- **Causal Two-Way Acoustic Ranging:** 150 ms `2–6 kHz` linear chirp at `48 kHz` with earliest-peak FFT cross-correlation, `15 ms` multipath lockout, and a `96`-bit BFSK reply (`3000`/`4500 Hz`) carrying the victim's self-measured turnaround time (`dt_v`).
- **Cryptographic Authentication:** `64`-bit payload (`16`-bit `dt_v` | `32`-bit truncated `HMAC-SHA3-256` | `16`-bit `CRC-16`) verified on both Python backend and the standalone JS victim node.
- **Hardware Acceleration:** Zero-DSP-slice 64-tap 1-bit sign XNOR correlator in Verilog with `921,600`-baud UART framing (`0xAA | dt12 | dt13 | dt14 | sha3_pass | 0x55`) for triangular mic-array TDOA bearing estimation.
