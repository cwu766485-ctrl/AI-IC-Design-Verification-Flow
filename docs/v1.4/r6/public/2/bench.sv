`timescale 1ns/1ps
module tb;
reg clk=0,reset=1,wr=0,mi=0;
reg [3:0] en=0;
reg [31:0] payload=0;
wire [31:0] reply;
wire csn,sck,mo;
integer i=0,edges=0;
reg [23:0] bits=0;
reg prev=1;
darkspi #(.DIV_COEF(3)) dut(.CLK(clk),.RES(reset),.WR(wr),.RD(~wr),.BE(en),
    .DATAI(payload),.DATAO(reply),.CSN(csn),.SCK(sck),.MOSI(mo),.MISO(mi));
always #5 clk=~clk;
always @(posedge clk) begin
    if (csn===0 && sck===1 && prev===0) begin
        bits={bits[22:0],mo}; edges=edges+1;
    end
    prev=sck;
end
task command(input [3:0] mask,input [31:0] data,input incoming,
             input integer frame,input integer idle);
reg [21:0] result;
begin
    repeat(idle) @(negedge clk);
    edges=0; bits=0; result=0;
    wr=1; en=mask; payload=data; mi=incoming;
    @(negedge clk); result[21]=reply[24]; wr=0;
    @(negedge clk); result[20]=reply[24];
    repeat(5) @(negedge clk);
    result[19]=reply[24];
    if (frame!=0) begin
        if (csn!==0) $fatal(1,"missing frame");
        while (edges<frame) @(negedge clk);
        result[18]=reply[24];
        while (reply[25]!==1) @(negedge clk);
        repeat(2) @(negedge clk);
        if (edges!=frame || bits!==(frame==16 ? {8'h00,data[15:0]} : data[23:0]))
            $fatal(1,"wire data or length");
        result[17]=reply[25]; result[15:0]=reply[15:0];
    end else begin
        if (edges!=0 || csn===0) $fatal(1,"unexpected frame");
    end
    result[16]=reply[24];
    $display("OBS %0d %b",i,result);
    i=i+1;
end
endtask
initial begin
    repeat(4) @(negedge clk); reset=0;
    command(4'h3,32'hee8faa9c,0,16,2);
    command(4'hf,32'h0005a186,1,24,0);
    command(4'h3,32'h2a407d98,1,16,3);
    command(4'hf,32'h80800002,1,0,2);
    command(4'h4,32'h537a4169,0,0,2);
    command(4'h8,32'hda7266a3,1,0,2);
    command(4'h4,32'hd900382d,0,0,1);
    command(4'h3,32'ha37e6a86,1,16,2);
    command(4'h3,32'h180e8ad7,1,16,3);
    command(4'hf,32'h0002cbb6,1,24,3);
    command(4'hf,32'h00a1bb4d,1,24,2);
    command(4'h3,32'h6f08259f,1,16,0);
    command(4'h4,32'h90d92cc3,1,0,2);
    command(4'hf,32'h00cb68ef,0,24,0);
    command(4'hf,32'h00683f71,0,24,0);
    command(4'hf,32'h00dc6b25,1,24,0);
    command(4'hf,32'h80800002,1,0,2);
    command(4'h3,32'h80b1c7dc,0,16,0);
    command(4'h3,32'he061edf9,0,16,3);
    command(4'h3,32'h71d30c57,0,16,1);
    command(4'h3,32'hda9f78d2,1,16,0);
    command(4'hf,32'h80800001,1,0,0);
    command(4'h3,32'h45986e56,1,16,0);
    command(4'hf,32'h0011ed35,1,24,1);
    command(4'hf,32'h80800003,0,0,3);
    command(4'h4,32'h07f1c49b,0,0,0);
    command(4'hf,32'h00582fad,0,24,1);
    command(4'h3,32'h695c7e83,0,16,1);
    command(4'h3,32'h5c053b53,1,16,3);
    command(4'h3,32'he4d8521c,0,16,0);
    command(4'h3,32'h442c6b1f,0,16,3);
    command(4'hf,32'h00550f79,0,24,2);
    command(4'h3,32'h6bdd55c0,1,16,3);
    command(4'hf,32'h00e0e121,0,24,3);
    command(4'h3,32'h0101402a,0,16,1);
    command(4'h3,32'hc92c621b,1,16,3);
    command(4'hf,32'h00c06866,0,24,3);
    command(4'hf,32'h80800004,1,0,0);
    command(4'hf,32'h00b83442,1,24,2);
    command(4'hf,32'h80800006,1,0,2);
    command(4'h3,32'hc8a62ee7,0,16,0);
    command(4'hf,32'h00c013e1,0,24,1);
    command(4'hf,32'h0068074f,0,24,2);
    command(4'hf,32'h00b15cce,1,24,0);
    command(4'h3,32'h26dca7ba,1,16,0);
    command(4'hf,32'h80800007,0,0,1);
    command(4'h3,32'h31f09a45,1,16,3);
    command(4'h1,32'heb9ecaf2,0,0,2);
    command(4'hf,32'h0000abef,0,24,1);
    command(4'hf,32'h00b34427,1,24,1);
    command(4'h3,32'h3f7e2c4f,1,16,2);
    command(4'h3,32'h63da2bf5,0,16,0);
    command(4'hf,32'h80800006,0,0,2);
    command(4'hf,32'h00f4d9c7,1,24,1);
    command(4'hf,32'h00a5fc81,0,24,2);
    command(4'h3,32'h283aa21f,1,16,2);
    command(4'h3,32'h4d6bbf3f,0,16,3);
    command(4'h3,32'h2160a45c,0,16,1);
    command(4'h3,32'h765db3f7,1,16,1);
    command(4'hf,32'h80800007,1,0,1);
    command(4'hf,32'h80800007,0,0,2);
    command(4'h3,32'hdb1ae726,0,16,1);
    command(4'h3,32'hd8157755,0,16,0);
    command(4'h8,32'hfd45578a,1,0,1);
    command(4'h3,32'h3286e583,1,16,3);
    command(4'hf,32'h80800001,1,0,3);
    command(4'hf,32'h80800002,1,0,0);
    command(4'h3,32'h9e5fb077,0,16,1);
    $finish(0);
end
initial #2000000 $fatal(1,"timeout");
endmodule
