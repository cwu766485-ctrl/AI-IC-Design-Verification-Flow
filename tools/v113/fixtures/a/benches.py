"""Protocol reference models and independent SystemVerilog stimuli."""
from random import Random

HEADER = '`timescale 1ns/1ps\nmodule tb; integer i=0; reg clk=0; always #5 clk=~clk;\n'
TAIL = '$finish(0); end\ninitial #25000000 $fatal(1,"fixture timeout");\nendmodule\n'
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'

SPECS = {
    'serial_init': '''The slave transfers 32-bit frames least significant bit first. Bit 6 of
its status acknowledges reception while the slave is waiting for initialization,
including the frame carrying the initialization command (low byte 1). This
command is consumed by the slave. After initialization, an ordinary frame is
made available on the receive interface and is held until acknowledged. While
a frame is pending, the receive-ready status is clear and the pending word is
preserved. The master samples status just before the corresponding SCK edge.''',
    'camera_raster': '''The LCD raster has a 524-line field for the default 800×480
panel. Its first four lines assert vertical sync. A 40-line back porch then
covers the incoming camera's vertical blanking before the 480 active rows.
Horizontal timings are parameterized. Display data is blank outside the active
region. The data request coordinates are one pixel ahead of displayed data.
A camera FIELD transition re-aligns the next horizontal line to field line zero
when there is enough time for the input synchronizer before rollover.''',
}


def serial_init(seed, split):
    random = Random(seed)
    bench = [HEADER, f'''
reg reset=1, sck=0, select_n=1, mosi=0, ack=0;
wire miso, available;
wire [31:0] received;
reg [32:0] obs;
spi_slave dut(.clk(clk),.reset(reset),.SPI_SCK(sck),.SPI_SS(select_n),
    .SPI_MOSI(mosi),.SPI_MISO(miso),.wr_buffer_free(),.wr_en(1'b0),
    .wr_data(24'b0),.rd_data_available(available),.rd_ack(ack),.rd_data(received));
task frame(input [31:0] word, input integer low_cycles,high_cycles, gap);
    select_n=0;
    repeat (gap) @(negedge clk);
    for (integer bit_index=0;bit_index<32;bit_index=bit_index+1) begin
        mosi=word[bit_index];
        repeat (low_cycles) @(negedge clk);
        if (bit_index == 6) begin
            obs={{32'b0,miso}}; {OBS}
        end
        sck=1;
        repeat (high_cycles) @(negedge clk);
        sck=0;
    end
    select_n=1;
    repeat (gap) @(negedge clk);
    obs={{available,received}}; {OBS}
endtask
task restart;
    reset=1;
    repeat (4) @(negedge clk);
    reset=0;
    repeat (5) @(negedge clk);
endtask
task consume;
    ack=1;
    repeat (3) @(negedge clk);
    ack=0;
endtask
initial begin @(negedge clk);
''']
    expected = []
    ready, received, initialized = False, 0, False

    def frame(opcode):
        nonlocal ready, received, initialized
        word = random.getrandbits(24) << 8 | opcode
        low = random.randint(4+split, 7+2*split)
        high = random.randint(4, 8+split)
        gap = random.randint(4, 8+split)
        bench.append(f"frame(32'h{word:08x},{low},{high},{gap});\n")
        expected.append(int(not ready))
        if not initialized:
            initialized = opcode == 1
        elif not ready:
            ready, received = True, word
        expected.append((int(ready) << 32) | received)

    for attempt in range((2, 3, 5)[split]):
        bench.append('restart;\n')
        ready, received, initialized = False, 0, False
        for _ in range((1, 2, 3)[split]):
            frame(random.choice((0, 2, 3, 4, 5, 127, 254)))
        frame(1)
        frame(random.randrange(2, 256))
        if split or attempt:
            frame(random.randrange(2, 256))
        bench.append('consume;\n')
        ready = False
        frame(random.randrange(2, 256))
    return 'spi_slave', ['SPI_MISO','rd_data_available','rd_data'], ''.join(bench) + TAIL, expected


def camera_raster(seed, split):
    random = Random(seed)
    sync, back, active, total = ((10,46,800,1272), (3,8,15,34), (4,11,21,49))[split]
    bench = [HEADER, f'''
reg reset_n=0, field=0;
reg [23:0] pixel=0;
wire hs,vs,de;
wire [11:0] x,y;
wire [23:0] rgb;
wire [50:0] obs={{hs,vs,de,x,y,rgb}};
lcd_ctrl #(.H_SYNC({sync}),.H_BACK({back}),.H_DISP({active}),
    .H_TOTAL({total})) dut(.clk(clk),.rst_n(reset_n),.lcd_data(pixel),
    .sync_hs_in(1'b0),.sync_vs_in(field),.lcd_hs(hs),.lcd_vs(vs),
    .lcd_de(de),.lcd_rgb(rgb),.lcd_xpos(x),.lcd_ypos(y));
task reset_panel;
    reset_n=0; field=0;
    repeat (3) @(negedge clk);
    reset_n=1;
endtask
task advance(input integer ticks);
    repeat (ticks) @(negedge clk);
endtask
task sample(input [23:0] value);
    pixel=value; #1; {OBS}
endtask
initial begin @(negedge clk);
''']
    expected = []
    h = v = 0
    pending = False

    def reset():
        nonlocal h, v, pending
        h = v = 0
        pending = False
        bench.append('reset_panel;\n')

    def advance(ticks):
        nonlocal h, v, pending
        if ticks < 0:
            raise ValueError('checkpoints must move forward')
        if ticks:
            bench.append(f'advance({ticks});\n')
        lines, h = divmod(h+ticks, total)
        if pending and lines:
            v = lines-1
            pending = False
        else:
            v += lines
        v %= 524

    def sample():
        pixel = random.getrandbits(24)
        bench.append(f"sample(24'h{pixel:06x});\n")
        left = sync+back
        visible = 44 <= v < 524
        de = visible and left <= h < left+active
        request = visible and left-1 <= h < left+active-1
        x,y = (h-left+1,v-44) if request else (0,0)
        expected.append((((int(h>=sync)*2+int(v>=4))*2+int(de))<<48)
                        | (x<<36) | (y<<24) | (pixel if de else 0))

    def line(y):
        if h:
            advance(total-h)
        advance((y-v)%524*total)
        for x in sorted({0,sync-1,sync,sync+back-1,sync+back,
                         sync+back+random.randrange(1,active-1),sync+back+active-1,
                         sync+back+active,total-1}):
            advance(x-h)
            sample()

    reset()
    for y in ((0,3,4,26,27,40,43,44,45,49),
              (0,27,39,43,44,57,262,506,507,523,0),
              (0,27,31,43,44,73,503,505,507,522,523,0,26,43,44))[split]:
        line(y)
    if split:
        for _ in range(split):
            advance(total-h+6)
            bench.append('field=~field;\n')
            pending = True
            advance(total-h)
            sample()
            line(27)
            line(43)
            line(44)
    return 'lcd_ctrl', ['lcd_de','lcd_hs','lcd_vs','lcd_xpos','lcd_ypos','lcd_rgb'], ''.join(bench)+TAIL, expected

BUILDERS = {'serial_init': serial_init, 'camera_raster': camera_raster}

SPECS.update({
    'clip_transfer': '''The signed 18-bit activation computes the difference of the
magnitudes of input+1 and input−1, divided by two with a signed arithmetic
right shift. In the supported interior input domain, this saturates negative
inputs to −1 and positive inputs to +1, with zero mapping to zero. The test
keeps all intermediate magnitudes representable and verifies the encoded
18-bit output.''',
    'register_read': '''A register read starts with ASCII S, a register index byte,
and ASCII R. The response contains the four bytes for the selected input word,
least significant byte first. Each transmit strobe presents one value. The
consumer acknowledges each accepted byte. The registers carry different words,
and sequences include repeated and changed selections with varying timing.''',
    'shift_keys': '''Each PS/2 input event has a toggled event bit, independent press
or release state, and a scan code. The left and right shift keys combine as
one logical shift. A transition into shifted mode queues octal 74, and a
transition back to unshifted mode queues octal 72. Pressing another shift key
while shifted or releasing one while another still holds must not queue a mode
change. The driver begins by releasing both shift keys and consumes each
available output through the usual acknowledgement.''',
})


def clip_transfer(seed, split):
    random = Random(seed)
    bench = [HEADER, f'''
reg signed [17:0] value;
wire signed [17:0] obs;
eq2 dut(.X(value),.out(obs));
task sample(input integer operand);
    value=operand; @(negedge clk); {OBS}
endtask
initial begin
''']
    prescribed = ((0,1,-1,2,-2,13,-15), (-255,255,-256,256,0,-1,1,-2,2),
                  (-131070,131070,-131069,131069,-32768,32767,-1,0,1))[split]
    magnitudes = (43,4500,131070)
    domain = magnitudes[split]
    values = list(prescribed)+[random.randint(-domain,domain) for _ in range((15,25,50)[split])]
    expected = []
    for operand in values:
        bench.append(f'sample({operand});\n')
        sign = int(operand > 0) - int(operand < 0)
        expected.append(sign & ((1 << 18)-1))
    return 'eq2',['out'],''.join(bench)+TAIL,expected


def register_read(seed, split):
    random = Random(seed)
    count = (4,8,16)[split]
    bench = [HEADER, f'''
reg rst=1, rx_ready=0, tx_done=0;
reg [7:0] rx_value=0;
reg [{count-1}:0][3:0][7:0] register_values;
wire [7:0] tx_value;
wire tx_write;
wire [7:0] obs=tx_value;
uart_reg_if #(.NUM_REGISTERS({count}),.NUM_BYTES_PER_REG(4)) dut(
    .clock(clk),.srst(rst),.uart_rx_value(rx_value),.uart_rx_value_ready(rx_ready),
    .uart_tx_value(tx_value),.uart_tx_value_write(tx_write),.uart_tx_value_done(tx_done),
    .value_in(register_values),.value_out());
task send(input [7:0] value,input integer gap);
    rx_value=value; rx_ready=1;
    @(negedge clk); rx_ready=0;
    repeat (gap) @(negedge clk);
endtask
task get_word(input integer ack_gap);
    for (integer byte_index=0;byte_index<4;byte_index=byte_index+1) begin
        for (integer timeout_count=0; tx_write !== 1'b1 && timeout_count<16;
             timeout_count=timeout_count+1) @(negedge clk);
        if (tx_write !== 1'b1) $fatal(1,"missing response byte");
        {OBS}
        repeat (ack_gap) @(negedge clk);
        tx_done=1; @(negedge clk); tx_done=0;
    end
endtask
initial begin
''']
    words = [random.getrandbits(32) for _ in range(count)]
    for index,word in enumerate(words):
        bench.append(f"register_values[{index}]=32'h{word:08x};\n")
    bench.append('repeat (4) @(negedge clk); rst=0; repeat (3) @(negedge clk);\n')
    expected = []
    indices = [1,count-1,count-1,0]+[random.randrange(count) for _ in range((3,8,14)[split])]
    for index in indices:
        gap = random.randint(2,4+split)
        ack = random.randint(2,5+split)
        bench.append(f"send(8'h53,{gap}); send(8'd{index},{gap});\n")
        # Capture the first byte after the read command before delaying ACK.
        bench.append(f"rx_value=8'h52; rx_ready=1; @(negedge clk); rx_ready=0; get_word({ack});\n")
        expected.extend(words[index] >> (8*byte) & 255 for byte in range(4))
    return 'uart_reg_if',['uart_tx_value','uart_tx_value_write'],''.join(bench)+TAIL,expected


def shift_keys(seed, split):
    random = Random(seed)
    bench = [HEADER, f'''
reg [10:0] key=0;
reg ack=0;
wire ready;
wire [6:0] character;
wire [7:0] obs={{ready,(ready ? character : 7'b0)}};
keyboard dut(.clk(clk),.ps2_key(key),.key_was_processed(ack),
    .kbd_read_strobe(ready),.kbd_char_out(character));
task change(input [7:0] code,input pressed,input integer cycles);
    key={{~key[10],pressed,1'b0,code}};
    repeat (cycles) @(negedge clk);
endtask
task check_output(input integer gap);
    {OBS}
    if (ready) begin
        ack=1; @(negedge clk); ack=0;
    end
    repeat (gap) @(negedge clk);
endtask
initial begin
repeat (4) @(negedge clk);
change(8'h12,0,4); change(8'h59,0,4);
''']
    expected = []
    held = [False,False]

    def event(key, pressed):
        previous = any(held)
        held[key] = pressed
        gap = random.randint(4,6+split)
        bench.append(f"change(8'h{(0x12,0x59)[key]:02x},{int(pressed)},{gap}); check_output({gap});\n")
        active = any(held)
        expected.append(0 if active == previous else (128 | (0o74 if active else 0o72)))

    for run in range((3,5,10)[split]):
        key = (run+split)%2
        event(key,True)
        if split and (run%2 or split==2):
            event(key,True)
        event(1-key,True)
        if run%3==0:
            event(1-key,False)
            event(key,False)
        else:
            event(key,False)
            event(1-key,False)
    return 'keyboard',['kbd_read_strobe','kbd_char_out'],''.join(bench)+TAIL,expected


BUILDERS.update(clip_transfer=clip_transfer,register_read=register_read,shift_keys=shift_keys)
