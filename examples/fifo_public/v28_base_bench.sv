`timescale 1ns/1ps
module aic_fifo_tb;
    reg clk=0, rst=0, push=0, pop=0;
    reg [7:0] din=0;
    wire [7:0] dout;
    wire full, empty;
    roadmap_fifo dut(.*);
    integer cycle=0;
    task step(input bit clear, wr, rd, input [7:0] data);
        rst=clear; push=wr; pop=rd; din=data;
        #4; clk=1; #6; clk=0; cycle++;
    endtask
    task head(input [7:0] expected);
        if (empty !== 0 || dout !== expected)
            $fatal(1, "PILOT_FAIL cycle=%0d signal=dout expected=%0d actual=%0d empty=%b",
                   cycle, expected, dout, empty);
    endtask
    initial begin
        $dumpfile("public.vcd");
        $dumpvars(0, aic_fifo_tb);
        step(1,0,0,0);
        step(0,1,0,21);
        step(0,1,0,34);
        step(0,1,0,55);
        if (full !== 1) $fatal(1, "PILOT_FAIL cycle=%0d signal=full expected=1 actual=%b", cycle, full);
        step(0,1,1,89);
        head(34);
        step(0,0,1,0);
        head(55);
        step(0,0,1,0);
        head(89);
        $display("PILOT_PASS");
        $finish(0);
    end
endmodule
