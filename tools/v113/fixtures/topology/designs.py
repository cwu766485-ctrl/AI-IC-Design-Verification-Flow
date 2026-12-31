"""Independent functional models and paired RTL sources for the frozen selection."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Design:
    name: str
    inputs: tuple
    outputs: tuple
    rtl: str
    mutations: tuple
    specification: str
    model: Callable
    directed: tuple


def frame_model(rows):
    payload = []
    checksum = 0
    for reset, valid, start, stop, octet in rows:
        commit = 0
        if reset:
            payload.clear()
            checksum = 0
        elif valid:
            if start:
                payload = [octet]
            elif payload:
                payload.append(octet)
                if stop:
                    commit = 1
                    checksum = sum(payload) % 256
                    payload.clear()
        yield commit, checksum, int(bool(payload))


FRAME = Design(
    "packet_annotator",
    (("clear", 1), ("valid_octet", 1), ("first_octet", 1), ("last_octet", 1), ("octet", 8)),
    (("commit", 1), ("checksum", 8), ("in_frame", 1)),
    """
reg [7:0] running_sum;
always @(posedge tick) begin
    if (clear) begin
        {commit, checksum, in_frame, running_sum} <= 0;
    end else begin
        commit <= 0;
        if (valid_octet) begin
            if (first_octet) begin
                running_sum <= octet;
                in_frame <= 1;
            end else if (in_frame) begin
                if (last_octet) begin
                    checksum <= running_sum + octet;
                    in_frame <= 0;
                    commit <= 1;
                end else begin
                    running_sum <= running_sum + octet;
                end
            end
        end
    end
end
""",
    (
        ("running_sum <= octet;", "running_sum <= in_frame ? running_sum + octet : octet;"),
        ("checksum <= running_sum + octet;", "checksum <= running_sum;"),
    ),
    """Synchronous clear zeros every output and discards any partial packet. On an edge with valid_octet and first_octet, start a packet with octet as its first payload byte, discarding any partial packet. This start rule also applies when last_octet is asserted. A valid non-first octet is ignored outside a packet. Inside a packet it joins the payload and, if last_octet is asserted, ends the packet. The ending edge pulses commit and publishes the sum of all payload bytes modulo 256. Other edges deassert commit and hold checksum. in_frame reflects whether a packet is open after the edge.""",
    frame_model,
    (
        ((1, 1, 0, 13), (1, 0, 0, 29), (0, 0, 1, 99), (1, 1, 0, 240), (1, 0, 1, 99)),
        ((1, 1, 1, 45), (1, 1, 1, 201), (1, 0, 0, 100), (1, 0, 1, 43), (1, 0, 1, 10)),
        ((1, 0, 1, 99), (1, 1, 0, 219), (1, 0, 0, 47), (1, 1, 0, 7), (0, 1, 1, 10),
         (1, 0, 0, 221), (1, 0, 1, 53)),
    ),
)


def median_model(rows):
    median = span = 0
    for reset, sample, alpha, beta, gamma in rows:
        if reset:
            median = span = 0
        elif sample:
            low, median, high = sorted((alpha, beta, gamma))
            span = high - low
        yield median, span


MEDIAN = Design(
    "triplet_ranker",
    (("clear", 1), ("sample", 1), ("alpha", 6), ("beta", 6), ("gamma", 6)),
    (("median", 6), ("span", 6)),
    """
wire [5:0] low_pair = alpha < beta ? alpha : beta;
wire [5:0] high_pair = alpha < beta ? beta : alpha;
always @(posedge tick) begin
    if (clear) begin
        {median, span} <= 0;
    end else if (sample) begin
        if (gamma < low_pair) begin
            median <= low_pair;
            span <= high_pair - gamma;
        end else if (gamma > high_pair) begin
            median <= high_pair;
            span <= gamma - low_pair;
        end else begin
            median <= gamma;
            span <= high_pair - low_pair;
        end
    end
end
""",
    (
        ("median <= high_pair;", "median <= low_pair;"),
        ("span <= high_pair - gamma;", "span <= high_pair - low_pair;"),
    ),
    """Synchronous clear zeros both outputs. With sample high on another rising edge, order the three unsigned input values and store the middle value in median. Store the difference between the greatest and least values in span. Equal values count individually when ordering. With sample low, both outputs hold.""",
    median_model,
    (
        ((1, 1, 17, 40), (1, 32, 41, 8), (0, 63, 0, 33), (1, 21, 21, 19)),
        ((1, 63, 0, 60), (1, 13, 21, 55), (1, 39, 4, 1), (1, 20, 20, 20)),
        ((1, 8, 31, 2), (1, 30, 8, 37), (1, 3, 39, 10), (0, 20, 1, 5), (1, 40, 63, 40)),
    ),
)


def mac_model(rows):
    def signed(raw, bits):
        return raw if raw < (1 << (bits - 1)) else raw - (1 << bits)

    terms = []
    result = 0
    for reset, capture, flush, sample, weight in rows:
        ready = 0
        if reset:
            terms.clear()
            result = 0
        else:
            if capture:
                terms.append(signed(sample, 5) * signed(weight, 4))
            if flush:
                result = sum(terms) % 1024
                terms.clear()
                ready = 1
        yield ready, result


MAC = Design(
    "coefficient_integrator",
    (("clear", 1), ("capture", 1), ("flush_block", 1), ("sample_code", 5), ("weight_code", 4)),
    (("block_ready", 1), ("block_value", 10)),
    """
reg [9:0] accumulator;
wire signed [8:0] product = $signed(sample_code) * $signed(weight_code);
wire [9:0] contribution = {{1{product[8]}}, product};
wire [9:0] advanced = accumulator + (capture ? contribution : 10'd0);
always @(posedge tick) begin
    if (clear) begin
        {block_ready, block_value, accumulator} <= 0;
    end else begin
        block_ready <= flush_block;
        if (flush_block) begin
            block_value <= advanced;
            accumulator <= 0;
        end else begin
            accumulator <= advanced;
        end
    end
end
""",
    (
        ("{{1{product[8]}}, product}", "{1'b0, product}"),
        ("block_value <= advanced;", "block_value <= accumulator;"),
    ),
    """Each edge with capture adds the product of sample_code and weight_code to a block total. Interpret both fields as two's-complement values. flush_block publishes that total modulo 1024, pulses block_ready and starts a new empty block. If both controls are asserted, the current product goes into the block being published. An empty block publishes zero. Edges without flush_block deassert block_ready and hold block_value. Synchronous clear discards the current block and zeros the outputs.""",
    mac_model,
    (
        ((1, 0, 3, 9), (0, 1, 0, 0), (1, 1, 6, 7), (0, 1, 10, 13)),
        ((1, 1, 18, 5), (1, 0, 16, 8), (1, 0, 4, 15), (0, 1, 8, 6)),
        ((0, 1, 4, 2), (1, 0, 9, 13), (0, 0, 31, 8), (1, 0, 14, 9), (1, 1, 11, 2)),
    ),
)


def arbiter_model(rows):
    ordering = [0, 1, 2, 3]
    last = 0
    for reset, accept, requests in rows:
        grant = 0
        if reset:
            ordering = [0, 1, 2, 3]
            last = 0
        elif accept:
            for offset, lane in enumerate(ordering):
                if requests & (1 << lane):
                    grant, last = 1 << lane, lane
                    ordering = ordering[offset + 1:] + ordering[:offset + 1]
                    break
        yield grant, last


ARBITER = Design(
    "fair_dispatch",
    (("clear", 1), ("accept_slot", 1), ("requests", 4)),
    (("grant", 4), ("last_lane", 2)),
    """
reg [1:0] cursor;
reg [1:0] lane;
reg [1:0] selected;
reg found;
integer hop;
always @* begin
    selected = cursor;
    found = 0;
    for (hop = 0; hop < 4; hop = hop + 1) begin
        lane = cursor + hop[1:0];
        if (!found && requests[lane]) begin
            found = 1;
            selected = lane;
        end
    end
end
always @(posedge tick) begin
    if (clear) begin
        {grant, last_lane, cursor} <= 0;
    end else begin
        grant <= 0;
        if (accept_slot && found) begin
            grant <= 4'b0001 << selected;
            last_lane <= selected;
            cursor <= selected + 2'd1;
        end
    end
end
""",
    (
        ("cursor <= selected + 2'd1;", "cursor <= cursor + 2'd1;"),
        ("last_lane <= selected;", "last_lane <= cursor;"),
    ),
    """Synchronous clear zeros the outputs and restores priority to lane 0. On an edge with accept_slot and any requests bit set, inspect the four lanes in cyclic ascending order beginning with the current priority. grant pulses as a one-hot mask of the first requested lane and last_lane records its index. For the next acceptable edge, priority starts after the granted lane modulo four. An edge without an accepted grant clears grant and preserves both last_lane and the priority.""",
    arbiter_model,
    (
        ((1, 4), (1, 11), (1, 15), (1, 15), (0, 4), (1, 5), (1, 0)),
        ((1, 8), (1, 10), (0, 15), (1, 15), (1, 2), (1, 5)),
        ((0, 8), (1, 0), (1, 2), (1, 13), (1, 12), (1, 13), (1, 3)),
    ),
)


def memory_model(rows):
    contents = {}
    response = 0
    shadow = 0
    for reset, write, read, put_address, get_address, data in rows:
        if reset:
            contents.clear()
            response = shadow = 0
        else:
            if read:
                response = contents.get(get_address, 0)
                shadow = int(get_address in contents)
            if write:
                contents[put_address] = data
        yield response, shadow


MEMORY = Design(
    "history_store",
    (("clear", 1), ("write_enable", 1), ("read_enable", 1), ("write_address", 3),
     ("read_address", 3), ("write_data", 8)),
    (("read_data", 8), ("read_known", 1)),
    """
reg [7:0] memory [0:7];
reg [7:0] initialized;
wire collision = write_enable && write_address == read_address;
always @(posedge tick) begin
    if (clear) begin
        {read_data, read_known, initialized} <= 0;
    end else begin
        if (read_enable) begin
            read_data <= initialized[read_address] ? memory[read_address] : 8'd0;
            read_known <= initialized[read_address];
        end
        if (write_enable) begin
            memory[write_address] <= write_data;
            initialized[write_address] <= 1;
        end
    end
end
""",
    (
        ("read_data <= initialized[read_address] ? memory[read_address] : 8'd0;",
         "read_data <= collision ? write_data : initialized[read_address] ? memory[read_address] : 8'd0;"),
        ("read_known <= initialized[read_address];", "read_known <= initialized[write_address];"),
    ),
    """This synchronous register file tracks the validity of eight bytes. clear invalidates all addresses and zeros read_data and read_known. write_enable stores write_data and marks write_address valid. read_enable records the pre-edge validity and byte at read_address in read_known and read_data, returning zero for an invalid entry. Reads and writes can occur together. A same-address read returns the old entry. When read_enable is low both outputs hold.""",
    memory_model,
    (
        ((1, 1, 4, 4, 45), (0, 1, 5, 4, 19), (1, 1, 4, 4, 21), (0, 1, 4, 5, 28)),
        ((1, 1, 7, 7, 251), (0, 1, 0, 7, 0), (1, 0, 0, 7, 0), (0, 1, 7, 0, 10)),
        ((0, 1, 2, 2, 16), (1, 0, 3, 7, 33), (1, 1, 3, 3, 170), (1, 1, 3, 3, 15),
         (0, 1, 4, 3, 31)),
    ),
)


def carrier_model(rows):
    trajectory = (0, 1, 2, 3, 4, 5, 6, 7, 6, 5, 4, 3, 2, 1)
    position = 0
    strobe = 0
    for reset, run, threshold in rows:
        if reset:
            position = strobe = 0
        elif run:
            position = (position + 1) % len(trajectory)
            strobe = int(trajectory[position] < threshold)
        yield trajectory[position], strobe


CARRIER = Design(
    "triangle_carrier",
    (("clear", 1), ("advance", 1), ("threshold", 3)),
    (("phase", 3), ("drive", 1)),
    """
reg falling;
reg [2:0] next_phase;
always @* begin
    if (falling) begin
        next_phase = phase - 3'd1;
    end else begin
        next_phase = phase + 3'd1;
    end
end
always @(posedge tick) begin
    if (clear) begin
        {phase, drive, falling} <= 0;
    end else if (advance) begin
        phase <= next_phase;
        drive <= next_phase < threshold;
        if (next_phase == 7) falling <= 1;
        if (next_phase == 0) falling <= 0;
    end
end
""",
    (
        ("drive <= next_phase < threshold;", "drive <= next_phase <= threshold;"),
        ("if (next_phase == 7) falling <= 1;", "if (phase == 7) falling <= 1;"),
    ),
    """Synchronous clear zeros phase and drive and restarts the carrier. The successive phase values on advance edges are 1 through 7, then 6 down through 0, and the cycle repeats without duplicating either endpoint. drive equals one when the resulting phase is strictly below threshold on an advance edge. Without advance both outputs hold.""",
    carrier_model,
    (
        ((1, 1), (1, 7), (1, 2), (1, 3), (0, 6), (1, 4), (1, 6), (1, 7), (1, 7),
         (1, 5), (0, 0), (1, 1)),
        ((0, 0), (1, 2), (1, 2), (1, 7), (1, 5), (1, 0), (0, 5), (1, 2),
         (1, 6), (1, 4), (1, 4), (1, 1), (1, 2)),
        ((1, 7), (1, 1), (1, 3), (1, 4), (1, 3), (1, 7), (1, 1), (0, 5), (1, 6),
         (1, 5), (1, 1), (1, 0), (1, 2), (1, 4), (1, 7), (1, 0), (1, 1)),
    ),
)


def debounce_model(rows):
    filtered = 0
    recent = []
    for reset, enable, raw in rows:
        flipped = 0
        if reset:
            filtered = 0
            recent.clear()
        elif enable:
            recent.append(raw)
            if len(recent) > 4:
                recent.pop(0)
            agreement = 3 if raw else 4
            if (filtered != raw and len(recent) >= agreement
                    and all(value == raw for value in recent[-agreement:])):
                filtered = raw
                flipped = 1
        yield filtered, flipped


DEBOUNCE = Design(
    "contact_filter",
    (("clear", 1), ("sample_enable", 1), ("raw_contact", 1)),
    (("stable_contact", 1), ("transition", 1)),
    """
reg [1:0] mismatches;
always @(posedge tick) begin
    if (clear) begin
        {stable_contact, transition, mismatches} <= 0;
    end else begin
        transition <= 0;
        if (sample_enable) begin
            if (raw_contact == stable_contact) begin
                mismatches <= 0;
            end else if ((raw_contact && mismatches == 2) ||
                         (!raw_contact && mismatches == 3)) begin
                stable_contact <= raw_contact;
                transition <= 1;
                mismatches <= 0;
            end else begin
                mismatches <= mismatches + 1'b1;
            end
        end
    end
end
""",
    (
        ("raw_contact && mismatches == 2", "raw_contact && mismatches == 1"),
        ("if (raw_contact == stable_contact) begin\n                mismatches <= 0;",
         "if (raw_contact == stable_contact) begin\n                mismatches <= mismatches;"),
    ),
    """Synchronous clear sets stable_contact low and deasserts transition. A rising edge with sample_enable accepts a raw_contact sample. Change from low to high after three consecutive accepted high samples and from high to low after four consecutive accepted low samples. A sample agreeing with the stable value breaks the run. Edges without sample_enable preserve any partial run. transition pulses on a stable value change and is zero on all other edges.""",
    debounce_model,
    (
        ((1, 1), (1, 0), (1, 1), (0, 0), (1, 1), (1, 0), (1, 1), (1, 1), (1, 1),
         (1, 0), (1, 0), (1, 1), (1, 0), (0, 1), (1, 0), (1, 0), (1, 0)),
        ((0, 1), (1, 1), (1, 1), (1, 0), (0, 1), (1, 1), (1, 1), (1, 1), (1, 0),
         (1, 1), (1, 0), (1, 0), (1, 0), (1, 0)),
        ((1, 1), (1, 1), (1, 0), (1, 1), (1, 1), (0, 0), (1, 0), (1, 1), (0, 0),
         (1, 1), (1, 1), (1, 0), (1, 0), (1, 0), (0, 1), (1, 0)),
    ),
)


def decimal_model(rows):
    last = 0
    for reset, add, left, right, carry in rows:
        status = 0
        if reset:
            last = 0
        elif add:
            left_digits = divmod(left, 16)
            right_digits = divmod(right, 16)
            if max(left_digits + right_digits) > 9:
                status = 2
            else:
                total = 10 * (left_digits[0] + right_digits[0]) + left_digits[1] + right_digits[1] + carry
                hundreds, low_digits = divmod(total, 100)
                tens, ones = divmod(low_digits, 10)
                last = 16 * tens + ones
                status = 1 if hundreds else 0
        yield last, status


DECIMAL = Design(
    "decimal_ticket_total",
    (("clear", 1), ("add_ticket", 1), ("left_ticket", 8), ("right_ticket", 8), ("extra_unit", 1)),
    (("encoded_total", 8), ("status", 2)),
    """
wire invalid_digit = left_ticket[7:4] > 9 || left_ticket[3:0] > 9
                  || right_ticket[7:4] > 9 || right_ticket[3:0] > 9;
wire [4:0] ones_sum = {1'b0,left_ticket[3:0]} + {1'b0,right_ticket[3:0]} + extra_unit;
wire ones_carry = ones_sum >= 5'd10;
wire [4:0] tens_sum = {1'b0,left_ticket[7:4]} + {1'b0,right_ticket[7:4]} + ones_carry;
wire tens_carry = tens_sum >= 5'd10;
wire [3:0] ones = ones_carry ? ones_sum - 5'd10 : ones_sum;
wire [3:0] tens = tens_carry ? tens_sum - 5'd10 : tens_sum;
always @(posedge tick) begin
    if (clear) begin
        {encoded_total, status} <= 0;
    end else begin
        status <= 0;
        if (add_ticket) begin
            if (invalid_digit) begin
                status <= 2'b10;
            end else begin
                encoded_total <= {tens, ones};
                status <= {1'b0, tens_carry};
            end
        end
    end
end
""",
    (
        ("ones_sum >= 5'd10", "ones_sum > 5'd10"),
        ("+ ones_carry;", "+ extra_unit;"),
    ),
    """The two ticket fields each encode decimal tens in the high nibble and ones in the low nibble. On a rising edge with add_ticket and valid digits, add the two values and extra_unit, write the low two decimal digits in the same encoding, and set status to one if a hundred carries out and zero otherwise. A digit above nine sets status to two and leaves encoded_total unchanged. An edge without add_ticket clears status and holds encoded_total. Synchronous clear zeros both outputs.""",
    decimal_model,
    (
        ((1, 0x47, 0x62, 1), (1, 0x07, 0x09, 0), (1, 0x90, 0x00, 1), (1, 0xAB, 0x03, 0)),
        ((1, 0x84, 0x16, 0), (1, 0x48, 0x27, 0), (0, 0x65, 0x97, 1), (1, 0x22, 0x65, 1)),
        ((1, 0x00, 0x00, 0), (1, 0x09, 0x51, 0), (1, 0x33, 0x39, 0),
         (1, 0x99, 0x99, 1), (1, 0x99, 0x9F, 1)),
    ),
)


def interleave_model(rows):
    previous_fall = None
    combined = 0
    for reset, capture, enable, early, late in rows:
        published = 0
        if reset:
            combined = 0
        elif capture and previous_fall is not None:
            combined = 16 * previous_fall + early
            published = 1
        yield published, combined
        previous_fall = late if not reset and enable else None


INTERLEAVE = Design(
    "split_edge_assembler",
    (("clear", 1), ("capture_rise", 1), ("capture_fall", 1), ("rise_lane", 4), ("fall_lane", 4)),
    (("assembled", 1), ("pair_data", 8)),
    """
reg seen_fall;
reg [3:0] falling_nibble;
always @(negedge tick) begin
    if (clear) begin
        {seen_fall, falling_nibble} <= 0;
    end else begin
        seen_fall <= capture_fall;
        if (capture_fall) falling_nibble <= fall_lane;
    end
end
always @(posedge tick) begin
    if (clear) begin
        {assembled, pair_data} <= 0;
    end else begin
        assembled <= capture_rise && seen_fall;
        if (capture_rise && seen_fall)
            pair_data <= {falling_nibble,rise_lane};
    end
end
""",
    (
        ("seen_fall <= capture_fall;", "seen_fall <= seen_fall || capture_fall;"),
        ("pair_data <= {falling_nibble,rise_lane};", "pair_data <= {fall_lane,rise_lane};"),
    ),
    """Clear is sampled on each edge and zeros the registers that belong to that edge. A falling edge with capture_fall records fall_lane as a valid nibble. A falling edge without capture_fall invalidates the saved nibble. On a rising edge with capture_rise and a valid nibble from the immediately preceding falling edge, pulse assembled and publish the saved nibble over the current rise_lane in pair_data. A rising edge without a valid pair deasserts assembled and holds pair_data. A rising clear zeros both outputs.""",
    interleave_model,
    (
        ((1, 1, 2, 4), (1, 0, 5, 13), (1, 0, 10, 15), (0, 1, 3, 9), (1, 0, 1, 6)),
        ((0, 1, 8, 10), (1, 1, 2, 7), (1, 0, 4, 11), (1, 0, 2, 1), (0, 0, 8, 8)),
        ((1, 0, 5, 4), (0, 1, 0, 13), (1, 0, 4, 6), (0, 0, 1, 3), (1, 1, 4, 5),
         (1, 0, 12, 3), (1, 0, 9, 12)),
    ),
)


DESIGNS = (FRAME, MEDIAN, MAC, ARBITER, MEMORY, CARRIER, DEBOUNCE, DECIMAL, INTERLEAVE)
