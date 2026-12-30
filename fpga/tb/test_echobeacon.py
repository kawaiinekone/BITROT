"""cocotb testbench for EchoBeacon Phase 2 FPGA RTL (tdoa_uart_top).

Simulates:
- 4-channel plane wavefront arriving from 34° azimuth across a documented 4-mic array
- Additive noise + stronger (1.5x) delayed multipath wall reflection
- Missing-channel timeout reporting sentinel 0xFFFFFFFF
- Mid-run synchronous reset recovery
- SHA-3 authentication pass (1) vs fail (0) gating
- Real bit-level UART 8N1 decoding on `uart_tx_pin` at 921,600 baud (CLKS_PER_BIT=109)
"""

from __future__ import annotations

import math
import random
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

# Clock & UART timing (100.0 MHz Arty A7-100T)
CLK_PERIOD_NS = 10
CLKS_PER_BIT = 109
FRAME_BYTES = 15
MISSING_DELTA = 0xFFFFFFFF

# Sample pacing in simulation (each 48 kHz sample strobe spaced by SAMPLE_DIV clks)
SAMPLE_DIV = 10
FS_HZ = 48_000
SPEED_OF_SOUND_MPS = 343.0

# Correlator configuration (matches xnor_correlator.v)
TAPS = 64
CORR_THRESHOLD = 58  # Out of 64 bits (robust to small additive noise)

# Documented planar 4-mic array geometry (meters)
MIC_POSITIONS_M: tuple[tuple[float, float], ...] = (
    (0.00, 0.00),       # Ch 0 (reference)
    (0.12, 0.00),       # Ch 1
    (0.06, 0.103923),   # Ch 2
    (0.18, 0.103923),   # Ch 3
)


def generate_chirp_samples(n: int = TAPS, fs: int = FS_HZ) -> list[int]:
    """Generate deterministic signed 16-bit 2-6 kHz linear chirp matching RTL template."""
    f0, f1 = 2000.0, 6000.0
    dur = n / float(fs)
    out: list[int] = []
    for k in range(n):
        t = k / float(fs)
        phase = 2.0 * math.pi * (f0 * t + 0.5 * ((f1 - f0) / dur) * t * t)
        val = int(round(12000.0 * math.sin(phase)))
        out.append(val)
    return out


def compute_plane_wave_delays(azimuth_deg: float = 34.0) -> list[int]:
    """Compute non-negative sample delays relative to Ch 0 for an incoming plane wave.

    For a wave arriving at azimuth_deg, project each mic position onto the wave
    normal vector so Ch 0 has delay 0 and other mics have positive arrival delays.
    """
    rad = math.radians(azimuth_deg)
    ux, uy = math.cos(rad), math.sin(rad)
    raw = [
        ((x - MIC_POSITIONS_M[0][0]) * ux + (y - MIC_POSITIONS_M[0][1]) * uy)
        / SPEED_OF_SOUND_MPS
        * FS_HZ
        for (x, y) in MIC_POSITIONS_M
    ]
    # Shift so earliest is positive integer delay >= 0 with ch0 arriving first
    return [int(round(abs(d))) for d in raw]


def clamp_s16(val: float) -> int:
    iv = int(round(val))
    return max(-32768, min(32767, iv))


async def reset_dut(dut, cycles: int = 8) -> None:
    dut.rst_n.value = 0
    dut.sample_valid.value = 0
    dut.ch0_in.value = 0
    dut.ch1_in.value = 0
    dut.ch2_in.value = 0
    dut.ch3_in.value = 0
    dut.corr_threshold.value = CORR_THRESHOLD
    dut.auth_msg_word.value = 0x0102030405060708
    dut.auth_expected_tag.value = 0xDEADBEEF
    dut.stub_sha3_pass.value = 1
    for _ in range(cycles):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)


async def uart_rx_frame(dut, num_bytes: int = FRAME_BYTES, timeout_clks: int = 40_000) -> bytes:
    """Bit-bang 8N1 UART receiver sampling actual `uart_tx_pin` at CLKS_PER_BIT."""
    received = bytearray()
    for byte_idx in range(num_bytes):
        # Wait for falling edge (start bit == 0)
        waited = 0
        while int(dut.uart_tx_pin.value) != 0:
            await RisingEdge(dut.clk)
            waited += 1
            if waited > timeout_clks:
                raise TimeoutError(f"UART start bit timeout waiting for byte {byte_idx}")

        # Wait to center of data bit 0 (1.5 bit periods from start edge)
        for _ in range(CLKS_PER_BIT + (CLKS_PER_BIT // 2)):
            await RisingEdge(dut.clk)

        byte_val = 0
        for bit_idx in range(8):
            bit = int(dut.uart_tx_pin.value)
            byte_val |= (bit << bit_idx)
            if bit_idx < 7:
                for _ in range(CLKS_PER_BIT):
                    await RisingEdge(dut.clk)

        # Sample center of stop bit (must be 1)
        for _ in range(CLKS_PER_BIT):
            await RisingEdge(dut.clk)
        assert int(dut.uart_tx_pin.value) == 1, f"UART stop bit error on byte {byte_idx}"

        received.append(byte_val)
    return bytes(received)


def parse_frame(raw: bytes) -> tuple[int, int, int, int]:
    assert len(raw) == FRAME_BYTES, f"Expected {FRAME_BYTES} bytes, got {len(raw)}"
    header, dt12, dt13, dt14, sha3_pass, footer = struct.unpack("<BIIIBB", raw)
    assert header == 0xAA, f"Bad header: 0x{header:02X}"
    assert footer == 0x55, f"Bad footer: 0x{footer:02X}"
    return dt12, dt13, dt14, sha3_pass


async def drive_wavefront(
    dut,
    delays: list[int],
    active_mask: tuple[bool, bool, bool, bool] = (True, True, True, True),
    add_multipath: bool = True,
    noise_amp: float = 400.0,
    seed: int = 1234,
    total_samples: int = 300,
) -> None:
    """Drive 4 delayed chirp streams with optional noise & stronger delayed wall echo."""
    rng = random.Random(seed)
    chirp = generate_chirp_samples()
    lead_pad = 16
    multipath_delay = 70  # After 64-tap direct chirp, inside LOCKOUT_SAMPLES=160

    # Pre-build signed 16-bit waveforms per channel
    waveforms: list[list[int]] = []
    for ch in range(4):
        buf = [rng.uniform(-noise_amp, noise_amp) for _ in range(total_samples)]
        if active_mask[ch]:
            start_direct = lead_pad + delays[ch]
            for i, s in enumerate(chirp):
                idx = start_direct + i
                if 0 <= idx < total_samples:
                    buf[idx] += s
            if add_multipath:
                start_echo = start_direct + multipath_delay
                for i, s in enumerate(chirp):
                    idx = start_echo + i
                    if 0 <= idx < total_samples:
                        # Stronger (1.5x) wall reflection arriving after direct path
                        buf[idx] += 1.5 * s
        waveforms.append([clamp_s16(v) for v in buf])

    for n in range(total_samples):
        dut.ch0_in.value = waveforms[0][n]
        dut.ch1_in.value = waveforms[1][n]
        dut.ch2_in.value = waveforms[2][n]
        dut.ch3_in.value = waveforms[3][n]
        dut.sample_valid.value = 1
        await RisingEdge(dut.clk)
        dut.sample_valid.value = 0
        for _ in range(SAMPLE_DIV - 1):
            await RisingEdge(dut.clk)


@cocotb.test()
async def test_plane_wave_34deg_with_noise_and_multipath(dut):
    """34° plane wave with additive noise + 1.5x stronger delayed wall echo, sha3_pass=1."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, units="ns").start())
    await reset_dut(dut)
    dut.stub_sha3_pass.value = 1

    delays = compute_plane_wave_delays(34.0)
    expected_dt = [(delays[k] - delays[0]) * SAMPLE_DIV for k in (1, 2, 3)]
    dut._log.info("34 deg delays (samples)=%s expected_dt (clks)=%s", delays, expected_dt)

    rx_task = cocotb.start_soon(uart_rx_frame(dut))
    await drive_wavefront(dut, delays, add_multipath=True, noise_amp=400.0, seed=42)
    raw = await rx_task

    dt12, dt13, dt14, sha3_pass = parse_frame(raw)
    dut._log.info("RX frame: dt12=%d dt13=%d dt14=%d sha3_pass=%d", dt12, dt13, dt14, sha3_pass)

    assert (dt12, dt13, dt14) == tuple(expected_dt), (
        f"Expected {tuple(expected_dt)}, got {(dt12, dt13, dt14)}"
    )
    assert sha3_pass == 1


@cocotb.test()
async def test_sha3_pass_zero_gated(dut):
    """Same 34° wavefront with stub_sha3_pass=0 must transmit sha3_pass=0."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, units="ns").start())
    await reset_dut(dut)
    dut.stub_sha3_pass.value = 0

    delays = compute_plane_wave_delays(34.0)
    expected_dt = [(delays[k] - delays[0]) * SAMPLE_DIV for k in (1, 2, 3)]

    rx_task = cocotb.start_soon(uart_rx_frame(dut))
    await drive_wavefront(dut, delays, add_multipath=True, noise_amp=200.0, seed=99)
    raw = await rx_task

    dt12, dt13, dt14, sha3_pass = parse_frame(raw)
    assert (dt12, dt13, dt14) == tuple(expected_dt)
    assert sha3_pass == 0


@cocotb.test()
async def test_missing_channel_reports_sentinel(dut):
    """Missing ch3 must trigger timeout and emit dt14 = 0xFFFFFFFF."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, units="ns").start())
    await reset_dut(dut)
    dut.stub_sha3_pass.value = 1

    delays = compute_plane_wave_delays(34.0)
    expected_dt12 = (delays[1] - delays[0]) * SAMPLE_DIV
    expected_dt13 = (delays[2] - delays[0]) * SAMPLE_DIV

    rx_task = cocotb.start_soon(uart_rx_frame(dut))
    await drive_wavefront(
        dut,
        delays,
        active_mask=(True, True, True, False),
        add_multipath=False,
        noise_amp=150.0,
        seed=7,
        total_samples=260,
    )
    raw = await rx_task

    dt12, dt13, dt14, sha3_pass = parse_frame(raw)
    assert dt12 == expected_dt12
    assert dt13 == expected_dt13
    assert dt14 == MISSING_DELTA
    assert sha3_pass == 1


@cocotb.test()
async def test_mid_run_reset_recovery(dut):
    """Mid-run reset clears partial state cleanly and allows normal subsequent capture."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, units="ns").start())
    await reset_dut(dut)

    delays = compute_plane_wave_delays(34.0)
    expected_dt = [(delays[k] - delays[0]) * SAMPLE_DIV for k in (1, 2, 3)]

    # Start a partial waveform (enough to trigger early channels, not complete)
    await drive_wavefront(
        dut,
        delays,
        active_mask=(True, False, False, False),
        add_multipath=False,
        total_samples=90,
    )

    # Assert reset mid-run
    await reset_dut(dut, cycles=5)
    assert int(dut.uart_busy.value) == 0
    assert int(dut.uart_tx_pin.value) == 1
    assert int(dut.seen_vec.value) == 0

    # Follow with a clean full 4-channel capture
    dut.stub_sha3_pass.value = 1
    rx_task = cocotb.start_soon(uart_rx_frame(dut))
    await drive_wavefront(dut, delays, add_multipath=False, noise_amp=100.0, seed=55)
    raw = await rx_task

    dt12, dt13, dt14, sha3_pass = parse_frame(raw)
    assert (dt12, dt13, dt14) == tuple(expected_dt)
    assert sha3_pass == 1
