// The HLS BIST top (impl/hls/bist_hls.cpp).
#pragma once

#ifdef BIST_SCEN_F
// stream depth of one F frame: F_H rows of NOB + F_W samples
#define BIST_F_ROWS_DEPTH (F_H * ((1 << F_LOGNOB) + F_W))
#endif

void bist_hls_top(unsigned* crc, unsigned* nchk, unsigned* nbad, unsigned* first_bad, bool* pass);
