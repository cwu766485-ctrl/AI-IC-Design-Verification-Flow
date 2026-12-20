"""Original synthetic RTL cores for the V1.4 evaluator only.

Each marked line has one «reference¦mutation» choice. The surrounding launch
and timeout harness is identical in both versions and carries no site metadata.
"""
CORES = {
    'dispatch': """
reg [3:0] pc;
always @(posedge clock) begin
    if (reset || start) pc <= 0;
    else case (pc)
        0: pc <= «3¦0»;
        3: pc <= «8¦3»;
        8: pc <= «2¦0»;
        2: pc <= «6¦8»;
        6: pc <= «1¦6»;
        1: pc <= «7¦2»;
        7: pc <= «9¦1»;
        9: pc <= «4¦0»;
        4: pc <= «5¦4»;
        5: pc <= «10¦9»;
        default: pc <= pc;
    endcase
end
assign finished = pc == 10;
""",
    'mac': """
reg [7:0] a,b,c,d;
wire [15:0] prod_a,prod_b,prod_c,prod_d,even_sum,odd_sum;
always @(posedge clock) if (start || reset) begin
    a <= «9¦8»;
    b <= «11¦9»;
    c <= «5¦2»;
    d <= «7¦8»;
end
assign prod_a = a * «3¦2»;
assign prod_b = b * «6¦7»;
assign prod_c = c * «9¦3»;
assign prod_d = d * «4¦8»;
assign even_sum = prod_a «+¦-» prod_c;
assign odd_sum = prod_b «+¦-» prod_d;
assign finished = even_sum + odd_sum == 166;
""",
    'scrub': """
reg [7:0] mem [0:7];
reg [3:0] address;
reg [9:0] total;
always @(posedge clock) begin
    if (reset || start) begin
        mem[0] <= «13¦11»;
        mem[1] <= «29¦28»;
        mem[2] <= «8¦4»;
        mem[3] <= «17¦1»;
        mem[4] <= «37¦39»;
        mem[5] <= «3¦7»;
        mem[6] <= «22¦23»;
        mem[7] <= «5¦15»;
        address <= 0;
        total <= 0;
    end else if (address < 8) begin
        address <= address + «1¦2»;
        total <= total «+¦-» mem[address[2:0]];
    end
end
assign finished = address == 8 && total == 134;
""",
    'butterfly': """
reg [3:0] choose;
reg [7:0] data_in;
always @(posedge clock) if (start || reset) begin
    choose <= «4'b1010¦4'b1000»;
    data_in <= «8'hb2¦8'hf2»;
end
wire [7:0] routed;
assign routed[0] = choose[0] ? data_in[0] : data_in[«1¦0»];
assign routed[1] = choose[0] ? data_in[1] : data_in[«0¦1»];
assign routed[2] = choose[1] ? data_in[«4¦2»] : data_in[2];
assign routed[3] = choose[1] ? data_in[«2¦4»] : data_in[4];
assign routed[4] = choose[2] ? data_in[3] : data_in[«5¦3»];
assign routed[5] = choose[2] ? data_in[5] : data_in[«3¦5»];
assign routed[6] = choose[3] ? data_in[«7¦6»] : data_in[6];
assign routed[7] = choose[3] ? data_in[«6¦7»] : data_in[7];
assign finished = routed == 8'h55;
""",
    'watch': """
reg [4:0] ticks;
reg early_hit,mid_hit,late_hit;
always @(posedge clock) begin
    if (reset || start) begin
        ticks <= «0¦16»;
        early_hit <= 0;
        mid_hit <= 0;
        late_hit <= 0;
    end else if (ticks < «15¦10») begin
        ticks <= ticks + «1¦2»;
        if (ticks == «3¦16»)
            early_hit <= «1¦0»;
        if (ticks == «7¦16» && early_hit)
            mid_hit <= «1¦0»;
        if (ticks == «11¦16» && mid_hit)
            late_hit <= «1¦0»;
    end
end
assign finished = late_hit && ticks == «15¦16»;
""",
    'uart': """
reg [9:0] frame;
reg [3:0] bit_index;
reg [7:0] received;
reg framing_error;
always @(posedge clock) begin
    if (reset || start) begin
        frame <= «10'b1101001010¦10'b1101000010»;
        bit_index <= «0¦2»;
        received <= 0;
        framing_error <= 0;
    end else if (bit_index < «10¦9») begin
        frame <= frame >> «1¦2»;
        bit_index <= bit_index + «1¦2»;
        if (bit_index == 0)
            framing_error <= «frame[0]¦frame[1]»;
        else if (bit_index == «9¦10»)
            framing_error <= framing_error || «!frame[0]¦frame[0]»;
        else received <= {«frame[0]¦frame[1]»,received[7:1]};
    end
end
assign finished = !framing_error && bit_index == 10 && received == «8'ha5¦8'h5a»;
""",
    'reorder': """
reg [2:0] queue [0:3];
reg [3:0] retired;
reg [2:0] head;
wire [2:0] tag;
assign tag = queue[head[«1¦0»:0]];
always @(posedge clock) begin
    if (reset || start) begin
        queue[0] <= «3¦0»;
        queue[1] <= «1¦3»;
        queue[2] <= «0¦2»;
        queue[3] <= «2¦1»;
        retired <= 0;
        head <= «0¦1»;
    end else if (head < «4¦3») begin
        retired[tag] <= «1¦0»;
        head <= head + «1¦2»;
    end
end
assign finished = &retired && head == «4¦5»;
""",
    'normalize': """
reg [15:0] mantissa;
reg [3:0] exponent;
wire [15:0] shifted;
wire leading;
assign leading = mantissa[«15¦14»];
assign shifted = mantissa << «1¦2»;
always @(posedge clock) begin
    if (reset || start) begin
        mantissa <= «16'h0329¦16'h0328»;
        exponent <= «12¦11»;
    end else if («!leading¦leading» &&
                 exponent > «0¦8») begin
        mantissa <= «shifted¦mantissa»;
        exponent <= exponent - «1¦2»;
    end
end
wire valid;
assign valid = exponent == «6¦7»;
assign finished = valid && mantissa == «16'hca40¦16'hca41»;
""",
    'detector': """
reg [9:0] serial;
reg [3:0] matched;
always @(posedge clock) begin
    if (reset || start) begin
        serial <= 10'b1001110101;
        matched <= 0;
    end else if (matched < 10) begin
        serial <= {serial[8:0],1'b0};
        case (matched)
            0: matched <= serial[9] == «1¦0» ? 1 : 15;
            1: matched <= serial[9] == «0¦1» ? 2 : 15;
            2: matched <= serial[9] == «0¦1» ? 3 : 15;
            3: matched <= serial[9] == «1¦0» ? 4 : 15;
            4: matched <= serial[9] == «1¦0» ? 5 : 15;
            5: matched <= serial[9] == «1¦0» ? 6 : 15;
            6: matched <= serial[9] == «0¦1» ? 7 : 15;
            7: matched <= serial[9] == «1¦0» ? 8 : 15;
            8: matched <= serial[9] == «0¦1» ? 9 : 15;
            9: matched <= serial[9] == «1¦0» ? 10 : 15;
        endcase
    end
end
assign finished = matched == 10;
""",
    'population': """
reg [15:0] flags;
always @(posedge clock) if (reset || start) flags <= «16'hf72b¦16'he72b»;
wire [15:0] pairs,quads,bytesum;
wire [4:0] cardinality;
assign pairs = flags «-¦+» ((flags >> 1) & 16'h5555);
wire [15:0] lowpair,highpair;
assign lowpair = pairs & «16'h3333¦16'h0333»;
assign highpair = (pairs >> «2¦1») & 16'h3333;
assign quads = lowpair «+¦-» highpair;
assign bytesum = (quads + (quads >> «4¦8»)) & 16'h0f0f;
wire [4:0] left,right;
assign left = bytesum[«12¦9»:8];
assign right = bytesum[«4¦1»:0];
assign cardinality = left «+¦-» right;
assign finished = cardinality == «11¦12»;
""",
    'lifo': """
reg [4:0] stack [0:3];
reg [2:0] depth;
reg reverse_mode;
reg [15:0] outword;
wire [4:0] offset;
assign offset = depth * «3¦2»;
always @(posedge clock) begin
    if (reset || start) begin
        stack[0] <= 0;
        depth <= «0¦1»;
        reverse_mode <= 0;
        outword <= 0;
    end else if (!reverse_mode) begin
        stack[depth] <= offset + «1¦2»;
        depth <= depth + «1¦2»;
        if (depth == «3¦2»)
            reverse_mode <= «1¦0»;
    end else if (depth > «0¦1») begin
        depth <= depth - «1¦2»;
        outword <= (outword << «4¦3») | stack[depth - 1];
    end
end
assign finished = reverse_mode && depth == «0¦1» && outword == 16'ha741;
""",
    'bridge': """
reg [2:0] credits;
reg [3:0] sent, consumed;
reg [2:0] inflight;
wire accept,reply;
assign accept = sent < «12¦11» && credits != 0;
assign reply = «inflight[2]¦inflight[2] && inflight[1]»;
always @(posedge clock) begin
    if (reset || start) begin
        credits <= «3¦0»;
        sent <= 0;
        consumed <= 0;
        inflight <= 0;
    end else begin
        inflight <= {inflight[1:0],«accept¦1'b0»};
        if (accept) sent <= sent + «1¦2»;
        if (reply) consumed <= consumed + «1¦2»;
        case ({accept,reply})
            2'b10: credits <= credits - «1¦0»;
            2'b01: credits <= credits + «1¦0»;
            default: credits <= credits;
        endcase
    end
end
assign finished = consumed == «12¦13» &&
                  credits == «3¦2» && inflight == 0;
""",
}
