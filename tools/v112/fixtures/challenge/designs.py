"""Frozen source selection and temporal mutations for independent RTL fixtures."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Design:
    repo: str
    paths: tuple[str, ...]
    license_path: str
    license_id: str
    top: str
    outputs: tuple[str, ...]
    mutation: str
    changes: tuple[tuple[str, str], ...]
    seeds: tuple[int, int, int]
    spec: str


DESIGNS = (
    Design(
        'tvlad1234/fpga_audio_playground', ('uart/command_rx.v', 'uart/rx.v'),
        'LICENSE', 'Apache-2.0', 'command_rx', ('cmd_en', 'cmd_addr', 'cmd_data'),
        'move-one-payload-lane-from-byte-accept-to-acknowledge',
        (
            ('            cmd_data <= {rx_data, cmd_data[15:8]};',
             "            cmd_data[16:8] <= {1'b0, rx_data};"),
            ('        state_ack_d :\n        begin\n          rx_ack <= 0;',
             '        state_ack_d :\n        begin\n          rx_ack <= 0;\n'
             '          cmd_data[7:0] <= cmd_data[15:8];'),
        ),
        (510471, 821903, 297601),
        'A command consumes three 8N1 serial bytes, least-significant bit first. The first '
        'byte sets the address. Each accepted payload byte shifts the previous upper byte into '
        'the low lane and places the new byte in the upper lane. The 17th bit is zero. The '
        'receive acknowledgment leaves the payload undisturbed. After the second payload byte, '
        'cmd_en pulses for a single system clock with both bytes in place. Payload and address '
        'remain available between commands until a new byte changes its corresponding field. '
        'Reset discards the partially received command and clears fields as the decoder leaves reset.',
    ),
    Design(
        'Digilent/vivado-library', ('ip/MotorFeedback_1.0/hdl/posCounter.v',),
        'License.txt', 'MIT', 'posCounter', ('pos1', 'pos2'),
        'allow-sensor-events-through-priority-boundaries',
        (
            ("      end else if (~sensor_prev & sensor) begin\n"
             "         pos1 <= pos1 + 1'b1;\n"
             "         pos2 <= pos2 + 1'b1;\n"
             "      end",
             "      end\n"
             "      if (~sensor_prev & sensor) begin\n"
             "         if (!clear[0]) pos1 <= pos1 + 1'b1;\n"
             "         if (!clear[1]) pos2 <= pos2 + 1'b1;\n"
             "      end"),
        ),
        (262393, 477997, 516227),
        'The position counters start at zero. A nonzero two-bit clear mask clears its selected '
        'counters on the next rising edge and the other counter holds. A subtract request is '
        'serviced only when both clear bits are low. Subtract updates pos2 modulo 65536 and '
        'holds pos1. When neither clear nor subtract is active, a rising sensor transition '
        'increments both counters. The previous sensor sample updates at every clock, including '
        'clocks that service clear or subtract. Simultaneous requests follow this priority.',
    ),
    Design(
        'wyvernsemi/vproc', ('examples/riscv/mtimer.v',),
        'LICENSE', 'GPL-3.0-or-later', 'mtimer', ('rvalid', 'irq', 'rdata'),
        'split-counter-increment-priority-across-addressed-lanes',
        (
            ("      mtime                    <= mtime + 64'd1;",
             "      if (!(cs && wr && addr == 2'b00))\n"
             "        mtime[31:0] <= mtime[31:0] + 32'd1;\n"
             "      if (!(cs && wr && addr == 2'b01) && (&mtime[31:0]))\n"
             "        mtime[63:32] <= mtime[63:32] + 32'd1;"),
        ),
        (281083, 479363, 742547),
        'The timer increments its complete 64-bit time register every CLKFREQMHZ clocks. '
        'An asserted chip-select and write updates the addressed 32-bit word. Addresses 0 and '
        '1 select the time register and 2 and 3 select the compare register, low then high. '
        'The timer tick takes precedence over a time-register write to either word on the '
        'same edge. Compare writes can commit on a tick. Read data samples the pre-edge '
        'addressed word and IRQ samples whether pre-edge time is strictly greater than '
        'the compare value. Read-valid asserts on a read when its previous value was low.',
    ),
    Design(
        'will127534/TinyTapeOut_SuperCon2025', ('src/project.v',),
        'LICENSE', 'Apache-2.0', 'time_core_ac_bcd24', ('bcd24', 'pm_led', 'colon_1hz', 'sec_pulse_1hz'),
        'use-last-clock-carry-for-calendar-upper-fields',
        (
            ('    wire add_min      = run_mode ? run_add_min                   : inc_m_pulse;\n'
             '    wire run_add_hour = run_mode && run_add_min && min_roll;\n'
             '    wire add_hour     = run_mode ? run_add_hour                  : inc_h_pulse;',
             '    wire run_add_hour = run_mode && run_add_min && min_roll;\n'
             '    reg pending_minute, pending_hour;\n'
             '    always @(posedge clk_ac) begin\n'
             "        pending_minute <= rst ? 1'b0 : run_add_min;\n"
             "        pending_hour   <= rst ? 1'b0 : run_add_hour;\n"
             '    end\n'
             '    wire add_min      = run_mode ? pending_minute : inc_m_pulse;\n'
             '    wire add_hour     = run_mode ? pending_hour   : inc_h_pulse;'),
        ),
        (310019, 529673, 857087),
        'The BCD clock counts up on each selected 50 Hz or 60 Hz divider rollover or sampled '
        'rising PPS edge while in run mode. A run tick updates every affected time digit, '
        'including minute and hour carries, on the same rising AC edge. Hours wrap after 23. '
        'The colon toggles and the pulse asserts on that edge. Manual setting debounces '
        'the mode and increment buttons. Button edges increment the selected field in set mode '
        'and affect no other field. The display may use 12-hour formatting after debouncing '
        'the format input. The PM indicator follows the current display mode and hour.',
    ),
)
