`timescale 1ns/1ps
module stream_stall #(parameter START = 8, WIDTH = 32) (output reg done = 0);
    reg clk = 0, rst_n = 0, ready = 1;
    wire valid, last;
    wire [WIDTH-1:0] data;
    wire [WIDTH/8-1:0] strb;
    reg [WIDTH-1:0] held_data;
    reg [WIDTH/8-1:0] held_strb;
    reg held_last;
    always #5 clk = ~clk;
    xlnxstream_2018_3 #(.C_M_START_COUNT(START), .C_M_AXIS_TDATA_WIDTH(WIDTH)) dut (
        .M_AXIS_ACLK(clk), .M_AXIS_ARESETN(rst_n), .M_AXIS_TREADY(ready),
        .M_AXIS_TVALID(valid), .M_AXIS_TDATA(data), .M_AXIS_TSTRB(strb), .M_AXIS_TLAST(last)
    );
    initial begin
        repeat (3) @(negedge clk);
        rst_n = 1;
        do @(negedge clk); while (!valid || data != 7);
        ready = 0;
        held_data = data;
        held_last = last;
        held_strb = strb;
        repeat (4) begin
            @(negedge clk);
            if ({valid, data, last, strb} !== {1'b1, held_data, held_last, held_strb})
                $fatal(1, "stall mismatch: start=%0d width=%0d", START, WIDTH);
        end
        ready = 1;
        repeat (4) @(negedge clk);
        done = 1;
    end
endmodule

module wb2axip_stream_holdout;
    wire done_small, done_large;
    stream_stall #(.START(8), .WIDTH(16)) small_case(done_small);
    stream_stall #(.START(19), .WIDTH(32)) large_case(done_large);
    initial begin
        wait (done_small && done_large);
        $display("AXIS_HOLDOUT_PASS");
        $finish(0);
    end
    initial begin
        #10000;
        $fatal(1, "holdout timeout");
    end
endmodule
