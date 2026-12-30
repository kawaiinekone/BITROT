# ==============================================================================
# File        : v4_slim_apex/fpga/timing.sdc
# Description : PolarFire SoC Discovery Kit Timing Constraints for SHA-3 v4 Apex
# ==============================================================================

# Primary 50 MHz System Oscillator Input (Period: 20.000 ns)
create_clock -name {sys_clk} -period 20.000 [get_ports {sys_clk}]

# SPI Slave Clock (up to 25 MHz, Period: 40.000 ns)
create_clock -name {spi_sclk} -period 40.000 [get_ports {spi_sclk}]

# Asynchronous Clock Groups (Isolate SPI clock from internal system clock)
set_clock_groups -asynchronous -group [get_clocks {sys_clk}] -group [get_clocks {spi_sclk}]

# Static / Asynchronous Input Paths
set_false_path -from [get_ports {rst_n}]

# Diagnostic Telemetry & Visual Indicators
set_false_path -to [get_ports {uart_tx}]
set_false_path -to [get_ports {irq_done}]
set_false_path -to [get_ports {leds[*]}]
