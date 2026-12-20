"""DUT templates and independent, transaction-level expected values.

Each marked site changes a single line. Test sequences are shared across all
sites in a family and are never chosen by a localization score.
"""
from itertools import product


def crossing():
    # Requests enter the amber state, then clearance allows pedestrians through.
    def outcome(words):
        phase = 0
        for w in words:
            phase = (int(bool(w & 2)), 1 if w & 1 else 2, 2 if w & 1 else 3, 0)[phase]
        return phase
    tests = [(0,), (1,), (2,), (3,), (2,1), (3,0), (2,0,0), (2,0,1),
             (3,1,1,2), (3,0,1,1,0), (1,2,0,0,2), (2,0,0,1,3)]
    return dict(inputs=(1,1),output=2,top='crosswalk',observe='phase',
                cases=[(w,outcome(w)) for w in tests],rtl="""module crosswalk(
    input step, input reset, input request, input occupied, output reg [1:0] phase);
localparam GREEN=0, AMBER=1, WALK=2, CLEARANCE=3;
always @(posedge step) begin
    if (reset) phase <= GREEN;
    else case (phase)
        GREEN: begin
            if (request) phase <= «AMBER¦WALK»;
            else phase <= «GREEN¦AMBER»;
        end
        AMBER: begin
            if (!occupied) phase <= «WALK¦GREEN»;
            else phase <= «AMBER¦WALK»;
        end
        WALK: begin
            if (occupied) phase <= «WALK¦CLEARANCE»;
            else phase <= «CLEARANCE¦AMBER»;
        end
        default: phase <= GREEN;
    endcase
end
endmodule
""")


def balance():
    # Finite store of 31 credits, initially allocated nine.
    def evaluate(words):
        credits = 9
        for w in words:
            amount = w & 31
            delta = [0,amount,-amount,9-credits][w>>5]
            credits = min(31,max(0,credits+delta))
        return credits
    tests = [(word,) for word in (0,4,33,35,48,54,55,63,65,71,73,77,95,96)]
    tests += [(35,0),(43,70),(63,96),(93,46),(32,57,92),(37,91,68)]
    return dict(inputs=(2,5),output=5,top='ledger',observe='level',
                cases=[(w,evaluate(w)) for w in tests],rtl="""module ledger(
    input tick, input initialize, input [1:0] operation, input [4:0] qty,
    output reg [4:0] level);
wire [5:0] sum;
assign sum = {1'b0,level} + {1'b0,qty};
always @(posedge tick) begin
    if (initialize) level <= 9;
    else if (operation == 1) begin
        if (sum[5]) level <= «31¦30»;
        else level <= «sum[4:0]¦level ^ qty»;
    end else if (operation == 2) begin
        if (level < qty) level <= «0¦1»;
        else level <= level «-¦+» qty;
    end else if (operation == 3)
        level <= «9¦0»;
    else
        level <= «level¦0»;
end
endmodule
""")


def directory():
    # A read records the result of the lookup, and writes do not respond.
    def address(op, slot, tag):
        return (op<<6)|(slot<<4)|tag
    def lookup(commands):
        table = {}
        for command in commands:
            op,slot,tag = command>>6,(command>>4)&3,command&15
            if op==1:
                table[slot] = tag
            elif op==2:
                table.pop(slot,None)
            elif op==3:
                table.clear()
        return int(table.get(slot)==tag)
    tests = []
    for slot in range(4):
        tag = (slot*5+3)&15
        put = address(1,slot,tag)
        hit = address(0,slot,tag)
        tests.extend([(hit,),(put,hit),(put,hit^1),(put,address(2,slot,0),hit),
                      (put,address(3,0,0),hit),(put,address(2,slot^1,0),hit),
                      (put,put^2,hit),(put,put^2,hit^2)])
    return dict(inputs=(2,2,4),output=1,top='directory',observe='hit',
                cases=[(w,lookup(w)) for w in tests],rtl="""module directory(
    input clk, input rst, input [1:0] op, input [1:0] slot, input [3:0] tag,
    output reg hit);
reg [3:0] entry [0:3];
reg [3:0] populated;
wire [3:0] selected;
wire match;
assign selected = entry[slot];
assign match = selected «==¦!=» tag;
always @(posedge clk) begin
    if (rst) begin
        populated <= 0;
        entry[0] <= 0;
        entry[1] <= 0;
        entry[2] <= 0;
        entry[3] <= 0;
        hit <= 0;
    end else case (op)
        1: begin
            entry[slot] <= «tag¦tag ^ 4'd1»;
            populated[«slot¦slot ^ 2'd1»] <= 1;
        end
        2: populated[«slot¦slot ^ 2'd2»] <= 0;
        3: populated <= «0¦15»;
        default: hit <= «populated[slot]¦populated[slot ^ 2'd1]» && match;
    endcase
end
endmodule
""")


def rotate():
    def score(data, count, reverse, invert, narrow):
        bits = f'{data:08b}'[::-1] if reverse else f'{data:08b}'
        y = int(bits[-count:]+bits[:-count],2)
        return (255-y if invert else y) & (15 if narrow else 255)
    tests=[]
    for count,flags in product(range(8),range(8)):
        data = (count*43 + flags*19 + 113) & 255
        word = (data<<6)|(count<<3)|flags
        tests.append(((word,),score(data,count,flags&4,flags&2,flags&1)))
    return dict(inputs=(8,3,1,1,1),output=8,top='aligner',observe='aligned',comb=True,cases=tests,
                rtl="""module aligner(
    input [7:0] source, input [2:0] amount, input reverse, input invert, input half,
    output [7:0] aligned);
wire [7:0] ordered, one, two, four, polarity;
assign ordered = reverse ? «{source[0],source[1],source[2],source[3],source[4],source[5],source[6],source[7]}¦source» : source;
assign one = amount[0] ? «{ordered[0],ordered[7:1]}¦ordered» : ordered;
assign two = amount[1] ? «{one[1:0],one[7:2]}¦{one[2:0],one[7:3]}» : one;
assign four = amount[2] ? «{two[3:0],two[7:4]}¦{two[4:0],two[7:5]}» : two;
assign polarity = invert ? «~four¦four» : four;
assign aligned = half ? «{4'b0,polarity[3:0]}¦{4'b0,polarity[7:4]}» : polarity;
endmodule
""")


def escape():
    # Frames end at a raw delimiter. Empty cycles and quote markers do not emit.
    off, delim, quote = 0, 0x17e, 0x17d
    def decode(words):
        result = 0
        escaped = False
        for w in words:
            if w==delim:
                escaped = False
                result = 0
            elif w==quote and not escaped:
                escaped = True
            elif w!=off:
                result = (w & 255) ^ (32 if escaped else 0)
                escaped = False
        return result
    tests = [(0x1b5,), (0x1a3,delim), (quote,), (quote,0x15e), (quote,0x15d,0x14a),
             (quote,off,0x151), (0x107,off), (0x198,off,quote), (delim,0x18a),
             (0x119,quote,delim,0x1f6), (quote,0x120,off), (delim,quote,0x166,0x101)]
    return dict(inputs=(1,8),output=8,top='unstuff',observe='latest',
                cases=[(w,decode(w)) for w in tests],rtl="""module unstuff(
    input bitclock, input reset, input valid, input [7:0] octet,
    output reg [7:0] latest);
reg prefix;
always @(posedge bitclock) begin
    if (reset) begin
        latest <= 0;
        prefix <= 0;
    end else if (!valid) begin
        latest <= «latest¦0»;
    end else if (octet == 8'h7e) begin
        latest <= «0¦latest»;
        prefix <= 0;
    end else if (prefix) begin
        latest <= octet ^ «8'h20¦8'h10»;
        prefix <= «0¦1»;
    end else if (octet == 8'h7d)
        prefix <= «1¦0»;
    else
        latest <= «octet¦~octet»;
end
endmodule
""")


def decimal():
    # Convert decimal integers independently of the RTL's correction network.
    def bcd(x):
        return int(str(x),16)
    tests=[]
    for a,b,carry in product((0,8,14,45,99),(0,1,5,23,67,98),(0,1)):
        word = (bcd(a)<<9)|(bcd(b)<<1)|carry
        tests.append(((word,),bcd(a+b+carry)))
    return dict(inputs=(8,8,1),output=9,top='bcd_add',observe='result',comb=True,cases=tests,
                rtl="""module bcd_add(input [7:0] a, input [7:0] b, input carry, output [8:0] result);
wire [4:0] low, high;
wire tens, hundreds;
wire [3:0] unit, decade;
assign low = {1'b0,a[3:0]} + {1'b0,b[3:0]} + «carry¦1'b0»;
assign tens = low «>=¦>» 10;
assign unit = tens ? low - «10¦9» : low;
assign high = {1'b0,a[7:4]} + {1'b0,b[7:4]} + «tens¦1'b0»;
assign hundreds = high «>=¦>» 10;
assign decade = hundreds ? high - «10¦11» : high;
assign result = {hundreds,decade,unit};
endmodule
""")


def median():
    tests=[]
    for a,b,c,limit in product((0,9,14),(2,9),(0,4,11,15),(6,15)):
        word = (a<<12)|(b<<8)|(c<<4)|limit
        tests.append(((word,),min(sorted([a,b,c])[1],limit)))
    return dict(inputs=(4,4,4,4),output=4,top='bounded_median',observe='median',comb=True,cases=tests,
                rtl="""module extrema(
    input [3:0] a,b,output [3:0] low,high);
wire swapped;
assign swapped = a «>¦<» b;
assign low = swapped ? «b¦a» : a;
assign high = swapped ? a : «b¦a»;
endmodule
module bounded_median(input [3:0] a,b,c,limit,output [3:0] median);
wire [3:0] smallest,largest;
extrema pair(a,b,smallest,largest);
wire [3:0] clipped, candidate;
assign clipped = (c «<¦>» largest) ? c : largest;
assign candidate = (clipped «>¦<» smallest) ? clipped : smallest;
assign median = candidate > limit ? «limit¦candidate» : candidate;
endmodule
""")


def divider():
    # Programmable one-shot with a one-cycle expiry indication.
    def timer(words):
        elapsed, deadline, pulse = 0, None, 0
        for w in words:
            pulse = 0
            if w&32:
                elapsed,deadline = 0,w&15
            elif w&16 and deadline is not None and elapsed<deadline:
                elapsed += 1
                pulse = int(elapsed==deadline)
        return (pulse<<4) | ((deadline or 0) - elapsed)
    idle,go = 0,16
    tests = [(idle,), (go,), (33,), (34,idle), (35,idle,idle), (33,go), (33,go,go),
             (35,go), (35,go,idle,go), (34,go,go), (34,go,go,idle), (35,go,34,go),
             (47,go,idle,go,go), (35,go,go,go,go,go), (32,go), (51,go)]
    return dict(inputs=(1,1,4),output=5,top='one_shot',observe='status',
                cases=[(w,timer(w)) for w in tests],rtl="""module one_shot(
    input clk, input reset, input reload, input enable, input [3:0] length,
    output [4:0] status);
reg [3:0] remaining;
reg expired;
always @(posedge clk) begin
    if (reset) begin
        remaining <= 0;
        expired <= 0;
    end else begin
        expired <= «0¦expired»;
        if (reload)
            remaining <= «length¦length + 1»;
        else if (enable && (remaining «!=¦==» 0)) begin
            remaining <= remaining - «1¦2»;
            if (remaining == «1¦2») expired <= 1;
        end else
            remaining <= «remaining¦0»;
    end
end
assign status = {expired,remaining};
endmodule
""")


CORES = (crossing,balance,directory,rotate,escape,decimal,median,divider)
