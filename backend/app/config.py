"""Shared configuration constants for EchoBeacon backend."""

from __future__ import annotations

SAMPLE_RATE_HZ: int = 48_000
SPEED_OF_SOUND_MPS: float = 343.0

# Deterministic linear chirp parameters
CHIRP_DURATION_S: float = 0.150
CHIRP_NUM_SAMPLES: int = int(SAMPLE_RATE_HZ * CHIRP_DURATION_S)  # 7200
CHIRP_F_START_HZ: float = 2_000.0
CHIRP_F_END_HZ: float = 6_000.0
CHIRP_TUKEY_ALPHA: float = 0.15

# Bandpass filter parameters
BANDPASS_LOW_HZ: float = 2_000.0
BANDPASS_HIGH_HZ: float = 6_000.0
BANDPASS_ORDER: int = 4

# Correlation / multipath lockout parameters
LOCKOUT_DURATION_S: float = 0.015
LOCKOUT_SAMPLES: int = int(SAMPLE_RATE_HZ * LOCKOUT_DURATION_S)  # 720
DEFAULT_PEAK_THRESHOLD: float = 0.35

# Ranging parameters
DEFAULT_D_OFFSET_M: float = 0.0
MAX_RANGE_M: float = 100.0

# Audio-band BFSK modem parameters (Part 2 causal acoustic reply)
FSK_F0_HZ: float = 3_000.0
FSK_F1_HZ: float = 4_500.0
FSK_BIT_DURATION_S: float = 0.010
FSK_SAMPLES_PER_BIT: int = int(SAMPLE_RATE_HZ * FSK_BIT_DURATION_S)  # 480
FSK_PREAMBLE: int = 0xAAAA  # 16-bit alternating preamble
FSK_SYNC_WORD: int = 0x2DD4  # 16-bit sync word
FSK_HEADER_BITS: int = 32  # 16-bit preamble + 16-bit sync word
FSK_PAYLOAD_BITS: int = 64  # [16-bit dt_v | 32-bit HMAC-SHA3-256 | 16-bit CRC-16]
FSK_GUARD_GAP_S: float = 0.080
FSK_GUARD_GAP_SAMPLES: int = int(SAMPLE_RATE_HZ * FSK_GUARD_GAP_S)  # 3840

# Victim responder duty cycle (200 ms listen / 800 ms sleep)
RESPONDER_LISTEN_S: float = 0.200
RESPONDER_SLEEP_S: float = 0.800
RESPONDER_DEFAULT_KEY: bytes = b"echobeacon-phase1-hmac-sha3-key!"

# Hardware / UART parameters
SERIAL_BAUDRATE: int = 921_600
SERIAL_FRAME_SIZE: int = 15
SERIAL_HEADER: int = 0xAA
SERIAL_FOOTER: int = 0x55

# Triangular mic array geometry (meters) for TDOA bearing estimation
# Default equilateral array with 0.12 m spacing around origin
MIC_POSITIONS_M: tuple[tuple[float, float], tuple[float, float], tuple[float, float]] = (
    (0.0, 0.0),
    (0.12, 0.0),
    (0.06, 0.10392304845413264),
)

# API server settings
MAIN_API_HOST: str = "0.0.0.0"
MAIN_API_PORT: int = 8000
SOS_API_HOST: str = "0.0.0.0"
SOS_API_PORT: int = 5000
WS_BROADCAST_INTERVAL_S: float = 0.250
