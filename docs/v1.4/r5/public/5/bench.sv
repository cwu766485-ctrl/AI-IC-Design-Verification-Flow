`timescale 1ns/1ps
module tb;
reg clk=0, rst=1, cyc=0, stb=0, we=0, rx=1, cts_n=1;
reg [1:0] addr=0;
reg [31:0] data=0;
wire ack,stall,tx,rts_n,ri,ti,rhi,thi;
wire [31:0] rd;
wire [23:0] sample={ti,thi,ri,rhi,rd[31:16],rd[3:0]};
integer i=0;
always #5 clk=~clk;
wbuart #(.LGFLEN(4'd4)) dut(clk,rst,cyc,stb,we,addr,data,ack,stall,rd,rx,tx,cts_n,rts_n,ri,ti,rhi,thi);
task warm_reset;
begin
  rst=1; repeat(5) @(negedge clk); rst=0; repeat(700) @(negedge clk);
end
endtask
task wr_byte(input [7:0] d);
begin
  cyc=1; stb=1; we=1; addr=3; data={24'd0,d};
  @(negedge clk); stb=0; we=0; @(negedge clk);
  if(ack!==1 || stall!==0) $fatal(1,"write ack");
  cyc=0; repeat(2) @(negedge clk);
end
endtask
task check_status;
begin
  cyc=1; stb=1; we=0; addr=1; @(negedge clk); stb=0; @(negedge clk);
  if(ack!==1 || stall!==0) $fatal(1,"read ack");
  $display("OBS %0d %b",i,sample);
  i=i+1; cyc=0; repeat(2) @(negedge clk);
end
endtask
task send_rx(input [7:0] d);
integer k;
begin
  rx=0; repeat(25) @(negedge clk);
  for(k=0;k<8;k=k+1) begin rx=d[k]; repeat(25) @(negedge clk); end
  rx=1; repeat(60) @(negedge clk);
end
endtask
initial begin
    warm_reset;
    check_status;
    wr_byte(8'hca); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'hb2); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'hf4); repeat(10) @(negedge clk);
    check_status;
    wr_byte(8'hbf); repeat(11) @(negedge clk);
    check_status;
    wr_byte(8'h9d); repeat(8) @(negedge clk);
    check_status;
    wr_byte(8'h2c); repeat(11) @(negedge clk);
    check_status;
    wr_byte(8'he9); repeat(7) @(negedge clk);
    check_status;
    wr_byte(8'h69); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'h73); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'h28); repeat(6) @(negedge clk);
    check_status;
    wr_byte(8'h0b); repeat(6) @(negedge clk);
    check_status;
    wr_byte(8'h14); repeat(7) @(negedge clk);
    check_status;
    wr_byte(8'he6); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'hb5); repeat(9) @(negedge clk);
    check_status;
    wr_byte(8'h0f); repeat(2) @(negedge clk);
    check_status;
    cts_n=0; repeat(5100) @(negedge clk); cts_n=1; repeat(16) @(negedge clk);
    check_status;
    send_rx(8'hac);
    check_status;
    send_rx(8'hbe);
    check_status;
    send_rx(8'h3d);
    check_status;
    send_rx(8'h6c);
    check_status;
    warm_reset;
    check_status;
    wr_byte(8'h4a); repeat(1) @(negedge clk);
    check_status;
    wr_byte(8'hfa); repeat(5) @(negedge clk);
    check_status;
    wr_byte(8'h48); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'hc0); repeat(1) @(negedge clk);
    check_status;
    wr_byte(8'h78); repeat(9) @(negedge clk);
    check_status;
    wr_byte(8'h63); repeat(10) @(negedge clk);
    check_status;
    wr_byte(8'h55); repeat(1) @(negedge clk);
    check_status;
    wr_byte(8'hb3); repeat(7) @(negedge clk);
    check_status;
    wr_byte(8'h41); repeat(5) @(negedge clk);
    check_status;
    wr_byte(8'h4d); repeat(7) @(negedge clk);
    check_status;
    wr_byte(8'h95); repeat(9) @(negedge clk);
    check_status;
    wr_byte(8'he2); repeat(1) @(negedge clk);
    check_status;
    wr_byte(8'h53); repeat(11) @(negedge clk);
    check_status;
    wr_byte(8'hf5); repeat(6) @(negedge clk);
    check_status;
    wr_byte(8'h2a); repeat(5) @(negedge clk);
    check_status;
    cts_n=0; repeat(5100) @(negedge clk); cts_n=1; repeat(16) @(negedge clk);
    check_status;
    send_rx(8'h15);
    check_status;
    send_rx(8'h29);
    check_status;
    send_rx(8'ha3);
    check_status;
    send_rx(8'h07);
    check_status;
    warm_reset;
    check_status;
    wr_byte(8'h87); repeat(8) @(negedge clk);
    check_status;
    wr_byte(8'h0d); repeat(8) @(negedge clk);
    check_status;
    wr_byte(8'he6); repeat(11) @(negedge clk);
    check_status;
    wr_byte(8'haa); repeat(6) @(negedge clk);
    check_status;
    wr_byte(8'hc3); repeat(1) @(negedge clk);
    check_status;
    wr_byte(8'ha1); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'h8a); repeat(6) @(negedge clk);
    check_status;
    wr_byte(8'h67); repeat(4) @(negedge clk);
    check_status;
    wr_byte(8'h95); repeat(3) @(negedge clk);
    check_status;
    wr_byte(8'h69); repeat(11) @(negedge clk);
    check_status;
    wr_byte(8'h9b); repeat(10) @(negedge clk);
    check_status;
    wr_byte(8'h1c); repeat(10) @(negedge clk);
    check_status;
    wr_byte(8'hf0); repeat(8) @(negedge clk);
    check_status;
    wr_byte(8'hea); repeat(3) @(negedge clk);
    check_status;
    wr_byte(8'h49); repeat(11) @(negedge clk);
    check_status;
    cts_n=0; repeat(5100) @(negedge clk); cts_n=1; repeat(16) @(negedge clk);
    check_status;
    send_rx(8'h87);
    check_status;
    send_rx(8'hfc);
    check_status;
    send_rx(8'he5);
    check_status;
    send_rx(8'h2c);
    check_status;
    $finish(0);
end
endmodule
