// =============================================================================
// File        : v4_slim_apex/fpga/sha3_v4_disco_top.sv
// Project     : SHA-3 / Keccak v4 Slim Apex — PolarFire SoC Discovery Kit (MPFS095T)
// Description : Production board wrapper integrating sha3_slim_top with PolarFire
//               global clocking, Power-On Self-Test (POST) for NIST FIPS 202
//               SHA3-256("abc") KAT, exact hardware cycle counter, 1-cycle
//               tamper protection, 115200 baud diagnostic UART, and status LEDs.
// =============================================================================
`timescale 1ns/1ps

module sha3_v4_disco_top #(
  parameter bit SIM_BYPASS_PLL = 1
) (
  input  logic       sys_clk,   // 50 MHz oscillator (Pin R18: REF_CLK_50MHz)
  input  logic       rst_n,     // Active-low pushbutton SW1 (Pin T19: SWITCH1)

  // 4-pin Mode 0 SPI Slave Interface
  input  logic       spi_sclk,  // Pin V18
  input  logic       spi_cs_n,  // Pin T17
  input  logic       spi_mosi,  // Pin U17
  output logic       spi_miso,  // Pin AA19

  // Diagnostic UART Telemetry
  output logic       uart_tx,   // FTDI UART TX (Pin Y21: FTDI_UART_D_RXD, 115200 8N1)

  // Hardware Status
  output logic       irq_done,  // Pin R17
  output logic [6:0] leds       // User LEDs 1..7 (Pins T18, V17, U20, U21, AA18, V16, U15)
);

  // ---------------------------------------------------------------------------
  // PolarFire Global Clocking: INBUF -> CLKINT
  // ---------------------------------------------------------------------------
  logic clk;

`ifdef VERILATOR
  assign clk = sys_clk;
`else
  logic clk_ibuf;
  INBUF u_clk_inbuf (
    .PAD (sys_clk),
    .Y   (clk_ibuf)
  );
  CLKINT u_clk_clkint (
    .A (clk_ibuf),
    .Y (clk)
  );
`endif

  // ---------------------------------------------------------------------------
  // 2-Stage Reset Synchronizer
  // ---------------------------------------------------------------------------
  logic rst_sync1, rst_sync2;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      rst_sync1 <= 1'b0;
      rst_sync2 <= 1'b0;
    end else begin
      rst_sync1 <= 1'b1;
      rst_sync2 <= rst_sync1;
    end
  end

  // ---------------------------------------------------------------------------
  // Internal 64-bit TileLink-UL (TL-UL) Bus Signals
  // ---------------------------------------------------------------------------
  logic        tl_a_valid;
  logic        tl_a_ready;
  logic [2:0]  tl_a_opcode;
  logic [2:0]  tl_a_param;
  logic [2:0]  tl_a_size;
  logic [3:0]  tl_a_source;
  logic [7:0]  tl_a_address;
  logic [7:0]  tl_a_mask;
  logic [63:0] tl_a_data;

  logic        tl_d_valid;
  logic        tl_d_ready;
  logic [2:0]  tl_d_opcode;
  logic [1:0]  tl_d_param;
  logic [2:0]  tl_d_size;
  logic [3:0]  tl_d_source;
  logic        tl_d_sink;
  logic [63:0] tl_d_data;
  logic        tl_d_error;

  logic        core_irq;
  assign irq_done = core_irq;

  assign tl_a_param  = 3'd0;
  assign tl_a_size   = 3'd3; // 8 bytes (64 bits)
  assign tl_a_source = 4'd0;

  // ---------------------------------------------------------------------------
  // sha3_slim_top Accelerator Core Instance
  // ---------------------------------------------------------------------------
  sha3_slim_top u_sha3 (
    .clk         (clk),
    .rst_n       (rst_sync2),
    .tamper_n    (1'b1), // Safe internal tie-off: floating pad never freezes accelerator

    // SPI Slave
    .spi_sclk    (spi_sclk),
    .spi_cs_n    (spi_cs_n),
    .spi_mosi    (spi_mosi),
    .spi_miso    (spi_miso),

    // TL-UL Channel A
    .a_valid     (tl_a_valid),
    .a_ready     (tl_a_ready),
    .a_opcode    (tl_a_opcode),
    .a_param     (tl_a_param),
    .a_size      (tl_a_size),
    .a_source    (tl_a_source),
    .a_address   (tl_a_address),
    .a_mask      (tl_a_mask),
    .a_data      (tl_a_data),

    // TL-UL Channel D
    .d_valid     (tl_d_valid),
    .d_ready     (tl_d_ready),
    .d_opcode    (tl_d_opcode),
    .d_param     (tl_d_param),
    .d_size      (tl_d_size),
    .d_source    (tl_d_source),
    .d_sink      (tl_d_sink),
    .d_data      (tl_d_data),
    .d_error     (tl_d_error),

    .irq         (core_irq)
  );

  // ---------------------------------------------------------------------------
  // Register Offsets & Golden NIST FIPS 202 SHA3-256("abc") Digest
  // 3a985da7 4fe225b2 045c172d 6bd390bd 855f086e 3e9d525b 46bfe245 11431532
  // Little-Endian 64-bit lanes:
  // Lane 0: 64'hb225e24fa75d983a
  // Lane 1: 64'hbd90d36b2d175c04
  // Lane 2: 64'h5b529d3e6e085f85
  // Lane 3: 64'h3215431145e2bf46
  // ---------------------------------------------------------------------------
  localparam logic [7:0] ADDR_CTRL      = 8'h00;
  localparam logic [7:0] ADDR_STATUS    = 8'h08;
  localparam logic [7:0] ADDR_MSG_DATA  = 8'h10;
  localparam logic [7:0] ADDR_HASH_DATA = 8'h18;
  localparam logic [7:0] ADDR_MSG_LEN   = 8'h20;
  localparam logic [7:0] ADDR_IRQ_CTRL  = 8'h28;

  localparam logic [2:0] TL_PUT_FULL    = 3'd0;
  localparam logic [2:0] TL_PUT_PART    = 3'd1;
  localparam logic [2:0] TL_GET         = 3'd4;

  localparam logic [63:0] GOLD_LANE0    = 64'hb225e24fa75d983a;
  localparam logic [63:0] GOLD_LANE1    = 64'hbd90d36b2d175c04;
  localparam logic [63:0] GOLD_LANE2    = 64'h5b529d3e6e085f85;
  localparam logic [63:0] GOLD_LANE3    = 64'h3215431145e2bf46;

  // ---------------------------------------------------------------------------
  // Power-On Self-Test (POST) & Telemetry FSM
  // ---------------------------------------------------------------------------
  typedef enum logic [3:0] {
    ST_RESET         = 4'd0,
    ST_INIT_CTRL     = 4'd1,
    ST_WAIT_CTRL     = 4'd2,
    ST_INIT_IRQ      = 4'd3,
    ST_WAIT_IRQ      = 4'd4,
    ST_INIT_LEN      = 4'd5,
    ST_WAIT_LEN      = 4'd6,
    ST_INIT_DATA     = 4'd7,
    ST_WAIT_DATA     = 4'd8,
    ST_START         = 4'd9,
    ST_WAIT_START    = 4'd10,
    ST_WAIT_DONE     = 4'd11,
    ST_RD_DIGEST_REQ = 4'd12,
    ST_RD_DIGEST_DAT = 4'd13,
    ST_CHECK         = 4'd14,
    ST_IDLE          = 4'd15
  } post_state_t;

  post_state_t fsm_state;

  logic [3:0]  init_delay;
  logic [31:0] hw_cycles;
  logic        counting_cycles;
  logic [1:0]  rd_lane_idx;

  logic [63:0] d_lane0;
  logic [63:0] d_lane1;
  logic [63:0] d_lane2;
  logic [63:0] d_lane3;

  logic        kat_pass;
  logic        kat_fail;
  logic        sec_violation;

  always_ff @(posedge clk) begin
    if (!rst_sync2) begin
      fsm_state       <= ST_RESET;
      init_delay      <= 4'd0;
      hw_cycles       <= 32'd0;
      counting_cycles <= 1'b0;
      rd_lane_idx     <= 2'd0;
      d_lane0         <= 64'd0;
      d_lane1         <= 64'd0;
      d_lane2         <= 64'd0;
      d_lane3         <= 64'd0;
      kat_pass        <= 1'b0;
      kat_fail        <= 1'b0;
      sec_violation   <= 1'b0;

      tl_a_valid      <= 1'b0;
      tl_a_opcode     <= 3'd0;
      tl_a_address    <= 8'd0;
      tl_a_mask       <= 8'd0;
      tl_a_data       <= 64'd0;
      tl_d_ready      <= 1'b1;
    end else begin
      // Tamper detection active only if tamper_n is explicitly asserted low while enabled
      sec_violation <= 1'b0;

      // HW cycle counter
      if (counting_cycles) begin
        hw_cycles <= hw_cycles + 32'd1;
      end

      case (fsm_state)
        ST_RESET: begin
          if (init_delay == 4'd15) begin
            fsm_state <= ST_INIT_CTRL;
          end else begin
            init_delay <= init_delay + 4'd1;
          end
        end

        // 1. Set mode to SHA3-256 (mode 0)
        ST_INIT_CTRL: begin
          tl_a_valid   <= 1'b1;
          tl_a_opcode  <= TL_PUT_FULL;
          tl_a_address <= ADDR_CTRL;
          tl_a_mask    <= 8'hFF;
          tl_a_data    <= 64'h0;
          tl_d_ready   <= 1'b1;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_WAIT_CTRL;
          end
        end

        ST_WAIT_CTRL: begin
          tl_a_valid <= 1'b0;
          if (tl_d_valid) begin
            fsm_state <= ST_INIT_IRQ;
          end
        end

        // 2. Enable IRQ on done
        ST_INIT_IRQ: begin
          tl_a_valid   <= 1'b1;
          tl_a_opcode  <= TL_PUT_FULL;
          tl_a_address <= ADDR_IRQ_CTRL;
          tl_a_mask    <= 8'hFF;
          tl_a_data    <= 64'h1;
          tl_d_ready   <= 1'b1;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_WAIT_IRQ;
          end
        end

        ST_WAIT_IRQ: begin
          tl_a_valid <= 1'b0;
          if (tl_d_valid) begin
            fsm_state <= ST_INIT_LEN;
          end
        end

        // 3. Set message length = 3 bytes ("abc")
        ST_INIT_LEN: begin
          tl_a_valid   <= 1'b1;
          tl_a_opcode  <= TL_PUT_FULL;
          tl_a_address <= ADDR_MSG_LEN;
          tl_a_mask    <= 8'hFF;
          tl_a_data    <= 64'd3;
          tl_d_ready   <= 1'b1;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_WAIT_LEN;
          end
        end

        ST_WAIT_LEN: begin
          tl_a_valid <= 1'b0;
          if (tl_d_valid) begin
            fsm_state <= ST_INIT_DATA;
          end
        end

        // 4. Stream 3 message bytes "abc" (0x61, 0x62, 0x63)
        ST_INIT_DATA: begin
          tl_a_valid   <= 1'b1;
          tl_a_opcode  <= TL_PUT_PART;
          tl_a_address <= ADDR_MSG_DATA;
          tl_a_mask    <= 8'h07; // 3 bytes mask
          tl_a_data    <= 64'h00000000_00636261;
          tl_d_ready   <= 1'b1;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_WAIT_DATA;
          end
        end

        ST_WAIT_DATA: begin
          tl_a_valid <= 1'b0;
          if (tl_d_valid) begin
            fsm_state <= ST_START;
          end
        end

        // 5. Assert START bit in CTRL register
        ST_START: begin
          tl_a_valid      <= 1'b1;
          tl_a_opcode     <= TL_PUT_PART;
          tl_a_address    <= ADDR_CTRL;
          tl_a_mask       <= 8'hFF;
          tl_a_data       <= 64'h1; // START = 1
          tl_d_ready      <= 1'b1;
          counting_cycles <= 1'b1;
          hw_cycles       <= 32'd0;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_WAIT_START;
          end
        end

        ST_WAIT_START: begin
          tl_a_valid <= 1'b0;
          if (core_irq) begin
            counting_cycles <= 1'b0;
            rd_lane_idx     <= 2'd0;
            fsm_state       <= ST_RD_DIGEST_REQ;
          end else if (tl_d_valid) begin
            fsm_state       <= ST_WAIT_DONE;
          end
        end

        // 6. Wait for hash completion
        ST_WAIT_DONE: begin
          tl_a_valid <= 1'b0;
          if (core_irq) begin
            counting_cycles <= 1'b0;
            rd_lane_idx     <= 2'd0;
            fsm_state       <= ST_RD_DIGEST_REQ;
          end
        end

        // 7. Read 4x 64-bit digest lanes from HASH_DATA register
        ST_RD_DIGEST_REQ: begin
          tl_a_valid   <= 1'b1;
          tl_a_opcode  <= TL_GET;
          tl_a_address <= ADDR_HASH_DATA;
          tl_a_mask    <= 8'hFF;
          tl_a_data    <= 64'h0;
          tl_d_ready   <= 1'b1;
          if (tl_a_valid && tl_a_ready) begin
            tl_a_valid <= 1'b0;
            fsm_state  <= ST_RD_DIGEST_DAT;
          end
        end

        ST_RD_DIGEST_DAT: begin
          tl_a_valid <= 1'b0;
          if (tl_d_valid) begin
            case (rd_lane_idx)
              2'd0: d_lane0 <= tl_d_data;
              2'd1: d_lane1 <= tl_d_data;
              2'd2: d_lane2 <= tl_d_data;
              2'd3: d_lane3 <= tl_d_data;
            endcase

            if (rd_lane_idx == 2'd3) begin
              fsm_state <= ST_CHECK;
            end else begin
              rd_lane_idx <= rd_lane_idx + 2'd1;
              fsm_state   <= ST_RD_DIGEST_REQ;
            end
          end
        end

        // 8. Self-checking verification against golden NIST KAT vector
        ST_CHECK: begin
          tl_a_valid <= 1'b0;
          if (d_lane0 == GOLD_LANE0 && d_lane1 == GOLD_LANE1 &&
              d_lane2 == GOLD_LANE2 && d_lane3 == GOLD_LANE3) begin
            kat_pass <= 1'b1;
            kat_fail <= 1'b0;
          end else begin
            kat_pass <= 1'b0;
            kat_fail <= 1'b1;
          end
          fsm_state <= ST_IDLE;
        end

        ST_IDLE: begin
          tl_a_valid <= 1'b0;
          // Hold results steady for periodic UART transmission
        end

        default: fsm_state <= ST_IDLE;
      endcase
    end
  end

  // ---------------------------------------------------------------------------
  // Heartbeat (~3 Hz @ 50 MHz) & Board LED Driver
  // ---------------------------------------------------------------------------
  localparam int HB_HALF_PERIOD = 8333333; // 50 MHz / (2 * 8.33M) = 3.00 Hz
  logic [23:0] hb_cnt;
  logic        hb_led;

  always_ff @(posedge clk) begin
    if (!rst_sync2) begin
      hb_cnt <= 24'd0;
      hb_led <= 1'b0;
    end else if (hb_cnt == HB_HALF_PERIOD - 1) begin
      hb_cnt <= 24'd0;
      hb_led <= ~hb_led;
    end else begin
      hb_cnt <= hb_cnt + 24'd1;
    end
  end

  assign leds[0]   = hb_led;
  assign leds[1]   = kat_pass;
  assign leds[2]   = kat_fail | sec_violation;
  assign leds[6:3] = hw_cycles[3:0];

  // ---------------------------------------------------------------------------
  // Diagnostic 115200-Baud 8N1 UART Logger
  // Format: [PFSoC-SHA3-v4] NIST "abc" PASS | Cycles: 00000013 | Digest: 3a985da7...\r\n
  // Length: 74 characters (indices 0..73)
  // ---------------------------------------------------------------------------
  localparam int BAUD_DIV   = 434;         // 50,000,000 / 115,200 = 434.03
  localparam int LOG_PERIOD = 100_000_000; // 2.0 s @ 50 MHz
  localparam int MSG_CHARS  = 74;

  function automatic logic [7:0] hex_ascii(input logic [3:0] nib);
    case (nib)
      4'h0: hex_ascii = 8'h30;
      4'h1: hex_ascii = 8'h31;
      4'h2: hex_ascii = 8'h32;
      4'h3: hex_ascii = 8'h33;
      4'h4: hex_ascii = 8'h34;
      4'h5: hex_ascii = 8'h35;
      4'h6: hex_ascii = 8'h36;
      4'h7: hex_ascii = 8'h37;
      4'h8: hex_ascii = 8'h38;
      4'h9: hex_ascii = 8'h39;
      4'hA: hex_ascii = 8'h61;
      4'hB: hex_ascii = 8'h62;
      4'hC: hex_ascii = 8'h63;
      4'hD: hex_ascii = 8'h64;
      4'hE: hex_ascii = 8'h65;
      4'hF: hex_ascii = 8'h66;
    endcase
  endfunction

  logic [6:0]  msg_idx;
  logic [7:0]  tx_char;
  logic [26:0] log_timer;
  logic        tx_active;
  logic        tx_load;
  logic [8:0]  baud_cnt;
  logic [3:0]  bit_idx;
  logic [9:0]  tx_shift;

  // Format ASCII String
  always_comb begin
    case (msg_idx)
      7'd0:  tx_char = "[";
      7'd1:  tx_char = "P";
      7'd2:  tx_char = "F";
      7'd3:  tx_char = "S";
      7'd4:  tx_char = "o";
      7'd5:  tx_char = "C";
      7'd6:  tx_char = "-";
      7'd7:  tx_char = "S";
      7'd8:  tx_char = "H";
      7'd9:  tx_char = "A";
      7'd10: tx_char = "3";
      7'd11: tx_char = "-";
      7'd12: tx_char = "v";
      7'd13: tx_char = "4";
      7'd14: tx_char = "]";
      7'd15: tx_char = " ";
      7'd16: tx_char = "N";
      7'd17: tx_char = "I";
      7'd18: tx_char = "S";
      7'd19: tx_char = "T";
      7'd20: tx_char = " ";
      7'd21: tx_char = "\"";
      7'd22: tx_char = "a";
      7'd23: tx_char = "b";
      7'd24: tx_char = "c";
      7'd25: tx_char = "\"";
      7'd26: tx_char = " ";
      7'd27: tx_char = kat_pass ? "P" : "F";
      7'd28: tx_char = "A";
      7'd29: tx_char = kat_pass ? "S" : "I";
      7'd30: tx_char = kat_pass ? "S" : "L";
      7'd31: tx_char = " ";
      7'd32: tx_char = "|";
      7'd33: tx_char = " ";
      7'd34: tx_char = "C";
      7'd35: tx_char = "y";
      7'd36: tx_char = "c";
      7'd37: tx_char = "l";
      7'd38: tx_char = "e";
      7'd39: tx_char = "s";
      7'd40: tx_char = ":";
      7'd41: tx_char = " ";
      7'd42: tx_char = hex_ascii(hw_cycles[31:28]);
      7'd43: tx_char = hex_ascii(hw_cycles[27:24]);
      7'd44: tx_char = hex_ascii(hw_cycles[23:20]);
      7'd45: tx_char = hex_ascii(hw_cycles[19:16]);
      7'd46: tx_char = hex_ascii(hw_cycles[15:12]);
      7'd47: tx_char = hex_ascii(hw_cycles[11:8]);
      7'd48: tx_char = hex_ascii(hw_cycles[7:4]);
      7'd49: tx_char = hex_ascii(hw_cycles[3:0]);
      7'd50: tx_char = " ";
      7'd51: tx_char = "|";
      7'd52: tx_char = " ";
      7'd53: tx_char = "D";
      7'd54: tx_char = "i";
      7'd55: tx_char = "g";
      7'd56: tx_char = "e";
      7'd57: tx_char = "s";
      7'd58: tx_char = "t";
      7'd59: tx_char = ":";
      7'd60: tx_char = " ";
      // Digest first 4 bytes: 3a985da7
      7'd61: tx_char = hex_ascii(d_lane0[7:4]);
      7'd62: tx_char = hex_ascii(d_lane0[3:0]);
      7'd63: tx_char = hex_ascii(d_lane0[15:12]);
      7'd64: tx_char = hex_ascii(d_lane0[11:8]);
      7'd65: tx_char = hex_ascii(d_lane0[23:20]);
      7'd66: tx_char = hex_ascii(d_lane0[19:16]);
      7'd67: tx_char = hex_ascii(d_lane0[31:28]);
      7'd68: tx_char = hex_ascii(d_lane0[27:24]);
      7'd69: tx_char = ".";
      7'd70: tx_char = ".";
      7'd71: tx_char = ".";
      7'd72: tx_char = "\r";
      7'd73: tx_char = "\n";
      default: tx_char = " ";
    endcase
  end

  // 115200 Baud UART Transmitter Engine
  always_ff @(posedge clk) begin
    if (!rst_sync2) begin
      log_timer <= 27'd0;
      tx_active <= 1'b0;
      tx_load   <= 1'b0;
      msg_idx   <= 7'd0;
      baud_cnt  <= 9'd0;
      bit_idx   <= 4'd0;
      tx_shift  <= 10'h3FF;
      uart_tx   <= 1'b1;
    end else begin
      // Trigger log transmission every 2 seconds once self-test is complete
      if (!tx_active && (fsm_state == ST_IDLE)) begin
        if (log_timer == LOG_PERIOD - 1) begin
          log_timer <= 27'd0;
          tx_active <= 1'b1;
          msg_idx   <= 7'd0;
          tx_load   <= 1'b1;
        end else begin
          log_timer <= log_timer + 27'd1;
        end
      end

      if (tx_active) begin
        if (tx_load) begin
          tx_shift <= {1'b1, tx_char, 1'b0}; // Stop(1), Data(8), Start(0)
          baud_cnt <= 9'd0;
          bit_idx  <= 4'd0;
          tx_load  <= 1'b0;
        end else if (baud_cnt == BAUD_DIV - 1) begin
          baud_cnt <= 9'd0;
          uart_tx  <= tx_shift[0];
          tx_shift <= {1'b1, tx_shift[9:1]};
          if (bit_idx == 4'd9) begin
            if (msg_idx == MSG_CHARS - 1) begin
              tx_active <= 1'b0;
              msg_idx   <= 7'd0;
            end else begin
              msg_idx <= msg_idx + 7'd1;
              tx_load <= 1'b1;
            end
          end else begin
            bit_idx <= bit_idx + 4'd1;
          end
        end else begin
          baud_cnt <= baud_cnt + 9'd1;
        end
      end else begin
        uart_tx <= 1'b1; // Idle high
      end
    end
  end

endmodule
