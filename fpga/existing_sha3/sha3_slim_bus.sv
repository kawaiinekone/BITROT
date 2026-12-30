// =============================================================================
// File        : rtl/sha3_slim_bus.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : Ultra-lean 64-bit TileLink-UL (TL-UL) slave with direct-XOR
//               absorption into keccak_core. Zero shadow buffers, 1-cycle
//               tamper zeroization, bus fault clamping, and auto-increment readout.
// =============================================================================
`timescale 1ns/1ps

import sha3_pkg::*;

module sha3_slim_bus (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        tamper_n,

  // 64-bit TileLink-UL (TL-UL) Channel A (Request)
  input  logic        a_valid,
  output logic        a_ready,
  input  logic [2:0]  a_opcode,
  input  logic [2:0]  a_param,
  input  logic [2:0]  a_size,
  input  logic [3:0]  a_source,
  input  logic [7:0]  a_address,
  input  logic [7:0]  a_mask,
  input  logic [63:0] a_data,

  // 64-bit TileLink-UL (TL-UL) Channel D (Response)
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

  // TL-UL Opcode definitions
  localparam logic [2:0] TL_PUT_FULL    = 3'd0;
  localparam logic [2:0] TL_PUT_PARTIAL = 3'd1;
  localparam logic [2:0] TL_GET         = 3'd4;
  localparam logic [2:0] TL_ACCESS_ACK  = 3'd0;
  localparam logic [2:0] TL_ACCESS_DATA = 3'd1;

  // Register Address Map
  localparam logic [7:0] ADDR_CTRL      = 8'h00;
  localparam logic [7:0] ADDR_STATUS    = 8'h08;
  localparam logic [7:0] ADDR_MSG_DATA  = 8'h10;
  localparam logic [7:0] ADDR_HASH_DATA = 8'h18;
  localparam logic [7:0] ADDR_MSG_LEN   = 8'h20;
  localparam logic [7:0] ADDR_IRQ_CTRL  = 8'h28;

  typedef enum logic [2:0] {
    S_IDLE      = 3'd0,
    S_PERM_MID  = 3'd1,
    S_WAIT_PREV = 3'd2,
    S_PAD_DS    = 3'd3,
    S_PAD_80    = 3'd4,
    S_PERM_WAIT = 3'd5,
    S_DONE      = 3'd6
  } bus_state_t;

  bus_state_t  state;
  sha3_mode_t  reg_mode;
  logic        reg_done;
  logic        reg_irq_en;
  logic        tamper_locked;
  logic        sec_violation;

  logic [4:0]  lane_idx;
  logic [2:0]  tail_bytes;
  logic [31:0] reg_msg_len;
  logic [31:0] bytes_rem;
  logic [3:0]  hash_lane_idx;

  // Keccak Core Signals
  logic        core_zeroize;
  logic        core_clear;
  logic        core_start;
  logic        core_direct_xor_en;
  logic [4:0]  core_xor_lane_idx;
  logic [63:0] core_xor_lane_data;
  logic [63:0] core_state_out [0:24];
  logic        core_busy;
  logic        core_done;

  logic [4:0]  rate_lanes_cur;
  logic [3:0]  digest_lanes_cur;
  logic [7:0]  suffix_cur;

  assign rate_lanes_cur   = rate_lanes(reg_mode);
  assign digest_lanes_cur = digest_lanes(reg_mode);
  assign suffix_cur       = ds_suffix(reg_mode);

  keccak_core u_keccak (
    .clk           (clk),
    .rst_n         (rst_n),
    .zeroize       (core_zeroize),
    .state_clear   (core_clear),
    .start         (core_start),
    .direct_xor_en (core_direct_xor_en),
    .xor_lane_idx  (core_xor_lane_idx),
    .xor_lane_data (core_xor_lane_data),
    .state_out     (core_state_out),
    .busy          (core_busy),
    .done          (core_done)
  );

  // 1-Cycle Hardware / Software Zeroization
  wire sw_zeroize = a_valid && a_ready &&
                    ((a_opcode == TL_PUT_FULL) || (a_opcode == TL_PUT_PARTIAL)) &&
                    (a_address == ADDR_CTRL) && a_data[8];
  assign core_zeroize = !tamper_n || sw_zeroize;

  wire final_busy = (state != S_IDLE) && (state != S_DONE);
  wire engine_busy = core_busy || final_busy;

  // TL-UL a_ready backpressures during active permutation if writing MSG_DATA
  wire msg_write_req = a_valid && (a_address == ADDR_MSG_DATA) &&
                       ((a_opcode == TL_PUT_FULL) || (a_opcode == TL_PUT_PARTIAL));
  assign a_ready = (!d_valid || d_ready) && !(msg_write_req && engine_busy);

  // Combinational byte masking for 64-bit MSG_DATA write
  logic [63:0] masked_lane;
  wire has_ge8 = |bytes_rem[31:3];
  generate
    genvar gb;
    for (gb = 0; gb < 8; gb++) begin : gen_bmask
      assign masked_lane[gb*8 +: 8] =
        ((has_ge8 || (gb[2:0] < bytes_rem[2:0])) && a_mask[gb])
          ? a_data[gb*8 +: 8] : 8'h00;
    end
  endgenerate

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state              <= S_IDLE;
      reg_mode           <= MODE_SHA3_256;
      reg_done           <= 1'b0;
      reg_irq_en         <= 1'b0;
      tamper_locked      <= 1'b0;
      sec_violation      <= 1'b0;
      lane_idx           <= 5'd0;
      tail_bytes         <= 3'd0;
      reg_msg_len        <= 32'd0;
      bytes_rem          <= 32'd0;
      hash_lane_idx      <= 4'd0;
      core_clear         <= 1'b0;
      core_start         <= 1'b0;
      core_direct_xor_en <= 1'b0;
      core_xor_lane_idx  <= 5'd0;
      core_xor_lane_data <= 64'h0;
      d_valid            <= 1'b0;
      d_opcode           <= TL_ACCESS_ACK;
      d_param            <= 2'd0;
      d_size             <= 3'd3;
      d_source           <= 4'd0;
      d_sink             <= 1'b0;
      d_data             <= 64'h0;
      d_error            <= 1'b0;
      irq                <= 1'b0;
    end else if (core_zeroize) begin
      state              <= S_IDLE;
      reg_done           <= 1'b0;
      tamper_locked      <= !tamper_n ? 1'b1 : tamper_locked;
      lane_idx           <= 5'd0;
      tail_bytes         <= 3'd0;
      reg_msg_len        <= 32'd0;
      bytes_rem          <= 32'd0;
      hash_lane_idx      <= 4'd0;
      core_clear         <= 1'b0;
      core_start         <= 1'b0;
      core_direct_xor_en <= 1'b0;
      irq                <= 1'b0;
      if (a_valid && a_ready) begin
        d_valid  <= 1'b1;
        d_opcode <= (a_opcode == TL_GET) ? TL_ACCESS_DATA : TL_ACCESS_ACK;
        d_size   <= a_size;
        d_source <= a_source;
        d_data   <= 64'h0;
        d_error  <= !tamper_n;
      end else if (d_valid && d_ready) begin
        d_valid <= 1'b0;
      end
    end else begin
      core_clear         <= 1'b0;
      core_start         <= 1'b0;
      core_direct_xor_en <= 1'b0;

      if (d_valid && d_ready) begin
        d_valid <= 1'b0;
      end

      // -----------------------------------------------------------------------
      // Pipelined Final Padding & Execution FSM
      // -----------------------------------------------------------------------
      case (state)
        S_PERM_MID: begin
          if (core_done) begin
            state <= S_IDLE;
          end
        end

        S_WAIT_PREV: begin
          if (!core_busy) begin
            state <= S_PAD_DS;
          end
        end

        S_PAD_DS: begin
          // Direct-XOR domain separation byte at current tail position
          logic [63:0] ds_word;
          case (tail_bytes)
            3'd0: ds_word = {56'h0, suffix_cur};
            3'd1: ds_word = {48'h0, suffix_cur, 8'h0};
            3'd2: ds_word = {40'h0, suffix_cur, 16'h0};
            3'd3: ds_word = {32'h0, suffix_cur, 24'h0};
            3'd4: ds_word = {24'h0, suffix_cur, 32'h0};
            3'd5: ds_word = {16'h0, suffix_cur, 40'h0};
            3'd6: ds_word = {8'h0,  suffix_cur, 48'h0};
            3'd7: ds_word = {suffix_cur, 56'h0};
          endcase

          core_direct_xor_en <= 1'b1;
          core_xor_lane_idx  <= lane_idx;
          core_xor_lane_data <= ds_word ^
            ((lane_idx == (rate_lanes_cur - 5'd1)) ? 64'h8000_0000_0000_0000 : 64'h0);

          if (lane_idx == (rate_lanes_cur - 5'd1)) begin
            core_start <= 1'b1;
            state      <= S_PERM_WAIT;
          end else begin
            state      <= S_PAD_80;
          end
        end

        S_PAD_80: begin
          core_direct_xor_en <= 1'b1;
          core_xor_lane_idx  <= rate_lanes_cur - 5'd1;
          core_xor_lane_data <= 64'h8000_0000_0000_0000;
          core_start         <= 1'b1;
          state              <= S_PERM_WAIT;
        end

        S_PERM_WAIT: begin
          if (core_done) begin
            reg_done <= 1'b1;
            if (reg_irq_en) irq <= 1'b1;
            state    <= S_DONE;
          end
        end

        default: ;
      endcase

      // -----------------------------------------------------------------------
      // 1-Cycle TileLink-UL Channel A Request Handler
      // -----------------------------------------------------------------------
      if (a_valid && a_ready) begin
        logic is_write;
        logic is_read;
        is_write = (a_opcode == TL_PUT_FULL) || (a_opcode == TL_PUT_PARTIAL);
        is_read  = (a_opcode == TL_GET);

        d_valid  <= 1'b1;
        d_opcode <= is_read ? TL_ACCESS_DATA : TL_ACCESS_ACK;
        d_size   <= a_size;
        d_source <= a_source;
        d_data   <= 64'h0;
        d_error  <= 1'b0;

        if (tamper_locked) begin
          if (is_read && (a_address == ADDR_STATUS)) begin
            d_data  <= {59'd0, reg_irq_en, sec_violation, tamper_locked, reg_done, engine_busy};
            d_error <= 1'b0;
          end else begin
            d_data        <= 64'h0;
            d_error       <= 1'b1;
            sec_violation <= 1'b1;
          end
        end else if (is_write) begin
          case (a_address)
            ADDR_CTRL: begin
              if (a_data[2]) begin
                // Reset / Clear
                state         <= S_IDLE;
                reg_done      <= 1'b0;
                lane_idx      <= 5'd0;
                tail_bytes    <= 3'd0;
                hash_lane_idx <= 4'd0;
                bytes_rem     <= 32'd0;
                core_clear    <= 1'b1;
                irq           <= 1'b0;
              end else if (state == S_PERM_MID) begin
                if (a_data[0]) begin
                  reg_done      <= 1'b0;
                  hash_lane_idx <= 4'd0;
                  irq           <= 1'b0;
                  state         <= S_WAIT_PREV;
                end
              end else if (final_busy) begin
                d_error       <= 1'b1;
                sec_violation <= 1'b1;
              end else begin
                sha3_mode_t new_mode;
                if (a_data[4:3] != 2'b00) new_mode = sha3_mode_t'(a_data[4:3]);
                else if (a_data[1])       new_mode = MODE_SHA3_512;
                else                      new_mode = MODE_SHA3_256;
                reg_mode <= new_mode;

                if (a_data[0]) begin
                  // Start Padding & Final Permutation
                  reg_done      <= 1'b0;
                  hash_lane_idx <= 4'd0;
                  irq           <= 1'b0;
                  if (engine_busy) state <= S_WAIT_PREV;
                  else             state <= S_PAD_DS;
                end
              end
            end

            ADDR_MSG_DATA: begin
              if (final_busy || core_busy) begin
                d_error       <= 1'b1;
                sec_violation <= 1'b1;
              end else begin
                // Direct-XOR lane into keccak_core in 1 clock cycle!
                core_direct_xor_en <= 1'b1;
                core_xor_lane_idx  <= lane_idx;
                core_xor_lane_data <= masked_lane;

                if (has_ge8) begin
                  bytes_rem <= bytes_rem - 32'd8;
                  if (lane_idx == (rate_lanes_cur - 5'd1)) begin
                    // Block boundary reached: trigger intermediate permutation immediately
                    core_start <= 1'b1;
                    lane_idx   <= 5'd0;
                    tail_bytes <= 3'd0;
                    state      <= S_PERM_MID;
                  end else begin
                    lane_idx   <= lane_idx + 5'd1;
                    tail_bytes <= 3'd0;
                  end
                end else begin
                  // Partial final word
                  bytes_rem  <= 32'd0;
                  tail_bytes <= bytes_rem[2:0];
                end
              end
            end

            ADDR_MSG_LEN: begin
              if (final_busy) begin
                d_error       <= 1'b1;
                sec_violation <= 1'b1;
              end else begin
                reg_msg_len   <= a_data[31:0];
                bytes_rem     <= a_data[31:0];
                lane_idx      <= 5'd0;
                tail_bytes    <= 3'd0;
                hash_lane_idx <= 4'd0;
                reg_done      <= 1'b0;
                core_clear    <= 1'b1;
                state         <= S_IDLE;
              end
            end

            ADDR_IRQ_CTRL: begin
              reg_irq_en <= a_data[0];
            end

            default: begin
              d_error       <= 1'b1;
              sec_violation <= 1'b1;
            end
          endcase
        end else if (is_read) begin
          case (a_address)
            ADDR_STATUS: begin
              d_data  <= {59'd0, reg_irq_en, sec_violation, tamper_locked, reg_done, engine_busy};
              d_error <= 1'b0;
            end

            ADDR_HASH_DATA: begin
              if (!reg_done || final_busy) begin
                // DRDO Guard: Early read clamp to 0 and assert error
                d_data        <= 64'h0;
                d_error       <= 1'b1;
                sec_violation <= 1'b1;
              end else begin
                d_data  <= core_state_out[hash_lane_idx];
                d_error <= 1'b0;
                if (hash_lane_idx < (digest_lanes_cur - 4'd1)) begin
                  hash_lane_idx <= hash_lane_idx + 4'd1;
                end else begin
                  hash_lane_idx <= 4'd0; // Auto-wrap for repeated reads
                end
              end
            end

            ADDR_MSG_LEN: begin
              d_data  <= {32'd0, reg_msg_len};
              d_error <= 1'b0;
            end

            ADDR_IRQ_CTRL: begin
              d_data  <= {63'd0, reg_irq_en};
              d_error <= 1'b0;
            end

            default: begin
              // DRDO Guard: Unmapped address access clamps to 0 with d_error
              d_data        <= 64'h0;
              d_error       <= 1'b1;
              sec_violation <= 1'b1;
            end
          endcase
        end
      end
    end
  end

endmodule : sha3_slim_bus
