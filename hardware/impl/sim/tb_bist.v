`timescale 1ns/1ps
// Testbench of one BIST design: releases reset, waits for done and prints the result (hardware/impl/bist/
// bist_<case>.v with the sources of hardware/rtl; step 1 of hardware/impl/flow_cpu.py). The board top has its own
// testbench (hardware/impl/sim/tb_ulx3s.v), which also runs the synthesized netlists.
//   iverilog -DBIST=bist_A_notch ... hardware/impl/sim/tb_bist.v ; vvp a.out [+vcd=<file>] [+maxcyc=<n>]
`ifndef BIST
`define BIST bist_A_notch
`endif
module tb_bist;
    reg clk = 1'b0;
    always #5 clk = ~clk;                    // 100 MHz in simulated time
    reg rst = 1'b1;
    wire done, pass, timeout;
    wire [31:0] crc, nchk, nbad, first_bad, cycles, exp_crc, exp_n;
    wire [127:0] name;

    `BIST dut (.clk(clk), .rst(rst), .done(done), .pass(pass), .timeout(timeout), .crc(crc), .nchk(nchk),
               .nbad(nbad), .first_bad(first_bad), .cycles(cycles), .exp_crc(exp_crc), .exp_n(exp_n), .name(name));

    reg [8*256-1:0] vcd;
    integer maxcyc, n;
    initial begin
        if (!$value$plusargs("maxcyc=%d", maxcyc)) maxcyc = 20000000;
        if ($value$plusargs("vcd=%s", vcd)) begin
            $dumpfile(vcd);
            $dumpvars(1, dut);
        end
        repeat (5) @(posedge clk);
        @(negedge clk) rst = 1'b0;
        n = 0;
        while (done !== 1'b1 && n < maxcyc) begin
            @(posedge clk);
            n = n + 1;
        end
        repeat (8) @(posedge clk);          // a word after the last one would clear pass
        if (first_bad == 32'hFFFFFFFF)
            $display("BIST %0s %0s crc=%08x exp=%08x words=%0d/%0d bad=%0d first_bad=none cycles=%0d timeout=%0d",
                     name, (pass === 1'b1) ? "PASS" : "FAIL", crc, exp_crc, nchk, exp_n, nbad, cycles, timeout);
        else
            $display("BIST %0s %0s crc=%08x exp=%08x words=%0d/%0d bad=%0d first_bad=%0d cycles=%0d timeout=%0d",
                     name, (pass === 1'b1) ? "PASS" : "FAIL", crc, exp_crc, nchk, exp_n, nbad, first_bad, cycles,
                     timeout);
        $finish;
    end
endmodule
