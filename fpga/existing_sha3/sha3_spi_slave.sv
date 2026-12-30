// =============================================================================
// File        : rtl/sha3_spi_slave.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : Synchronous Mode 0 SPI Slave (CPOL=0, CPHA=0) with 2-FF CDC
//               synchronizers. Frames: [1B cmd/addr: bit7=W/nR, bits6:0=addr]
//               followed by [8B 64-bit data, MSB-first].
// =============================================================================
`timescale 1ns/1ps
`default_nettype none

module sha3_spi_slave (
  input  logic        clk,
  input  logic        rst_n,

  // External 4-pin SPI Slave
  input  logic        spi_sclk,
  input  logic        spi_cs_n,
  input  logic        spi_mosi,
  output logic        spi_miso,

  // Internal Master Interface into TL-UL Engine
  output logic        spi_active,
  output logic        m_a_valid,
  input  logic        m_a_ready,
  output logic [2:0]  m_a_opcode,
  output logic [7:0]  m_a_address,
  output logic [63:0] m_a_data,

  input  logic        m_d_valid,
  input  logic [63:0] m_d_data,
  input  logic        m_d_error
);

  // 2-FF Clock-Domain Synchronizers
  logic [2:0] sclk_sync;
  logic [1:0] cs_n_sync;
  logic [1:0] mosi_sync;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      sclk_sync <= 3'b000;
      cs_n_sync <= 2'b11;
      mosi_sync <= 2'b00;
    end else begin
      sclk_sync <= {sclk_sync[1:0], spi_sclk};
      cs_n_sync <= {cs_n_sync[0],   spi_cs_n};
      mosi_sync <= {mosi_sync[0],   spi_mosi};
    end
  end

  wire cs_active = ~cs_n_sync[1];
  wire sclk_rise = (sclk_sync[2:1] == 2'b01);
  wire sclk_fall = (sclk_sync[2:1] == 2'b10);
  wire mosi_bit  = mosi_sync[1];

  assign spi_active = cs_active;

  typedef enum logic [2:0] {
    SPI_IDLE     = 3'd0,
    SPI_CMD      = 3'd1,
    SPI_RD_ISSUE = 3'd2,
    SPI_RD_WAIT  = 3'd3,
    SPI_DATA     = 3'd4,
    SPI_WR_ISSUE = 3'd5
  } spi_state_t;

  spi_state_t  state;
  logic [7:0]  cmd_shift;
  logic [63:0] rx_shift;
  logic [63:0] tx_shift;
  logic [6:0]  bit_cnt;
  logic        is_write;
  logic [6:0]  reg_addr;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state       <= SPI_IDLE;
      cmd_shift   <= 8'h0;
      rx_shift    <= 64'h0;
      tx_shift    <= 64'h0;
      bit_cnt     <= 7'd0;
      is_write    <= 1'b0;
      reg_addr    <= 7'd0;
      spi_miso    <= 1'b0;
      m_a_valid   <= 1'b0;
      m_a_opcode  <= 3'd0;
      m_a_address <= 8'h0;
      m_a_data    <= 64'h0;
    end else if (!cs_active) begin
      state     <= SPI_IDLE;
      bit_cnt   <= 7'd0;
      m_a_valid <= 1'b0;
      spi_miso  <= 1'b0;
    end else begin
      if (m_a_valid && m_a_ready) begin
        m_a_valid <= 1'b0;
      end

      case (state)
        SPI_IDLE: begin
          bit_cnt  <= 7'd0;
          tx_shift <= 64'h0;
          state    <= SPI_CMD;
        end

        SPI_CMD: begin
          if (sclk_rise) begin
            logic [7:0] next_cmd;
            next_cmd = {cmd_shift[6:0], mosi_bit};
            cmd_shift <= next_cmd;
            if (bit_cnt == 7'd7) begin
              bit_cnt  <= 7'd0;
              is_write <= next_cmd[7];
              reg_addr <= next_cmd[6:0];
              if (next_cmd[7]) begin
                state <= SPI_DATA;
              end else begin
                m_a_valid   <= 1'b1;
                m_a_opcode  <= 3'd4; // TL_GET
                m_a_address <= {1'b0, next_cmd[6:0]};
                m_a_data    <= 64'h0;
                state       <= SPI_RD_ISSUE;
              end
            end else begin
              bit_cnt <= bit_cnt + 7'd1;
            end
          end
        end

        SPI_RD_ISSUE: begin
          if (!m_a_valid) begin
            state <= SPI_RD_WAIT;
          end
          if (m_d_valid) begin
            tx_shift <= m_d_error ? 64'h0 : m_d_data;
            spi_miso <= m_d_error ? 1'b0  : m_d_data[63];
            state    <= SPI_DATA;
          end
        end

        SPI_RD_WAIT: begin
          if (m_d_valid) begin
            tx_shift <= m_d_error ? 64'h0 : m_d_data;
            spi_miso <= m_d_error ? 1'b0  : m_d_data[63];
            state    <= SPI_DATA;
          end
        end

        SPI_DATA: begin
          if (sclk_rise) begin
            rx_shift <= {rx_shift[62:0], mosi_bit};
            if (bit_cnt == 7'd63) begin
              bit_cnt <= 7'd0;
              if (is_write) begin
                m_a_valid   <= 1'b1;
                m_a_opcode  <= 3'd0; // TL_PUT_FULL
                m_a_address <= {1'b0, reg_addr};
                m_a_data    <= {rx_shift[62:0], mosi_bit};
                state       <= SPI_WR_ISSUE;
              end else begin
                state <= SPI_IDLE;
              end
            end else begin
              bit_cnt <= bit_cnt + 7'd1;
            end
          end

          if (!is_write && sclk_fall && (bit_cnt != 7'd0)) begin
            tx_shift <= {tx_shift[62:0], 1'b0};
            spi_miso <= tx_shift[62];
          end
        end

        SPI_WR_ISSUE: begin
          if (!m_a_valid) begin
            state <= SPI_IDLE;
          end
        end

        default: state <= SPI_IDLE;
      endcase
    end
  end

endmodule : sha3_spi_slave

`default_nettype wire
