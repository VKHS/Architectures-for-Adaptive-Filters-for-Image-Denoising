# Shared procedures of the Versal builds (impl/versal/rtl/build.tcl, impl/versal/hls/build.tcl): arguments, the
# block design (CIPS, reset, SmartConnect, the BIST module behind M_AXI_LPD), the implementation run down to the
# device image, and the reports and checkpoints of every step.

# argument i of -tclargs, else environment variable name, else the default
proc af_arg {i name default} {
    global argv
    if {[info exists argv] && [llength $argv] > $i && [lindex $argv $i] ne ""} {
        return [lindex $argv $i]
    }
    if {[info exists ::env($name)] && $::env($name) ne ""} {
        return $::env($name)
    }
    return $default
}

# the newest version of a Xilinx IP in this Vivado
proc af_latest_ip {name} {
    set defs [lsort -dictionary [get_ipdefs -all "xilinx.com:ip:${name}:*"]]
    if {[llength $defs] == 0} {
        error "IP $name not found in this Vivado installation"
    }
    return [lindex $defs end]
}

# af_build.vh in folder out: the case macros (impl/versal/cases/<case>.vh), the cosine table, the clock
proc af_build_header {repo out case clk_mhz} {
    set fh [open [file join $out af_build.vh] w]
    puts $fh "// Written by impl/versal: the configuration of this build"
    puts $fh "`include \"[file join $repo impl versal cases $case.vh]\""
    puts $fh "`define AF_COS_FILE \"[file join $repo rtl scenarios cos1024_q12.hex]\""
    puts $fh "`define AF_CLK_MHZ $clk_mhz"
    close $fh
    return [file join $out af_build.vh]
}

# The block design: CIPS with one PL clock (clk_mhz), one PL reset and the LPD master port; a processor system
# reset; a SmartConnect; the BIST module (module reference) with its registers at 0x8000_0000.
#   board_preset 1: start from the board's CIPS preset (the project needs its board_part), which configures the
#                   DDR, the MIO and the boot as the board's own designs have them; 0: a CIPS with only what the
#                   test needs (PMC, PS with M_AXI_LPD, JTAG debug)
proc af_block_design {bd module clk_mhz board_preset} {
    create_bd_design $bd
    set cips [create_bd_cell -type ip -vlnv [af_latest_ip versal_cips] cips]
    if {$board_preset} {
        apply_bd_automation -rule xilinx.com:bd_rule:cips -config { board_preset {Yes} boot_config {Custom} \
            configure_noc {Add new AXI NoC} debug_config {JTAG} design_flow {Full System} mc_type {DDR} \
            num_mc_ddr {1} num_mc_lpddr {None} pl_clocks {1} pl_resets {1} } $cips
    }
    set_property -dict [list \
        CONFIG.CLOCK_MODE {Custom} \
        CONFIG.DEBUG_MODE {JTAG} \
        CONFIG.PS_PL_CONNECTIVITY_MODE {Custom} \
        CONFIG.PS_PMC_CONFIG [list \
            PS_USE_M_AXI_LPD {1} \
            PS_USE_PMCPL_CLK0 {1} \
            PMC_CRP_PL0_REF_CTRL_FREQMHZ $clk_mhz \
            PS_NUM_FABRIC_RESETS {1} \
            PS_PL_CONNECTIVITY_MODE {Custom} \
        ] \
    ] $cips

    set rst [create_bd_cell -type ip -vlnv [af_latest_ip proc_sys_reset] rst]
    set smc [create_bd_cell -type ip -vlnv [af_latest_ip smartconnect] smc]
    set_property -dict [list CONFIG.NUM_SI {1} CONFIG.NUM_MI {1}] $smc
    set bist [create_bd_cell -type module -reference $module bist]

    connect_bd_net [get_bd_pins cips/pl0_ref_clk] [get_bd_pins cips/m_axi_lpd_aclk] \
        [get_bd_pins rst/slowest_sync_clk] [get_bd_pins smc/aclk] [get_bd_pins bist/s_axi_aclk]
    connect_bd_net [get_bd_pins cips/pl0_resetn] [get_bd_pins rst/ext_reset_in]
    connect_bd_net [get_bd_pins rst/peripheral_aresetn] [get_bd_pins smc/aresetn] [get_bd_pins bist/s_axi_aresetn]
    connect_bd_intf_net [get_bd_intf_pins cips/M_AXI_LPD] [get_bd_intf_pins smc/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins smc/M00_AXI] [get_bd_intf_pins bist/s_axi]
    assign_bd_address -offset 0x80000000 -range 4K -target_address_space [get_bd_addr_spaces cips/M_AXI_LPD] \
        [get_bd_addr_segs bist/s_axi/*] -force
    validate_bd_design
    save_bd_design
}

# Synthesis and implementation down to the device image, with the reports and the checkpoints of every step.
# Writes <out>/summary.txt (key = value), the device image <out>/<name>.pdi and the checkpoints.
proc af_implement {out name jobs} {
    launch_runs synth_1 -jobs $jobs
    wait_on_run synth_1
    if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {
        error "synthesis failed: see [get_property DIRECTORY [get_runs synth_1]]/runme.log"
    }
    open_run synth_1
    write_checkpoint -force [file join $out post_synth.dcp]
    report_utilization -file [file join $out utilization_synth.rpt]
    report_utilization -hierarchical -file [file join $out utilization_synth_hier.rpt]
    close_design

    launch_runs impl_1 -to_step write_device_image -jobs $jobs
    wait_on_run impl_1
    if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {
        error "implementation failed: see [get_property DIRECTORY [get_runs impl_1]]/runme.log"
    }
    open_run impl_1
    write_checkpoint -force [file join $out post_route.dcp]
    report_utilization -file [file join $out utilization_impl.rpt]
    report_utilization -hierarchical -file [file join $out utilization_impl_hier.rpt]
    report_timing_summary -max_paths 10 -file [file join $out timing_summary.rpt]
    report_clock_utilization -file [file join $out clock_utilization.rpt]
    report_power -file [file join $out power.rpt]
    report_drc -file [file join $out drc.rpt]
    report_methodology -file [file join $out methodology.rpt]

    set pdis [glob -nocomplain [file join [get_property DIRECTORY [get_runs impl_1]] *.pdi]]
    if {[llength $pdis] == 0} {
        error "no device image written"
    }
    file copy -force [lindex $pdis 0] [file join $out $name.pdi]

    # summary: worst slacks and the device image (the resources are in the utilisation reports)
    set wns [get_property SLACK [lindex [get_timing_paths -max_paths 1 -nworst 1 -setup] 0]]
    set whs [get_property SLACK [lindex [get_timing_paths -max_paths 1 -nworst 1 -hold] 0]]
    set fh [open [file join $out summary.txt] w]
    puts $fh "name = $name"
    puts $fh "part = [get_property PART [current_design]]"
    puts $fh "vivado = [version -short]"
    puts $fh "wns_ns = $wns"
    puts $fh "whs_ns = $whs"
    puts $fh "timing_met = [expr {$wns >= 0 && $whs >= 0}]"
    puts $fh "pdi = $name.pdi"
    close $fh
}
