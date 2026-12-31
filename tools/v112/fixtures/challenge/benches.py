"""Seeded pin-level benches. Expected values come from the pinned upstream RTL."""
from random import Random

HEADER = '`timescale 1ns/1ps\nmodule tb; integer i=0; reg clk=0; always #5 clk=~clk;\n'
OBS = '$display("OBS %0d %b",i,obs); i=i+1;'
TAIL = '\n$finish(0); end\ninitial #2000000 $fatal(1,"timeout");\nendmodule\n'


def command(seed, split):
    rng = Random(seed)
    clocks_per_bit = (16, 32, 32)[split]
    body = [HEADER, f'''
reg rst=1, uart_rx=1;
wire cmd_en;
wire [7:0] cmd_addr;
wire [16:0] cmd_data;
wire [25:0] obs={{cmd_en,cmd_addr,cmd_data}};
command_rx #(.BAUD_DIV({clocks_per_bit})) dut(.*,.i_clk(clk));
task drive(input level,input integer cycles); begin
    uart_rx=level;
    repeat(cycles) begin @(negedge clk); {OBS} end
end endtask
initial begin
    repeat(8) @(negedge clk); rst=0;
    repeat(8) @(negedge clk);
''']
    points = 0

    def drive(level, duration):
        nonlocal points
        body.append(f"drive(1'b{level},{duration});\n")
        points += duration

    def byte(value):
        for level in (0, *((value >> bit) & 1 for bit in range(8)), 1):
            drive(level, clocks_per_bit)

    for frame in range((3, 4, 6)[split]):
        address = rng.randrange(256)
        lower, upper = rng.sample(range(256), 2)
        for index, value in enumerate((address, lower, upper)):
            drive(1, 4 + rng.randrange(5 + split * 7) + (frame + index) % 3)
            byte(value)
        drive(1, 8 + rng.randrange(8 + split))
    return ''.join(body)+TAIL, points


def position(seed, split):
    rng = Random(seed)
    body = [HEADER, f'''
reg sensor=0, subtract=0;
reg [1:0] clear=0;
reg [15:0] distance=0;
wire [15:0] pos1, pos2;
wire [31:0] obs={{pos1,pos2}};
posCounter dut(.*);
task tick(input sense,input [1:0] c,input sub,input [15:0] d); begin
    sensor=sense; clear=c; subtract=sub; distance=d; @(negedge clk); {OBS}
end endtask
initial begin @(negedge clk);
''']
    points = 0

    def tick(sensor, clear=0, sub=0, distance=0):
        nonlocal points
        body.append(f"tick({sensor},{clear},{sub},16'h{distance:04x});\n")
        points += 1

    directed = [(0,0), (1,1), (2,1), (3,1), (2,0), (1,0)]
    rng.shuffle(directed)
    for clear, sub in directed:
        tick(0)
        tick(1)
        tick(0)
        tick(1, clear, sub, rng.randrange(1, 65536))
        tick(1)
        tick(0, 0, 1, rng.choice((1, 0x8000, 0xffff)))
        tick(1)
    for _ in range((53, 151, 379)[split]):
        tick(rng.randrange(2), rng.choice((0,0,0,0,1,2,3)),
             int(rng.randrange(4) == 0), rng.getrandbits(16))
    return ''.join(body)+TAIL, points


def timer(seed, split):
    rng = Random(seed)
    period = (4, 7, 11)[split]
    start = 0x00000102FFFFFFFD
    body = [HEADER, f'''
reg nreset=0, cs=0, wr=0, rd=0;
reg [1:0] addr=0;
reg [31:0] wdata=0;
wire [31:0] rdata;
wire rvalid, irq;
wire [33:0] obs={{rvalid,irq,rdata}};
mtimer #(.CLKFREQMHZ({period}),.MTIME_INIT(64'h{start:016x}),
         .MTIMECMP_INIT(64'h{start+1:016x})) dut(.*);
task tick(input n,input c,input w,input read_enable,input [1:0] a,input [31:0] d,
          input sample); begin
    nreset=n; cs=c; wr=w; rd=read_enable; addr=a; wdata=d;
    @(negedge clk); if(sample) begin {OBS} end
end endtask
initial begin repeat(4) @(negedge clk);
''']
    points = 0
    age = 0

    def tick(addr=0, data=0, write=False, select=True, read=True, release=True, show=True):
        nonlocal points, age
        body.append(f"tick({int(release)},{int(select)},{int(write)},{int(read)},"
                    f"{addr},32'h{data:08x},{int(show)});\n")
        points += int(show)
        age = age + 1 if release else 0

    def collide(addr, value):
        while (age + 1) % period:
            tick(addr=rng.randrange(4), select=False, read=bool(rng.randrange(2)))
        tick(addr, value, write=True)
        for read_addr in (addr, 0, 1, 2, 3):
            tick(addr=read_addr)

    for _ in range(2):
        tick(release=False,show=False)
    for frame in range(3 + split):
        tick(addr=0,data=0xffffffff,write=True)
        collide(1, rng.getrandbits(32))
        collide(0, rng.getrandbits(32))
        collide(rng.choice((2,3)), rng.getrandbits(32))
        for _ in range(7 + split*4):
            tick(rng.randrange(4),rng.getrandbits(32),bool(rng.randrange(2)),
                 bool(rng.randrange(2)),bool(rng.randrange(2)))
        if frame == 1:
            tick(release=False,show=True)
    return ''.join(body)+TAIL, points


def calendar(seed, split):
    rng = Random(seed)
    debounce = (3, 4, 5)[split]
    body = [HEADER, f'''
reg rst=1, ac50_sel=0, pps_in=0, set_mode=0;
reg inc_hours=0, inc_minutes=0, inc_seconds=0, hour_12h=0;
wire [23:0] bcd24;
wire pm_led, colon_1hz, sec_pulse_1hz;
wire [26:0] obs={{bcd24,pm_led,colon_1hz,sec_pulse_1hz}};
time_core_ac_bcd24 #(.DEB_LEN({debounce})) dut(.*,.clk_ac(clk));
task drive(input r,input p,input s,input [2:0] buttons,input f,input m,input integer cycles); begin
    rst=r; pps_in=p; set_mode=s; {{inc_hours,inc_minutes,inc_seconds}}=buttons;
    ac50_sel=f; hour_12h=m;
    repeat(cycles) begin @(negedge clk); {OBS} end
end endtask
initial begin repeat({debounce+2}) @(negedge clk);
''']
    points = 0
    frequency, display = split % 2, (split + 1) % 2

    def drive(duration, *, reset=0, pps=0, setting=0, buttons=0):
        nonlocal points
        body.append(f'drive({reset},{pps},{setting},{buttons},{frequency},{display},{duration});\n')
        points += duration

    drive(debounce + 1,reset=1)
    drive(debounce + 3,setting=1)
    for event in range(59):
        buttons = 0b111 if event < 23 else 0b011
        drive(debounce + rng.randrange(1, 3),setting=1,buttons=buttons)
        drive(debounce + rng.randrange(1, 3),setting=1)
    drive(debounce + 2)
    drive(1,pps=1)
    drive(5)
    for item in range(62 + 2*split):
        drive(1 + rng.randrange(4),pps=1)
        drive(1 + rng.randrange(5 + split))
        if item in (4, 19):
            display ^= 1
            drive(debounce + 1)
    drive(65 + 19*split)
    frequency ^= 1
    drive(71 + 7*split)
    return ''.join(body)+TAIL, points


BENCHES = dict(command_rx=command, posCounter=position, mtimer=timer, time_core_ac_bcd24=calendar)
