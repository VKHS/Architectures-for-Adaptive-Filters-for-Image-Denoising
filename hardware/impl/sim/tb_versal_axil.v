`timescale 1ns/1ps
// Testbench of the Versal wrappers (hardware/impl/versal/rtl/versal_bist_rtl.v,
// hardware/impl/versal/hls/versal_bist_hls.v) as the processor or XSDB sees them: a 100 MHz clock, the AXI reset,
// and an AXI4-Lite master that polls STATUS until done, reads every register, writes CONTROL to run the test again
// and polls once more (hardware/impl/versal/check_wrappers.py).
//   iverilog -DWRAPPER=versal_bist_rtl -I <folder of af_build.vh> ...   vvp a.out
`ifndef WRAPPER
`define WRAPPER versal_bist_rtl
`endif
module tb_versal_axil;
    reg clk = 1'b0;
    always #5 clk = ~clk;
    reg resetn = 1'b0;
    reg [11:0] awaddr = 0, araddr = 0;
    reg awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
    reg [31:0] wdata = 0;
    wire awready, wready, bvalid, arready, rvalid;
    wire [1:0] bresp, rresp;
    wire [31:0] rdata;
    `WRAPPER dut (
        .s_axi_aclk(clk), .s_axi_aresetn(resetn),
        .s_axi_awaddr(awaddr), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
        .s_axi_wdata(wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
        .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
        .s_axi_araddr(araddr), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
        .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready));

    task axi_read(input [11:0] a, output [31:0] d);
        reg got;
        begin
            @(negedge clk);
            araddr = a; arvalid = 1'b1; rready = 1'b1; got = 1'b0;
            while (!got) begin
                @(posedge clk); #1;
                if (arready) arvalid = 1'b0;
                if (rvalid) begin
                    d = rdata;
                    got = 1'b1;
                end
            end
            @(posedge clk); #1 rready = 1'b0;           // the R handshake completes on this edge
        end
    endtask

    task axi_write(input [11:0] a, input [31:0] dd);
        reg gotb;
        begin
            @(negedge clk);
            awaddr = a; awvalid = 1'b1; wdata = dd; wvalid = 1'b1; bready = 1'b1; gotb = 1'b0;
            while (!gotb) begin
                @(posedge clk); #1;
                if (awready) awvalid = 1'b0;
                if (wready) wvalid = 1'b0;
                if (bvalid) gotb = 1'b1;
            end
            @(posedge clk); #1 bready = 1'b0;           // the B handshake completes on this edge
        end
    endtask

    reg [31:0] r [0:15];
    reg [31:0] st;
    integer i, polls, run;
    initial begin
        repeat (10) @(posedge clk);
        resetn = 1'b1;
        for (run = 0; run < 2; run = run + 1) begin
            st = 0;
            polls = 0;
            while (!st[0] && polls < 1000000) begin
                axi_read(12'h00C, st);
                polls = polls + 1;
            end
            for (i = 0; i < 16; i = i + 1) axi_read(i * 4, r[i]);
            $display("AXI run %0d: ID=%08x VERSION=%08x STATUS=%08x (done %0d pass %0d timeout %0d) CRC=%08x EXP_CRC=%08x NCHK=%0d EXP_N=%0d NBAD=%0d FIRST_BAD=%08x CYCLES=%0d CLK_MHZ=%0d NAME=%s",
                     run, r[0], r[1], r[3], r[3][0], r[3][1], r[3][2], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11],
                     {r[12], r[13], r[14], r[15]});
            if (run == 0) axi_write(12'h008, 32'd1);       // CONTROL: run the test again
            repeat (20) @(posedge clk);
        end
        $finish;
    end
endmodule
