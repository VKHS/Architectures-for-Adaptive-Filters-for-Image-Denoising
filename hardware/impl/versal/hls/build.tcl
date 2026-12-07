# Versal HLS flow of one BIST design, after hardware/impl/versal/hls/run_hls.tcl: a Vivado project with the RTL
# Vitis HLS generated (build/versal/hls/<case>/hls/sol/syn/verilog), the controller and register file of
# hardware/impl/versal/hls/versal_bist_hls.v, the block design of hardware/impl/versal/common/af_versal.tcl,
# synthesis, implementation and the device image (PDI), with the checkpoints and reports of every step.
#
#   vivado -mode batch -source hardware/impl/versal/hls/build.tcl -tclargs <case> [part] [clk_mhz] [board_part] [jobs]
#   AF_CASE, AF_PART, AF_CLK_MHZ, AF_BOARD, AF_JOBS do the same as environment variables
# Output: build/versal/hls/<case>/vivado/  <case>.pdi, post_synth.dcp, post_route.dcp, the reports, summary.txt
#
# Vitis HLS initialises its ROMs (the transactions and the expected results) with $readmemh from .dat files next to
# the Verilog; the copies in the run folder get absolute paths, so Vivado synthesis finds them from any run folder.
set repo [file normalize [file join [file dirname [info script]] .. .. .. ..]]
source [file join $repo hardware impl versal common af_versal.tcl]

set case  [af_arg 0 AF_CASE ""]
set part  [af_arg 1 AF_PART xcve2302-sfva784-1LP-e-S]
set clk   [af_arg 2 AF_CLK_MHZ 100]
set board [af_arg 3 AF_BOARD ""]
set jobs  [af_arg 4 AF_JOBS 4]
set hlsrtl [file join $repo build versal hls $case hls sol syn verilog]
if {$case eq "" || ![file isdirectory $hlsrtl]} {
    puts "usage: vivado -mode batch -source hardware/impl/versal/hls/build.tcl -tclargs <case> \[part\] \[clk_mhz\] \[board_part\] \[jobs\]"
    puts "       after  vitis_hls -f hardware/impl/versal/hls/run_hls.tcl -tclargs <case> syn  (needs $hlsrtl)"
    exit 1
}
set out [file join $repo build versal hls $case vivado]
file delete -force $out
file mkdir [file join $out hls_rtl]
set vh [af_build_header $repo $out $case $clk]

# the generated RTL, with absolute paths in its $readmemh calls
set rtl_dir [file join $out hls_rtl]
foreach f [glob -nocomplain [file join $hlsrtl *]] {
    file copy -force $f $rtl_dir
}
set hls_v [lsort [glob -nocomplain [file join $rtl_dir *.v]]]
foreach f $hls_v {
    set fh [open $f r]
    set txt [read $fh]
    close $fh
    set txt [string map [list "\$readmemh(\"./" "\$readmemh(\"$rtl_dir/"] $txt]
    set txt [regsub -all {\$readmemh\("([^/"][^"]*\.dat)"} $txt "\$readmemh(\"$rtl_dir/\\1\""]
    set fh [open $f w]
    puts -nonewline $fh $txt
    close $fh
}

create_project -force af_hls_$case [file join $out proj] -part $part
if {$board ne ""} {
    set_property board_part $board [current_project]
}
add_files -norecurse $hls_v
set dats [glob -nocomplain [file join $rtl_dir *.dat]]
if {[llength $dats] > 0} {
    add_files -norecurse $dats
}
add_files -norecurse [list [file join $repo hardware impl versal common axil_status.v] \
                           [file join $repo hardware impl versal hls versal_bist_hls.v] $vh]
set_property file_type {Verilog Header} [get_files $vh]
set_property include_dirs [list $out] [current_fileset]
update_compile_order -fileset sources_1

af_block_design af_bd versal_bist_hls $clk [expr {$board ne ""}]
set wrapper [make_wrapper -files [get_files af_bd.bd] -top]
add_files -norecurse $wrapper
set_property top af_bd_wrapper [current_fileset]
update_compile_order -fileset sources_1
af_implement $out $case $jobs
close_project
puts "AF HLS BUILD DONE $case"
