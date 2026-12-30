// =============================================================================
// File        : rtl/sha3_pkg.sv
// Project     : SHA-3 / Keccak v4 Slim Apex (Microchip PolarFire SoC MPFS095T)
// Description : FIPS 202 mode parameters, lane metrics, domain separation,
//               and register address mapping.
// =============================================================================
`timescale 1ns/1ps

/* verilator lint_off DECLFILENAME */
package sha3_pkg;
/* verilator lint_on DECLFILENAME */

  typedef enum logic [1:0] {
    MODE_SHA3_256 = 2'b00,
    MODE_SHA3_512 = 2'b01,
    MODE_SHAKE128 = 2'b10,
    MODE_SHAKE256 = 2'b11
  } sha3_mode_t;

  function automatic logic [4:0] rate_lanes(input sha3_mode_t mode);
    case (mode)
      MODE_SHA3_256: rate_lanes = 5'd17; // 136 B
      MODE_SHA3_512: rate_lanes = 5'd9;  //  72 B
      MODE_SHAKE128: rate_lanes = 5'd21; // 168 B
      MODE_SHAKE256: rate_lanes = 5'd17; // 136 B
      default:       rate_lanes = 5'd17;
    endcase
  endfunction

  function automatic logic [3:0] digest_lanes(input sha3_mode_t mode);
    case (mode)
      MODE_SHA3_256: digest_lanes = 4'd4; // 256 bits = 32 B
      MODE_SHA3_512: digest_lanes = 4'd8; // 512 bits = 64 B
      MODE_SHAKE128: digest_lanes = 4'd4; // 256 bits = 32 B
      MODE_SHAKE256: digest_lanes = 4'd8; // 512 bits = 64 B
      default:       digest_lanes = 4'd4;
    endcase
  endfunction

  function automatic logic [7:0] ds_suffix(input sha3_mode_t mode);
    case (mode)
      MODE_SHA3_256: ds_suffix = 8'h06;
      MODE_SHA3_512: ds_suffix = 8'h06;
      MODE_SHAKE128: ds_suffix = 8'h1F;
      MODE_SHAKE256: ds_suffix = 8'h1F;
      default:       ds_suffix = 8'h06;
    endcase
  endfunction

endpackage : sha3_pkg
