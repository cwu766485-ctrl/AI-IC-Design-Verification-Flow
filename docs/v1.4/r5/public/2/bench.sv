`timescale 1ns/1ps
module tb;
reg clk=0,rst=1;
reg [2:0] addr=0;
reg [7:0] din=0;
wire [7:0] dout;
reg wr=0,stb=0;
wire ack,scl,sda_out;
reg slave_release=1;
wire sda=sda_out & slave_release;
reg prev_scl,prev_sda,started,stopped;
integer i=0,k,n;
reg [17:0] captured;
reg [27:0] summary;
reg [7:0] returned;
always #5 clk=~clk;
i2c_master_wbs_8 #(.CMD_FIFO(0)) dev (
    .clk(clk),.rst(rst),.wbs_adr_i(addr),.wbs_dat_i(din),.wbs_dat_o(dout),
    .wbs_we_i(wr),.wbs_stb_i(stb),.wbs_cyc_i(stb),.wbs_ack_o(ack),
    .i2c_scl_i(scl),.i2c_scl_o(scl),.i2c_sda_i(sda),.i2c_sda_o(sda_out));
task automatic wb(input we,input [2:0] a,input [7:0] d);
begin
    @(negedge clk); addr=a; din=d; wr=we; stb=1;
    @(negedge clk);
    if (ack!==1'b1) $fatal(1,"missing acknowledgement");
    if (!we) returned=dout;
    stb=0; wr=0;
end
endtask
task automatic transfer(input [6:0] a,input [7:0] data,input rd,input run,input explicit_start,input [7:0] divisor);
begin
    @(negedge clk); rst=1; slave_release=1; returned=0;
    repeat(3) @(negedge clk);
    rst=0; repeat(6) @(negedge clk);
    wb(1,6,divisor);
    wb(1,2,{1'b0,a});
    if (!rd) wb(1,4,data);
    wb(1,3,run ? ((rd ? 8'h12 : 8'h14) | {7'b0,explicit_start}) : 8'h00);
    prev_scl=scl; prev_sda=sda;
    captured=0; started=0; stopped=0; n=0;
    for(k=0;k<(240+divisor*100) && !stopped;k=k+1) begin
        @(negedge clk);
        if (prev_scl && !scl && started) begin
            if (n==8 || (n==17 && !rd)) slave_release=0;
            else if (rd && n>=9 && n<17) slave_release=data[16-n];
            else slave_release=1;
        end
        #1;
        if (prev_scl && scl && prev_sda && !sda) started=1;
        if (prev_scl && scl && !prev_sda && sda && started) stopped=1;
        if (!prev_scl && scl && started && n<18) begin
            captured={captured[16:0],sda}; n=n+1;
        end
        prev_scl=scl;prev_sda=sda;
    end
    if (stopped && rd && n==18) begin
        repeat(12) @(negedge clk);
        wb(0,4,0);
    end
    summary={started,stopped,captured,returned};
    $display("OBS %0d %b",i,summary);
    i=i+1;
end
endtask
initial begin
    // Exercise clock with idle inputs before the first synchronous reset.
    repeat(3) @(negedge clk);
    rst=0;
    repeat(3) @(negedge clk);
    transfer(7'h67,8'h9c,1,1,1,2);
    transfer(7'h4e,8'hac,1,1,0,3);
    transfer(7'h3c,8'hd9,0,1,1,2);
    transfer(7'h12,8'h8e,1,1,0,2);
    transfer(7'h26,8'h95,1,1,1,3);
    transfer(7'h2d,8'h73,0,1,0,3);
    transfer(7'h1f,8'hf4,1,1,1,2);
    transfer(7'h41,8'h67,0,1,0,3);
    transfer(7'h72,8'hce,0,0,1,2);
    transfer(7'h3d,8'h03,1,1,1,2);
    transfer(7'h71,8'h28,1,1,0,2);
    transfer(7'h4d,8'h68,1,1,0,2);
    transfer(7'h31,8'h43,0,0,0,3);
    transfer(7'h45,8'h57,0,1,1,2);
    transfer(7'h0e,8'h16,1,1,1,2);
    transfer(7'h50,8'hba,1,1,0,3);
    transfer(7'h67,8'ha0,0,0,1,2);
    transfer(7'h45,8'h55,0,1,0,2);
    transfer(7'h62,8'h83,1,1,1,3);
    transfer(7'h4c,8'hdb,0,0,0,2);
    transfer(7'h69,8'h3b,1,1,0,3);
    transfer(7'h54,8'h23,0,1,1,3);
    transfer(7'h38,8'h97,0,0,1,2);
    transfer(7'h53,8'h00,1,1,1,2);
    transfer(7'h51,8'hab,1,1,0,3);
    transfer(7'h3f,8'h43,0,1,0,3);
    transfer(7'h0a,8'hf7,0,1,0,2);
    transfer(7'h4b,8'hfd,1,1,1,3);
    transfer(7'h14,8'hb4,1,1,0,3);
    transfer(7'h0a,8'hfa,0,1,0,3);
    transfer(7'h48,8'he5,0,1,1,3);
    transfer(7'h64,8'h0c,0,1,1,2);
    transfer(7'h55,8'hf1,1,1,0,2);
    transfer(7'h67,8'h68,1,1,1,3);
    transfer(7'h4c,8'hc0,1,1,1,2);
    transfer(7'h1e,8'hbc,0,1,0,2);
    transfer(7'h67,8'h82,0,1,1,3);
    transfer(7'h39,8'hfe,1,1,0,2);
    transfer(7'h40,8'hdc,1,1,0,3);
    transfer(7'h5c,8'h2c,0,1,0,2);
    transfer(7'h61,8'h0a,0,1,0,2);
    transfer(7'h6a,8'hc0,0,1,0,3);
    transfer(7'h16,8'h98,1,1,0,2);
    transfer(7'h38,8'ha1,0,0,1,3);
    transfer(7'h08,8'hd1,0,1,0,2);
    transfer(7'h4c,8'h39,1,1,0,3);
    transfer(7'h1a,8'h1b,1,1,1,2);
    transfer(7'h4b,8'h1d,0,1,0,2);
    $finish(0);
end
endmodule
