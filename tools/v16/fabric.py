"""Independent evaluation fixture. Never import in the diagnostic policy."""
import random

files=['priority_encoder.v','arbiter.v','axil_interconnect.v']
headers=[]
top='axil_interconnect'
outputs=['m_axil_rready','m_axil_arvalid','s_axil_rvalid','s_axil_rdata','s_axil_rresp']
width=42
spec="""# AXI4-Lite fabric

Fix the synthesizable interconnect while preserving parameterization, buffering, throughput, arbitration policy, reset and write-side behavior. Four clients share four destinations. A rising edge with both VALID and READY high transfers one item. Endpoints may delay acceptance or response and must hold unaccepted payloads stable. Each accepted read goes to the unique accessible region containing the presented address. Each mapped destination owns a 16 MiB window at its configured base, with index zero in the least significant slice. Read connections are enabled for all clients. Only one transaction is outstanding in these tests.

For a mapped read, the fabric must advertise response readiness to exactly the addressed destination from the cycle immediately following client address acceptance until the downstream response handshake. Forward the unmodified address and return the destination's data and response to only the originating client. Unmapped addresses produce zero data with DECERR (3), with no downstream activity. Read and write handshakes are independent. These timing requirements are specific to this fabric.

One checkpoint per transaction concatenates the four-bit downstream RREADY mask sampled immediately after client address acceptance, the four-bit client RVALID mask at response, the two-bit client RRESP and its 32-bit RDATA. Lane 0 is the least significant bit of each mask. Both ends can apply backpressure.
"""
def sample(group):
    pub=group=='public'
    n=95 if pub else 291
    rng=random.Random(619248 if pub else 871093)
    mapping=[0,1,2,3] if pub else [0x48,0x0e,0xa0,0x16]
    vec=[]
    expected=[]
    for i in range(n):
        src=rng.randrange(4)
        dst=[0,2,1,1,3,4][i] if pub and i<6 else rng.randrange(5)
        addr=((mapping[dst] if dst<4 else 0xb6)<<24)|(rng.getrandbits(22)<<2)
        reply=rng.getrandbits(32)
        resp=rng.choice([0,0,2])
        expected.append((((1<<dst)<<38) if dst<4 else 0)|((1<<src)<<34)|
                        (((resp<<32)|reply) if dst<4 else (3<<32)))
        vec.append(f"    read_one({src},32'h{addr:08x},{dst},32'h{reply:08x},{resp},{rng.randrange(4)},{rng.randrange(5)},{rng.randrange(5)});")
    bases="{"+",".join(f"32'h{b:02x}000000" for b in reversed(mapping))+"}"
    return """`timescale 1ns/1ps
module tb;
reg clk=0, rst=1;
integer i=0;
reg [127:0] client_addr=0,down_data=0;
reg [3:0] client_req=0,client_take=0,down_accept=0,down_valid=0;
reg [7:0] down_resp=0;
wire [3:0] client_ack,client_valid,down_req,down_take;
wire [127:0] down_addr,client_data;
wire [7:0] client_resp;
axil_interconnect #(.S_COUNT(4),.M_COUNT(4),.M_BASE_ADDR(BASES)) dut(
    .clk(clk),.rst(rst),
    .s_axil_awaddr(128'b0),.s_axil_awprot(12'b0),.s_axil_awvalid(4'b0),
    .s_axil_wdata(128'b0),.s_axil_wstrb(16'b0),.s_axil_wvalid(4'b0),.s_axil_bready(4'b0),
    .s_axil_araddr(client_addr),.s_axil_arprot(12'b0),.s_axil_arvalid(client_req),
    .s_axil_arready(client_ack),.s_axil_rdata(client_data),.s_axil_rresp(client_resp),
    .s_axil_rvalid(client_valid),.s_axil_rready(client_take),
    .m_axil_awready(4'b0),.m_axil_wready(4'b0),.m_axil_bresp(8'b0),.m_axil_bvalid(4'b0),
    .m_axil_araddr(down_addr),.m_axil_arvalid(down_req),.m_axil_arready(down_accept),
    .m_axil_rdata(down_data),.m_axil_rresp(down_resp),.m_axil_rvalid(down_valid),.m_axil_rready(down_take));
always #5 clk=~clk;
task read_one(input integer src,input [31:0] address,input integer dest,input [31:0] data,
              input [1:0] response,input integer delay_a,input integer delay_r,input integer stall);
reg [3:0] early;
reg [41:0] result;
begin
    client_addr=0; client_addr[src*32+:32]=address; client_req=1<<src;
    while (!client_ack[src]) @(negedge clk);
    @(negedge clk); early=down_take; client_req=0;
    if (dest<4) begin
        while (!down_req[dest]) @(negedge clk);
        repeat(delay_a) begin
            if (down_req!==(4'b1<<dest) || down_addr[dest*32+:32]!==address ||
                down_take!==(4'b1<<dest)) $fatal(1,"address or response selection");
            @(negedge clk);
        end
        if (down_req!==(4'b1<<dest) || down_addr[dest*32+:32]!==address) $fatal(1,"address");
        down_accept=1<<dest;
        @(negedge clk); down_accept=0;
        repeat(delay_r) begin
            if (down_take!==(4'b1<<dest)) $fatal(1,"response selection");
            @(negedge clk);
        end
        down_data=0; down_resp=0; down_data[dest*32+:32]=data;
        down_resp[dest*2+:2]=response; down_valid=1<<dest;
        while (!down_take[dest]) @(negedge clk);
        @(negedge clk); down_valid=0;
    end
    while (!client_valid[src]) @(negedge clk);
    result={early,client_valid,client_resp[src*2+:2],client_data[src*32+:32]};
    repeat(stall) begin
        @(negedge clk);
        if ({early,client_valid,client_resp[src*2+:2],client_data[src*32+:32]}!==result)
            $fatal(1,"changed during backpressure");
    end
    if (down_req!==0 || down_take!==0) $fatal(1,"lingering transaction");
    $display("OBS %0d %b",i,result);
    i=i+1;
    client_take=1<<src;
    @(negedge clk); client_take=0;
end
endtask
initial begin
    repeat(4) @(negedge clk); rst=0;
""".replace('BASES',bases)+'\n'.join(vec)+"""
    $finish(0);
end
initial #1000000 $fatal(1,"timeout");
endmodule
""",expected
