# Versal RTL flow of one BIST design: a Vivado project with the RTL of hardware/rtl and the case's BIST design, the
# block design of hardware/impl/versal/common/af_versal.tcl, synthesis, implementation and the device image (PDI),
# with the checkpoints and reports of every step; then an out-of-context synthesis of the BIST module alone, written
# as a functional netlist for the post-synthesis simulation of hardware/impl/versal/run.sh (xsim,
# hardware/impl/sim/tb_bist.v).
#
#   vivado -mode batch -source hardware/impl/versal/rtl/build.tcl -tclargs <case> [part] [clk_mhz] [board_part] [jobs]
#   AF_CASE, AF_PART, AF_CLK_MHZ, AF_BOARD, AF_JOBS do the same as environment variables
#
#   case        a case of hardware/impl/bist/cases.json (A_notch, B_bias, C_periodic, D_self_tuning,
#               E_line_enhancer, F_reference)
#   part        default xcve2302-sfva784-1LP-e-S (Versal AI Edge VE2302)
#   clk_mhz     default 100, the PL clock pl0_ref_clk
#   board_part  optional, e.g. the board_part string of the VE2302 board's board files: the CIPS then starts from
#               the board preset (DDR, MIO, boot); without it the CIPS has only the PMC, the PS with M_AXI_LPD and
#               JTAG debug
# Output: build/versal/rtl/<case>/  <case>.pdi, post_synth.dcp, post_route.dcp, the reports, summary.txt,
#         funcsim/bist_<case>_funcsim.v
set repo [file normalize [file join [file dirname [info script]] .. .. .. ..]]
source [file join $repo hardware impl versal common af_versal.tcl]

set case  [af_arg 0 AF_CASE ""]
set part  [af_arg 1 AF_PART xcve2302-sfva784-1LP-e-S]
set clk   [af_arg 2 AF_CLK_MHZ 100]
set board [af_arg 3 AF_BOARD ""]
set jobs  [af_arg 4 AF_JOBS 4]
if {$case eq "" || ![file exists [file join $repo hardware impl bist bist_$case.v]]} {
    puts "usage: vivado -mode batch -source hardware/impl/versal/rtl/build.tcl -tclargs <case> \[part\] \[clk_mhz\] \[board_part\] \[jobs\]"
    set names {}
    foreach f [glob -tails -directory [file join $repo hardware impl bist] bist_*.v] {
        lappend names [string range $f 5 end-2]
    }
    puts "cases: [lsort $names]"
    exit 1
}
set out [file join $repo build versal rtl $case]
file delete -force $out
file mkdir $out
set vh [af_build_header $repo $out $case $clk]

create_project -force af_rtl_$case [file join $out proj] -part $part
if {$board ne ""} {
    set_property board_part $board [current_project]
}
set rtl [lsort [glob [file join $repo hardware rtl *.v]]]
add_files -norecurse $rtl
add_files -norecurse [list [file join $repo hardware impl bist bist_$case.v] \
                           [file join $repo hardware impl versal common axil_status.v] \
                           [file join $repo hardware impl versal rtl versal_bist_rtl.v] $vh]
set_property file_type {Verilog Header} [get_files $vh]
set_property include_dirs [list $out] [current_fileset]
update_compile_order -fileset sources_1

af_block_design af_bd versal_bist_rtl $clk [expr {$board ne ""}]
set wrapper [make_wrapper -files [get_files af_bd.bd] -top]
add_files -norecurse $wrapper
set_property top af_bd_wrapper [current_fileset]
update_compile_order -fileset sources_1
af_implement $out $case $jobs
close_project

# the BIST module alone, out of context, as a functional netlist for xsim
create_project -in_memory -part $part
read_verilog $rtl
read_verilog [list [file join $repo hardware impl bist bist_$case.v]]
synth_design -top bist_$case -mode out_of_context
file mkdir [file join $out funcsim]
write_verilog -force -mode funcsim [file join $out funcsim bist_${case}_funcsim.v]
report_utilization -file [file join $out funcsim utilization_bist_ooc.rpt]
write_checkpoint -force [file join $out funcsim bist_ooc_synth.dcp]
puts "AF RTL BUILD DONE $case"
