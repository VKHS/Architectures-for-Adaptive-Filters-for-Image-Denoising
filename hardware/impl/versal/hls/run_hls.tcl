# Vitis HLS run of one HLS BIST design for the Versal: C simulation, C synthesis, C/RTL co-simulation and the IP
# export. The design is hardware/impl/hls/cases/bist_<case>.cpp (hardware/impl/hls/bist_hls.cpp for the case, with
# the HLS C++ core of hardware/impl/hls/cores.h), the testbench hardware/impl/hls/cases/tb_<case>.cpp. The types
# are those of the RTL (16-bit words, a 64-bit accumulator), in C simulation as in synthesis.
#
#   vitis_hls -f hardware/impl/versal/hls/run_hls.tcl -tclargs <case> [flow] [part] [period_ns]
#   vitis-run --mode hls --tcl hardware/impl/versal/hls/run_hls.tcl   (releases without vitis_hls; AF_CASE,
#                                                                       AF_FLOW, AF_PART, AF_PERIOD as environment
#                                                                       variables)
#   flow    csim | syn | cosim | export      each includes the steps before it (default cosim)
#   part    default xcve2302-sfva784-1LP-e-S
#   period  default 10.0 ns (the 100 MHz PL clock of the block design)
# Output: build/versal/hls/<case>/hls/sol: csim/report, syn/report (csynth.rpt, csynth.xml), syn/verilog (the RTL
# hardware/impl/versal/hls/build.tcl takes), sim/report (co-simulation), impl/ip (the exported IP).
set repo [file normalize [file join [file dirname [info script]] .. .. .. ..]]
source [file join $repo hardware impl versal common af_versal.tcl]

set case   [af_arg 0 AF_CASE ""]
set flow   [af_arg 1 AF_FLOW cosim]
set part   [af_arg 2 AF_PART xcve2302-sfva784-1LP-e-S]
set period [af_arg 3 AF_PERIOD 10.0]
set steps {csim syn cosim export}
set last [lsearch -exact $steps $flow]
if {$case eq "" || $last < 0 || ![file exists [file join $repo hardware impl hls cases bist_$case.cpp]]} {
    puts "usage: vitis_hls -f hardware/impl/versal/hls/run_hls.tcl -tclargs <case> \[csim|syn|cosim|export\] \[part\] \[period_ns\]"
    exit 1
}

open_project -reset [file join $repo build versal hls $case hls]
set_top bist_hls_top
set cflags "-I[file join $repo hardware impl hls]"
add_files [file join $repo hardware impl hls cases bist_$case.cpp] -cflags $cflags
add_files -tb [file join $repo hardware impl hls cases tb_$case.cpp] -cflags $cflags
open_solution -reset sol -flow_target vivado
set_part $part
create_clock -period $period -name default

csim_design
if {$last >= 1} { csynth_design }
if {$last >= 2} { cosim_design -trace_level none }
if {$last >= 3} { export_design -format ip_catalog -rtl verilog }
puts "AF HLS DONE $case $flow"
exit
