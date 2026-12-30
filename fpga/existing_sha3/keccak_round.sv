// =============================================================================
// File        : rtl/keccak_round.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : Ultra-lean combinational Keccak-f[1600] single round module.
//               Optimized Theta XOR trees and 1-LUT4 Chi logic mapping.
// =============================================================================
`timescale 1ns/1ps

module keccak_round (
  input  logic [63:0] in_state    [0:24],
  input  logic [63:0] round_const,
  output logic [63:0] out_state   [0:24]
);

  function automatic logic [63:0] rotl64(input logic [63:0] val, input int shift);
    return (val << shift) | (val >> (64 - shift));
  endfunction

  // ---------------------------------------------------------------------------
  // Step 1: Theta (Theta column parity C and inter-column parity D)
  // ---------------------------------------------------------------------------
  logic [63:0] c [0:4];
  logic [63:0] d [0:4];
  logic [63:0] theta_out [0:24];

  generate
    genvar x, y;
    for (x = 0; x < 5; x++) begin : gen_theta_c
      assign c[x] = in_state[x] ^ in_state[x + 5] ^ in_state[x + 10] ^
                    in_state[x + 15] ^ in_state[x + 20];
    end

    for (x = 0; x < 5; x++) begin : gen_theta_d
      localparam int x_prev = (x + 4) % 5;
      localparam int x_next = (x + 1) % 5;
      assign d[x] = c[x_prev] ^ {c[x_next][62:0], c[x_next][63]};
    end

    for (y = 0; y < 5; y++) begin : gen_theta_y
      for (x = 0; x < 5; x++) begin : gen_theta_x
        assign theta_out[x + 5*y] = in_state[x + 5*y] ^ d[x];
      end
    end
  endgenerate

  // ---------------------------------------------------------------------------
  // Step 2 & 3: Rho and Pi (Bit-level rotation and coordinate permutation)
  // ---------------------------------------------------------------------------
  logic [63:0] b [0:24];

  assign b[0]  = theta_out[0];
  assign b[1]  = rotl64(theta_out[6],  44);
  assign b[2]  = rotl64(theta_out[12], 43);
  assign b[3]  = rotl64(theta_out[18], 21);
  assign b[4]  = rotl64(theta_out[24], 14);

  assign b[5]  = rotl64(theta_out[3],  28);
  assign b[6]  = rotl64(theta_out[9],  20);
  assign b[7]  = rotl64(theta_out[10],  3);
  assign b[8]  = rotl64(theta_out[16], 45);
  assign b[9]  = rotl64(theta_out[22], 61);

  assign b[10] = rotl64(theta_out[1],   1);
  assign b[11] = rotl64(theta_out[7],   6);
  assign b[12] = rotl64(theta_out[13], 25);
  assign b[13] = rotl64(theta_out[19],  8);
  assign b[14] = rotl64(theta_out[20], 18);

  assign b[15] = rotl64(theta_out[4],  27);
  assign b[16] = rotl64(theta_out[5],  36);
  assign b[17] = rotl64(theta_out[11], 10);
  assign b[18] = rotl64(theta_out[17], 15);
  assign b[19] = rotl64(theta_out[23], 56);

  assign b[20] = rotl64(theta_out[2],  62);
  assign b[21] = rotl64(theta_out[8],  55);
  assign b[22] = rotl64(theta_out[14], 39);
  assign b[23] = rotl64(theta_out[15], 41);
  assign b[24] = rotl64(theta_out[21],  2);

  // ---------------------------------------------------------------------------
  // Step 4 & 5: Chi (Non-linear mapping) and Iota (Round constant injection)
  // ---------------------------------------------------------------------------
  generate
    for (y = 0; y < 5; y++) begin : gen_chi_y
      for (x = 0; x < 5; x++) begin : gen_chi_x
        localparam int idx   = x + 5*y;
        localparam int idx_1 = ((x + 1) % 5) + 5*y;
        localparam int idx_2 = ((x + 2) % 5) + 5*y;
        wire [63:0] chi_val = b[idx] ^ ((~b[idx_1]) & b[idx_2]);
        if (idx == 0) begin : gen_iota
          assign out_state[0] = chi_val ^ round_const;
        end else begin : gen_passthru
          assign out_state[idx] = chi_val;
        end
      end
    end
  endgenerate

endmodule : keccak_round
