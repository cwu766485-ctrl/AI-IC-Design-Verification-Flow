`timescale 1ns/1ps
module aic_fifo_eval_tb;
  reg clk = 0, rst, push, pop;
  reg [7:0] din;
  wire [7:0] dout;
  wire full, empty;
  public_fifo dut (.clk(clk), .rst(rst), .push(push), .pop(pop),
                   .din(din), .dout(dout), .full(full), .empty(empty));

  task transact(input reg wr, rd, input reg [7:0] word,
                input reg want_full, want_empty, input reg [7:0] head);
    begin
      push = wr;
      pop = rd;
      din = word;
      #3;
      if ({full, empty} !== {want_full, want_empty})
        $fatal(1, "unexpected flags");
      if ((rd || !want_empty) && dout !== head)
        $fatal(1, "unexpected FIFO head");
      #4 clk = 1;
      #2 clk = 0;
    end
  endtask

  initial begin
    rst = 1;
    push = 0;
    pop = 0;
    din = 0;
    #7 clk = 1;
    #2 clk = 0;
    rst = 0;
    transact(1, 1, 8'hC1, 0, 1, 8'hC1);
    transact(1, 0, 8'hF4, 0, 1, 0);
    transact(1, 0, 8'h60, 0, 0, 8'hF4);
    transact(1, 0, 8'hAC, 0, 0, 8'hF4);
    transact(1, 1, 8'h55, 1, 0, 8'hF4);
    transact(0, 1, 0, 1, 0, 8'h60);
    transact(0, 1, 0, 0, 0, 8'hAC);
    transact(0, 1, 0, 0, 0, 8'h55);
    transact(0, 0, 0, 0, 1, 0);
    $display("AIC_FIFO_EVAL_PASS");
    $finish;
  end
endmodule
