// =============================================================================
// File        : rtl/keccak_core.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : Pipelined 2-round unrolled Keccak-f[1600] permutation core.
//               Features direct-XOR absorption port, mid_state_reg pipeline
//               register (4-5 LUT4 levels, 225+ MHz), 13-cycle constant-time
//               permutation, and 1-cycle synchronous zeroization.
// =============================================================================
`timescale 1ns/1ps

module keccak_core (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        zeroize,
  input  logic        state_clear,
  input  logic        start,

  // Direct-XOR Absorption Interface (1 clock cycle per 64-bit word)
  input  logic        direct_xor_en,
  input  logic [4:0]  xor_lane_idx,
  input  logic [63:0] xor_lane_data,

  // Keccak State Output & Status
  output logic [63:0] state_out [0:24],
  output logic        busy,
  output logic        done
);

  localparam logic [63:0] RC [0:23] = '{
    64'h0000000000000001, 64'h0000000000008082, 64'h800000000000808a, 64'h8000000080008000,
    64'h000000000000808b, 64'h0000000080000001, 64'h8000000080008081, 64'h8000000000008009,
    64'h000000000000008a, 64'h0000000000000088, 64'h0000000080008009, 64'h000000008000000a,
    64'h000000008000808b, 64'h800000000000008b, 64'h8000000000008089, 64'h8000000000008003,
    64'h8000000000008002, 64'h8000000000000080, 64'h000000000000800a, 64'h800000008000000a,
    64'h8000000080008081, 64'h8000000000008080, 64'h0000000080000001, 64'h8000000080008008
  };

  logic [63:0] state_reg     [0:24];
  logic [63:0] mid_state_reg [0:24];
  logic [3:0]  cycle_cnt;

  assign state_out = state_reg;

  // Direct combinational XOR state view (updates immediately on direct_xor_en)
  logic [63:0] cur_state [0:24];
  generate
    genvar si;
    for (si = 0; si < 25; si++) begin : gen_cur_state
      assign cur_state[si] = (direct_xor_en && (xor_lane_idx == si[4:0]))
                           ? (state_reg[si] ^ xor_lane_data)
                           : state_reg[si];
    end
  endgenerate

  // ---------------------------------------------------------------------------
  // Cascaded 2-Round Datapath with Single Mid-Stage Pipeline Register
  // ---------------------------------------------------------------------------
  logic [63:0] round_a_in  [0:24];
  logic [63:0] round_a_out [0:24];
  logic [63:0] rc_a;

  logic [63:0] round_b_in  [0:24];
  logic [63:0] round_b_out [0:24];
  logic [63:0] rc_b;

  // Round A (even round): takes cur_state on start cycle 0, or round_b_out during cycles 1..11
  assign round_a_in = (!busy) ? cur_state : round_b_out;

  wire [4:0] rc_idx_a = (!busy) ? 5'd0 : {cycle_cnt, 1'b0};
  wire [4:0] rc_idx_b = {cycle_cnt - 4'd1, 1'b1};

  assign rc_a = (rc_idx_a < 5'd24) ? RC[rc_idx_a] : 64'h0;
  assign rc_b = (busy && rc_idx_b < 5'd24) ? RC[rc_idx_b] : 64'h0;

  keccak_round u_round_a (
    .in_state    (round_a_in),
    .round_const (rc_a),
    .out_state   (round_a_out)
  );

  // Round B (odd round): takes mid_state_reg
  assign round_b_in = mid_state_reg;

  keccak_round u_round_b (
    .in_state    (round_b_in),
    .round_const (rc_b),
    .out_state   (round_b_out)
  );

  // ---------------------------------------------------------------------------
  // Sequential Control & Constant-Time 13-Cycle Permutation Engine
  // ---------------------------------------------------------------------------
  always_ff @(posedge clk) begin
    if (!rst_n || zeroize) begin
      for (int i = 0; i < 25; i++) begin
        state_reg[i]     <= 64'h0;
        mid_state_reg[i] <= 64'h0;
      end
      cycle_cnt <= 4'd0;
      busy      <= 1'b0;
      done      <= 1'b0;
    end else if (state_clear) begin
      for (int i = 0; i < 25; i++) begin
        state_reg[i]     <= 64'h0;
        mid_state_reg[i] <= 64'h0;
      end
      cycle_cnt <= 4'd0;
      busy      <= 1'b0;
      done      <= 1'b0;
    end else begin
      done <= 1'b0;

      if (!busy) begin
        // Direct-XOR lane absorption when idle
        if (direct_xor_en && (xor_lane_idx < 5'd25)) begin
          state_reg[xor_lane_idx] <= cur_state[xor_lane_idx];
        end

        if (start) begin
          busy          <= 1'b1;
          cycle_cnt     <= 4'd1;
          mid_state_reg <= round_a_out; // Stores output of Round 0 (with RC[0])
        end
      end else begin
        // busy == 1
        if (cycle_cnt == 4'd12) begin
          // Round 23 completes from round_b_out (with RC[23])
          state_reg <= round_b_out;
          busy      <= 1'b0;
          done      <= 1'b1;
          cycle_cnt <= 4'd0;
        end else begin
          // Cycles 1 through 11: pipeline Round A into mid_state_reg
          mid_state_reg <= round_a_out;
          cycle_cnt     <= cycle_cnt + 4'd1;
        end
      end
    end
  end

endmodule : keccak_core
