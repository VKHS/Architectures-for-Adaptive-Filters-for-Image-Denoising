`timescale 1ns/1ps
// The HLS BIST design of one core on the Versal: the RTL that Vitis HLS generates from
// hardware/impl/hls/bist_hls.cpp (top bist_hls_top, block handshake ap_ctrl_hs, five ap_vld outputs), a controller
// that starts it after reset and latches its result, and the AXI4-Lite register file of the RTL flow
// (hardware/impl/versal/common/axil_status.v, FLOW = 1). It is the module-reference block of the block design that
// hardware/impl/versal/hls/build.tcl creates: clock pl0_ref_clk, reset pl0_resetn, registers at 0x8000_0000 on
// M_AXI_LPD. A write of 1 to CONTROL runs the test again.
//
// af_build.vh (written by build.tcl into the run folder) names the case: `AF_NAME, `AF_EXP_CRC, `AF_EXP_N,
// `AF_CLK_MHZ.
`include "af_build.vh"
module versal_bist_hls (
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
    wire clk = s_axi_aclk;
    wire restart;
    reg [3:0] rst_sh = 4'hF;
    always @(posedge clk) rst_sh <= (!s_axi_aresetn || restart) ? 4'hF : {rst_sh[2:0], 1'b0};
    wire rst = rst_sh[3];

    // the HLS top
    reg  ap_start;
    wire ap_done, ap_idle, ap_ready;
    wire [31:0] crc_o, nchk_o, nbad_o, first_bad_o;
    wire pass_o, crc_v, nchk_v, nbad_v, first_bad_v, pass_v;
    bist_hls_top u_hls (
        .ap_clk(clk), .ap_rst(rst), .ap_start(ap_start), .ap_done(ap_done), .ap_idle(ap_idle), .ap_ready(ap_ready),
        .crc(crc_o), .crc_ap_vld(crc_v), .nchk(nchk_o), .nchk_ap_vld(nchk_v), .nbad(nbad_o), .nbad_ap_vld(nbad_v),
        .first_bad(first_bad_o), .first_bad_ap_vld(first_bad_v), .pass(pass_o), .pass_ap_vld(pass_v));

    // controller: ap_start until ap_ready (one run), the outputs latched on their ap_vld, cycles until ap_done
    reg done, pass, timeout;
    reg [31:0] crc, nchk, nbad, first_bad, cycles;
    always @(posedge clk) begin
        if (rst) begin
            ap_start <= 1'b1; done <= 1'b0; pass <= 1'b0; timeout <= 1'b0; cycles <= 32'd0;
            crc <= 32'd0; nchk <= 32'd0; nbad <= 32'd0; first_bad <= 32'hFFFFFFFF;
        end else begin
            if (ap_ready) ap_start <= 1'b0;
            if (!done) cycles <= cycles + 1'b1;
            if (crc_v) crc <= crc_o;
            if (nchk_v) nchk <= nchk_o;
            if (nbad_v) nbad <= nbad_o;
            if (first_bad_v) first_bad <= first_bad_o;
            if (pass_v) pass <= pass_o;
            if (ap_done) done <= 1'b1;
            if (!done && cycles[31]) begin
                done <= 1'b1;
                timeout <= 1'b1;
            end
        end
    end

    localparam [127:0] NAME = `AF_NAME;
    axil_status #(.FLOW(4'd1), .CLK_MHZ(`AF_CLK_MHZ)) u_regs (
        .clk(clk), .resetn(s_axi_aresetn),
        .s_axi_awaddr(s_axi_awaddr), .s_axi_awvalid(s_axi_awvalid), .s_axi_awready(s_axi_awready),
        .s_axi_wdata(s_axi_wdata), .s_axi_wstrb(s_axi_wstrb), .s_axi_wvalid(s_axi_wvalid), .s_axi_wready(s_axi_wready),
        .s_axi_bresp(s_axi_bresp), .s_axi_bvalid(s_axi_bvalid), .s_axi_bready(s_axi_bready),
        .s_axi_araddr(s_axi_araddr), .s_axi_arvalid(s_axi_arvalid), .s_axi_arready(s_axi_arready),
        .s_axi_rdata(s_axi_rdata), .s_axi_rresp(s_axi_rresp), .s_axi_rvalid(s_axi_rvalid), .s_axi_rready(s_axi_rready),
        .restart(restart), .done(done), .pass(pass & ~timeout), .timeout(timeout), .crc(crc), .exp_crc(`AF_EXP_CRC),
        .nchk(nchk), .exp_n(`AF_EXP_N), .nbad(nbad), .first_bad(first_bad), .cycles(cycles), .name(NAME));
endmodule
