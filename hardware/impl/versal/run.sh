#!/usr/bin/env bash
# Every BIST design through the Versal flows, on a machine with Vivado and Vitis HLS (source <Vivado>/settings64.sh
# and <Vitis>/settings64.sh first).
#
#   bash hardware/impl/versal/run.sh rtl [case ...]
#       RTL flow: Vivado project, PDI, checkpoints, reports, and the post-synthesis functional simulation of the
#       BIST module in xsim
#   bash hardware/impl/versal/run.sh hls [case ...]
#       HLS flow: Vitis HLS (C simulation, synthesis, C/RTL co-simulation), then the Vivado project, PDI,
#       checkpoints and reports
#   bash hardware/impl/versal/run.sh all [case ...]
#       both
#   AF_PART (default xcve2302-sfva784-1LP-e-S), AF_CLK_MHZ (100), AF_BOARD (board_part, optional), AF_JOBS (4)
#
# Then  python hardware/impl/versal/collect.py  gathers the results into hardware/impl/records/versal_rtl.json and
# versal_hls.json, and  xsdb hardware/impl/versal/read_status.tcl build/versal/rtl/<case>/<case>.pdi  runs a design
# on the board.
set -uo pipefail
repo="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$repo"
what="${1:-all}"
shift || true
cases=("$@")
if [ ${#cases[@]} -eq 0 ]; then
    mapfile -t cases < <(python3 -c "import json; [print(c['name']) for c in json.load(open('hardware/impl/bist/cases.json'))['cases']]")
fi
part="${AF_PART:-xcve2302-sfva784-1LP-e-S}"
clk="${AF_CLK_MHZ:-100}"
board="${AF_BOARD:-}"
jobs="${AF_JOBS:-4}"
period=$(python3 -c "print(round(1000.0 / $clk, 3))")
hls_cmd() {                                   # vitis_hls where it exists, vitis-run otherwise
    if command -v vitis_hls >/dev/null; then
        vitis_hls -f hardware/impl/versal/hls/run_hls.tcl -tclargs "$1" cosim "$part" "$period"
    else
        AF_CASE="$1" AF_FLOW=cosim AF_PART="$part" AF_PERIOD="$period" vitis-run --mode hls --tcl hardware/impl/versal/hls/run_hls.tcl
    fi
}
status=0
for c in "${cases[@]}"; do
    if [ "$what" = rtl ] || [ "$what" = all ]; then
        mkdir -p "build/versal/rtl/$c"
        log="build/versal/rtl/$c.log"
        echo "== RTL $c  (log $log)"
        if vivado -mode batch -nojournal -nolog -source hardware/impl/versal/rtl/build.tcl -tclargs "$c" "$part" "$clk" "$board" "$jobs" > "$log" 2>&1; then
            # post-synthesis functional simulation of the BIST module, the testbench of the ECP5 flow
            fs="build/versal/rtl/$c/funcsim"
            ( cd "$fs" && xvlog -d "BIST=bist_$c" "bist_${c}_funcsim.v" "$XILINX_VIVADO/data/verilog/src/glbl.v" "$repo/hardware/impl/sim/tb_bist.v" > xvlog.log 2>&1 \
              && xelab -L unisims_ver -L secureip tb_bist glbl -s tb_bist_funcsim > xelab.log 2>&1 \
              && xsim tb_bist_funcsim -R > xsim.log 2>&1 )
            grep -h "BIST " "$fs/xsim.log" || { echo "   funcsim: no result (see $fs)"; status=1; }
            grep -h "timing_met" "build/versal/rtl/$c/summary.txt"
        else
            echo "   FAILED (see $log)"; status=1
        fi
    fi
    if [ "$what" = hls ] || [ "$what" = all ]; then
        mkdir -p "build/versal/hls/$c"
        log="build/versal/hls/$c.hls.log"
        echo "== HLS $c  (logs build/versal/hls/$c.*.log)"
        if hls_cmd "$c" > "$log" 2>&1 \
           && vivado -mode batch -nojournal -nolog -source hardware/impl/versal/hls/build.tcl -tclargs "$c" "$part" "$clk" "$board" "$jobs" > "build/versal/hls/$c.vivado.log" 2>&1; then
            grep -h "HLS BIST" "$log" | tail -2
            grep -h "timing_met" "build/versal/hls/$c/vivado/summary.txt"
        else
            echo "   FAILED (see build/versal/hls/$c.*.log)"; status=1
        fi
    fi
done
python3 hardware/impl/versal/collect.py || status=1
exit $status
