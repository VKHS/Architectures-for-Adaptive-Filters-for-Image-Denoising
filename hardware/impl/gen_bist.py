"""Built-in self-test (BIST) designs of the six hardware cores, in the configurations of their testbenches
(hardware/tb), for the RTL and for the HLS implementation.

    python hardware/impl/gen_bist.py

A BIST design replays one golden transaction stream of hardware/vectors in hardware. Every transaction (its inputs:
the primary, the target, the previous row, the slow offset, the adapt/gate/row-start bits, the threshold and the
packed references) and its expected outputs (data, prediction, error, flag) sit in on-chip ROM. A controller presents
each transaction to the core, waits for the result, compares all four outputs with the expected ones, holds the
output for (n mod 3) + 1 cycles of back-pressure while checking that it stays put and that no new input is
accepted, and then takes it: the protocol of the testbenches hardware/tb/tb_<x>.v. Every result is folded into a
CRC-32 as two 32-bit words, {prediction, data} and {flag, error}. The design reports done, pass, the CRC, the
number of transactions, the failed transactions, the first of them and the clock cycles.

Every core is generated three times:
  hardware/impl/bist/bist_<case>.v        the RTL design around hardware/rtl/scenario_<x>_*.v
  hardware/impl/hls/cases/<case>.h        the same transactions for the HLS design hardware/impl/hls/bist_hls.cpp
                                          (with bist_<case>.cpp and tb_<case>.cpp, one file each for Vitis HLS)
  hardware/impl/versal/cases/<case>.vh    the macros of the case for the Versal wrappers
The CRC is CRC-32 (IEEE 802.3, zlib.crc32) of the words as little-endian 32-bit integers.
"""
import json
import re
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]          # hardware/
IMPL = ROOT / "impl"
STD = dict(data="out_data", pred="out_prediction", err="out_error", flag="out_flag")
# name, core, parameters (those of hardware/tb/tb_<x>.v), references width, port -> field, outputs
CORES = {
    "a": dict(name="A_notch", top="scenario_a_notch", params=".MU_SHIFT(3)", refs=32,
              ports=dict(in_primary="d", in_quadrature="refs", in_adapt="adapt"), outs=STD,
              what="adaptive notch, one harmonic (cos, sin references), mu = 2^-3"),
    "b": dict(name="B_bias", top="scenario_b_bias", params=".MU_SHIFT(6)", refs=0,
              ports=dict(in_primary="d", in_previous="prev", in_slow_offset="slow", in_estimate="adapt",
                         in_row_start="row"),
              outs=dict(data="out_data", pred="out_bias", err=None, flag="out_applied"),
              what="sign-error bias estimator with two-phase row replay, mu = 2^-6"),
    "c": dict(name="C_periodic", top="scenario_c_periodic", params=".TAPS(4),.DELAY(2),.MU_SHIFT(3)", refs=0,
              ports=dict(in_primary="d", in_highband="target", in_adapt="adapt", in_row_start="row"), outs=STD,
              what="reference-free canceller, 4 taps, delay 2, mu = 2^-3"),
    "d": dict(name="D_self_tuning", top="scenario_d_self_tuning", params=".MU_SHIFT(5),.INIT_WEIGHT(16'sd170)",
              refs=400, ports=dict(in_primary="d", in_window="refs", in_adapt="adapt", in_gate="gate",
                                   in_threshold="th"), outs=STD,
              what="self-tuning 5 x 5 blind-spot predictor with the gate, 24 taps, mu = 2^-5"),
    "e": dict(name="E_line_enhancer", top="scenario_e_line_enhancer", params=".R(4),.H(2),.MU_SHIFT(5)", refs=1296,
              ports=dict(in_primary="d", in_window="refs", in_adapt="adapt"), outs=STD,
              what="9 x 9 line enhancer with a 5 x 5 hole, 56 taps, mu = 2^-5"),
    "f": dict(name="F_reference", top="scenario_f_reference", params=".MU_SHIFT(3)", refs=16,
              ports=dict(in_primary="d", in_reference="refs", in_adapt="adapt"), outs=STD,
              what="reference-sensor canceller, one tap, mu = 2^-3"),
}
FIELDS = dict(d=16, target=16, prev=16, slow=16, adapt=1, gate=1, row=1, th=16)   # refs: per core


def clog2(n):
    return max(1, int(n - 1).bit_length())


def read_vectors(x):
    rows = []
    for ln in (ROOT / "vectors" / f"{x}.txt").read_text().splitlines():
        v = ln.split()
        if len(v) != 13:
            continue
        d, t, p, s, a, g, r, th = (int(u) for u in v[:8])
        rows.append(dict(d=d, target=t, prev=p, slow=s, adapt=a, gate=g, row=r, th=th, refs=int(v[8], 16),
                         xd=int(v[9]), xy=int(v[10]), xe=int(v[11]), xf=int(v[12])))
    return rows


def words(rows):
    out = []
    for r in rows:
        out += [(r["xd"] & 0xFFFF) | ((r["xy"] & 0xFFFF) << 16), (r["xe"] & 0x1FFFF) | ((r["xf"] & 1) << 17)]
    return out


def crc32_words(ws):
    return zlib.crc32(np.asarray(ws, "<u4").tobytes()) & 0xFFFFFFFF


def rom(var, width, values):
    nhex = (width + 3) // 4
    mask = (1 << width) - 1
    return "\n".join(f"        {var}[{i}] = {width}'h{(v & mask):0{nhex}x};" for i, v in enumerate(values))


def verilog(x, c, rows):
    n = len(rows)
    aw = clog2(n + 1)
    used = sorted(set(c["ports"].values()) - {"refs"}, key=list(FIELDS).index)
    ws = words(rows)
    crc = crc32_words(ws)
    roms, reads = [], []
    for f in used:
        w = FIELDS[f]
        roms.append(f"    reg [{w - 1}:0] rom_{f} [0:{n - 1}];")
        reads.append(f"        q_{f} <= rom_{f}[n];")
    if c["refs"]:
        roms.append(f"    reg [{c['refs'] - 1}:0] rom_refs [0:{n - 1}];")
        reads.append("        q_refs <= rom_refs[n];")
    for f, w in (("xd", 16), ("xy", 16), ("xe", 17), ("xf", 1)):
        roms.append(f"    reg [{w - 1}:0] rom_{f} [0:{n - 1}];")
        reads.append(f"        q_{f} <= rom_{f}[n];")
    inits = []
    for f in used:
        inits.append(rom(f"rom_{f}", FIELDS[f], [r[f] for r in rows]))
    if c["refs"]:
        inits.append(rom("rom_refs", c["refs"], [r["refs"] for r in rows]))
    for f, w in (("xd", 16), ("xy", 16), ("xe", 17), ("xf", 1)):
        inits.append(rom(f"rom_{f}", w, [r[f] for r in rows]))
    qdecl = [f"    reg [{FIELDS[f] - 1}:0] q_{f};" for f in used]
    if c["refs"]:
        qdecl.append(f"    reg [{c['refs'] - 1}:0] q_refs;")
    qdecl += ["    reg [15:0] q_xd, q_xy;", "    reg [16:0] q_xe;", "    reg q_xf;"]
    conns = ", ".join(f".{p}(q_{f})" for p, f in c["ports"].items())
    o = c["outs"]
    err_wire = ("    wire signed [16:0] o_err;\n" if o["err"] else
                "    wire signed [16:0] o_err = 17'sd0;   // B has no error output (0 in the vectors)\n")
    out_conn = (f".{o['data']}(o_data), .{o['pred']}(o_pred), .{o['flag']}(o_flag)"
                + (f", .{o['err']}(o_err)" if o["err"] else ""))
    return f"""`timescale 1ns/1ps
// Built-in self-test of the core {c['top']}: {c['what']}.
// Generated by hardware/impl/gen_bist.py from hardware/vectors/{x}.txt; do not edit, run the generator again.
//
// On-chip ROM holds the {n} golden transactions: their inputs and their expected outputs (data, prediction, error,
// flag). A controller presents each transaction, waits for the result (at most 512 cycles), compares the four
// outputs, holds the result for (n mod 3) + 1 cycles of back-pressure while checking that it stays put and that
// no input is accepted, then takes it (the protocol of hardware/tb/tb_{x}.v). Every result goes into a CRC-32 as
// the words {{prediction, data}} and {{flag, error}}. done rises after the last transaction; pass = every
// transaction right, {n} of them and the expected CRC.
module bist_{c['name']} #(
    parameter COS_FILE = "",                // unused: the same parameter list as the BIST designs of impl/bist
    parameter [7:0] IDLE = 8'd0             // unused
)(
    input  wire         clk,
    input  wire         rst,                // synchronous, active high: starts the test again
    output reg          done,
    output reg          pass,
    output reg          timeout,
    output wire [31:0]  crc,                // CRC-32 of the results so far
    output reg  [31:0]  nchk,               // checked transactions
    output reg  [31:0]  nbad,               // transactions with a wrong output, an unstable output or an early input
    output reg  [31:0]  first_bad,          // index of the first of them (all ones: none)
    output reg  [31:0]  cycles,             // clock cycles from the end of reset to done
    output wire [31:0]  exp_crc,
    output wire [31:0]  exp_n,
    output wire [127:0] name                // "{c['name']}", ASCII, first character in bits 127..120
);
    localparam [31:0] EXP_CRC = 32'h{crc:08x};
    localparam integer NTX = {n};
    localparam integer AW = {aw};
    assign exp_crc = EXP_CRC;
    assign exp_n = NTX;
    assign name = "{c['name']:<16s}";

    function [31:0] crc32_step;             // CRC-32, reflected polynomial 0xEDB88320, one word, bit 0 first
        input [31:0] cc;
        input [31:0] dd;
        integer i;
        reg [31:0] r;
        begin
            r = cc;
            for (i = 0; i < 32; i = i + 1)
                r = (r[0] ^ dd[i]) ? ((r >> 1) ^ 32'hEDB88320) : (r >> 1);
            crc32_step = r;
        end
    endfunction

    // ------------------------------------------------------------------ the golden transactions
{chr(10).join(roms)}
    initial begin
{chr(10).join(inits)}
    end
    reg [AW-1:0] n;                         // transaction
{chr(10).join(qdecl)}
    always @(posedge clk) begin             // the ROMs, read at n (ready one cycle after n changes)
{chr(10).join(reads)}
    end

    // ------------------------------------------------------------------ the core
    localparam S_LOAD = 3'd0, S_REQ = 3'd1, S_WAIT = 3'd2, S_STALL = 3'd3, S_ACK = 3'd4, S_END = 3'd5;
    reg [2:0] st;
    wire in_valid = (st == S_REQ);
    wire out_ready = (st == S_ACK);
    wire in_ready, out_valid, o_flag;
    wire signed [15:0] o_data, o_pred;
{err_wire}    {c['top']} #({c['params']}) core (
        .clk(clk), .rst(rst), .in_valid(in_valid), .in_ready(in_ready), {conns},
        .out_valid(out_valid), .out_ready(out_ready), {out_conn});

    // ------------------------------------------------------------------ checker
    wire [31:0] w0 = {{o_pred, o_data}};
    wire [31:0] w1 = {{14'd0, o_flag, o_err}};
    wire right = (o_data == q_xd) && (o_pred == q_xy) && (o_err == q_xe) && (o_flag == q_xf);
    reg  [31:0] crc_r;
    reg  [31:0] cap0, cap1;                 // the result as first seen
    reg  [1:0]  m3;                         // n mod 3
    reg  [1:0]  stall;
    reg  [9:0]  wcnt;
    reg  bad;                               // the current transaction failed
    assign crc = ~crc_r;
    always @(posedge clk) begin
        if (rst) begin
            st <= S_LOAD; n <= {{AW{{1'b0}}}}; m3 <= 2'd0; stall <= 2'd0; wcnt <= 10'd0; bad <= 1'b0;
            crc_r <= 32'hFFFFFFFF; cap0 <= 32'd0; cap1 <= 32'd0; nchk <= 32'd0; nbad <= 32'd0;
            first_bad <= 32'hFFFFFFFF; cycles <= 32'd0; done <= 1'b0; pass <= 1'b0; timeout <= 1'b0;
        end else begin
            if (!done) cycles <= cycles + 1'b1;
            case (st)
                S_LOAD: st <= S_REQ;
                S_REQ: if (in_ready) begin
                    st <= S_WAIT;
                    wcnt <= 10'd0;
                    bad <= 1'b0;
                end
                S_WAIT: if (out_valid) begin
                    crc_r <= crc32_step(crc32_step(crc_r, w0), w1);
                    cap0 <= w0;
                    cap1 <= w1;
                    bad <= !right;
                    stall <= m3 + 2'd1;
                    st <= S_STALL;
                end else if (wcnt == 10'd512) begin
                    timeout <= 1'b1;
                    st <= S_END;
                end else begin
                    wcnt <= wcnt + 1'b1;
                end
                S_STALL: begin                  // back-pressure: the result must stay, no input may be taken
                    if (!out_valid || w0 != cap0 || w1 != cap1 || in_ready) bad <= 1'b1;
                    stall <= stall - 1'b1;
                    if (stall == 2'd1) st <= S_ACK;
                end
                S_ACK: begin
                    nchk <= nchk + 1'b1;
                    if (bad) begin
                        nbad <= nbad + 1'b1;
                        if (first_bad == 32'hFFFFFFFF) first_bad <= n;
                    end
                    m3 <= (m3 == 2'd2) ? 2'd0 : m3 + 2'd1;
                    n <= n + 1'b1;
                    st <= (n == NTX - 1) ? S_END : S_LOAD;
                end
                default: ;
            endcase
            if (st == S_END && !done) begin
                done <= 1'b1;
                pass <= !timeout && (nbad == 32'd0) && (nchk == NTX) && (~crc_r == EXP_CRC);
            end
        end
    end
endmodule
""", crc, ws


HLS_FIELDS = ("d", "target", "prev", "slow", "adapt", "gate", "row", "th")


def hls_header(x, c, rows, crc):
    n = len(rows)
    nw = max(1, c["refs"] // 16)
    lines = [f"// Generated by hardware/impl/gen_bist.py: the golden transactions of {c['top']} "
             f"(hardware/vectors/{x}.txt) for hardware/impl/hls/bist_hls.cpp.", "#pragma once", "",
             f'#define BIST_NAME "{c["name"]}"', f"#define BIST_CORE_{x.upper()} 1", f"#define BIST_NTX {n}",
             f"#define BIST_REFS_WORDS {nw}", f"#define BIST_EXP_CRC 0x{crc:08x}u", "",
             "static const short BIST_IN[BIST_NTX][8] = {   // d target prev slow adapt gate row threshold"]
    for r in rows:
        lines.append("    {" + ", ".join(str(r[f] if f != "th" else r[f]) for f in HLS_FIELDS) + "},")
    lines.append("};")
    lines.append("static const short BIST_REFS[BIST_NTX][BIST_REFS_WORDS] = {"
                 "   // reference/window words, word 0 first")
    for r in rows:
        v = r["refs"]
        ws = []
        for _ in range(nw):
            t = v & 0xFFFF
            ws.append(t - 65536 if t >= 32768 else t)
            v >>= 16
        lines.append("    {" + ", ".join(str(w) for w in ws) + "},")
    lines.append("};")
    lines.append("static const int BIST_EXPECT[BIST_NTX][4] = {   // data prediction error flag")
    for r in rows:
        lines.append(f"    {{{r['xd']}, {r['xy']}, {r['xe']}, {r['xf']}}},")
    lines.append("};")
    return "\n".join(lines) + "\n"


def main():
    (IMPL / "bist").mkdir(parents=True, exist_ok=True)
    (IMPL / "hls" / "cases").mkdir(parents=True, exist_ok=True)
    (IMPL / "versal" / "cases").mkdir(parents=True, exist_ok=True)
    cases = []
    for i, (x, c) in enumerate(CORES.items()):
        rows = read_vectors(x)
        text, crc, ws = verilog(x, c, rows)
        (IMPL / "bist" / f"bist_{c['name']}.v").write_text(text)
        (IMPL / "hls" / "cases" / f"{c['name']}.h").write_text(hls_header(x, c, rows, crc))
        for kind, src in (("bist", "bist_hls.cpp"), ("tb", "tb_bist_hls.cpp")):
            role = "the design (top bist_hls_top)" if kind == "bist" else "the testbench"
            (IMPL / "hls" / "cases" / f"{kind}_{c['name']}.cpp").write_text(
                f"// Generated by hardware/impl/gen_bist.py: {role} of the HLS BIST of {c['top']}, one source file\n"
                f"// for g++ (hardware/impl/hls/run_csim.py) and Vitis HLS (hardware/impl/versal/hls/run_hls.tcl).\n"
                f'#define BIST_CASE "cases/{c["name"]}.h"\n#include "../{src}"\n')
        (IMPL / "versal" / "cases" / f"{c['name']}.vh").write_text(
            f"// Generated by hardware/impl/gen_bist.py: the BIST of {c['top']} for the Versal designs.\n"
            f"`define AF_BIST bist_{c['name']}\n`define AF_NAME \"{c['name']:<16s}\"\n`define AF_CASE_ID {i + 1}\n"
            f"`define AF_EXP_CRC 32'h{crc:08x}\n`define AF_EXP_N {len(rows)}\n")
        cases.append(dict(name=c["name"], core=c["top"], vectors=f"hardware/vectors/{x}.txt", what=c["what"],
                          parameters=c["params"], transactions=len(rows), crc_words=len(ws),
                          expected_crc32=f"{crc:08x}", references_bits=c["refs"],
                          files=dict(rtl=f"hardware/impl/bist/bist_{c['name']}.v",
                                     hls_case=f"hardware/impl/hls/cases/{c['name']}.h",
                                     hls_design=f"hardware/impl/hls/cases/bist_{c['name']}.cpp",
                                     hls_testbench=f"hardware/impl/hls/cases/tb_{c['name']}.cpp",
                                     versal_macros=f"hardware/impl/versal/cases/{c['name']}.vh")))
        print(f"{c['name']:16s} {c['top']:26s} {len(rows):4d} transactions  crc {crc:08x}")
    (IMPL / "bist" / "cases.json").write_text(json.dumps(dict(
        description="BIST designs of the six cores, in the configurations of their testbenches (hardware/tb): the "
                    "golden transactions of hardware/vectors in on-chip ROM, checked output by output, under "
                    "back-pressure, and by CRC-32",
        generator="hardware/impl/gen_bist.py", cases=cases), indent=1))
    print("wrote hardware/impl/bist/cases.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
