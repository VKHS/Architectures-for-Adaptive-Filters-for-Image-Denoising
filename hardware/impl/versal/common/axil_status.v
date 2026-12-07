`timescale 1ns/1ps
// AXI4-Lite register file of a BIST design on the Versal: the processor, or XSDB over JTAG, reads the result of
// the test and can start it again. One transaction at a time; 4 KB of address space, 16 registers used.
//
//   0x00 ID        0x42495354 ("BIST")         0x20 NBAD      checked words that differ
//   0x04 VERSION   0x0001000F, F = 0 RTL, 1 HLS 0x24 FIRST_BAD index of the first of them (0xFFFFFFFF: none)
//   0x08 CONTROL   write 1 to bit 0: restart    0x28 CYCLES    clock cycles of the test
//   0x0C STATUS    bit 0 done, 1 pass, 2 timeout 0x2C CLK_MHZ  the clock frequency the design was built for
//   0x10 CRC       CRC-32 of the checked words  0x30..0x3C NAME  the case name, 16 ASCII characters, the first
//   0x14 EXP_CRC   the expected CRC-32                           character in bits 31..24 of 0x30
//   0x18 NCHK      checked output words
//   0x1C EXP_N     expected number of them
module axil_status #(
    parameter [3:0] FLOW = 4'd0,
    parameter [31:0] CLK_MHZ = 32'd100
)(
    input  wire         clk,
    input  wire         resetn,
    // AXI4-Lite slave
    input  wire [11:0]  s_axi_awaddr,
    input  wire         s_axi_awvalid,
    output reg          s_axi_awready,
    input  wire [31:0]  s_axi_wdata,
    input  wire [3:0]   s_axi_wstrb,
    input  wire         s_axi_wvalid,
    output reg          s_axi_wready,
    output wire [1:0]   s_axi_bresp,
    output reg          s_axi_bvalid,
    input  wire         s_axi_bready,
    input  wire [11:0]  s_axi_araddr,
    input  wire         s_axi_arvalid,
    output reg          s_axi_arready,
    output reg  [31:0]  s_axi_rdata,
    output wire [1:0]   s_axi_rresp,
    output reg          s_axi_rvalid,
    input  wire         s_axi_rready,
    // the BIST
    output reg          restart,                // one-cycle pulse
    input  wire         done,
    input  wire         pass,
    input  wire         timeout,
    input  wire [31:0]  crc,
    input  wire [31:0]  exp_crc,
    input  wire [31:0]  nchk,
    input  wire [31:0]  exp_n,
    input  wire [31:0]  nbad,
    input  wire [31:0]  first_bad,
    input  wire [31:0]  cycles,
    input  wire [127:0] name
);
    assign s_axi_bresp = 2'b00;
    assign s_axi_rresp = 2'b00;

    // write channel: take address and data together, answer with one response
    reg [11:0] awaddr;
    reg aw_ok, w_ok;
    reg [31:0] wdata;
    always @(posedge clk) begin
        if (!resetn) begin
            s_axi_awready <= 1'b0; s_axi_wready <= 1'b0; s_axi_bvalid <= 1'b0;
            aw_ok <= 1'b0; w_ok <= 1'b0; awaddr <= 12'd0; wdata <= 32'd0; restart <= 1'b0;
        end else begin
            restart <= 1'b0;
            s_axi_awready <= 1'b0;
            s_axi_wready <= 1'b0;
            if (s_axi_awvalid && !aw_ok && !s_axi_awready && !s_axi_bvalid) begin
                s_axi_awready <= 1'b1;
                awaddr <= s_axi_awaddr;
                aw_ok <= 1'b1;
            end
            if (s_axi_wvalid && !w_ok && !s_axi_wready && !s_axi_bvalid) begin
                s_axi_wready <= 1'b1;
                wdata <= s_axi_wdata;
                w_ok <= 1'b1;
            end
            if (aw_ok && w_ok && !s_axi_bvalid) begin
                if (awaddr[11:2] == 10'h002 && wdata[0]) restart <= 1'b1;
                s_axi_bvalid <= 1'b1;
                aw_ok <= 1'b0;
                w_ok <= 1'b0;
            end
            if (s_axi_bvalid && s_axi_bready) s_axi_bvalid <= 1'b0;
        end
    end

    // read channel
    reg [31:0] rd;
    always @(*) begin
        case (s_axi_araddr[11:2])
            10'h000: rd = 32'h42495354;
            10'h001: rd = {12'h000, 4'h1, 12'h000, FLOW};
            10'h002: rd = 32'd0;
            10'h003: rd = {29'd0, timeout, pass, done};
            10'h004: rd = crc;
            10'h005: rd = exp_crc;
            10'h006: rd = nchk;
            10'h007: rd = exp_n;
            10'h008: rd = nbad;
            10'h009: rd = first_bad;
            10'h00A: rd = cycles;
            10'h00B: rd = CLK_MHZ;
            10'h00C: rd = name[127:96];
            10'h00D: rd = name[95:64];
            10'h00E: rd = name[63:32];
            10'h00F: rd = name[31:0];
            default: rd = 32'd0;
        endcase
    end
    always @(posedge clk) begin
        if (!resetn) begin
            s_axi_arready <= 1'b0; s_axi_rvalid <= 1'b0; s_axi_rdata <= 32'd0;
        end else begin
            s_axi_arready <= 1'b0;
            if (s_axi_arvalid && !s_axi_arready && !s_axi_rvalid) begin
                s_axi_arready <= 1'b1;
                s_axi_rdata <= rd;
                s_axi_rvalid <= 1'b1;
            end else if (s_axi_rvalid && s_axi_rready) begin
                s_axi_rvalid <= 1'b0;
            end
        end
    end
endmodule
