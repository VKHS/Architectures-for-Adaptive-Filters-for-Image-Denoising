"""Figures of the implementation flows of the six cores (hardware/figures/impl/*.png): the BIST design, the
board top, the Versal block designs, the RTL and HLS flows with their checkpoints, the verification evidence of
every core, the ECP5 resources and timing, and waveforms of BIST runs. The block diagrams are drawn from the
structure of the Verilog and Tcl sources; the charts read the records of hardware/impl/records and the manifest of
hardware/impl/ecp5/bitstreams.

    python hardware/impl/figures.py            # all
    python hardware/impl/figures.py flows evidence
"""
import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle
from matplotlib.ticker import MaxNLocator

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from afarch.plotstyle import (HwDiagram, INK, INK2, MUTED, GRID, BLUE, ORANGE, AQUA, VIOLET, RED, YELLOW,   # noqa: E402
                              MAGENTA, GREEN, NEUTRAL, BLUE_LIGHT, ORANGE_LIGHT, AQUA_LIGHT, clean_axes, setup)

setup()
OUT = REPO / "hardware" / "figures" / "impl"
OUT.mkdir(parents=True, exist_ok=True)
REC = REPO / "hardware" / "impl" / "records"
VIOLET_LIGHT = "#e6e1fb"
GOOD, GOOD_FILL = "#00733a", "#dcf1e4"                # status: passed (always with a check mark and a value)
NOT_RUN_FILL = "#f0efec"
TAPS = {"A": "2 taps", "B": "bias, no taps", "C": "4 taps", "D": "24 taps", "E": "56 taps", "F": "1 tap"}
SCEN_COLOR = {"A": BLUE, "B": ORANGE, "C": AQUA, "D": YELLOW, "E": MAGENTA, "F": GREEN}   # fixed order


def save(d, name):
    d.save(OUT / name)
    print("wrote", f"hardware/figures/impl/{name}", flush=True)


def save_fig(fig, name):
    fig.savefig(OUT / name, dpi=170, bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    print("wrote", f"hardware/figures/impl/{name}", flush=True)


def load(path, default=None):
    p = REPO / path
    return json.loads(p.read_text()) if p.exists() else default


def cases():
    return load("hardware/impl/bist/cases.json")["cases"]


# ------------------------------------------------------------------------------------------- the BIST design
def bist_architecture():
    d = HwDiagram(14.6, 8.1)
    d.title("The BIST design of a core: its golden transactions in ROM, the core, a checker with back-pressure")
    d.subtitle("hardware/impl/gen_bist.py writes one module per core (hardware/impl/bist/bist_<case>.v) from the "
               "golden vectors of hardware/vectors, the protocol of the testbenches of hardware/tb.\nThe same "
               "module runs in the RTL simulation, as the synthesized netlist, on the ULX3S and on the Versal; its "
               "ports are the result.")
    # ROMs and the controller -------------------------------------------------------------------------------
    d.region(0.25, 0.35, 5.0, 6.3, "transaction player", color=BLUE, fs=8.5)
    rom = d.mem(1.55, 5.25, 2.2, 1.15, "transaction ROM, per n:\nprimary d, target,\nreferences, adapt, gate,\n"
                "row start, threshold", fs=7.0)
    q = d.reg(3.55, 5.25, label="q", w=0.42)
    d.wire([rom["r"], q["l"]], color=INK, lw=1.3)
    d.text(3.55, 5.78, "the inputs of\ntransaction n", fs=6.3, color=INK2)
    states = [("LOAD", "q <- ROM[n]"), ("REQ", "in_valid until\nin_ready"), ("WAIT", "for out_valid,\n<= 512 cycles"),
              ("STALL", "(n mod 3) + 1\ncycles: result\nmust hold"), ("ACK", "out_ready:\ntake it; n + 1")]
    xs = [0.85, 1.75, 2.65, 3.55, 4.45]
    for (st, what), x in zip(states, xs):
        b = d.block(x, 3.55, 0.8, 0.5, st, fs=7.0, fill=BLUE_LIGHT, edge=BLUE)
        d.text(x, 2.95, what, fs=5.9, color=INK2, va="top")
    for x1, x2 in zip(xs[:-1], xs[1:]):
        d.wire([(x1 + 0.4, 3.55), (x2 - 0.4, 3.55)], color=INK, lw=1.0)
    d.curved((4.45, 3.82), (0.85, 3.82), rad=0.32, color=INK2, lw=1.0)
    d.text(2.65, 4.42, "next transaction", fs=6.3, color=INK2)
    d.note(0.4, 1.85, "after the last transaction: END, done\n"
                      "while stalled the checker requires the result to\n"
                      "stay as first seen and in_ready not to accept a new\n"
                      "input; a wait longer than 512 cycles fails the\n"
                      "transaction (the protocol of hardware/tb/tb_<x>.v)", fs=6.8, color=INK)
    # the core ----------------------------------------------------------------------------------------------
    core = d.block(7.35, 4.5, 2.35, 2.1, "the core\nhardware/rtl/scenario_<x>.v\nas in hardware/tb\nlms_serial: one "
                   "multiply-\naccumulate per clock, or\nthe bias estimator (B)", fs=7.2, fill=ORANGE_LIGHT,
                   edge=ORANGE)
    d.bus([(q["r"][0], 5.25), (5.75, 5.25), (5.75, 5.05), (core["l"][0], 5.05)], label="", lw=1.8)
    d.text(5.6, 5.42, "in_valid, inputs", fs=6.5, color=INK2)
    d.wire([(core["l"][0], 4.55), (5.45, 4.55)], color=INK2, lw=1.0)
    d.text(5.75, 4.4, "in_ready", fs=6.5, color=INK2)
    d.wire([(5.45, 3.9), (core["l"][0], 3.9)], color=INK2, lw=1.0)
    d.text(5.75, 3.75, "out_ready (ACK)", fs=6.5, color=INK2)
    # checker -----------------------------------------------------------------------------------------------
    d.region(9.0, 0.35, 5.4, 6.3, "checker", color=AQUA, fs=8.5)
    d.bus([(core["r"][0], 4.95), (9.6, 4.95)], label="out_valid, data,\npred, err, flag", at=0.5, fs=6.2)
    ex = d.mem(10.4, 6.0, 1.75, 0.62, "expected outputs\ndata, pred, err, flag", fs=6.6)
    cmp_ = d.op(10.4, 4.95, "=", r=0.24, fs=12)
    d.wire([(9.6, 4.95), cmp_["l"]])
    d.wire([ex["b"], cmp_["t"]], color=INK2, lw=1.1)
    cap = d.block(12.75, 5.95, 2.1, 0.75, "cap0, cap1: the result\nas first seen; it must\nstay put while stalled",
                  fs=6.3, fill="white")
    crc = d.block(12.75, 4.6, 2.1, 0.95, "CRC-32 (0xEDB88320) of\nw0 = {pred, data}\nw1 = {flag, err}\n"
                  "per transaction", fs=6.5, fill=AQUA_LIGHT, edge=AQUA)
    d.wire([cmp_["r"], (11.35, 4.95), (11.35, 5.95), cap["l"]], color=INK2, lw=1.0, ls="--")
    d.wire([(9.85, 4.6), crc["l"]], color=INK, lw=1.1)
    cnt = d.block(10.65, 3.1, 2.4, 0.95, "counters\nn, nchk, nbad,\nfirst_bad, cycles", fs=6.9, fill="white")
    d.wire([cmp_["b"], (10.4, cnt["t"][1])], color=INK2, lw=1.0)
    bad = d.block(13.1, 3.1, 1.95, 0.95, "a transaction is bad:\nwrong output, unstable\noutput, early input,\n"
                  "or a wait > 512", fs=6.3, fill="white")
    dec = d.block(11.75, 1.35, 4.9, 1.2, "done   after the last transaction (END)\n"
                  "pass   = nbad = 0, nchk = the number of transactions,\n"
                  "            CRC = the expected CRC-32\n"
                  "the four outputs of every transaction are compared", fs=6.8, fill=NEUTRAL)
    d.wire([cnt["b"], (10.65, dec["t"][1])], color=INK2, lw=1.0)
    d.wire([bad["b"], (13.1, dec["t"][1])], color=INK2, lw=1.0)
    d.wire([crc["b"], (13.1, bad["t"][1])], color=INK2, lw=1.0)
    po = d.block(7.65, 1.6, 1.75, 1.45, "ports\ndone, pass, timeout\ncrc, exp_crc\nnchk, exp_n, nbad\n"
                 "first_bad, cycles\nname[127:0]", fs=6.6, fill="white", edge=INK)
    d.wire([dec["l"], (po["r"][0], 1.35)], color=INK, lw=1.3)
    d.note(6.8, 0.45, "to the LEDs and the UART (ULX3S),\nto AXI4-Lite registers (Versal)", fs=6.5, color=INK2,
           va="bottom")
    save(d, "bist_architecture.png")

# ------------------------------------------------------------------------------------------- the ULX3S board top
def board_ulx3s():
    d = HwDiagram(14.6, 6.35)
    d.title("The board top on the ULX3S (hardware/impl/ecp5/ulx3s_bist.v): the test at power-up and on FIRE1, the "
            "result on LEDs and the UART")
    d.subtitle("Lattice ECP5 LFE5U-85F-6BG381C with its 25 MHz oscillator; the pins are those of "
               "hardware/impl/ecp5/ulx3s_v20.lpf. One bitstream per core:\nhardware/impl/ecp5/bitstreams/<case>.bit, "
               "loaded with openFPGALoader -b ulx3s <case>.bit (or fujprog); a terminal at 115200 baud on the "
               "board's USB port shows the status line.")
    osc = d.block(1.15, 4.35, 1.6, 0.75, "oscillator 25 MHz\nclk_25mhz  (G2)", fs=7.0, fill="white")
    fire = d.block(1.15, 2.75, 1.6, 0.75, "FIRE1 button\nbtn[1]  (R1)", fs=7.0, fill="white")
    s1 = d.reg(2.55, 2.75, label="")
    s2 = d.reg(3.05, 2.75, label="")
    d.wire([fire["r"], s1["l"]])
    d.wire([s1["r"], s2["l"]])
    d.text(2.8, 2.3, "2-FF sync", fs=6.4, color=INK2)
    por = d.block(4.75, 2.75, 2.0, 1.0, "power-on reset\n9-bit counter: " + r"$2^8$" + " cycles\n(10 us); FIRE1 "
                  "clears it", fs=6.9, fill=BLUE_LIGHT, edge=BLUE)
    d.wire([s2["r"], por["l"]])
    bist = d.block(7.65, 3.55, 2.05, 2.15, "bist_<case>\n(the BIST design,\nmacro BIST)\n\nruns after every\n"
                   "reset", fs=7.2, fill=ORANGE_LIGHT, edge=ORANGE)
    d.wire([por["r"], (6.15, 2.75), (bist["l"][0], 2.75)])
    d.text(6.3, 2.9, "rst", fs=6.6, color=INK2)
    d.wire([osc["r"], (6.35, 4.35), (bist["l"][0], 4.35)], color=INK2, lw=1.0)
    d.text(6.3, 4.5, "clk", fs=6.6, color=INK2)
    d.wire([(4.75, 4.35), (4.75, por["t"][1])], color=INK2, lw=1.0)
    uart = d.block(10.85, 4.6, 2.3, 1.05, "uart_status\n115200 8N1 (divider 217)\none line at done, then every\n"
                   r"$2^{24}$" + " cycles (0.67 s)", fs=6.8, fill=AQUA_LIGHT, edge=AQUA)
    d.bus([(bist["r"][0], 4.6), (uart["l"][0], 4.6)], label="name, crc, nchk ...", at=0.5, fs=6.2)
    tx = d.block(13.55, 4.6, 1.55, 0.75, "ftdi_rxd  (L4)\nUSB serial", fs=6.9, fill="white")
    d.wire([uart["r"], tx["l"]])
    led = d.block(10.85, 2.55, 2.3, 1.6, "LEDs\nled[0] done        (B2)\nled[1] pass        (C2)\n"
                  "led[2] fail         (C1)\nled[3] heartbeat  (D2)\nled[7:4] case number\n(D1, E2, E1, H3)", fs=6.6,
                  fill="white")
    d.wire([(bist["r"][0], 2.9), (led["l"][0], 2.9)])
    d.text(9.2, 3.05, "done, pass", fs=6.4, color=INK2)
    hb = d.reg(9.2, 1.6, label="", w=0.42)
    d.text(9.2, 1.2, "24-bit counter:\nbeat[23], 1.5 Hz", fs=6.3, color=INK2)
    d.wire([hb["r"], (led["l"][0] - 0.25, 1.6), (led["l"][0] - 0.25, 2.0), (led["l"][0], 2.0)], color=INK2,
           lw=1.0)
    d.note(12.35, 1.25, "wifi_gpio0 (L2) driven 1:\nthe ESP32 must not reset\nthe FPGA", fs=6.6, color=INK2)
    # an actual status line, from the board-top simulation of hardware/impl/flow_cpu.py
    line = None
    for c in cases():
        r = load(f"hardware/impl/records/flow_cpu_cases/{c['name']}.json")
        if r and r["steps"].get("board", {}).get("uart_line"):
            line = r["steps"]["board"]["uart_line"]
            break
    if line:
        d.rect(0.35, 0.35, 8.0, 0.62, fc="#1f1f1f", z=3)
        d.text(0.5, 0.66, line, fs=7.4, color="#e8e8e8", ha="left", family="DejaVu Sans Mono")
        d.text(0.35, 1.12, "the line the UART sends (board-top RTL simulation, "
               "hardware/impl/records/logs/<case>/board_rtl.log)", fs=6.6, color=INK2, ha="left")
    save(d, "board_ulx3s.png")


# ------------------------------------------------------------------------------------------- the Versal designs
def _bd(d, x0, y0, tag, module, inner):
    """One block design: CIPS, proc_sys_reset, SmartConnect and the module reference with its inner blocks."""
    cips = d.block(x0 + 1.3, y0 + 1.75, 2.2, 2.45, "CIPS  (versal_cips)\n\nPMC\npl0_ref_clk: 100 MHz\n"
                   "pl0_resetn\nJTAG debug\n\nPS\nM_AXI_LPD (master)", fs=6.9, fill=VIOLET_LIGHT, edge=VIOLET)
    rst = d.block(x0 + 3.75, y0 + 0.75, 1.6, 0.7, "proc_sys_reset\nperipheral_aresetn", fs=6.4, fill="white")
    smc = d.block(x0 + 3.75, y0 + 2.75, 1.35, 0.7, "SmartConnect\n1 SI, 1 MI", fs=6.7, fill="white")
    d.bus([(cips["r"][0], y0 + 2.75), (smc["l"][0], y0 + 2.75)], label="M_AXI_LPD", at=0.5, fs=6.0, lw=1.8)
    d.wire([(cips["r"][0], y0 + 0.75), rst["l"]], color=INK2, lw=0.9)
    d.text(x0 + 2.5, y0 + 0.6, "pl0_resetn", fs=5.9, color=INK2, ha="left")
    d.note(x0 + 0.2, y0 + 0.38, "pl0_ref_clk clocks the SmartConnect, the reset block and the module",
           fs=5.9, color=INK2)
    mx0, mw = x0 + 4.85, 6.35
    d.region(mx0, y0 + 0.15, mw, 3.2, f"bist: {module}  (module reference)", color=ORANGE, fs=7.4)
    d.text(mx0 + mw - 0.1, y0 + 3.2, "registers at 0x8000_0000, 4 KB", fs=6.3, color=INK2, ha="right")
    d.bus([(smc["r"][0], y0 + 2.75), (mx0, y0 + 2.75)], label="s_axi", at=0.5, fs=6.0, lw=1.8)
    d.wire([rst["r"], (mx0, y0 + 0.75)], color=INK2, lw=0.9)
    d.text(mx0 - 0.28, y0 + 0.6, "aresetn", fs=5.9, color=INK2)
    rg = inner(d, mx0, y0)
    d.wire([(mx0, y0 + 2.75), (rg["l"][0], y0 + 2.75)], color=INK, lw=1.8)
    d.note(x0 + 0.2, y0 + 3.45, tag, fs=8.0, color=INK)


def _regs_block(d, mx0, y0, text):
    return d.block(mx0 + 5.15, y0 + 1.65, 2.0, 2.5, text, fs=6.2, fill=AQUA_LIGHT, edge=AQUA)


def _inner_rtl(d, mx0, y0):
    sh = d.block(mx0 + 0.85, y0 + 1.35, 1.35, 0.8, "reset shaper\n4 cycles after\naresetn or restart", fs=6.2,
                 fill="white")
    b = d.block(mx0 + 2.75, y0 + 1.6, 1.75, 1.25, "bist_<case>\nthe BIST design of\nhardware/impl/bist\n"
                "(the same module\nas on the ULX3S)", fs=6.4, fill=ORANGE_LIGHT, edge=ORANGE)
    rg = _regs_block(d, mx0, y0, "axil_status\nFLOW = 0 (RTL)\n\n16 registers:\nID, VERSION,\nCONTROL, STATUS,\n"
                     "CRC, EXP_CRC, NCHK,\nEXP_N, NBAD,\nFIRST_BAD, CYCLES,\nCLK_MHZ, NAME")
    d.wire([sh["r"], (b["l"][0], y0 + 1.35)], color=INK2, lw=0.9)
    d.text(mx0 + 1.72, y0 + 1.47, "rst", fs=5.9, color=INK2)
    d.bus([(b["r"][0], y0 + 1.6), (rg["l"][0], y0 + 1.6)], label="result", at=0.5, fs=6.0, lw=1.6)
    d.wire([(rg["l"][0], y0 + 0.6), (mx0 + 0.85, y0 + 0.6), sh["b"]], color=INK2, lw=0.9)
    d.text(mx0 + 2.75, y0 + 0.47, "restart (write 1 to CONTROL)", fs=5.9, color=INK2)
    return rg


def _inner_hls(d, mx0, y0):
    sh = d.block(mx0 + 0.85, y0 + 1.35, 1.35, 0.8, "reset shaper\n4 cycles after\naresetn or restart", fs=6.2,
                 fill="white")
    ctl = d.block(mx0 + 2.75, y0 + 1.3, 1.75, 1.05, "controller\nap_start until ap_ready;\nlatch on ap_vld;\n"
                  "cycles; timeout at\ncycles[31]", fs=6.0, fill="white")
    h = d.block(mx0 + 2.75, y0 + 2.3, 1.75, 0.55, "bist_hls_top (Vitis HLS)\nap_ctrl_hs, 5 ap_vld", fs=6.0,
                fill=ORANGE_LIGHT, edge=ORANGE)
    d.wire([(mx0 + 2.5, h["b"][1]), (mx0 + 2.5, ctl["t"][1])], color=INK2, lw=0.9)
    d.wire([(mx0 + 3.0, ctl["t"][1]), (mx0 + 3.0, h["b"][1])], color=INK2, lw=0.9)
    rg = _regs_block(d, mx0, y0, "axil_status\nFLOW = 1 (HLS)\n\nthe 16 registers\nof the RTL flow;\n"
                     "EXP_CRC, EXP_N\nand NAME from\nthe case header\n(af_build.vh)")
    d.wire([sh["r"], (ctl["l"][0], y0 + 1.35)], color=INK2, lw=0.9)
    d.bus([(ctl["r"][0], y0 + 1.3), (rg["l"][0], y0 + 1.3)], label="result", at=0.5, fs=6.0, lw=1.6)
    d.wire([(rg["l"][0], y0 + 0.6), (mx0 + 0.85, y0 + 0.6), sh["b"]], color=INK2, lw=0.9)
    d.text(mx0 + 2.75, y0 + 0.47, "restart (write 1 to CONTROL)", fs=5.9, color=INK2)
    return rg


def versal_block_designs():
    d = HwDiagram(15.0, 10.2)
    d.title("The Versal VE2302 designs: one block design, the RTL BIST or the HLS BIST behind AXI4-Lite registers")
    d.subtitle("hardware/impl/versal/common/af_versal.tcl builds the block design af_bd; the build.tcl scripts of "
               "hardware/impl/versal/rtl and hardware/impl/versal/hls add the module, synthesize,\nimplement and "
               "write the device image (xcve2302-sfva784-1LP-e-S by default). hardware/impl/versal/read_status.tcl "
               "programs the PDI over JTAG and reads the registers with XSDB.")
    _bd(d, 0.3, 5.15, "(a) RTL flow: module versal_bist_rtl (hardware/impl/versal/rtl/versal_bist_rtl.v)",
        "versal_bist_rtl", _inner_rtl)
    _bd(d, 0.3, 1.15, "(b) HLS flow: module versal_bist_hls (hardware/impl/versal/hls/versal_bist_hls.v)",
        "versal_bist_hls", _inner_hls)
    # register map
    x0 = 11.75
    d.note(x0, 8.85, "(c) registers (axil_status.v)", fs=8.0, color=INK)
    regs = [("0x00", "ID", "0x42495354"), ("0x04", "VERSION", "0x0001000F,\nF = 0 RTL, 1 HLS"),
            ("0x08", "CONTROL", "bit 0: restart"), ("0x0C", "STATUS", "bit 0 done, 1 pass,\n2 timeout"),
            ("0x10", "CRC", "CRC-32 so far"), ("0x14", "EXP_CRC", "expected CRC"), ("0x18", "NCHK", "checked words"),
            ("0x1C", "EXP_N", "words to check"), ("0x20", "NBAD", "wrong words"),
            ("0x24", "FIRST_BAD", "index, or\n0xFFFFFFFF"), ("0x28", "CYCLES", "clock cycles"),
            ("0x2C", "CLK_MHZ", "build clock"), ("0x30-3C", "NAME", "16 ASCII chars")]
    y = 8.45
    for off, nm, what in regs:
        hgt = 0.52 if "\n" in what else 0.37
        d.rect(x0, y - hgt, 3.05, hgt, fc="white", ec=GRID, lw=0.8, z=2)
        d.text(x0 + 0.06, y - hgt / 2, off, fs=6.0, color=INK2, ha="left", family="DejaVu Sans Mono")
        d.text(x0 + 0.72, y - hgt / 2, nm, fs=6.2, color=INK, ha="left")
        d.text(x0 + 1.62, y - hgt / 2, what, fs=6.0, color=INK2, ha="left")
        y -= hgt
    d.note(0.3, 0.75, "read_status.tcl prints, e.g.  VERSAL RTL BIST C_periodic PASS crc=4715ecaf exp=4715ecaf "
                      "words=384/384 bad=0 first_bad=none cycles=5721 clk_mhz=100\n"
                      "(here the values of the wrapper simulation of hardware/impl/versal/check_wrappers.py, which "
                      "plays the processor in Icarus Verilog; a Linux on the board reads the same registers with "
                      "devmem)", fs=6.8, color=INK2)
    save(d, "versal_block_designs.png")


# ------------------------------------------------------------------------------------------- the two flows
RUN_HERE, RUN_CI, RUN_VIVADO = AQUA, BLUE, ORANGE
FILL = {AQUA: AQUA_LIGHT, BLUE: BLUE_LIGHT, ORANGE: ORANGE_LIGHT}


def _lane(d, y, title, steps, x0=0.35, pitch=1.83, w=1.58, h=0.95):
    """A row of steps; each step is (text, colour, checkpoint or None); the checkpoints hang below their step."""
    d.note(x0, y + 1.25, title, fs=8.6, color=INK, fontweight="bold")
    prev = None
    for i, (txt, col, ck) in enumerate(steps):
        x = x0 + w / 2 + i * pitch
        if col is None:                                   # sources
            b = d.mem(x, y + 0.5, w, h, txt, fs=6.6)
        else:
            b = d.block(x, y + 0.5, w, h, txt, fs=6.6, fill=FILL[col], edge=col, lw=1.3)
        if prev is not None:
            d.wire([prev["r"], b["l"]], color=INK, lw=1.2)
        if ck:
            c = d.mem(x, y - 0.55, w, 0.62, ck, fs=6.1, rows=3)
            d.wire([b["b"], c["t"]], color=INK2, lw=0.9)
        prev = b
    return prev


def flows():
    d = HwDiagram(15.0, 10.0)
    d.title("The RTL flow and the HLS flow, step by step: what runs, what each step leaves behind, where it runs")
    d.subtitle("Each box is a step, each yellow box below it the checkpoint or report it leaves. Green: run with "
               "Icarus Verilog, Yosys and g++, records and logs in hardware/impl/records; blue: run\nby GitHub "
               "Actions (.github/workflows/hardware-bitstreams.yml), the outputs in hardware/impl/ecp5/bitstreams; "
               "orange: scripted for Vivado and Vitis HLS (hardware/impl/versal/run.sh).")
    _lane(d, 7.55, "RTL flow to the ECP5 (ULX3S): hardware/impl/flow_cpu.py, then the bitstreams workflow", [
        ("bist_<case>.v\n+ hardware/rtl\n(the core)", None, None),
        ("1 RTL simulation\nIcarus Verilog\ntb_bist.v: PASS,\nCRC, cycles", RUN_HERE, "logs/<case>/\nrtl_sim.log"),
        ("2 board top\nulx3s_bist.v, UART\ntb_ulx3s.v: LEDs,\nstatus line", RUN_HERE, "board_rtl.log\n(UART line)"),
        ("3 synthesis\nYosys synth_ecp5\n-nobram, flatten", RUN_HERE,
         "ecp5/netlists/\n<case>.json.gz\n+ SHA-256, stats"),
        ("4 gate level\nnetlist + ECP5\ncell models:\n= RTL to the cycle", RUN_HERE, "gate_sim.log"),
        ("5 place, route\nnextpnr-ecp5 --85k\nCABGA381, speed 6\n25 MHz constraint", RUN_CI,
         "<case>.config\n(routed design),\nreport.json"),
        ("6 bitstream\necppack --compress", RUN_CI, "<case>.bit\n+ SHA-256\nmanifest.json"),
        ("7 round trip\necpunpack, ecppack:\nthe same bytes", RUN_CI, None),
    ])
    _lane(d, 4.35, "RTL flow to the Versal VE2302: hardware/impl/versal/check_wrappers.py, rtl/build.tcl", [
        ("bist_<case>.v\nversal_bist_rtl.v\naxil_status.v", None, None),
        ("1 wrapper\nsimulation, Icarus:\nAXI4-Lite reads,\nrestart", RUN_HERE, "versal_wrappers\n.json"),
        ("2 Vivado project\nblock design af_bd\nCIPS, SmartConnect,\nmodule reference", RUN_VIVADO, None),
        ("3 synthesis\nsynth_1", RUN_VIVADO, "post_synth.dcp\nutilization_synth"),
        ("4 implementation\nplace, route\nimpl_1", RUN_VIVADO, "post_route.dcp\ntiming, power,\nDRC, methodology"),
        ("5 device image\nwrite_device_image", RUN_VIVADO, "<case>.pdi\nsummary.txt"),
        ("6 post-synthesis\nsimulation: OOC\nnetlist in xsim,\ntb_bist.v", RUN_VIVADO, "funcsim/\nxsim.log"),
        ("7 on the board\nXSDB read_status\n.tcl over JTAG", RUN_VIVADO, None),
    ])
    _lane(d, 1.15, "HLS flow to the Versal VE2302: hardware/impl/hls/run_csim.py, versal/hls/run_hls.tcl, build.tcl", [
        ("bist_<case>.cpp\n+ cores.h\n(the HLS core)", None, None),
        ("1 C simulation\ng++ -O2, and with\nthe undefined-\nbehaviour sanitizer", RUN_HERE,
         "hls_csim.json\nhls_o2.log"),
        ("2 controller\nsimulation, Icarus:\nstand-in for the\nHLS RTL", RUN_HERE, "versal_wrappers\n.json"),
        ("3 Vitis HLS\ncsim, csynth\n(10 ns clock)", RUN_VIVADO, "csynth.rpt/.xml\nsyn/verilog"),
        ("4 C/RTL\nco-simulation\ncosim_design", RUN_VIVADO, "sim/report\n(cosim.rpt)"),
        ("5 Vivado project\nversal_bist_hls.v\n+ af_bd", RUN_VIVADO, None),
        ("6 synthesis,\nimplementation,\ndevice image", RUN_VIVADO, "post_synth.dcp\npost_route.dcp\n<case>.pdi"),
        ("7 on the board\nXSDB read_status\n.tcl over JTAG", RUN_VIVADO, None),
    ])
    for k, (col, txt) in enumerate(((RUN_HERE, "run: Icarus Verilog, Yosys, g++"),
                                    (RUN_CI, "run: GitHub Actions"),
                                    (RUN_VIVADO, "scripted: Vivado, Vitis HLS"))):
        x = 0.4 + k * 3.6
        d.rect(x, 0.05, 0.32, 0.2, fc=FILL[col], ec=col, lw=1.2, z=3)
        d.text(x + 0.42, 0.15, txt, fs=7.2, color=INK, ha="left")
    save(d, "flows.png")


# ------------------------------------------------------------------------------------------- the evidence
def _records():
    flow = {c["name"]: c for c in (load("hardware/impl/records/flow_cpu.json", {}) or {}).get("cases", [])}
    hls = {c["name"]: c for c in (load("hardware/impl/records/hls_csim.json", {}) or {}).get("cases", [])}
    wr = {c["name"]: c for c in (load("hardware/impl/records/versal_wrappers.json", {}) or {}).get("cases", [])}
    man = {c["name"]: c for c in (load("hardware/impl/ecp5/bitstreams/manifest.json", {}) or {}).get("cases", [])}
    return flow, hls, wr, man


def _fmax(m):
    """The achieved and the constrained frequency of the board clock in a manifest row."""
    if not m or not m.get("fmax"):
        return None, None
    v = list(m["fmax"].values())[0]
    return v["achieved_mhz"], v["constraint_mhz"]


def evidence():
    flow, hls, wr, man = _records()
    cs = cases()
    cols = ["RTL BIST\n(cycles)", "board top\n+ UART line", "synthesis\ncheckpoint\n(LUT4)", "gate level\n= RTL",
            "HLS C sim\n-O2", "HLS C sim\nUB sanitizer", "Versal RTL\nwrapper\n(AXI4-Lite)",
            "Versal HLS\ncontroller\n(stand-in)", "ECP5 route\nFmax (MHz)\n25 MHz clock", "bitstream\nround trip"]

    def cell(name, j):
        """(state, text): state 1 passed, 0 failed, None not run."""
        f = flow.get(name, {}).get("steps", {})
        if j == 0 and "rtl" in f:
            return f["rtl"]["ok"], f"{f['rtl']['cycles']:,}"
        if j == 1 and "board" in f:
            return f["board"]["ok"], "PASS" if f["board"]["ok"] else "FAIL"
        if j == 2 and "synth" in f:
            return f["synth"]["ok"], f"{f['synth']['cells'].get('LUT4', 0):,}"
        if j == 3 and "gate" in f:
            return f["gate"]["ok"], "same" if f["gate"].get("same_as_rtl") else "differs"
        h = hls.get(name, {})
        if j == 4 and "o2" in h:
            return h["o2"]["ok"], "PASS" if h["o2"]["ok"] else "FAIL"
        if j == 5 and "ubsan" in h:
            return h["ubsan"]["ok"], "PASS" if h["ubsan"]["ok"] else "FAIL"
        w = wr.get(name, {})
        if j == 6 and "rtl" in w:
            return w["rtl"]["ok"], "PASS" if w["rtl"]["ok"] else "FAIL"
        if j == 7 and "hls_controller" in w:
            return w["hls_controller"]["ok"], "PASS" if w["hls_controller"]["ok"] else "FAIL"
        m = man.get(name)
        if j == 8 and m:
            a, c = _fmax(m)
            return (m.get("timing_met") is True), (f"{a:.1f}" if a else "-")
        if j == 9 and m and m.get("roundtrip_identical") is not None:
            return m["roundtrip_identical"], "same" if m["roundtrip_identical"] else "differs"
        return None, "-"

    n, k = len(cs), len(cols)
    fig = plt.figure(figsize=(14.6, 0.5 * n + 2.6))
    ax = fig.add_axes([0.14, 0.04, 0.85, 0.58])
    ax.set_xlim(0, k)
    ax.set_ylim(n, 0)
    ax.axis("off")
    npass = 0
    for i, c in enumerate(cs):
        for j in range(k):
            st, txt = cell(c["name"], j)
            fc = GOOD_FILL if st else ("#f9dede" if st is False else NOT_RUN_FILL)
            ax.add_patch(Rectangle((j + 0.03, i + 0.06), 0.94, 0.88, fc=fc, ec="white", lw=0))
            mark = "\u2713 " if st else ("\u2717 " if st is False else "")
            ax.text(j + 0.5, i + 0.5, mark + txt, ha="center", va="center", fontsize=7.6,
                    color=GOOD if st else (RED if st is False else MUTED))
            npass += bool(st)
        ax.text(-0.08, i + 0.5, c["name"], ha="right", va="center", fontsize=8.2, color=INK)
        ax.add_patch(Rectangle((-1.62, i + 0.2), 0.09, 0.6, fc=SCEN_COLOR[c["name"][0]], ec="none",
                               clip_on=False))
        ax.text(-1.45, i + 0.5, TAPS[c["name"][0]], ha="left", va="center", fontsize=6.6, color=INK2)
    for j, t in enumerate(cols):
        ax.text(j + 0.5, -0.25, t, ha="center", va="bottom", fontsize=7.6, color=INK, linespacing=1.15)
    ax.plot([4, 4], [-0.05, n + 0.05], color=INK2, lw=0.9, clip_on=False)
    ax.plot([8, 8], [-0.05, n + 0.05], color=INK2, lw=0.9, clip_on=False)
    for x, t in ((2, "RTL flow, Icarus Verilog and Yosys"), (6, "HLS C++ and the Versal wrappers"),
                 (9, "GitHub Actions: nextpnr, ecppack")):
        ax.text(x, -1.45, t, ha="center", va="bottom", fontsize=8.2, color=INK2)
    fig.text(0.01, 0.985, "Verification evidence of the six cores: each cell is one recorded check, "
             f"{npass} of {n * k} passed", fontsize=11.5, fontweight="bold", color=INK, va="top")
    fig.text(0.01, 0.93, "Records: hardware/impl/records/flow_cpu.json, hls_csim.json, versal_wrappers.json and "
             "hardware/impl/ecp5/bitstreams/manifest.json; logs in hardware/impl/records/logs/<case>/. Grey: not "
             "run.\nEvery passed check compares the four outputs of every golden transaction and the CRC-32.",
             fontsize=8.3, color=INK2, va="top")
    save_fig(fig, "evidence.png")


def ecp5_resources():
    flow, hls, wr, man = _records()
    cs = [c for c in cases() if c["name"] in flow and "synth" in flow[c["name"]]["steps"]]
    names = [c["name"] for c in cs]
    colors = [SCEN_COLOR[c["name"][0]] for c in cs]
    cell = lambda c, k: flow[c["name"]]["steps"]["synth"]["cells"].get(k, 0)        # noqa: E731
    panels = [("LUT4", "LUT4 (logic and ROM)"), ("TRELLIS_FF", "flip-flops (TRELLIS_FF)"),
              ("CCU2C", "carry cells (CCU2C, two adder bits each)"), ("MULT18X18D", "multipliers (MULT18X18D)")]
    have_fmax = any(_fmax(man.get(c["name"]))[0] for c in cs)
    rows = 3 if have_fmax else 2
    fig, axs = plt.subplots(rows, 2, figsize=(14.6, 2.9 * rows + 0.6), squeeze=False)
    x = np.arange(len(cs))
    for ax, (key, title) in zip(axs.flat, panels):
        v = np.array([cell(c, key) for c in cs], float)
        ax.bar(x, v, color=colors, width=0.72, edgecolor="white", linewidth=0.6)
        for xi, vi in zip(x, v):
            ax.text(xi, vi, f"{int(vi):,}", ha="center", va="bottom", fontsize=6.3, color=INK2, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=0, fontsize=7.6)
        ax.set_title(title, loc="left", fontsize=9.2, color=INK)
        ax.set_ylim(0, max(v.max() * 1.28, 1))
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        clean_axes(ax)
    if have_fmax:
        ax = axs[2, 0]
        a = [(_fmax(man.get(c["name"]))[0] or 0) for c in cs]
        ax.bar(x, a, color=colors, width=0.72, edgecolor="white", linewidth=0.6)
        ax.axhline(25, color=INK, lw=1.2, ls="--", zorder=3)
        for xi, vi in zip(x, a):
            ax.text(xi, vi, f"{vi:.1f}", ha="center", va="bottom", fontsize=6.3, color=INK2, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=0, fontsize=7.6)
        ax.set_title("maximum frequency after place and route (nextpnr-ecp5), MHz; dashed: the 25 MHz constraint",
                     loc="left", fontsize=9.2, color=INK)
        ax.set_ylim(0, max(a) * 1.25)
        clean_axes(ax)
        ax = axs[2, 1]
        u = []
        for c in cs:
            m = man.get(c["name"], {})
            comb = m.get("utilization", {}).get("TRELLIS_COMB", {})
            u.append(100.0 * comb.get("used", 0) / comb["available"] if comb.get("available") else 0)
        ax.bar(x, u, color=colors, width=0.72, edgecolor="white", linewidth=0.6)
        for xi, vi in zip(x, u):
            ax.text(xi, vi, f"{vi:.1f}", ha="center", va="bottom", fontsize=6.3, color=INK2, rotation=90)
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=0, fontsize=7.6)
        ax.set_title("logic cells used, % of the LFE5U-85F (TRELLIS_COMB, nextpnr)", loc="left", fontsize=9.2,
                     color=INK)
        ax.set_ylim(0, max(max(u) * 1.3, 1))
        clean_axes(ax)
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=SCEN_COLOR[k], label=f"scenario {k}") for k in "ABCDEF"], loc="upper left",
               ncol=6, fontsize=8, bbox_to_anchor=(0.005, 0.968))
    fig.suptitle("The BIST designs of the six cores on the ECP5: Yosys cell counts of the synthesis checkpoints"
                 + (" and the place-and-route results" if have_fmax else ""), x=0.01, ha="left", fontsize=11.5,
                 fontweight="bold", color=INK, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    save_fig(fig, "ecp5_resources.png")


# ------------------------------------------------------------------------------------------- waveforms
def _digital(ax, y, vals, x0, color=INK, h=0.62):
    """A one-bit trace from per-cycle values."""
    xs, ys = [], []
    for i, v in enumerate(vals):
        lv = y + (h if v == 1 else 0)
        xs += [x0 + i, x0 + i + 1]
        ys += [lv, lv]
    ax.plot(xs, ys, color=color, lw=1.1, solid_joinstyle="miter")
    on = [i for i, v in enumerate(vals) if v == 1]
    for i in on:
        ax.add_patch(Rectangle((x0 + i, y), 1, h, fc=color, ec="none", alpha=0.12))


def _busv(ax, y, vals, x0, h=0.62, fmt="{}", every=1, fs=5.8):
    """A bus trace: a box per run of equal values, labelled when wide enough."""
    i = 0
    while i < len(vals):
        j = i
        while j + 1 < len(vals) and vals[j + 1] == vals[i]:
            j += 1
        ax.add_patch(Rectangle((x0 + i, y), j - i + 1, h, fc="white", ec=INK2, lw=0.7))
        if vals[i] is not None and (j - i + 1) >= every:
            ax.text(x0 + (i + j + 1) / 2, y + h / 2, fmt.format(vals[i]), ha="center", va="center", fontsize=fs,
                    color=INK, clip_on=True)
        i = j + 1


def bist_waveforms():
    specs = [("A_notch", "A_notch: two references, a short wait"),
             ("D_self_tuning", "D_self_tuning: 24 taps, one multiply-accumulate per clock"),
             ("E_line_enhancer", "E_line_enhancer: 56 taps, the longest wait")]
    waves = [(n, t, load(f"hardware/impl/records/waveforms/{n}.json")) for n, t in specs]
    waves = [w for w in waves if w[2]]
    allw = [(c["name"], load(f"hardware/impl/records/waveforms/{c['name']}.json")) for c in cases()]
    allw = [w for w in allw if w[1]]
    fig = plt.figure(figsize=(14.6, 2.75 * len(waves) + 3.4))
    gs = fig.add_gridspec(len(waves) + 1, 1, height_ratios=[1.0] * len(waves) + [1.05], hspace=0.5, top=0.925,
                          bottom=0.045, left=0.1, right=0.97)
    names = {0: "LOAD", 1: "REQ", 2: "WAIT", 3: "STALL", 4: "ACK", 5: "END"}
    sig_rows = [("rst", "rst", "bit"), ("st", "state", "state"), ("n", "n (transaction)", "bus"),
                ("in_valid", "in_valid", "bit"), ("in_ready", "in_ready", "bit"), ("out_valid", "out_valid", "bit"),
                ("out_ready", "out_ready", "bit"), ("stall", "stall left", "bus"), ("nchk", "nchk", "bus")]
    for r, (name, title, w) in enumerate(waves):
        ax = fig.add_subplot(gs[r])
        vals = w["head"]["values"]
        n = len(vals["st"])
        x0 = w["head"]["first_cycle"]
        rows = [s_ for s_ in sig_rows if s_[0] in vals]
        for i, (key, label, kind) in enumerate(rows):
            y = len(rows) - 1 - i
            ax.text(x0 - 2, y + 0.31, label, ha="right", va="center", fontsize=7.4, color=INK)
            if kind == "bit":
                col = {"rst": MUTED, "out_valid": ORANGE, "out_ready": GOOD}.get(key, BLUE)
                _digital(ax, y, vals[key], x0, color=col)
            elif kind == "state":
                _busv(ax, y, [names.get(v, v) for v in vals[key]], x0, every=1 if n < 60 else 4,
                      fs=5.2 if n < 60 else 5.6)
            else:
                _busv(ax, y, vals[key], x0, every=2, fs=5.6)
        ax.axvspan(x0, 0, color=NEUTRAL, zorder=0)
        ax.set_xlim(x0 - 0.5, x0 + n + 0.5)
        ax.set_ylim(-0.25, len(rows) + 0.15)
        ax.set_yticks([])
        for sp in ("left", "right", "top"):
            ax.spines[sp].set_visible(False)
        ax.set_xlabel("clock cycle after reset", fontsize=7.8, color=INK2, labelpad=1)
        ax.tick_params(axis="x", labelsize=7)
        ax.set_title(f"{title}: the first three transactions   ({w['result'].split()[2]}, "
                     f"{w['cycles_to_done']:,} cycles to done)", loc="left", fontsize=9.0, color=INK)
    ax = fig.add_subplot(gs[len(waves)])
    tx = {c["name"]: c["transactions"] for c in cases()}
    xs = np.arange(len(allw))
    per = [w["cycles_to_done"] / tx[name] for name, w in allw]
    ax.bar(xs, per, color=[SCEN_COLOR[name[0]] for name, _ in allw], width=0.62, edgecolor="white")
    for x, (name, w), v in zip(xs, allw, per):
        ax.text(x, v, f"{v:.1f}\n({w['cycles_to_done']:,} cycles, {tx[name]} transactions)", ha="center",
                va="bottom", fontsize=7.0, color=INK2)
    ax.set_xticks(xs)
    ax.set_xticklabels([name for name, _ in allw], fontsize=8)
    ax.set_ylim(0, max(per) * 1.35)
    ax.set_ylabel("clock cycles per transaction", fontsize=8, color=INK2)
    ax.set_title("the whole runs: clock cycles per transaction (lms_serial makes a filter pass and an update pass, "
                 "one clock per tap each; the stall adds 2 on average)", loc="left", fontsize=9.0, color=INK)
    clean_axes(ax)
    fig.text(0.01, 0.995, "Three BIST runs at RTL: the transaction protocol of the core, with the request, the "
             "wait, the back-pressure stall and the acknowledge", ha="left", va="top", fontsize=11.5,
             fontweight="bold", color=INK)
    fig.text(0.01, 0.972, "Values per clock cycle from the VCD of hardware/impl/sim/tb_bist.v "
             "(hardware/impl/sim/waveform.py, hardware/impl/records/waveforms/<case>.json). The stall lasts "
             "(n mod 3) + 1 cycles; the result must not change meanwhile.", ha="left", va="top", fontsize=8.3,
             color=INK2)
    save_fig(fig, "bist_waveforms.png")


def main(argv):
    figs = dict(bist=bist_architecture, board=board_ulx3s, versal=versal_block_designs, flows=flows,
                evidence=evidence, resources=ecp5_resources, waveforms=bist_waveforms)
    for k, f in figs.items():
        if not argv or k in argv:
            f()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
