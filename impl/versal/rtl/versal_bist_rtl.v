`timescale 1ns/1ps
// The RTL BIST design of one smoke case on the Versal, behind an AXI4-Lite register file (impl/versal/common/
// axil_status.v). It is the module-reference block of the block design that impl/versal/rtl/build.tcl creates:
// the CIPS gives it its clock (pl0_ref_clk) and reset (pl0_resetn), and M_AXI_LPD reaches its registers at
// 0x8000_0000. The test runs after reset and again on every write of 1 to CONTROL.
//
// af_build.vh (written by build.tcl into the run folder) names the case: `AF_BIST, `AF_COS_FILE, `AF_CLK_MHZ.
`include "af_build.vh"
module versal_bist_rtl (
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn" *)
    input  wire         s_axi_aclk,
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire         s_axi_aresetn,
    input  wire [11:0]  s_axi_awaddr,
    input  wire         s_axi_awvalid,
    output wire         s_axi_awready,
    input  wire [31:0]  s_axi_wdata,
    input  wire [3:0]   s_axi_wstrb,
    input  wire         s_axi_wvalid,
    output wire         s_axi_wready,
    output wire [1:0]   s_axi_bresp,
    output wire         s_axi_bvalid,
    input  wire         s_axi_bready,
    input  wire [11:0]  s_axi_araddr,
    input  wire         s_axi_arvalid,
    output wire         s_axi_arready,
    output wire [31:0]  s_axi_rdata,
    output wire [1:0]   s_axi_rresp,
    output wire         s_axi_rvalid,
    input  wire         s_axi_rready
);
    wire restart;
    reg [3:0] rst_sh = 4'hF;                 // reset of the test: 4 cycles after the AXI reset or a restart
    always @(posedge s_axi_aclk) rst_sh <= (!s_axi_aresetn || restart) ? 4'hF : {rst_sh[2:0], 1'b0};
    wire rst = rst_sh[3];

    wire done, pass, timeout;
    wire [31:0] crc, nchk, nbad, first_bad, cycles, exp_crc, exp_n;
    wire [127:0] name;
    `AF_BIST #(.COS_FILE(`AF_COS_FILE)) u_bist (
        .clk(s_axi_aclk), .rst(rst), .done(done), .pass(pass), .timeout(timeout), .crc(crc), .nchk(nchk), .nbad(nbad),
        .first_bad(first_bad), .cycles(cycles), .exp_crc(exp_crc), .exp_n(exp_n), .name(name));

    axil_status #(.FLOW(4'd0), .CLK_MHZ(`AF_CLK_MHZ)) u_regs (
        .clk(s_axi_aclk), .resetn(s_axi_aresetn),
        .s_axi_awaddr(s_axi_awaddr), .s_axi_awvalid(s_axi_awvalid), .s_axi_awready(s_axi_awready),
        .s_axi_wdata(s_axi_wdata), .s_axi_wstrb(s_axi_wstrb), .s_axi_wvalid(s_axi_wvalid), .s_axi_wready(s_axi_wready),
        .s_axi_bresp(s_axi_bresp), .s_axi_bvalid(s_axi_bvalid), .s_axi_bready(s_axi_bready),
        .s_axi_araddr(s_axi_araddr), .s_axi_arvalid(s_axi_arvalid), .s_axi_arready(s_axi_arready),
        .s_axi_rdata(s_axi_rdata), .s_axi_rresp(s_axi_rresp), .s_axi_rvalid(s_axi_rvalid), .s_axi_rready(s_axi_rready),
        .restart(restart), .done(done), .pass(pass), .timeout(timeout), .crc(crc), .exp_crc(exp_crc), .nchk(nchk),
        .exp_n(exp_n), .nbad(nbad), .first_bad(first_bad), .cycles(cycles), .name(name));
endmodule
