`timescale 1ns/10ps
module tb;
reg clk=0,rst=1,arst_n=0,we=0,stb=0,cyc=0;
reg [2:0] addr=0;
reg [7:0] data=0;
wire [7:0] rd;
wire ack, irq, scl_drive, scl_oe_n, sda_drive, sda_oe_n;
reg ext_clk=1,ext_data=1;
wire scl=ext_clk && (scl_oe_n || scl_drive);
wire sda=ext_data && (sda_oe_n || sda_drive);
wire [4:0] sample={irq,rd[6:5],rd[1:0]};
integer i=0;
always #5 clk=~clk;
i2c_master_top dut(clk,rst,arst_n,addr,data,rd,we,stb,cyc,ack,irq,
                   scl,scl_drive,scl_oe_n,sda,sda_drive,sda_oe_n);
task wb_write(input [2:0] a,input [7:0] d);
begin
  addr=a; data=d; cyc=1; we=1; stb=1; @(negedge clk);
  if (ack!==1) $fatal(1,"write handshake");
  cyc=0; stb=0; we=0; repeat(7) @(negedge clk);
end
endtask
task check_status;
begin
  addr=4; cyc=1; stb=1; we=0; @(negedge clk);
  if (ack!==1) $fatal(1,"read handshake");
  $display("OBS %0d %b",i,sample);
  i=i+1; cyc=0; stb=0; repeat(5) @(negedge clk);
end
endtask
task init_core(input [7:0] divider,input ien);
begin
  rst=1; arst_n=0; ext_clk=1; ext_data=1;
  repeat(5) @(negedge clk); arst_n=1; rst=0;
  repeat(4) @(negedge clk);
  wb_write(0,divider); wb_write(1,0); wb_write(2,{1'b1,ien,6'd0});
end
endtask
task external_byte(input [7:0] byteval,input integer n);
integer k;
begin
  ext_data=0; repeat(n) @(negedge clk);
  for(k=7;k>=-1;k=k-1) begin
    ext_clk=0; repeat(2) @(negedge clk);
    ext_data=k<0 ? 0 : byteval[k]; repeat(n) @(negedge clk);
    ext_clk=1; repeat(n) @(negedge clk);
  end
  ext_clk=0; repeat(n) @(negedge clk);
end
endtask
task repeated_byte(input [7:0] byteval,input integer n);
begin
  ext_data=1; repeat(n) @(negedge clk);
  ext_clk=1; repeat(n) @(negedge clk);
  external_byte(byteval,n);
end
endtask
task external_stop;
begin
  ext_clk=1; repeat(8) @(negedge clk);
  ext_data=1; repeat(14) @(negedge clk);
end
endtask
task contend_one(input [7:0] payload);
begin
  wb_write(3,payload); wb_write(4,8'h90);
  @(negedge scl); @(negedge clk); ext_data=0;
  @(posedge scl); repeat(20) @(negedge clk);
end
endtask
task interrupt_read;
begin
  wb_write(4,8'ha0);
  @(negedge scl); @(negedge clk); ext_data=0;
  @(posedge scl); repeat(2) @(negedge clk); ext_data=1;
  repeat(18) @(negedge clk);
end
endtask
initial begin
    init_core(8'd7,1'b1);
    check_status;
    external_byte(8'hca,8);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    contend_one(8'hd9);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    interrupt_read;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b0);
    check_status;
    external_byte(8'h7f,12);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b0);
    contend_one(8'hdf);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    check_status;
    external_byte(8'h9d,12);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    contend_one(8'h96);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b0);
    check_status;
    external_byte(8'he9,11);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b0);
    contend_one(8'hb4);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    check_status;
    external_byte(8'h60,15);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    init_core(8'd7,1'b1);
    contend_one(8'hb9);
    check_status;
    external_stop;
    check_status;
    wb_write(4,1);
    check_status;
    $finish(0);
end
initial begin #2000000; $fatal(1,"timeout"); end
endmodule
