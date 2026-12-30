// Synchronous 4-channel digital sample capture on the 100 MHz system clock.
// Uses a `sample_valid` strobe to preserve 48 kHz sample ordering.
// Zero DSP slices; explicit active-low synchronous reset.

`timescale 1ns/1ps

module mic_array_rx #(
    parameter integer SAMPLE_WIDTH = 16
) (
    input  wire                           clk,
    input  wire                           rst_n,
    input  wire                           sample_valid,
    input  wire signed [SAMPLE_WIDTH-1:0] ch0_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch1_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch2_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch3_in,
    output reg  signed [SAMPLE_WIDTH-1:0] ch0_sample,
    output reg  signed [SAMPLE_WIDTH-1:0] ch1_sample,
    output reg  signed [SAMPLE_WIDTH-1:0] ch2_sample,
    output reg  signed [SAMPLE_WIDTH-1:0] ch3_sample,
    output reg                            ch0_sign,
    output reg                            ch1_sign,
    output reg                            ch2_sign,
    output reg                            ch3_sign,
    output reg                            out_valid,
    output reg         [31:0]             sample_count
);

    always @(posedge clk) begin
        if (!rst_n) begin
            ch0_sample   <= {SAMPLE_WIDTH{1'b0}};
            ch1_sample   <= {SAMPLE_WIDTH{1'b0}};
            ch2_sample   <= {SAMPLE_WIDTH{1'b0}};
            ch3_sample   <= {SAMPLE_WIDTH{1'b0}};
            ch0_sign     <= 1'b0;
            ch1_sign     <= 1'b0;
            ch2_sign     <= 1'b0;
            ch3_sign     <= 1'b0;
            out_valid    <= 1'b0;
            sample_count <= 32'd0;
        end else begin
            out_valid <= sample_valid;
            if (sample_valid) begin
                ch0_sample   <= ch0_in;
                ch1_sample   <= ch1_in;
                ch2_sample   <= ch2_in;
                ch3_sample   <= ch3_in;
                // 1-bit sign: 1 for non-negative (>= 0), 0 for negative (< 0)
                ch0_sign     <= ~ch0_in[SAMPLE_WIDTH-1];
                ch1_sign     <= ~ch1_in[SAMPLE_WIDTH-1];
                ch2_sign     <= ~ch2_in[SAMPLE_WIDTH-1];
                ch3_sign     <= ~ch3_in[SAMPLE_WIDTH-1];
                sample_count <= sample_count + 32'd1;
            end
        end
    end

endmodule
