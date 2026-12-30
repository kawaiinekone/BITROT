// =============================================================================
// File        : rtl/sha3_slim_top.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : Top-level module integrating 64-bit TL-UL slave, 4-pin SPI slave,
//               direct-XOR keccak_core, and hardware zeroization.
// =============================================================================
`timescale 1ns/1ps

module sha3_slim_top (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        tamper_n,

  // External 4-Pin Mode 0 SPI Slave
  input  logic        spi_sclk,
  input  logic        spi_cs_n,
  input  logic        spi_mosi,
  output logic        spi_miso,

  // 64-bit Native TileLink-UL (TL-UL) Channel A (Request)
  input  logic        a_valid,
  output logic        a_ready,
  input  logic [2:0]  a_opcode,
  input  logic [2:0]  a_param,
  input  logic [2:0]  a_size,
  input  logic [3:0]  a_source,
  input  logic [7:0]  a_address,
  input  logic [7:0]  a_mask,
  input  logic [63:0] a_data,

  // 64-bit Native TileLink-UL (TL-UL) Channel D (Response)
  output logic        d_valid,
  input  logic        d_ready,
  output logic [2:0]  d_opcode,
  output logic [1:0]  d_param,
  output logic [2:0]  d_size,
  output logic [3:0]  d_source,
  output logic        d_sink,
  output logic [63:0] d_data,
  output logic        d_error,

  // Interrupt
  output logic        irq
);

  // SPI Master Interface signals
  logic        spi_active;
  logic        spi_m_a_valid;
  logic        spi_m_a_ready;
  logic [2:0]  spi_m_a_opcode;
  logic [7:0]  spi_m_a_address;
  logic [63:0] spi_m_a_data;

  logic        bus_d_valid;
  logic [63:0] bus_d_data;
  logic        bus_d_error;

  sha3_spi_slave u_spi (
    .clk         (clk),
    .rst_n       (rst_n),
    .spi_sclk    (spi_sclk),
    .spi_cs_n    (spi_cs_n),
    .spi_mosi    (spi_mosi),
    .spi_miso    (spi_miso),
    .spi_active  (spi_active),
    .m_a_valid   (spi_m_a_valid),
    .m_a_ready   (spi_m_a_ready),
    .m_a_opcode  (spi_m_a_opcode),
    .m_a_address (spi_m_a_address),
    .m_a_data    (spi_m_a_data),
    .m_d_valid   (bus_d_valid),
    .m_d_data    (bus_d_data),
    .m_d_error   (bus_d_error)
  );

  // Multiplex between Native TL-UL and SPI Master
  logic        mux_a_valid;
  logic        mux_a_ready;
  logic [2:0]  mux_a_opcode;
  logic [2:0]  mux_a_param;
  logic [2:0]  mux_a_size;
  logic [3:0]  mux_a_source;
  logic [7:0]  mux_a_address;
  logic [7:0]  mux_a_mask;
  logic [63:0] mux_a_data;

  logic        mux_d_valid;
  logic        mux_d_ready;
  logic [2:0]  mux_d_opcode;
  logic [1:0]  mux_d_param;
  logic [2:0]  mux_d_size;
  logic [3:0]  mux_d_source;
  logic        mux_d_sink;
  logic [63:0] mux_d_data;
  logic        mux_d_error;

  assign mux_a_valid   = spi_active ? spi_m_a_valid   : a_valid;
  assign mux_a_opcode  = spi_active ? spi_m_a_opcode  : a_opcode;
  assign mux_a_param   = spi_active ? 3'd0            : a_param;
  assign mux_a_size    = spi_active ? 3'd3            : a_size;
  assign mux_a_source  = spi_active ? 4'd0            : a_source;
  assign mux_a_address = spi_active ? spi_m_a_address : a_address;
  assign mux_a_mask    = spi_active ? 8'hFF           : a_mask;
  assign mux_a_data    = spi_active ? spi_m_a_data    : a_data;

  assign a_ready       = spi_active ? 1'b0            : mux_a_ready;
  assign spi_m_a_ready = spi_active ? mux_a_ready     : 1'b0;

  assign mux_d_ready   = spi_active ? 1'b1            : d_ready;

  assign d_valid       = spi_active ? 1'b0            : mux_d_valid;
  assign d_opcode      = mux_d_opcode;
  assign d_param       = mux_d_param;
  assign d_size        = mux_d_size;
  assign d_source      = mux_d_source;
  assign d_sink        = mux_d_sink;
  assign d_data        = mux_d_data;
  assign d_error       = mux_d_error;

  assign bus_d_valid   = mux_d_valid;
  assign bus_d_data    = mux_d_data;
  assign bus_d_error   = mux_d_error;

  sha3_slim_bus u_bus (
    .clk       (clk),
    .rst_n     (rst_n),
    .tamper_n  (tamper_n),
    .a_valid   (mux_a_valid),
    .a_ready   (mux_a_ready),
    .a_opcode  (mux_a_opcode),
    .a_param   (mux_a_param),
    .a_size    (mux_a_size),
    .a_source  (mux_a_source),
    .a_address (mux_a_address),
    .a_mask    (mux_a_mask),
    .a_data    (mux_a_data),
    .d_valid   (mux_d_valid),
    .d_ready   (mux_d_ready),
    .d_opcode  (mux_d_opcode),
    .d_param   (mux_d_param),
    .d_size    (mux_d_size),
    .d_source  (mux_d_source),
    .d_sink    (mux_d_sink),
    .d_data    (mux_d_data),
    .d_error   (mux_d_error),
    .irq       (irq)
  );

endmodule : sha3_slim_top
