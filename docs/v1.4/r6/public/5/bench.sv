`timescale 1ns/1ps
module tb;
localparam W=8;
reg clk=0,rst=1,start=0,oe=1;
reg signed [W-1:0] x0=0,y0=0,x1=0,y1=0,x2=0,y2=0;
wire signed [W-1:0] x,y;
wire drawing,busy,done;
reg [83:0] sample;
integer i=0;
always #5 clk=~clk;
draw_triangle_fill #(.CORDW(W)) dut(clk,rst,start,oe,x0,y0,x1,y1,x2,y2,x,y,drawing,busy,done);
task request(input integer ax,ay,bx,by,cx,cy,left,base,pause);
integer t,dx,dy;
begin
    rst=1; oe=1; repeat(4) @(negedge clk);
    x0=ax; y0=ay; x1=bx; y1=by; x2=cx; y2=cy;
    rst=0; start=1; @(negedge clk); start=0; sample=0;
    t=0;
    while(t<500 && !done) begin
        if (pause>0) oe=t%pause!=0;
        @(negedge clk); t=t+1;
        if(drawing) begin
            dx=$signed(x)-left; dy=$signed(y)-base;
            if(dx<0 || dx>=9 || dy<0 || dy>=9) sample[81]=1;
            else sample[dy*9+dx]=1;
        end
    end
    sample[82]=!done;
    @(negedge clk);
    sample[83]=busy || done;
    $display("OBS %0d %b",i,sample);
    i=i+1;
end
endtask
initial begin
    request(6,2,7,3,6,4,6,2,0);
    request(6,4,6,2,7,3,6,2,0);
    request(7,3,6,4,6,2,6,2,0);
    request(6,4,7,3,6,2,6,2,0);
    request(7,3,6,2,6,4,6,2,0);
    request(6,2,6,4,7,3,6,2,0);
    request(-3,7,-1,5,-1,9,-3,5,0);
    request(-1,9,-1,5,-3,7,-3,5,0);
    request(-1,5,-1,9,-3,7,-3,5,0);
    request(-3,7,-1,9,-1,5,-3,5,0);
    request(-1,5,-3,7,-1,9,-3,5,0);
    request(-1,9,-3,7,-1,5,-3,5,0);
    request(-1,13,-4,16,-4,10,-4,10,0);
    request(-4,10,-1,13,-4,16,-4,10,0);
    request(-1,13,-4,10,-4,16,-4,10,0);
    request(-4,16,-4,10,-1,13,-4,10,0);
    request(-4,10,-4,16,-1,13,-4,10,0);
    request(-4,16,-1,13,-4,10,-4,10,0);
    request(1,-2,1,-10,-3,-6,-3,-10,0);
    request(1,-10,1,-2,-3,-6,-3,-10,0);
    request(1,-2,-3,-6,1,-10,-3,-10,0);
    request(-3,-6,1,-2,1,-10,-3,-10,0);
    request(1,-10,-3,-6,1,-2,-3,-10,0);
    request(-3,-6,1,-10,1,-2,-3,-10,0);
    request(-3,8,-2,7,-3,6,-3,6,0);
    request(-3,6,-3,8,-2,7,-3,6,0);
    request(-2,7,-3,8,-3,6,-3,6,0);
    request(-3,6,-2,7,-3,8,-3,6,0);
    request(-3,8,-3,6,-2,7,-3,6,0);
    request(-2,7,-3,6,-3,8,-3,6,0);
    request(-1,-5,1,-3,1,-7,-1,-7,0);
    request(-1,-5,1,-7,1,-3,-1,-7,0);
    request(1,-3,1,-7,-1,-5,-1,-7,0);
    request(1,-7,-1,-5,1,-3,-1,-7,0);
    request(1,-3,-1,-5,1,-7,-1,-7,0);
    request(1,-7,1,-3,-1,-5,-1,-7,0);
    $finish(0);
end
endmodule
