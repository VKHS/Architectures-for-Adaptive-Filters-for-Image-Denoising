#!/usr/bin/env bash
# Place, route and pack one synthesis checkpoint into an ECP5 bitstream for the ULX3S (LFE5U-85F-6BG381C).
#
#   bash hardware/impl/ecp5/pnr.sh <case> [out_dir]      # needs nextpnr-ecp5 and ecppack (Project Trellis) on the PATH
#
# Input:  hardware/impl/ecp5/netlists/<case>.json.gz   the Yosys netlist written by hardware/impl/flow_cpu.py
#                                               (synth_ecp5 -nobram)
# Output: <out_dir>/<case>.bit                  the bitstream (compressed), for openFPGALoader / fujprog
#         <out_dir>/<case>.config               the routed design as Trellis text configuration (route checkpoint)
#         <out_dir>/<case>.report.json          nextpnr utilisation and timing report
#         <out_dir>/<case>.nextpnr.log          the full log
# The clock constraint is the 25 MHz of the board oscillator (ulx3s_v20.lpf); nextpnr fails when it is not met.
set -euo pipefail
case_name="${1:?usage: pnr.sh <case> [out_dir]}"
out="${2:-build/hardware_impl/ecp5/bitstreams}"
repo="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$repo"
mkdir -p "$out"
seed="${AF_SEED:-1}"
json="$out/$case_name.json"
gunzip -c "hardware/impl/ecp5/netlists/$case_name.json.gz" > "$json"
nextpnr-ecp5 --85k --package CABGA381 --speed 6 --json "$json" --lpf hardware/impl/ecp5/ulx3s_v20.lpf \
    --textcfg "$out/$case_name.config" --report "$out/$case_name.report.json" --seed "$seed" \
    --log "$out/$case_name.nextpnr.log" -q
ecppack --compress --input "$out/$case_name.config" --bit "$out/$case_name.bit"
rm -f "$json"
sha256sum "$out/$case_name.bit" "$out/$case_name.config"
