// 921,600 baud 8N1 UART transmitter at 100.0 MHz (CLKS_PER_BIT = 109, ~0.46% error).
// Serializes the exact 15-byte little-endian EchoBeacon frame:
//   [0xAA | dt12[31:0] | dt13[31:0] | dt14[31:0] | sha3_pass[7:0] | 0x55]

`timescale 1ns/1ps

module uart_tx #(
    parameter integer CLKS_PER_BIT = 109  // round(100_000_000 / 921_600)
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,
    input  wire [31:0] dt12,
    input  wire [31:0] dt13,
    input  wire [31:0] dt14,
    input  wire [7:0]  sha3_pass,
    output reg         tx,
    output reg         busy,
    output reg         done
);

    localparam [1:0] ST_IDLE  = 2'd0;
    localparam [1:0] ST_START = 2'd1;
    localparam [1:0] ST_DATA  = 2'd2;
    localparam [1:0] ST_STOP  = 2'd3;

    reg [1:0]  state;
    reg [15:0] clk_cnt;
    reg [2:0]  bit_idx;
    reg [3:0]  byte_idx;
    reg [7:0]  frame_bytes [0:14];
    reg [7:0]  cur_byte;

    integer k;
    always @(posedge clk) begin
        if (!rst_n) begin
            state    <= ST_IDLE;
            clk_cnt  <= 16'd0;
            bit_idx  <= 3'd0;
            byte_idx <= 4'd0;
            cur_byte <= 8'h00;
            tx       <= 1'b1;  // UART idle line is high
            busy     <= 1'b0;
            done     <= 1'b0;
            for (k = 0; k < 15; k = k + 1) begin
                frame_bytes[k] <= 8'h00;
            end
        end else begin
            done <= 1'b0;

            case (state)
                ST_IDLE: begin
                    tx      <= 1'b1;
                    clk_cnt <= 16'd0;
                    bit_idx <= 3'd0;
                    if (start && !busy) begin
                        // Latch exact 15-byte little-endian frame
                        frame_bytes[0]  <= 8'hAA;
                        frame_bytes[1]  <= dt12[7:0];
                        frame_bytes[2]  <= dt12[15:8];
                        frame_bytes[3]  <= dt12[23:16];
                        frame_bytes[4]  <= dt12[31:24];
                        frame_bytes[5]  <= dt13[7:0];
                        frame_bytes[6]  <= dt13[15:8];
                        frame_bytes[7]  <= dt13[23:16];
                        frame_bytes[8]  <= dt13[31:24];
                        frame_bytes[9]  <= dt14[7:0];
                        frame_bytes[10] <= dt14[15:8];
                        frame_bytes[11] <= dt14[23:16];
                        frame_bytes[12] <= dt14[31:24];
                        frame_bytes[13] <= sha3_pass;
                        frame_bytes[14] <= 8'h55;

                        cur_byte <= 8'hAA;
                        byte_idx <= 4'd0;
                        busy     <= 1'b1;
                        tx       <= 1'b0;  // Start bit
                        state    <= ST_START;
                    end
                end

                ST_START: begin
                    tx <= 1'b0;
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        clk_cnt <= 16'd0;
                        bit_idx <= 3'd0;
                        state   <= ST_DATA;
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                ST_DATA: begin
                    tx <= cur_byte[bit_idx];
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        clk_cnt <= 16'd0;
                        if (bit_idx == 3'd7) begin
                            bit_idx <= 3'd0;
                            state   <= ST_STOP;
                        end else begin
                            bit_idx <= bit_idx + 3'd1;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                ST_STOP: begin
                    tx <= 1'b1;
                    if (clk_cnt == CLKS_PER_BIT - 1) begin
                        clk_cnt <= 16'd0;
                        if (byte_idx == 4'd14) begin
                            busy  <= 1'b0;
                            done  <= 1'b1;
                            state <= ST_IDLE;
                        end else begin
                            byte_idx <= byte_idx + 4'd1;
                            cur_byte <= frame_bytes[byte_idx + 4'd1];
                            tx       <= 1'b0;
                            state    <= ST_START;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
