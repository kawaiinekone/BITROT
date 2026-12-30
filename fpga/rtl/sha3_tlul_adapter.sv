// Synthesizable 64-bit TileLink-UL master FSM driving `sha3_slim_top`
// (`0x00`-`0x28` register map documented in `fpga/existing_sha3/PORT_MAP.md`).
// Target: Vivado / Libero / Verilator synthesis & simulation.
// Note: For iverilog 11.0 simulation (which lacks unpacked array literals in
//       keccak_core.sv:29), use `sha3_auth_stub.v` with identical handshake ports.

`timescale 1ns/1ps

module sha3_tlul_adapter (
    // Identical handshake interface shared with `sha3_auth_stub.v`
    input  logic        clk,
    input  logic        rst_n,
    input  logic        auth_start,
    input  logic [63:0] msg_word,
    input  logic [31:0] expected_tag,
    output logic        auth_busy,
    output logic        auth_done,
    output logic        auth_pass,

    // TL-UL master ports connected to `sha3_slim_top` / `sha3_slim_bus`
    output logic        a_valid,
    input  logic        a_ready,
    output logic [2:0]  a_opcode,
    output logic [2:0]  a_param,
    output logic [2:0]  a_size,
    output logic [3:0]  a_source,
    output logic [7:0]  a_address,
    output logic [7:0]  a_mask,
    output logic [63:0] a_data,
    input  logic        d_valid,
    output logic        d_ready,
    input  logic [2:0]  d_opcode,
    input  logic [1:0]  d_param,
    input  logic [2:0]  d_size,
    input  logic [3:0]  d_source,
    input  logic        d_sink,
    input  logic [63:0] d_data,
    input  logic        d_error,
    input  logic        irq
);

    // TL-UL opcodes
    localparam logic [2:0] OP_PUT_FULL = 3'd0;
    localparam logic [2:0] OP_GET      = 3'd4;

    // Register offsets from PORT_MAP.md
    localparam logic [7:0] ADDR_CTRL      = 8'h00;
    localparam logic [7:0] ADDR_STATUS    = 8'h08;
    localparam logic [7:0] ADDR_MSG_DATA  = 8'h10;
    localparam logic [7:0] ADDR_HASH_DATA = 8'h18;
    localparam logic [7:0] ADDR_MSG_LEN   = 8'h20;
    localparam logic [7:0] ADDR_IRQ_CTRL  = 8'h28;

    typedef enum logic [3:0] {
        ST_IDLE,
        ST_WR_IRQ_REQ,
        ST_WR_IRQ_RSP,
        ST_WR_LEN_REQ,
        ST_WR_LEN_RSP,
        ST_WR_MSG_REQ,
        ST_WR_MSG_RSP,
        ST_WR_CTRL_REQ,
        ST_WR_CTRL_RSP,
        ST_WAIT_IRQ,
        ST_RD_HASH_REQ,
        ST_RD_HASH_RSP,
        ST_FINISH
    } state_t;

    state_t state;
    logic [63:0] msg_latched;
    logic [31:0] tag_latched;
    logic [63:0] hash_lane0;

    assign d_ready  = 1'b1;
    assign a_param  = 3'd0;
    assign a_size   = 3'd3;     // 8-byte (64-bit) access
    assign a_source = 4'd0;
    assign a_mask   = 8'hFF;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state       <= ST_IDLE;
            msg_latched <= 64'd0;
            tag_latched <= 32'd0;
            hash_lane0  <= 64'd0;
            auth_busy   <= 1'b0;
            auth_done   <= 1'b0;
            auth_pass   <= 1'b0;
            a_valid     <= 1'b0;
            a_opcode    <= OP_PUT_FULL;
            a_address   <= 8'h00;
            a_data      <= 64'd0;
        end else begin
            auth_done <= 1'b0;

            case (state)
                ST_IDLE: begin
                    a_valid <= 1'b0;
                    if (auth_start) begin
                        msg_latched <= msg_word;
                        tag_latched <= expected_tag;
                        auth_busy   <= 1'b1;
                        auth_pass   <= 1'b0;
                        // Step 1: Enable IRQ on completion
                        a_valid     <= 1'b1;
                        a_opcode    <= OP_PUT_FULL;
                        a_address   <= ADDR_IRQ_CTRL;
                        a_data      <= 64'd1;
                        state       <= ST_WR_IRQ_REQ;
                    end
                end

                ST_WR_IRQ_REQ: begin
                    if (a_valid && a_ready) begin
                        a_valid <= 1'b0;
                        state   <= ST_WR_IRQ_RSP;
                    end
                end

                ST_WR_IRQ_RSP: begin
                    if (d_valid) begin
                        // Step 2: Set message length = 8 bytes
                        a_valid   <= 1'b1;
                        a_opcode  <= OP_PUT_FULL;
                        a_address <= ADDR_MSG_LEN;
                        a_data    <= 64'd8;
                        state     <= ST_WR_LEN_REQ;
                    end
                end

                ST_WR_LEN_REQ: begin
                    if (a_valid && a_ready) begin
                        a_valid <= 1'b0;
                        state   <= ST_WR_LEN_RSP;
                    end
                end

                ST_WR_LEN_RSP: begin
                    if (d_valid) begin
                        // Step 3: Write 64-bit message lane
                        a_valid   <= 1'b1;
                        a_opcode  <= OP_PUT_FULL;
                        a_address <= ADDR_MSG_DATA;
                        a_data    <= msg_latched;
                        state     <= ST_WR_MSG_REQ;
                    end
                end

                ST_WR_MSG_REQ: begin
                    if (a_valid && a_ready) begin
                        a_valid <= 1'b0;
                        state   <= ST_WR_MSG_RSP;
                    end
                end

                ST_WR_MSG_RSP: begin
                    if (d_valid) begin
                        // Step 4: Start SHA3-256 (mode 2'b00, start = bit 0)
                        a_valid   <= 1'b1;
                        a_opcode  <= OP_PUT_FULL;
                        a_address <= ADDR_CTRL;
                        a_data    <= 64'd1;
                        state     <= ST_WR_CTRL_REQ;
                    end
                end

                ST_WR_CTRL_REQ: begin
                    if (a_valid && a_ready) begin
                        a_valid <= 1'b0;
                        state   <= ST_WR_CTRL_RSP;
                    end
                end

                ST_WR_CTRL_RSP: begin
                    if (d_valid) begin
                        state <= ST_WAIT_IRQ;
                    end
                end

                ST_WAIT_IRQ: begin
                    if (irq) begin
                        // Step 5: Read first 64-bit digest lane
                        a_valid   <= 1'b1;
                        a_opcode  <= OP_GET;
                        a_address <= ADDR_HASH_DATA;
                        a_data    <= 64'd0;
                        state     <= ST_RD_HASH_REQ;
                    end
                end

                ST_RD_HASH_REQ: begin
                    if (a_valid && a_ready) begin
                        a_valid <= 1'b0;
                        state   <= ST_RD_HASH_RSP;
                    end
                end

                ST_RD_HASH_RSP: begin
                    if (d_valid) begin
                        hash_lane0 <= d_data;
                        state      <= ST_FINISH;
                    end
                end

                ST_FINISH: begin
                    auth_pass <= (hash_lane0[31:0] == tag_latched) && !d_error;
                    auth_done <= 1'b1;
                    auth_busy <= 1'b0;
                    state     <= ST_IDLE;
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
