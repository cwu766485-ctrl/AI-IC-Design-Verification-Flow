"""Synthetic stimuli and independent behavioral expectations for frozen RTL pairs."""
from random import Random

HEADER = "`timescale 1ns/1ps\nmodule tb; integer i=0; reg clk=0; always #5 clk=~clk;\n"
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'
TAIL = '$finish(0); end\ninitial #100000000 $fatal(1,"testbench timeout");\nendmodule\n'

SPECS = {
    'pixel': '''The text display reads the requested character row and selects one of eight
pixels per character. The pixel index proceeds modulo eight at both clock
resolutions. Character and attribute bytes enter separately. After the
pixel pipeline, a set glyph bit selects the foreground color from the
low attribute nibble and a clear bit selects the high nibble. Sync blanks
the output. The bench provides a synthetic character ROM image.''',
    'serial': '''The UART packet receiver uses 8N1 at 9600 baud with a 12 MHz host clock.
A length byte of zero requests a one-byte response containing 1. A complete
packet with an unrecognized type returns eight bytes. Its first four bytes
are 8, 0, 0, 1 and the remaining four are the most recent received data
bytes in reverse arrival order. The byte framing and existing packet
format remain consistent across idle gaps.''',
    'lcd': '''The LCD status register at FF41 exposes its mode in bits 1:0.
With display control bit 7 cleared, the stable idle mode is 0. When enabled
and waiting for vertical blank to begin, the idle mode is 1. The mode
reflects changes after the device observes the new LCD enable setting.
Preserve reset and read/write access to neighboring display registers.''',
    'mux': '''This vector register write multiplexer has nine sources. A one-hot selector
chooses the matching source and forwards its write enables, lane mask,
address and data. No source or any unsupported selection must disable all
write enables and clear the write mask. Address and data are unspecified
when selection is invalid. The bench encodes unknown write control values
as a distinct result and samples two words of the selected write data.''',
    'bus': '''The memory bridge accepts a request when the core request and ack are high.
Once an AHB access is in the data phase, queued requests stay pending while
HREADY is low. A completed AHB error responds with a core error. A queued
request cannot start during an error response and must still be issued in
the next address phase. Preserve the queued request address and bus size.
The bench distinguishes address transfers from idle phases.''',
    'join': '''The ready/valid join uses a mask to select channels. A nonempty selection
produces valid only when every selected channel is valid. Empty selection
produces no transaction even with other valid inputs. A channel is ready
when it is selected, the consumer is ready, and every other selected
channel has valid asserted. The bench covers both documented empty-mask
configurations and multiple channel counts.''',
}


def pixel(seed, split):
    rng = Random(seed)
    lines = [HEADER, f'''
reg [4:0] phase=0, row=0;
reg high_res=0, thin=0, fetch_character=0, fetch_attribute=0, fetch_glyph=0;
reg active=1, sync_blank=0;
reg [7:0] data=0;
wire [3:0] obs, video;
assign obs=video;
fixture_font font();
cga_pixel dut(.clk(clk), .clk_seq(phase), .hres_mode(high_res), .grph_mode(1'b0),
 .bw_mode(1'b0), .mode_640(1'b0), .tandy_16_mode(1'b0), .thin_font(thin),
 .vram_data(data), .vram_read_char(fetch_character), .vram_read_att(fetch_attribute),
 .disp_pipeline(1'b1), .charrom_read(fetch_glyph), .display_enable(1'b1),
 .cursor(1'b0), .row_addr(row), .blink_enabled(1'b0), .blink(1'b0),
 .hsync(sync_blank), .vsync(1'b0), .video_enabled(active), .cga_color_reg(8'h00), .video(video));
task prepare(input [7:0] name, attr, input [2:0] line, input bank, mode); begin
 data=name; row={{2'b00,line}}; thin=bank; high_res=mode; sync_blank=0;
 fetch_character=1; @(negedge clk); fetch_character=0;
 data=attr; fetch_attribute=1; fetch_glyph=1;
 @(negedge clk); fetch_attribute=0; fetch_glyph=0;
 repeat(3) @(negedge clk);
end endtask
task step(input [4:0] next_phase, input blank, enable); begin
 phase=next_phase; sync_blank=blank; active=enable;
 @(negedge clk); #1;
 {OBS}
end endtask
initial begin
 repeat(4) @(negedge clk);
''']
    expected = []
    for trial in range((4, 8, 13)[split]):
        mode = (trial + split) & 1
        bank = rng.randrange(2)
        char = rng.randrange(256)
        row = rng.randrange(8)
        first, second = rng.sample(range(16), 2)
        address = (1-bank)*2048 + char*8 + row
        dots = (29*address ^ (address >> 3) ^ (address >> 7)) & 255
        phases = list(range(32)) if split == 0 else rng.sample(range(32), 32)
        lines.append(f'prepare({char},8\'h{first*16+second:02x},{row},{bank},{mode});\n')
        for j, phase in enumerate(phases):
            blank = int(j % (13 + split) == 12)
            enable = int(j % (17 + split) != 16)
            index = ((phase >> (1 if mode else 2)) + (6 if mode else 7)) & 7
            bit = (dots >> (7-index)) & 1
            expected.append(0 if blank or not enable else second if bit else first)
            lines.append(f'step({phase},{blank},{enable});\n')
    font = '''module fixture_font;
integer file, address, value;
initial begin
 file=$fopen("cga.hex","w");
 if (file == 0) $fatal(1,"font file unavailable");
 for (address=0; address<4096; address=address+1) begin
  value=(29*address ^ (address>>3) ^ (address>>7)) & 255;
  $fdisplay(file,"%02x",value[7:0]);
 end
 $fclose(file);
end
endmodule
'''
    return 'cga_pixel', ['video'], ''.join(lines) + TAIL + font, expected


def serial(seed, split):
    rng = Random(seed)
    lines = [HEADER, f'''
localparam BIT_CYCLES=1250;
reg rx=1;
wire tx_serial;
reg [7:0] observed_byte;
wire [7:0] obs=observed_byte;
integer b;
uart_comm dut(.sys_clk(clk), .rx_serial(rx), .tx_serial(tx_serial));
task send(input [7:0] value, input integer gap); integer n; begin
 rx=0; repeat(BIT_CYCLES) @(negedge clk);
 for (n=0;n<8;n=n+1) begin
  rx=value[n]; repeat(BIT_CYCLES) @(negedge clk);
 end
 rx=1; repeat(BIT_CYCLES+gap) @(negedge clk);
end endtask
always @(negedge tx_serial) begin
 repeat(BIT_CYCLES+BIT_CYCLES/2) @(negedge clk);
 for (b=0;b<8;b=b+1) begin
  observed_byte[b]=tx_serial;
  repeat(BIT_CYCLES) @(negedge clk);
 end
 {OBS}
end
initial begin
 repeat(16) @(negedge clk);
''']
    expected = []
    for trial in range((3, 4, 6)[split]):
        if trial == 0 or (trial+split)%4 == 0:
            lines.append(f'send(0,{rng.randrange(31, 210)}); repeat(16000) @(negedge clk);\n')
            expected.append(1)
        length = rng.randrange(8, 10 + split)
        packet = [length, rng.randrange(256), rng.randrange(256), rng.randrange(1, 256)]
        packet.extend(rng.randrange(1, 256) for _ in range(length-4))
        for value in packet:
            lines.append(f'send(8\'h{value:02x},{rng.randrange(50, 200)});\n')
        lines.append(f'repeat({115000+rng.randrange(9000)}) @(negedge clk);\n')
        expected.extend([8, 0, 0, 1, *packet[-4:][::-1]])
    return 'uart_comm', ['tx_serial'], ''.join(lines) + TAIL, expected


def lcd(seed, split):
    rng = Random(seed)
    lines = [HEADER, f'''
reg rst=1, wr=0;
reg [15:0] addr=16'hff41;
reg [7:0] data=0;
wire [7:0] mmio_dout;
wire [7:0] obs=(addr==16'hff41) ? {{6'b0,mmio_dout[1:0]}} : mmio_dout;
ppu dut(.clk(clk), .rst(rst), .mmio_a(addr), .mmio_dout(mmio_dout),
 .mmio_din(data), .mmio_rd(!wr), .mmio_wr(wr), .vram_din(8'h0), .oam_din(8'h0),
 .int_vblank_ack(1'b0), .int_lcdc_ack(1'b0));
task write_byte(input [15:0] a, input [7:0] d); begin
 addr=a; data=d; wr=1; @(negedge clk); wr=0;
end endtask
task sample(input [15:0] a, input integer settle); begin
 addr=a; repeat(settle) @(negedge clk); #1; {OBS}
end endtask
initial begin
 repeat(4) @(negedge clk);
''']
    expected = []
    registers = {0xff40: 0, 0xff42: 0, 0xff43: 0, 0xff45: 0, 0xff47: 252}
    registers_reset = registers.copy()

    def read(address=0xff41, cycles=None):
        delay = rng.randrange(1, 7 + 6*split) if cycles is None else cycles
        lines.append(f"sample(16'h{address:04x},{delay}); @(negedge clk);\n")
        observed = (registers[0xff40] >> 7) if address == 0xff41 else registers.get(address, 255)
        expected.append(observed)

    for trial in range((8, 14, 25)[split]):
        if trial % 6 == 0:
            lines.append('rst=1; repeat(3) @(negedge clk); rst=0;\n')
            registers = registers_reset.copy()
            read()
        for address in rng.sample(tuple(registers), 2):
            value = rng.getrandbits(8)
            registers[address] = value
            lines.append(f"write_byte(16'h{address:04x},8'h{value:02x});\n")
            read(address)
        if trial % 3 != 2:
            value = (128 if (trial+split)%2 else 0) | rng.getrandbits(7)
            registers[0xff40] = value
            lines.append(f"write_byte(16'hff40,8'h{value:02x});\n")
        read(cycles=1)
        read()
        read(0xff40)
        if trial % 5 == 2:
            read(0xff4f)
    return 'ppu', ['mmio_dout'], ''.join(lines) + TAIL, expected


def mux(seed, split):
    rng = Random(seed)
    declarations = []
    ports = []
    for n in range(9):
        declarations.append(f'reg [3:0] en{n}=0; reg [63:0] mask{n}=0; '
                            f'reg [9:0] addr{n}=0; reg [2047:0] data{n}=0;\n')
        for port, signal in [('en','en'),('mask','mask'),('addr','addr'),('data','data')]:
            ports.append(f'.port{n}_wr_{port}({signal}{n})')
    lines = [HEADER, *declarations, f'''
reg [15:0] select=0;
wire [3:0] en_out;
wire [63:0] mask_out;
wire [9:0] addr_out;
wire [2047:0] data_out;
wire valid_select = (^select === 1'bx) ? 1'b0 :
 ((select!=0) && ((select & (select-1'b1))==0) && (select<16'h200));
wire control_known=(^{{en_out,mask_out}} !== 1'bx);
wire [142:0] obs={{control_known,(control_known ? {{en_out,mask_out}} : 68'b0),
 (valid_select ? {{addr_out,data_out[2047:2016],data_out[31:0]}} : 74'b0)}};
wr_port_mux_9to1 dut(.wr_port_select(select), .muxed_port_wr_en(en_out),
 .muxed_port_wr_mask(mask_out), .muxed_port_wr_addr(addr_out),
 .muxed_port_wr_data(data_out), {', '.join(ports)});
task observe(input [15:0] selection); begin
 select=selection; #2; {OBS}
end endtask
initial begin #3;
''']
    expected = []
    for group in range((4, 8, 12)[split]):
        payloads = []
        for n in range(9):
            en, mask, addr, data = (rng.getrandbits(width) for width in (4, 64, 10, 2048))
            lines.append(f"en{n}=4'h{en:x}; mask{n}=64'h{mask:016x}; addr{n}=10'h{addr:03x}; "
                         f"data{n}=2048'h{data:0512x};\n")
            payloads.append((en, mask, addr, data))
        choices = [0, *(1 << n for n in range(9)), 0x203, 0x8000, 3, 0x102]
        if split:
            choices.extend(rng.randrange(1 << 16) for _ in range(split*4))
            rng.shuffle(choices)
        for selection in choices:
            lines.append(f"observe(16'h{selection:04x});\n")
            value = 1 << 142
            if selection.bit_count() == 1 and selection < 512:
                en, mask, addr, data = payloads[selection.bit_length()-1]
                value |= (en << 138) | (mask << 74) | (addr << 64)
                value |= ((data >> 2016) << 32) | (data & 0xffffffff)
            expected.append(value)
    return 'wr_port_mux_9to1', ['muxed_port_wr_en','muxed_port_wr_mask',
            'muxed_port_wr_addr','muxed_port_wr_data'], ''.join(lines) + TAIL, expected


def bus(seed, split):
    rng = Random(seed)
    lines = ['`include "scr1_memif.svh"\n', HEADER, f'''
reg rst_n=0, req=0, hready=1, hresp=0;
reg [31:0] addr=0;
reg [31:0] hrdata=32'h62493817;
wire dmem_req_ack;
wire [1:0] dmem_resp, htrans;
wire [31:0] haddr;
wire [2:0] hsize;
wire [38:0] obs={{dmem_resp,htrans,(htrans==2'b10 ? {{haddr,hsize}} : 35'b0)}};
scr1_dmem_ahb dut(.rst_n(rst_n), .clk(clk), .dmem_req_ack(dmem_req_ack),
 .dmem_req(req), .dmem_cmd(SCR1_MEM_CMD_RD), .dmem_width(SCR1_MEM_WIDTH_WORD),
 .dmem_addr(addr), .dmem_wdata(32'b0), .dmem_resp(dmem_resp),
 .hsize(hsize), .htrans(htrans), .haddr(haddr), .hready(hready), .hrdata(hrdata), .hresp(hresp));
task step(input request, input [31:0] address, input ready, err); begin
 req=request; addr=address; hready=ready; hresp=err;
 @(negedge clk); #1; {OBS}
end endtask
initial begin
 repeat(4) @(negedge clk);
''']
    expected = []

    def step(request=0, addr=0, ready=1, err=0, resp=0, transfer=None):
        lines.append(f"step({request},32'h{addr:08x},{ready},{err}); @(negedge clk);\n")
        value = 0 if transfer is None else (2 << 35) | (transfer << 3) | 2
        expected.append((resp << 37) | value)

    for trial in range((4, 7, 12)[split]):
        addr_a = rng.getrandbits(26) << 2
        addr_b = rng.getrandbits(26) << 2
        lines.append('rst_n=0; repeat(3) @(negedge clk); rst_n=1;\n')
        step(1,addr_a,transfer=addr_a)
        step(1,addr_b,ready=0)
        for delay in range(rng.randrange(1, 4+split)):
            step(ready=0,err=int(delay%2!=0))
        step(err=1, resp=2, transfer=addr_b)
        step()
        step(resp=1)
        step()
    return 'scr1_dmem_ahb', ['htrans','haddr','hsize','dmem_resp'], ''.join(lines) + TAIL, expected


def join(seed, split):
    rng = Random(seed)
    width = (3, 4, 6)[split]
    limit = (1 << width) - 1
    fixed_select = 1 + (1 << (width-1))
    lines = [HEADER, f'''
localparam WIDTH={width};
reg rst=1, pop_ready=0;
reg [WIDTH-1:0] selected=0, pushed=0;
wire [WIDTH-1:0] push_ready, always_push_ready;
wire pop_valid_unstable, always_valid;
wire [2*WIDTH+1:0] obs={{always_valid,always_push_ready,pop_valid_unstable,push_ready}};
br_flow_join_select_multihot #(.NumFlows(WIDTH),.AllowEmptySelect(1)) dut(
 .clk(clk), .rst(rst), .select_multihot(selected), .push_ready(push_ready),
 .push_valid(pushed), .pop_ready(pop_ready), .pop_valid_unstable(pop_valid_unstable));
fixture_nonempty_join #(.WIDTH(WIDTH),.SELECT({width}'d{fixed_select})) check_nonempty(
 .clk(clk), .rst(rst), .push_ready(always_push_ready), .push_valid(pushed),
 .pop_ready(pop_ready), .pop_valid(always_valid));
task step(input [WIDTH-1:0] sel, val, input ready); begin
 selected=sel; pushed=val; pop_ready=ready;
 @(negedge clk); #1; {OBS}
end endtask
initial begin repeat(2) @(negedge clk); rst=0;
''']
    expected = []

    def ref(select, pushes, ready):
        pending = {channel for channel in range(width) if (1 << channel) & select and
                   not (1 << channel) & pushes}
        ready_lanes = sum(1 << channel for channel in range(width) if
                          ready and (1 << channel) & select and not pending - {channel})
        return (int(select != 0 and not pending) << width) | ready_lanes

    vectors = [(0, 0, 0), (0, limit, 1), (0, 1, 0)]
    if split == 0:
        vectors.extend((select, pushes, ready) for select in range(limit+1)
                       for pushes in range(limit+1) for ready in (0, 1))
    else:
        for _ in range((0, 52, 90)[split]):
            select, pushes = rng.randrange(limit+1), rng.randrange(limit+1)
            vectors.extend(((select,pushes,1),(select,pushes | select,0),(0,pushes | 1,1)))
    for select, pushes, ready in vectors:
        lines.append(f'step({select},{pushes},{ready}); @(negedge clk);\n')
        expected.append((ref(fixed_select, pushes, ready) << (width+1)) | ref(select,pushes,ready))
    fixtures = '''// These integration checks consume a signal without producing an output.
module br_misc_unused #(parameter int Width=1)(input logic [Width-1:0] in);
endmodule

// Keep the companion configuration outside the evaluated DUT hierarchy.
module fixture_nonempty_join #(parameter integer WIDTH=3, parameter [WIDTH-1:0] SELECT=1)(
 input clk, rst, input [WIDTH-1:0] push_valid, input pop_ready,
 output [WIDTH-1:0] push_ready, output pop_valid
);
br_flow_join_select_multihot #(.NumFlows(WIDTH),.AllowEmptySelect(0)) instance_under_check(
 .clk(clk), .rst(rst), .select_multihot(SELECT), .push_ready(push_ready),
 .push_valid(push_valid), .pop_ready(pop_ready), .pop_valid_unstable(pop_valid));
endmodule
'''
    return 'br_flow_join_select_multihot', ['pop_valid_unstable','push_ready'], ''.join(lines) + TAIL + fixtures, expected


BUILDERS = dict(pixel=pixel, serial=serial, lcd=lcd, mux=mux, bus=bus, join=join)
