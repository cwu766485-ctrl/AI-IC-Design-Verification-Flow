"""Independent evaluation fixture. Never import in the diagnostic policy."""
import random
import math
import struct

files=['double_multiplier.v']
headers=[]
top='double_multiplier'
outputs=['output_z']
width=64
spec="""# Binary64 stream multiply

Repair the synthesizable design while preserving its multicycle datapath, reset and ready/strobe interfaces. On a rising edge with both strobe and acknowledge high, consume the first operand, then use the same protocol for the second operand. Each accepted pair produces one IEEE 754 binary64 product, rounded once to nearest with ties to even. The sign is the exclusive OR of the two signs for the finite products here. Both operands are finite normal values and the correctly rounded magnitude is finite and normal. Bit 63 is the sign, bits 62 through 52 are the biased exponent, and bits 51 through 0 are the trailing fraction. Retain the existing behavior for special values.

Output data and strobe must remain stable under backpressure until the consuming edge. Checkpoints give the complete 64-bit product for each accepted output, in input order. The checker varies signs, scales, leading significands, fractional residues and output stalls. Preserve the existing latency. Do not replace the arithmetic pipeline with a behavioral model or real-valued operations.
"""
def sample(group):
    rng=random.Random(47320 if group=='public' else 180922)
    n=120 if group=='public' else 430
    vectors=[]
    expected=[]
    def bits(x):return int.from_bytes(struct.pack('>d',x),'big')
    while len(expected)<n:
        k=len(expected)
        a=1+rng.getrandbits(52)/2**52
        if k%4==0:
            b=2.0/a
            # Probe either side of a normalization boundary.
            numa,dena=a.as_integer_ratio()
            numb,denb=b.as_integer_ratio()
            if numa*numb>=2*dena*denb or a*b!=2.0:continue
        elif k%4==1:
            b=math.nextafter(2.0/a,0.0)
        elif k%4==2:
            b=math.nextafter(2.0/a,2.0)
        else:b=1+rng.getrandbits(52)/2**52
        a=math.ldexp(a*rng.choice([-1,1]),rng.randint(-310,310))
        b=math.ldexp(b*rng.choice([-1,1]),rng.randint(-310,310))
        vectors.append(f"    send(64'h{bits(a):016x},64'h{bits(b):016x},{rng.randrange(5)});")
        expected.append(bits(a*b))
    return """`timescale 1ns/1ps
module tb;
reg clk=0,rst=1,asig=0,bsig=0,take=0;
reg [63:0] a=0,b=0;
wire aa,ba,zv;
wire [63:0] product;
integer i=0;
double_multiplier dut(.input_a(a),.input_b(b),.input_a_stb(asig),.input_b_stb(bsig),
    .input_a_ack(aa),.input_b_ack(ba),.clk(clk),.rst(rst),
    .output_z_ack(take),.output_z_stb(zv),.output_z(product));
always #5 clk=~clk;
task send(input [63:0] lhs, input [63:0] rhs, input integer stall);
reg [63:0] hold;
begin
    a=lhs; b=rhs; asig=1;
    while (aa!==1) @(negedge clk);
    @(negedge clk); asig=0; bsig=1;
    while (ba!==1) @(negedge clk);
    @(negedge clk); bsig=0;
    while (zv!==1) @(negedge clk);
    hold=product;
    repeat(stall) begin
        @(negedge clk);
        if (zv!==1 || product!==hold) $fatal(1,"output changed while stalled");
    end
    take=1;
    $display("OBS %0d %b",i,product);
    i=i+1;
    @(negedge clk); take=0;
    if (zv!==0) $fatal(1,"duplicate product");
end
endtask
initial begin
    repeat(3) @(negedge clk); rst=0;
""" + '\n'.join(vectors) + """
    $finish(0);
end
initial #1000000 $fatal(1,"timeout");
endmodule
""",expected
