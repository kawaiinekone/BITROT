// Zero-DSP-slice 1-bit sign XNOR matched filter for a 2-6 kHz linear chirp.
// Outputs correlation score (0..TAPS) and an earliest-arrival detection pulse
// with programmable threshold and parameterized multipath lockout window.

`timescale 1ns/1ps

module xnor_correlator #(
    parameter integer TAPS            = 64,
    parameter integer SCORE_WIDTH     = 7,
    parameter integer LOCKOUT_SAMPLES = 720,  // 15 ms at 48 kHz
    // Deterministic 64-tap 2-6 kHz chirp sign template at 48 kHz (shift-reg aligned)
    parameter [TAPS-1:0] TEMPLATE     = 64'hFFE01FC07C0F87C3
) (
    input  wire                   clk,
    input  wire                   rst_n,
    input  wire                   sample_valid,
    input  wire                   sample_sign,
    input  wire [SCORE_WIDTH-1:0] threshold,
    output reg  [SCORE_WIDTH-1:0] score,
    output reg                    detect_pulse,
    output wire                   in_lockout
);

    reg [TAPS-1:0] shift_reg;
    reg [15:0]     valid_cnt;
    reg [15:0]     lockout_cnt;

    wire [TAPS-1:0] next_shift = {shift_reg[TAPS-2:0], sample_sign};
    wire [TAPS-1:0] xnor_vec   = ~(next_shift ^ TEMPLATE);

    reg [SCORE_WIDTH-1:0] popcount;
    integer i;
    always @(*) begin
        popcount = {SCORE_WIDTH{1'b0}};
        for (i = 0; i < TAPS; i = i + 1) begin
            popcount = popcount + xnor_vec[i];
        end
    end

    assign in_lockout = (lockout_cnt != 16'd0);

    always @(posedge clk) begin
        if (!rst_n) begin
            shift_reg    <= {TAPS{1'b0}};
            valid_cnt    <= 16'd0;
            lockout_cnt  <= 16'd0;
            score        <= {SCORE_WIDTH{1'b0}};
            detect_pulse <= 1'b0;
        end else begin
            detect_pulse <= 1'b0;

            if (sample_valid) begin
                shift_reg <= next_shift;
                score     <= popcount;

                if (valid_cnt < TAPS[15:0]) begin
                    valid_cnt <= valid_cnt + 16'd1;
                end

                if (lockout_cnt != 16'd0) begin
                    lockout_cnt <= lockout_cnt - 16'd1;
                end else if (valid_cnt >= (TAPS - 1) && popcount >= threshold) begin
                    // Earliest-arrival lock: fire 1-cycle pulse and enter multipath lockout
                    detect_pulse <= 1'b1;
                    lockout_cnt  <= LOCKOUT_SAMPLES[15:0];
                end
            end
        end
    end

endmodule
