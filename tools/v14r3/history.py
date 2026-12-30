"""Trusted evaluator only. Two historical public upstream fixes, excluded from training.

Obtain the pinned files separately as described in docs/v1.4/r3-history.md.
The diagnostic worker must never mount this module, its cache, or held-out tests.
"""
from hashlib import sha256
import os
from pathlib import Path


# repository, relative path, parent, parent digest, fix, fix digest
PINS = {
    'axis_fifo': (
        'alexforencich/verilog-axis', 'rtl/axis_fifo.v',
        '8e969aa14ce74b66e48099686fb9929ede637c87',
        'f392a8ef44fa5204aae5ca9cdc284104de3d53f8db7ec484c3fb01bb5b61b1e2',
        'ccc15324a6aea80d6790a0f4f4bc125e8d5bfa9c',
        '62e0ac28bc03eb14461b17d48c5634c37b133955cd28fbc17e1c06e6027998a3'),
    'picorv32': (
        'YosysHQ/picorv32', 'picorv32.v',
        'b91af1c87e8bc4ae5b0b438c4ac04400a12b76fb',
        '5dca8a8d045d7d694dd3b34ed356962210c6daf32d45d55663b45797f2f08e00',
        'de92ce54e8a3f24f2adc6b5d04de35e4edb873e5',
        '0836050971b3c6cdd28ac3b1e5719a67fb645161912bef1e472e63995ceb0622'),
}


def original(top, fixed):
    offset = 4 if fixed else 2
    sha, digest = PINS[top][offset:offset+2]
    path = Path(os.environ['AICFLOW_R3_HISTORY']) / (sha+'.v')
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError('historical source digest mismatch')
    return data.decode('utf-8')


def _adapt(top, code, fixed):
    # Keep the faulty line untouched. Specialize the same configuration in both files.
    if top == 'axis_fifo':
        for name, val in [('ADDR_WIDTH','3'), ('FRAME_FIFO','1'), ('USER_WIDTH','4'),
                          ('USER_BAD_FRAME_MASK',"4'b0100"), ('USER_BAD_FRAME_VALUE',"4'b0100"),
                          ('DROP_BAD_FRAME','1')]:
            prefix = '    parameter '+name+' = '
            if code.count(prefix) != 1:
                raise ValueError('FIFO parameter drift')
            head, tail = code.split(prefix)
            code = head+prefix+val+','+tail[tail.index('\n'):]
    else:
        code = code.replace('ENABLE_REGS_16_31 = 1,','ENABLE_REGS_16_31 = 0,',1)
        if fixed:
            # Only join the two adjacent declarations for single-line diff alignment.
            code = code.replace('decoded_rd, decoded_rs1;\n\treg [4:0] decoded_rs2;',
                                'decoded_rd, decoded_rs1; reg [4:0] decoded_rs2;',1)
    return code


def _fifo(hidden):
    # Even-parity metadata publicly, odd parity privately. One-hot bad-frame flag.
    words = [word for word in range(16) if word.bit_count()%2 == int(hidden)]
    lines = []
    for i, word in enumerate(words):
        lines.append(f'''    rst = 1; valid = 0; tag = 0; last = 0;
    repeat(2) @(negedge clk);
    rst = 0; valid = 1; tag = 4'd{15-word}; last = 0;
    @(posedge clk); if (ready !== 1'b1) $fatal;
    @(negedge clk); tag = 4'd{word}; last = 1;
    @(posedge clk); if (ready !== 1'b1) $fatal;
    @(negedge clk); $display("OBS %0d %b", {i}, bad);''')
    bench = '''`timescale 1ns/1ps
module tb;
reg clk = 0, rst, valid, last;
reg [3:0] tag;
wire ready, bad;
always #5 clk = !clk;
axis_fifo #(.ADDR_WIDTH(3), .FRAME_FIFO(1), .USER_WIDTH(4),
    .USER_BAD_FRAME_MASK(4'b0100), .USER_BAD_FRAME_VALUE(4'b0100), .DROP_BAD_FRAME(1))
    dut(.clk(clk), .rst(rst), .s_axis_tdata(8'hb7), .s_axis_tkeep(1'b1),
        .s_axis_tid(8'd0), .s_axis_tdest(8'd0), .s_axis_tuser(tag),
        .s_axis_tvalid(valid), .s_axis_tlast(last), .s_axis_tready(ready),
        .m_axis_tready(1'b1), .status_bad_frame(bad));
initial begin
'''+'\n'.join(lines)+'''
    $finish(0);
end
endmodule
'''
    return bench, [(word>>2)&1 for word in words]


def _cpu(hidden):
    # ADDI x1,x0,imm; SLLI x2,x1,shamt; SW x2,64(x0); JAL x0,0.
    probes = [(3 if hidden else 1, shift) for shift in range(int(hidden),32,2)]
    lines = []
    for i,(value, shift) in enumerate(probes):
        addi = (value << 20) | (1<<7) | 0x13
        slli = (shift << 20) | (1<<15) | (1<<12) | (2<<7) | 0x13
        lines.append(f'''    resetn = 0; first = 32'h{addi:08x}; second = 32'h{slli:08x};
    repeat (4) @(negedge clk);
    resetn = 1;
    begin : probe_{i}
        repeat (120) begin
            @(posedge clk);
            if (trap === 1'b1) $fatal;
            if (valid === 1'b1 && strobe === 4'b1111) begin
                if (addr !== 32'd64) $fatal;
                $display("OBS %0d %b", {i}, data);
                disable probe_{i};
            end
        end
        $fatal;
    end
    @(negedge clk);''')
    bench = '''`timescale 1ns/1ps
module tb;
reg clk=0, resetn;
reg [31:0] first,second;
wire valid, trap;
wire [3:0] strobe;
wire [31:0] addr, data;
wire [31:0] instr = addr == 0 ? first : addr == 4 ? second :
                    addr == 8 ? 32'h04202023 : 32'h0000006f;
always #5 clk = !clk;
picorv32 #(.ENABLE_REGS_16_31(0)) dut(.clk(clk),.resetn(resetn),.trap(trap),
    .mem_valid(valid),.mem_ready(1'b1),.mem_addr(addr),.mem_wdata(data),
    .mem_wstrb(strobe),.mem_rdata(instr),.pcpi_wr(1'b0),.pcpi_rd(32'd0),
    .pcpi_wait(1'b0),.pcpi_ready(1'b0),.irq(32'd0));
initial begin
'''+'\n'.join(lines)+'''
    $finish(0);
end
endmodule
'''
    return bench, [(n<<shift)&0xffffffff for n,shift in probes]


def cases():
    for family, top, port, make in [('verilog_axis','axis_fifo','status_bad_frame',_fifo),
                                    ('picorv32','picorv32','mem_wdata',_cpu)]:
        old, new = [_adapt(top,original(top,fixed),fixed) for fixed in (False,True)]
        delta = [i for i,(a,b) in enumerate(zip(old.splitlines(),new.splitlines(),strict=True),1)
                 if a!=b]
        if len(delta)!=1:
            raise ValueError('expected exactly one differing line')
        bench, expected = make(False)
        hidden_bench, hidden_expected = make(True)
        yield dict(family=family, pair='history', variant='plain', top=top, observe=port,
                   rtl=old, clean=new, target=delta[0], bench=bench, hidden_bench=hidden_bench,
                   expected=expected, hidden_expected=hidden_expected)
