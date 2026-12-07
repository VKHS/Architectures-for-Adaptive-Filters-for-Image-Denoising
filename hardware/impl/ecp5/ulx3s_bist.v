`timescale 1ns/1ps
// Board top of a BIST design on the ULX3S (Lattice ECP5 LFE5U-85F, 25 MHz oscillator): the test runs at power-up
// and again on every press of FIRE1 (btn[1]).
//
//   led[0]  done             led[1]  pass             led[2]  fail (done, no pass)
//   led[3]  heartbeat        led[7:4] the case number (hardware/impl/bist/cases.json, from 1)
//   UART (ftdi_rxd, 115200 8N1): one status line when the test ends and every 0.67 s after that, e.g.
//   BIST A_notch          PASS crc=3F720093 exp=3F720093 n=00000068 bad=00000000 cyc=00000468
//
// The BIST module comes from the macro BIST (yosys read_verilog -DBIST=bist_A_notch -DCASE_ID=1).
`ifndef BIST
`define BIST bist_A_notch
`endif
`ifndef CASE_ID
`define CASE_ID 0
`endif
module ulx3s_bist (
    input  wire       clk_25mhz,
    input  wire [6:0] btn,                  // btn[0] active low (PWR), btn[1..6] active high
    output wire [7:0] led,
    output wire       ftdi_rxd,             // UART, FPGA to the FTDI chip
    output wire       wifi_gpio0            // held high: the ESP32 must not reset the FPGA
);
    assign wifi_gpio0 = 1'b1;

    // power-on reset of 2^8 cycles (10 us); FIRE1 restarts the test
    reg [8:0] por = 9'd0;
    reg [1:0] fire = 2'b00;
    always @(posedge clk_25mhz) begin
        fire <= {fire[0], btn[1]};
        if (fire[1]) por <= 9'd0;
        else if (!por[8]) por <= por + 1'b1;
    end
    wire rst = !por[8];

    wire done, pass, timeout;
    wire [31:0] crc, nchk, nbad, first_bad, cycles, exp_crc, exp_n;
    wire [127:0] name;
    `BIST u_bist (.clk(clk_25mhz), .rst(rst), .done(done), .pass(pass), .timeout(timeout), .crc(crc), .nchk(nchk),
                  .nbad(nbad), .first_bad(first_bad), .cycles(cycles), .exp_crc(exp_crc), .exp_n(exp_n),
                  .name(name));

    uart_status #(.CLK_HZ(25000000), .BAUD(115200), .PERIOD_LOG2(24)) u_uart (
        .clk(clk_25mhz), .rst(rst), .done(done), .pass(pass), .timeout(timeout), .name(name), .crc(crc),
        .exp_crc(exp_crc), .nchk(nchk), .nbad(nbad), .cycles(cycles), .tx(ftdi_rxd));

    reg [23:0] beat = 24'd0;
    always @(posedge clk_25mhz) beat <= beat + 1'b1;
    localparam [3:0] CASE = `CASE_ID;
    assign led = {CASE, beat[23], done & ~pass, pass, done};
endmodule
