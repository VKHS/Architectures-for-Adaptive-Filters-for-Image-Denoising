`timescale 1ns/1ps
// The status of a BIST design as one ASCII line on a UART (8N1), sent when the test ends and again every
// 2^PERIOD_LOG2 clock cycles after that:
//
//   BIST <name, 16 characters> PASS crc=<8 hex> exp=<8 hex> n=<8 hex> bad=<8 hex> cyc=<8 hex>\r\n
//
// The status word is PASS, FAIL or TOUT (the watchdog ended the run). 91 characters at 115200 baud take 7.9 ms.
module uart_status #(
    parameter integer CLK_HZ = 25000000,
    parameter integer BAUD = 115200,
    parameter integer PERIOD_LOG2 = 24
)(
    input  wire         clk,
    input  wire         rst,
    input  wire         done,
    input  wire         pass,
    input  wire         timeout,
    input  wire [127:0] name,
    input  wire [31:0]  crc,
    input  wire [31:0]  exp_crc,
    input  wire [31:0]  nchk,
    input  wire [31:0]  nbad,
    input  wire [31:0]  cycles,
    output reg          tx
);
    localparam integer DIV = (CLK_HZ + BAUD / 2) / BAUD;    // clock cycles per bit
    localparam integer LEN = 91;                             // characters per line

    function [7:0] hexc;                                     // '0'..'9', 'A'..'F'
        input [3:0] v;
        hexc = (v < 4'd10) ? (8'd48 + {4'd0, v}) : (8'd55 + {4'd0, v});
    endfunction

    function [7:0] namec;                                    // a printable character of the name
        input [7:0] c;
        namec = (c < 8'd32 || c > 8'd126) ? 8'd32 : c;
    endfunction

    reg [6:0] ci;                                            // character of the line
    reg [7:0] ch;
    wire [31:0] status_word = timeout ? "TOUT" : (pass ? "PASS" : "FAIL");
    always @(*) begin
        ch = 8'd32;
        if (ci < 7'd5)        ch = (ci == 7'd0) ? "B" : (ci == 7'd1) ? "I" : (ci == 7'd2) ? "S" : (ci == 7'd3) ? "T" : " ";
        else if (ci < 7'd21)  ch = namec(name[127 - 8 * (ci - 7'd5) -: 8]);
        else if (ci == 7'd21) ch = " ";
        else if (ci < 7'd26)  ch = status_word[31 - 8 * (ci - 7'd22) -: 8];
        else if (ci < 7'd31)  ch = (ci == 7'd26) ? " " : (ci == 7'd27) ? "c" : (ci == 7'd28) ? "r" : (ci == 7'd29) ? "c" : "=";
        else if (ci < 7'd39)  ch = hexc(crc[31 - 4 * (ci - 7'd31) -: 4]);
        else if (ci < 7'd44)  ch = (ci == 7'd39) ? " " : (ci == 7'd40) ? "e" : (ci == 7'd41) ? "x" : (ci == 7'd42) ? "p" : "=";
        else if (ci < 7'd52)  ch = hexc(exp_crc[31 - 4 * (ci - 7'd44) -: 4]);
        else if (ci < 7'd55)  ch = (ci == 7'd52) ? " " : (ci == 7'd53) ? "n" : "=";
        else if (ci < 7'd63)  ch = hexc(nchk[31 - 4 * (ci - 7'd55) -: 4]);
        else if (ci < 7'd68)  ch = (ci == 7'd63) ? " " : (ci == 7'd64) ? "b" : (ci == 7'd65) ? "a" : (ci == 7'd66) ? "d" : "=";
        else if (ci < 7'd76)  ch = hexc(nbad[31 - 4 * (ci - 7'd68) -: 4]);
        else if (ci < 7'd81)  ch = (ci == 7'd76) ? " " : (ci == 7'd77) ? "c" : (ci == 7'd78) ? "y" : (ci == 7'd79) ? "c" : "=";
        else if (ci < 7'd89)  ch = hexc(cycles[31 - 4 * (ci - 7'd81) -: 4]);
        else if (ci == 7'd89) ch = 8'd13;
        else                  ch = 8'd10;
    end

    // line scheduler: one line when done rises, then one every 2^PERIOD_LOG2 cycles
    reg done_q, pending, busy;
    reg [PERIOD_LOG2-1:0] period;
    // bit engine
    reg [15:0] bitcnt;                                       // clock cycles left in the current bit
    reg [3:0] nbit;                                          // bits left in the frame (start, 8 data, stop)
    reg [9:0] shift;
    always @(posedge clk) begin
        if (rst) begin
            tx <= 1'b1; done_q <= 1'b0; pending <= 1'b0; busy <= 1'b0; period <= 0; ci <= 7'd0;
            bitcnt <= 16'd0; nbit <= 4'd0; shift <= 10'h3FF;
        end else begin
            done_q <= done;
            period <= done ? period + 1'b1 : {PERIOD_LOG2{1'b0}};
            if ((done & ~done_q) || (done && (&period))) pending <= 1'b1;
            if (!busy) begin
                if (pending) begin
                    pending <= 1'b0;
                    busy <= 1'b1;
                    ci <= 7'd0;
                    nbit <= 4'd0;                            // load the first character next cycle
                end
            end else if (nbit == 4'd0) begin                 // load a character: start bit, 8 data bits, stop bit
                shift <= {1'b1, ch, 1'b0};
                nbit <= 4'd10;
                bitcnt <= DIV - 1;
                tx <= 1'b0;
            end else if (bitcnt != 16'd0) begin
                bitcnt <= bitcnt - 1'b1;
            end else begin
                bitcnt <= DIV - 1;
                if (nbit == 4'd1) begin                      // the stop bit is over
                    nbit <= 4'd0;
                    tx <= 1'b1;
                    if (ci == LEN - 1) busy <= 1'b0;
                    else ci <= ci + 1'b1;
                end else begin
                    nbit <= nbit - 1'b1;
                    shift <= {1'b1, shift[9:1]};
                    tx <= shift[1];
                end
            end
        end
    end
endmodule
