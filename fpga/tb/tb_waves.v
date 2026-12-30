// Minimal simulation-only VCD dump helper for cocotb + Icarus Verilog.
`timescale 1ns/1ps

module tb_waves;
    initial begin
        $dumpfile("dump.vcd");
        $dumpvars(0, tdoa_uart_top);
    end
endmodule
