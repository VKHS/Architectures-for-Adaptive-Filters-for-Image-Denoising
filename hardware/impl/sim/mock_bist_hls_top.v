`timescale 1ns/1ps
// A stand-in for the RTL that Vitis HLS generates from hardware/impl/hls/bist_hls.cpp, for checking the controller
// and the register file of hardware/impl/versal/hls/versal_bist_hls.v on a machine without Vitis HLS. It has the
// port list of an ap_ctrl_hs block with five ap_vld outputs and returns, after LATENCY cycles, the values the C
// simulation of the case printed (hardware/impl/records/hls_csim.json). It checks no arithmetic: the arithmetic of
// the HLS code is checked by the C simulation itself, and the generated RTL by Vitis HLS's C/RTL co-simulation
// (run_hls.tcl, step cosim).
`ifndef AF_EXP_CRC
`define AF_EXP_CRC 32'h0
`define AF_EXP_N 0
`endif
module bist_hls_top #(
    parameter integer LATENCY = 5000,
    parameter [31:0] CRC = `AF_EXP_CRC,      // the case's expected values (af_build.vh, compiled before this file)
    parameter [31:0] NCHK = `AF_EXP_N
)(
    input  wire        ap_clk,
    input  wire        ap_rst,
    input  wire        ap_start,
    output reg         ap_done,
    output wire        ap_idle,
    output reg         ap_ready,
    output reg  [31:0] crc,
    output reg         crc_ap_vld,
    output reg  [31:0] nchk,
    output reg         nchk_ap_vld,
    output reg  [31:0] nbad,
    output reg         nbad_ap_vld,
    output reg  [31:0] first_bad,
    output reg         first_bad_ap_vld,
    output reg         pass,
    output reg         pass_ap_vld
);
    reg busy;
    reg [31:0] n;
    assign ap_idle = !busy;
    always @(posedge ap_clk) begin
        {ap_done, ap_ready, crc_ap_vld, nchk_ap_vld, nbad_ap_vld, first_bad_ap_vld, pass_ap_vld} <= 7'd0;
        if (ap_rst) begin
            busy <= 1'b0; n <= 0; crc <= 0; nchk <= 0; nbad <= 0; first_bad <= 0; pass <= 0;
        end else if (!busy) begin
            if (ap_start) begin
                busy <= 1'b1;
                n <= 0;
            end
        end else begin
            n <= n + 1;
            if (n == LATENCY) begin
                crc <= CRC; nchk <= NCHK; nbad <= 0; first_bad <= 32'hFFFFFFFF; pass <= 1'b1;
                {crc_ap_vld, nchk_ap_vld, nbad_ap_vld, first_bad_ap_vld, pass_ap_vld} <= 5'h1F;
                ap_done <= 1'b1;
                ap_ready <= 1'b1;
                busy <= 1'b0;
            end
        end
    end
endmodule
