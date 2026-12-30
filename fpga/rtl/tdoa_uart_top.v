// EchoBeacon top-level TDOA + SHA-3 gate + UART transmitter RTL.
// Target: Digilent Arty A7-100T (xc7a100tcsg324-1), 100.0 MHz clk (10 ns ts resolution),
//         921,600 baud 8N1 UART emitting 15-byte little-endian frames:
//         [0xAA | dt12[31:0] | dt13[31:0] | dt14[31:0] | sha3_pass[7:0] | 0x55]

`timescale 1ns/1ps

module tdoa_uart_top #(
    parameter integer SAMPLE_WIDTH    = 16,
    parameter integer TAPS            = 64,
    parameter integer SCORE_WIDTH     = 7,
    parameter integer LOCKOUT_SAMPLES = 720,
    parameter integer CLKS_PER_BIT    = 109,
    parameter integer TIMEOUT_CLKS    = 200_000,  // 2 ms collection window at 100 MHz
    parameter [31:0]  MISSING_DELTA   = 32'hFFFF_FFFF
) (
    input  wire                           clk,
    input  wire                           rst_n,
    input  wire                           sample_valid,
    input  wire signed [SAMPLE_WIDTH-1:0] ch0_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch1_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch2_in,
    input  wire signed [SAMPLE_WIDTH-1:0] ch3_in,
    input  wire        [SCORE_WIDTH-1:0]  corr_threshold,
    input  wire        [63:0]             auth_msg_word,
    input  wire        [31:0]             auth_expected_tag,
    // Simulation-only control for `sha3_auth_stub` (ignored in synthesis wrapper)
    input  wire                           stub_sha3_pass,
    output wire                           uart_tx_pin,
    output wire                           uart_busy,
    output wire                           frame_done,
    output wire        [3:0]              detect_vec,
    output wire        [3:0]              seen_vec,
    output wire                           sha3_auth_valid,
    output reg         [31:0]             dt12_out,
    output reg         [31:0]             dt13_out,
    output reg         [31:0]             dt14_out,
    output reg         [7:0]              sha3_pass_out
);

    // -------------------------------------------------------------------------
    // 1. Synchronous 4-channel capture
    // -------------------------------------------------------------------------
    wire ch0_sign, ch1_sign, ch2_sign, ch3_sign;
    wire rx_valid;
    wire [31:0] sample_count_unused;

    mic_array_rx #(
        .SAMPLE_WIDTH(SAMPLE_WIDTH)
    ) u_mic_rx (
        .clk          (clk),
        .rst_n        (rst_n),
        .sample_valid (sample_valid),
        .ch0_in       (ch0_in),
        .ch1_in       (ch1_in),
        .ch2_in       (ch2_in),
        .ch3_in       (ch3_in),
        .ch0_sample   (),
        .ch1_sample   (),
        .ch2_sample   (),
        .ch3_sample   (),
        .ch0_sign     (ch0_sign),
        .ch1_sign     (ch1_sign),
        .ch2_sign     (ch2_sign),
        .ch3_sign     (ch3_sign),
        .out_valid    (rx_valid),
        .sample_count (sample_count_unused)
    );

    // -------------------------------------------------------------------------
    // 2. Four zero-DSP-slice 1-bit XNOR chirp correlators
    // -------------------------------------------------------------------------
    wire det0, det1, det2, det3;

    xnor_correlator #(
        .TAPS(TAPS),
        .SCORE_WIDTH(SCORE_WIDTH),
        .LOCKOUT_SAMPLES(LOCKOUT_SAMPLES)
    ) u_corr0 (
        .clk          (clk),
        .rst_n        (rst_n),
        .sample_valid (rx_valid),
        .sample_sign  (ch0_sign),
        .threshold    (corr_threshold),
        .score        (),
        .detect_pulse (det0),
        .in_lockout   ()
    );

    xnor_correlator #(
        .TAPS(TAPS),
        .SCORE_WIDTH(SCORE_WIDTH),
        .LOCKOUT_SAMPLES(LOCKOUT_SAMPLES)
    ) u_corr1 (
        .clk          (clk),
        .rst_n        (rst_n),
        .sample_valid (rx_valid),
        .sample_sign  (ch1_sign),
        .threshold    (corr_threshold),
        .score        (),
        .detect_pulse (det1),
        .in_lockout   ()
    );

    xnor_correlator #(
        .TAPS(TAPS),
        .SCORE_WIDTH(SCORE_WIDTH),
        .LOCKOUT_SAMPLES(LOCKOUT_SAMPLES)
    ) u_corr2 (
        .clk          (clk),
        .rst_n        (rst_n),
        .sample_valid (rx_valid),
        .sample_sign  (ch2_sign),
        .threshold    (corr_threshold),
        .score        (),
        .detect_pulse (det2),
        .in_lockout   ()
    );

    xnor_correlator #(
        .TAPS(TAPS),
        .SCORE_WIDTH(SCORE_WIDTH),
        .LOCKOUT_SAMPLES(LOCKOUT_SAMPLES)
    ) u_corr3 (
        .clk          (clk),
        .rst_n        (rst_n),
        .sample_valid (rx_valid),
        .sample_sign  (ch3_sign),
        .threshold    (corr_threshold),
        .score        (),
        .detect_pulse (det3),
        .in_lockout   ()
    );

    assign detect_vec = {det3, det2, det1, det0};

    // -------------------------------------------------------------------------
    // 3. SHA-3 authentication handshake (simulation stub for iverilog 11.0;
    //    swap with `sha3_tlul_adapter` + `sha3_slim_top` for Vivado/Libero)
    // -------------------------------------------------------------------------
    reg  auth_start;
    wire auth_busy;
    wire auth_done;
    wire auth_pass;

    assign sha3_auth_valid = auth_done;

    sha3_auth_stub u_sha3_auth (
        .clk            (clk),
        .rst_n          (rst_n),
        .auth_start     (auth_start),
        .msg_word       (auth_msg_word),
        .expected_tag   (auth_expected_tag),
        .auth_busy      (auth_busy),
        .auth_done      (auth_done),
        .auth_pass      (auth_pass),
        .stub_pass_ctrl (stub_sha3_pass)
    );

    // -------------------------------------------------------------------------
    // 4. UART TX (921,600 baud 8N1 at 100 MHz, 15-byte little-endian frame)
    // -------------------------------------------------------------------------
    reg  uart_start;
    wire uart_done;

    assign frame_done = uart_done;

    uart_tx #(
        .CLKS_PER_BIT(CLKS_PER_BIT)
    ) u_uart_tx (
        .clk       (clk),
        .rst_n     (rst_n),
        .start     (uart_start),
        .dt12      (dt12_out),
        .dt13      (dt13_out),
        .dt14      (dt14_out),
        .sha3_pass (sha3_pass_out),
        .tx        (uart_tx_pin),
        .busy      (uart_busy),
        .done      (uart_done)
    );

    // -------------------------------------------------------------------------
    // 5. 100 MHz timestamp counter & TDOA capture FSM
    // -------------------------------------------------------------------------
    localparam [1:0] ST_IDLE      = 2'd0;
    localparam [1:0] ST_COLLECT   = 2'd1;
    localparam [1:0] ST_AUTH_WAIT = 2'd2;
    localparam [1:0] ST_UART_WAIT = 2'd3;

    reg [1:0]  state;
    reg [31:0] ts_cnt;
    reg [31:0] wait_cnt;
    reg [3:0]  seen_ch;
    reg [31:0] t_ch0, t_ch1, t_ch2, t_ch3;

    assign seen_vec = seen_ch;

    // Next-state views of arrival flags & timestamps to avoid losing same-cycle arrivals
    wire [3:0]  seen_next = seen_ch | detect_vec;
    wire [31:0] t0_next   = (det0 && !seen_ch[0]) ? ts_cnt : t_ch0;
    wire [31:0] t1_next   = (det1 && !seen_ch[1]) ? ts_cnt : t_ch1;
    wire [31:0] t2_next   = (det2 && !seen_ch[2]) ? ts_cnt : t_ch2;
    wire [31:0] t3_next   = (det3 && !seen_ch[3]) ? ts_cnt : t_ch3;

    always @(posedge clk) begin
        if (!rst_n) begin
            state         <= ST_IDLE;
            ts_cnt        <= 32'd0;
            wait_cnt      <= 32'd0;
            seen_ch       <= 4'b0000;
            t_ch0         <= 32'd0;
            t_ch1         <= 32'd0;
            t_ch2         <= 32'd0;
            t_ch3         <= 32'd0;
            dt12_out      <= 32'd0;
            dt13_out      <= 32'd0;
            dt14_out      <= 32'd0;
            sha3_pass_out <= 8'd0;
            auth_start    <= 1'b0;
            uart_start    <= 1'b0;
        end else begin
            ts_cnt     <= ts_cnt + 32'd1;
            auth_start <= 1'b0;
            uart_start <= 1'b0;

            case (state)
                ST_IDLE: begin
                    wait_cnt <= 32'd0;
                    if (detect_vec != 4'b0000) begin
                        seen_ch <= seen_next;
                        t_ch0   <= t0_next;
                        t_ch1   <= t1_next;
                        t_ch2   <= t2_next;
                        t_ch3   <= t3_next;
                        if (seen_next == 4'b1111) begin
                            dt12_out   <= t1_next - t0_next;
                            dt13_out   <= t2_next - t0_next;
                            dt14_out   <= t3_next - t0_next;
                            auth_start <= 1'b1;
                            state      <= ST_AUTH_WAIT;
                        end else begin
                            state <= ST_COLLECT;
                        end
                    end
                end

                ST_COLLECT: begin
                    seen_ch  <= seen_next;
                    t_ch0    <= t0_next;
                    t_ch1    <= t1_next;
                    t_ch2    <= t2_next;
                    t_ch3    <= t3_next;
                    wait_cnt <= wait_cnt + 32'd1;

                    if (seen_next == 4'b1111 || wait_cnt >= (TIMEOUT_CLKS - 1)) begin
                        // Modular unsigned 32-bit subtraction handles counter wraparound.
                        // Missing channels report MISSING_DELTA (32'hFFFF_FFFF).
                        dt12_out   <= (seen_next[0] && seen_next[1]) ? (t1_next - t0_next) : MISSING_DELTA;
                        dt13_out   <= (seen_next[0] && seen_next[2]) ? (t2_next - t0_next) : MISSING_DELTA;
                        dt14_out   <= (seen_next[0] && seen_next[3]) ? (t3_next - t0_next) : MISSING_DELTA;
                        auth_start <= 1'b1;
                        state      <= ST_AUTH_WAIT;
                    end
                end

                ST_AUTH_WAIT: begin
                    // Gate UART transmission strictly on sha3_auth_valid (auth_done)
                    if (auth_done) begin
                        sha3_pass_out <= {7'd0, auth_pass};
                        uart_start    <= 1'b1;
                        state         <= ST_UART_WAIT;
                    end
                end

                ST_UART_WAIT: begin
                    if (uart_done) begin
                        seen_ch  <= 4'b0000;
                        wait_cnt <= 32'd0;
                        state    <= ST_IDLE;
                    end
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
