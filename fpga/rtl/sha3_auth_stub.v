// SIMULATION STUB ONLY — NOT FOR SYNTHESIS.
// Clean iverilog 11.0-compatible behavioral model matching `sha3_tlul_adapter.sv`'s
// exact handshake ports (`clk`, `rst_n`, `auth_start`, `msg_word`, `expected_tag`,
// `auth_busy`, `auth_done`, `auth_pass`).
//
// Why this exists: `iverilog 11.0` fails to parse unpacked array literals (`'{...}`)
// in `fpga/existing_sha3/keccak_core.sv:29`. Use `sha3_tlul_adapter.sv` +
// `sha3_slim_top.sv` for Vivado/Libero/Verilator builds.
//
// Pass/fail result is controlled by the testbench via `stub_pass_ctrl`.

`timescale 1ns/1ps

module sha3_auth_stub #(
    parameter integer LATENCY_CYCLES = 13  // Matches Keccak-f[1600] 2-round unrolled latency
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        auth_start,
    input  wire [63:0] msg_word,
    input  wire [31:0] expected_tag,
    output reg         auth_busy,
    output reg         auth_done,
    output reg         auth_pass,
    // Simulation-only testbench control input
    input  wire        stub_pass_ctrl
);

    reg [7:0]  cnt;
    reg        pass_latched;
    reg [63:0] unused_msg;
    reg [31:0] unused_tag;

    always @(posedge clk) begin
        if (!rst_n) begin
            cnt          <= 8'd0;
            pass_latched <= 1'b0;
            unused_msg   <= 64'd0;
            unused_tag   <= 32'd0;
            auth_busy    <= 1'b0;
            auth_done    <= 1'b0;
            auth_pass    <= 1'b0;
        end else begin
            auth_done <= 1'b0;

            if (!auth_busy) begin
                if (auth_start) begin
                    auth_busy    <= 1'b1;
                    cnt          <= LATENCY_CYCLES[7:0];
                    pass_latched <= stub_pass_ctrl;
                    unused_msg   <= msg_word;
                    unused_tag   <= expected_tag;
                end
            end else begin
                if (cnt <= 8'd1) begin
                    auth_busy <= 1'b0;
                    auth_done <= 1'b1;
                    auth_pass <= pass_latched;
                    cnt       <= 8'd0;
                end else begin
                    cnt <= cnt - 8'd1;
                end
            end
        end
    end

endmodule
