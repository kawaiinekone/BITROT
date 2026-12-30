# Inner SHA-3 Engine Port Map (Simulation / Platform-Independent)

For Phase 2 RTL simulation (`iverilog` + `cocotb`), instantiate the **platform-independent** engine — **do NOT instantiate `sha3_v4_disco_top`** (which uses PolarFire `INBUF`/`CLKINT` clock macros).

## Copied Files (`EchoBeacon/fpga/existing_sha3/`)

| File | Scope | Role |
|---|---|---|
| `sha3_pkg.sv` | Platform-independent | FIPS 202 modes (`MODE_SHA3_256`, `MODE_SHA3_512`, `MODE_SHAKE128`, `MODE_SHAKE256`), rate/digest/domain-separation helpers |
| `keccak_round.sv` | Platform-independent | Single-round Keccak-f[1600] permutation |
| `keccak_core.sv` | Platform-independent | Pipelined 2-round unrolled Keccak-f[1600] core (13 cycles, direct-XOR absorb, 1-cycle zeroize) |
| `sha3_slim_bus.sv` | Platform-independent | 64-bit TileLink-UL slave, register map, padding FSM, IRQ, zeroization |
| `sha3_spi_slave.sv` | Platform-independent | 4-pin Mode 0 SPI slave bridge into internal TL-UL |
| `sha3_slim_top.sv` | Platform-independent | Recommended top-level engine (`sha3_spi_slave` + `sha3_slim_bus` + `keccak_core`) |
| `sha3_v4_disco_top.sv` | PolarFire-only | Board wrapper (`INBUF`/`CLKINT`, POST FSM, telemetry UART TX) — **skip in simulation** |
| `io.pdc`, `timing.sdc` | PolarFire-only | Libero pin/timing constraints — ignored by `iverilog`/`cocotb` |

*(Original files in `/home/shubhi/Desktop/shubhi-sha3/` are untouched.)*

## Primary Module to Instantiate: `sha3_slim_top`

No PolarFire primitives. Pure SystemVerilog.

| Port | Dir | Width | Notes |
|---|---|---|---|
| `clk` | `input` | 1 | System clock |
| `rst_n` | `input` | 1 | Active-low reset |
| `tamper_n` | `input` | 1 | Active-low tamper zeroize (tie to `1'b1` during normal sim) |
| `spi_sclk` | `input` | 1 | SPI Mode 0 clock (tie to `1'b0` if using TL-UL only) |
| `spi_cs_n` | `input` | 1 | Active-low SPI CS (tie to `1'b1` if using TL-UL only) |
| `spi_mosi` | `input` | 1 | SPI MOSI (tie to `1'b0` if using TL-UL only) |
| `spi_miso` | `output` | 1 | SPI MISO (leave unconnected if using TL-UL only) |
| `a_valid` | `input` | 1 | TL-UL Channel A request valid |
| `a_ready` | `output` | 1 | TL-UL Channel A ready (backpressures `ADDR_MSG_DATA` while busy) |
| `a_opcode` | `input` | `[2:0]` | `3'd0` = PutFull, `3'd1` = PutPartial, `3'd4` = Get |
| `a_param` | `input` | `[2:0]` | Tie to `3'd0` |
| `a_size` | `input` | `[2:0]` | `3'd3` (8 bytes / 64-bit) |
| `a_source` | `input` | `[3:0]` | Transaction source ID (`4'd0` fine for single master) |
| `a_address` | `input` | `[7:0]` | Register offset (see map below) |
| `a_mask` | `input` | `[7:0]` | Byte enable mask (`8'hFF` for full 64-bit word) |
| `a_data` | `input` | `[63:0]` | Write data |
| `d_valid` | `output` | 1 | TL-UL Channel D response valid |
| `d_ready` | `input` | 1 | TL-UL Channel D ready (tie `1'b1` if always accepting) |
| `d_opcode` | `output` | `[2:0]` | `3'd0` = AccessAck, `3'd1` = AccessAckData |
| `d_param` | `output` | `[1:0]` | Reserved (`2'd0`) |
| `d_size` | `output` | `[2:0]` | Response size |
| `d_source` | `output` | `[3:0]` | Echoed `a_source` |
| `d_sink` | `output` | 1 | Reserved (`1'b0`) |
| `d_data` | `output` | `[63:0]` | Read data (digest lanes / status) |
| `d_error` | `output` | 1 | Bus error indicator |
| `irq` | `output` | 1 | Asserts high on hash completion (when enabled in `ADDR_IRQ_CTRL`) |

## Alternate Direct-Core Module: `sha3_slim_bus`

Same ports as `sha3_slim_top`, **minus** the 4 SPI ports (`spi_sclk`, `spi_cs_n`, `spi_mosi`, `spi_miso`). Use this if `tdoa_uart_top.v` only drives TL-UL.

## Low-Level Permutation Core: `keccak_core`

| Port | Dir | Width | Notes |
|---|---|---|---|
| `clk`, `rst_n` | `input` | 1 ea | Clock and active-low reset |
| `zeroize`, `state_clear` | `input` | 1 ea | 1-cycle synchronous state clear |
| `start` | `input` | 1 | Start 13-cycle Keccak-f[1600] permutation |
| `direct_xor_en` | `input` | 1 | Direct-XOR absorb enable (when idle) |
| `xor_lane_idx` | `input` | `[4:0]` | Lane index `0..24` |
| `xor_lane_data` | `input` | `[63:0]` | 64-bit word XORed into `state_reg[xor_lane_idx]` |
| `state_out` | `output` | `[63:0] [0:24]` | Full 1600-bit state (unpacked array) |
| `busy`, `done` | `output` | 1 ea | Status flags (`done` pulses 1 cycle) |

## TL-UL Register Map (`sha3_slim_bus` / `sha3_slim_top`)

| Offset | Name | Purpose |
|---|---|---|
| `0x00` | `ADDR_CTRL` | Mode select (`2'b00` = SHA3-256), start command, `a_data[8]` = software zeroize |
| `0x08` | `ADDR_STATUS` | Engine status |
| `0x10` | `ADDR_MSG_DATA` | 64-bit message input lane (auto-masked by `bytes_rem` & `a_mask`) |
| `0x18` | `ADDR_HASH_DATA` | 64-bit digest output lane (auto-increments; 4 reads for SHA3-256) |
| `0x20` | `ADDR_MSG_LEN` | Total message length in bytes |
| `0x28` | `ADDR_IRQ_CTRL` | Enable `irq` output on completion |

## Note for Phase 2 (`iverilog 11.0` Compatibility)

A dry-run syntax check (`iverilog -g2012 -t null`) on the copied files reports:
```
keccak_core.sv:29: syntax error
keccak_core.sv:29: error: syntax error localparam list.
```
Icarus Verilog `11.0` does not support SystemVerilog unpacked-array assignment patterns (`localparam logic [63:0] RC [0:23] = '{...};`). Phase 2 will need either a simulation-safe copy/wrapper in `fpga/rtl/` or a newer simulator (e.g., Verilator / Icarus Verilog 12+). The copied files in `existing_sha3/` were left unmodified.
