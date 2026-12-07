# Program a BIST device image into the Versal board over JTAG and read the result from the registers of
# hardware/impl/versal/common/axil_status.v at 0x8000_0000 (M_AXI_LPD).
#
#   xsdb hardware/impl/versal/read_status.tcl <design.pdi> [hw_server url, default TCP:127.0.0.1:3121] [restart]
#
# Prints one line in the format of the other testbenches, e.g.
#   VERSAL RTL BIST C_periodic PASS crc=4715ecaf exp=4715ecaf words=384/384 bad=0 first_bad=none cycles=5721 clk_mhz=100
# On a board that runs Linux, the same registers can be read with  devmem 0x8000000C  (STATUS) etc. after the
# device image is loaded (fpgautil, or the board's own boot flow).
set pdi [lindex $argv 0]
set url [expr {[llength $argv] > 1 ? [lindex $argv 1] : "TCP:127.0.0.1:3121"}]
set again [expr {[llength $argv] > 2 && [lindex $argv 2] eq "restart"}]
if {$pdi eq ""} {
    puts "usage: xsdb hardware/impl/versal/read_status.tcl <design.pdi> \[hw_server url\] \[restart\]"
    exit 1
}
connect -url $url
targets -set -nocase -filter {name =~ "*Versal*"}
device program $pdi
after 1000
targets -set -nocase -filter {name =~ "*Versal*"}

set base 0x80000000
proc rd {off} {
    global base
    return [expr {[mrd -force -value [expr {$base + $off}]] & 0xFFFFFFFF}]
}
if {[rd 0x00] != 0x42495354} {
    puts [format "no BIST register file at 0x%08x (read 0x%08x)" $base [rd 0x00]]
    exit 2
}
if {$again} {
    mwr -force [expr {$base + 0x08}] 1
}
set t0 [clock milliseconds]
while {([rd 0x0C] & 1) == 0 && [clock milliseconds] - $t0 < 10000} {
    after 50
}
set st [rd 0x0C]
set name ""
foreach off {0x30 0x34 0x38 0x3C} {
    set w [rd $off]
    foreach sh {24 16 8 0} {
        set c [expr {($w >> $sh) & 0xFF}]
        if {$c >= 33 && $c <= 126} { append name [format %c $c] }
    }
}
set flow [expr {([rd 0x04] & 0xF) == 1 ? "HLS" : "RTL"}]
set verdict [expr {($st & 1) == 0 ? "NOT DONE" : (($st & 4) ? "TIMEOUT" : (($st & 2) ? "PASS" : "FAIL"))}]
set fb [rd 0x24]
puts [format "VERSAL %s BIST %s %s crc=%08x exp=%08x words=%d/%d bad=%d first_bad=%s cycles=%d clk_mhz=%d" \
          $flow $name $verdict [rd 0x10] [rd 0x14] [rd 0x18] [rd 0x1C] [rd 0x20] \
          [expr {$fb == 0xFFFFFFFF ? "none" : $fb}] [rd 0x28] [rd 0x2C]]
exit [expr {$verdict eq "PASS" ? 0 : 3}]
