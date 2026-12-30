module tb;
  reg [2:0] word;
  wire flag;
  integer i;
  parity dut(word, flag);
  initial begin
    for (i=0; i<8; i=i+1) begin
      word=i;
      #1;
      $display("OBS %0d %b",i,flag);
    end
    $finish(0);
  end
endmodule
