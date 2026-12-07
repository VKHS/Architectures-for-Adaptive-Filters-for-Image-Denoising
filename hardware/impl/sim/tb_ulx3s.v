`timescale 1ns/1ps
// Testbench of the ULX3S board top (hardware/impl/ecp5/ulx3s_bist.v), as RTL or as the synthesized ECP5 netlist
// (compiled with -DGATE): a 25 MHz clock, the buttons released. It waits for led[0] (done), prints the LEDs and the
// BIST registers, and with +uart also waits for the status line the board sends on ftdi_rxd and prints it.
//   vvp a.out [+uart] [+maxms=<simulated milliseconds, default 60>]
// In the netlist the BIST registers are flattened nets: gate_nets.vh, which flow_cpu.py writes next to the netlist,
// names them as Yosys kept them (\u_bist.nbad, or \u_uart.nbad when the two names of that net were merged).
module tb_ulx3s;
    localparam integer BIT_NS = 217 * 40;   // 115200 baud from 25 MHz: 217 cycles of 40 ns per bit
    reg clk = 1'b0;
    always #20 clk = ~clk;
    reg [6:0] btn = 7'b0000001;             // PWR (active low) released, FIRE1..RIGHT released
    wire [7:0] led;
    wire tx, gpio0;
    ulx3s_bist dut (.clk_25mhz(clk), .btn(btn), .led(led), .ftdi_rxd(tx), .wifi_gpio0(gpio0));

`ifdef GATE
    `include "gate_nets.vh"
`else
    wire [31:0] crc = dut.u_bist.crc;
    wire [31:0] nchk = dut.u_bist.nchk;
    wire [31:0] nbad = dut.u_bist.nbad;
    wire [31:0] cycles = dut.u_bist.cycles;
`endif

    reg [8*120-1:0] line = 0;
    reg [7:0] c;
    integer i, got = 0, maxms;
    initial begin : uart_rx
        forever begin
            @(negedge tx);
            #(BIT_NS / 2);
            if (tx == 1'b0) begin
                for (i = 0; i < 8; i = i + 1) begin
                    #(BIT_NS);
                    c[i] = tx;
                end
                #(BIT_NS);                   // the stop bit
                if (c == 8'd10) begin
                    $display("UART %0s", line);
                    got = 1;
                end else if (c != 8'd13) begin
                    line = {line[8*119-1:0], c};
                end
            end
        end
    end

    initial begin
        if (!$value$plusargs("maxms=%d", maxms)) maxms = 60;
        while (led[0] !== 1'b1 && $time < maxms * 1000000.0) #1000;
        $display("LED %b (done %b pass %b fail %b case %0d) at %0d ns", led, led[0], led[1], led[2], led[7:4], $time);
        $display("STATUS crc=%08x words=%0d bad=%0d cycles=%0d", crc, nchk, nbad, cycles);
        if ($test$plusargs("uart")) begin
            while (!got && $time < maxms * 1000000.0) #10000;
            if (!got) $display("UART nothing received in %0d ms", maxms);
        end
        $finish;
    end
endmodule
