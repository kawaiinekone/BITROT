# EchoBeacon Phase 2 cocotb Makefile (Icarus Verilog 11.0 + cocotb 1.9.2)
SIM ?= icarus
TOPLEVEL_LANG ?= verilog

VERILOG_SOURCES += $(PWD)/rtl/mic_array_rx.v
VERILOG_SOURCES += $(PWD)/rtl/xnor_correlator.v
VERILOG_SOURCES += $(PWD)/rtl/uart_tx.v
VERILOG_SOURCES += $(PWD)/rtl/sha3_auth_stub.v
VERILOG_SOURCES += $(PWD)/rtl/tdoa_uart_top.v
VERILOG_SOURCES += $(PWD)/tb/tb_waves.v

TOPLEVEL = tdoa_uart_top
MODULE = test_echobeacon

PYTHONPATH := $(PWD)/tb:$(PYTHONPATH)
export PYTHONPATH

COMPILE_ARGS += -g2012 -s tb_waves
COMPILE_ARGS += -P tdoa_uart_top.LOCKOUT_SAMPLES=160
COMPILE_ARGS += -P tdoa_uart_top.TIMEOUT_CLKS=1500
COMPILE_ARGS += -P tdoa_uart_top.CLKS_PER_BIT=109

# Note: rtl/sha3_tlul_adapter.sv targets Vivado/Libero/Verilator synthesis
# because iverilog 11.0 lacks unpacked array literals in existing_sha3/keccak_core.sv.

include $(shell cocotb-config --makefiles)/Makefile.sim
