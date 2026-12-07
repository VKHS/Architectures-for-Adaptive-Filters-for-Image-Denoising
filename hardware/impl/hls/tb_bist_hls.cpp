// C-simulation testbench of the HLS BIST top: one call, the result printed in the format of the RTL testbench
// (hardware/impl/sim/tb_bist.v). Exit status 0 when the test passes. The same file is the testbench of Vitis HLS's
// C simulation and C/RTL co-simulation (hardware/impl/versal/hls/run_hls.tcl).
#include <cstdio>

#ifndef BIST_CASE
#error "compile with -DBIST_CASE=\"cases/<case>.h\""
#endif
#include BIST_CASE
#include "bist_hls.h"

int main() {
    unsigned crc = 0, nchk = 0, nbad = 0, first_bad = 0;
    bool pass = false;
    bist_hls_top(&crc, &nchk, &nbad, &first_bad, &pass);
    if (first_bad == 0xFFFFFFFFu)
        std::printf("HLS BIST %s %s crc=%08x exp=%08x words=%u/%u bad=%u first_bad=none\n", BIST_NAME,
                    pass ? "PASS" : "FAIL", crc, (unsigned)BIST_EXP_CRC, nchk, (unsigned)BIST_NTX, nbad);
    else
        std::printf("HLS BIST %s %s crc=%08x exp=%08x words=%u/%u bad=%u first_bad=%u\n", BIST_NAME,
                    pass ? "PASS" : "FAIL", crc, (unsigned)BIST_EXP_CRC, nchk, (unsigned)BIST_NTX, nbad, first_bad);
    return pass ? 0 : 1;
}
