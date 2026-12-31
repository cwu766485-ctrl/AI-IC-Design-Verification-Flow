"""Independently specified small RTL machines for the V1.6 action study.

A row declares an unsigned byte with a continuous assignment (=) or a resettable
register (<-). Arithmetic wraps to a byte. Connections, state equations and
operators are authored per family. Shared vocabulary: data_a, data_b, aux, ctl.
These are behavioral circuits, not copies of any upstream or held-out RTL.
"""

DESIGNS = {
    # DSP
    "symmetric_fir": """
take = ctl[0] && !ctl[3]
tap_a <- take ? data_a : tap_a
tap_b <- take ? tap_a : tap_b
tap_c <- take ? tap_b : tap_c
tap_d <- take ? tap_c : tap_d
outer_sum = tap_a + tap_d
inner_sum = tap_b + tap_c
weighted = inner_sum * data_b
mixed = outer_sum * aux + weighted
response = ctl[2] ? mixed >> 1 : mixed
""",
    "peak_envelope": """
enabled = ctl[1] && ctl[0]
delta = aux[3:0] + 1
decay = peak > delta ? peak - delta : 0
sample = ctl[2] ? data_a : data_b
rising = sample > decay
next_peak = rising ? sample : decay
peak <- enabled ? next_peak : peak
age <- rising ? 0 : age + enabled
alarm = peak >= aux
response = alarm && ctl[5] ? age : peak
""",
    "moving_average": """
accept = ctl[0] || ctl[3]
slot <- accept ? (slot + 1) & 3 : slot
bucket_a <- accept && slot == 0 ? data_a : bucket_a
bucket_b <- accept && slot == 1 ? data_a : bucket_b
bucket_c <- accept && slot == 2 ? data_a : bucket_c
bucket_d <- accept && slot == 3 ? data_a : bucket_d
left_avg = (bucket_a >> 1) + (bucket_c >> 1)
right_avg = (bucket_b >> 1) + (bucket_d >> 1)
response = (left_avg >> 1) + (right_avg >> 1)
""",
    "iir_smoother": """
incoming = ctl[3] ? data_a : data_b
up = incoming >= history
error_mag = up ? incoming - history : history - incoming
gain = ctl[2:1] + 1
step_size = (error_mag >> gain) + (error_mag != 0)
correction = up ? history + step_size : history - step_size
history <- ctl[0] ? correction : history
response = ctl[7] ? correction : history
""",
    "dc_blocker": """
gate = ctl[0] && !ctl[6]
sample = data_a ^ data_b
previous <- gate ? sample : previous
change = sample - previous
leak = residual >> aux[1:0]
feedback = residual - leak
innovation = change + feedback
residual <- gate ? innovation : residual
response = ctl[1] ? innovation : residual
""",
    "integrate_dump": """
run = ctl[0] || ctl[1]
length_limit = aux[2:0] + 1
done = count >= length_limit
product = data_a * data_b
partial = ctl[2] ? running - product : running + product
count <- run ? (done ? 0 : count + 1) : count
running <- run ? (done ? 0 : partial) : running
dumped <- run && done ? partial : dumped
response = ctl[3] ? running : dumped
""",
    # Scheduling, flow control and time
    "credit_ledger": """
debit = ctl[0] ? data_a[3:0] : 0
refund = ctl[1] ? data_b[3:0] : 0
available = balance + refund
low = available < debit
remaining = low ? available : available - debit
cap = aux | 15
limited = remaining > cap ? cap : remaining
balance <- ctl[2] ? cap : limited
denials <- low ? denials + 1 : denials
response = ctl[5] ? denials : balance
""",
    "retry_timer": """
start = ctl[0] && !active
ack = ctl[1] && active
expired = active && ticks == 0
limit_hit = attempts >= aux[1:0]
abort_now = ack || (expired && limit_hit)
active <- start || (active && !abort_now)
initial_wait = data_a[2:0] + 1
retry_wait = data_b[2:0] + attempts
ticks <- start ? initial_wait : (expired ? retry_wait : (active ? ticks - 1 : ticks))
attempts <- start ? 0 : (expired ? attempts + 1 : attempts)
response = {active[0], attempts[2:0], ticks[3:0]}
""",
    "token_bucket": """
rate = data_b[3:0] + 1
space_left = 255 - tokens
supply = rate > space_left ? space_left : rate
refill = ctl[1] ? supply : 0
credit = tokens + refill
demand = data_a[4:0]
accept = ctl[0] && credit >= demand
tokens <- accept ? credit - demand : credit
sent <- accept ? sent + demand : sent
response = ctl[2] ? sent : tokens
""",
    "phase_divider": """
speed = ctl[2] ? data_a : data_b
increment = speed | 1
sum = phase + increment
overflowed = sum < phase
reload = ctl[3] && ctl[4]
phase <- reload ? aux : (ctl[0] ? sum : phase)
ticks <- ctl[0] && overflowed ? ticks + 1 : ticks
phase_out = phase >> ctl[6:5]
response = ctl[1] ? phase_out : ticks
""",
    "quadrature_decoder": """
pair_now = {data_a[0], data_b[0]}
previous <- ctl[0] ? pair_now : previous
transitions = previous ^ pair_now
illegal = transitions == 3
step_valid = ctl[0] && !illegal && transitions != 0
direction = previous[0] ^ pair_now[1]
next_pos = direction ? position + 1 : position - 1
position <- step_valid ? next_pos : position
errors <- ctl[0] && illegal ? errors + 1 : errors
response = ctl[1] ? errors : position
""",
    "rotating_grant": """
requests = data_a & data_b
upper = requests & mask
preferred = upper == 0 ? requests : upper
winner = preferred & (0 - preferred)
advance = ctl[0] && winner != 0
next_mask = ~(winner | (winner - 1))
mask <- advance ? next_mask : mask
accepted <- advance ? winner : accepted
response = ctl[1] ? accepted : winner
""",
    # Datapath
    "sort_four": """
alpha = data_a[7:4]
beta = data_a[3:0]
gamma = data_b[7:4]
delta = data_b[3:0]
a_lo = alpha < beta ? alpha : beta
a_hi = alpha < beta ? beta : alpha
b_lo = gamma < delta ? gamma : delta
b_hi = gamma < delta ? delta : gamma
left = a_hi < b_hi ? a_hi : b_hi
right = a_lo > b_lo ? a_lo : b_lo
lower = left < right ? left : right
higher = left < right ? right : left
response = {lower[3:0],higher[3:0]}
""",
    "permutation_network": """
word_in = ctl[3] ? data_a : data_b
odds = (word_in & 8'haa) >> 1
evens = (word_in & 8'h55) << 1
swapped = ctl[0] ? odds | evens : word_in
low_pair = (swapped & 8'h33) << 2
high_pair = (swapped & 8'hcc) >> 2
shuffled = ctl[1] ? low_pair | high_pair : swapped
reversed = {shuffled[3:0],shuffled[7:4]}
response = ctl[2] ? reversed : shuffled
""",
    "fractional_product": """
left = data_a[6:0]
right = data_b[6:0]
negative = data_a[7] ^ data_b[7]
rounding = ctl[0] ? 64 : 0
scale = ((left * right) + 16'd0 + rounding) >> 7
limited = scale > 127 ? 127 : scale
magnitude = ctl[1] && limited < aux[6:0] ? 0 : limited
response = negative ? 0 - magnitude : magnitude
""",
    "sad_tree": """
a_hi = data_a[7:4]
b_hi = data_b[7:4]
a_lo = data_a[3:0]
b_lo = data_b[3:0]
top_distance = a_hi > b_hi ? a_hi - b_hi : b_hi - a_hi
bottom_distance = a_lo > b_lo ? a_lo - b_lo : b_lo - a_lo
total = top_distance + bottom_distance
accum <- ctl[0] ? total : accum + total
response = ctl[1] ? accum : total
""",
    "decimal_adder": """
a_low = data_a[3:0] % 10
b_low = data_b[3:0] % 10
unit_sum = a_low + b_low + ctl[0]
carry = unit_sum >= 10
ones = carry ? unit_sum - 10 : unit_sum
tens_sum = (data_a[7:4] % 10) + (data_b[7:4] % 10) + carry
tens = tens_sum >= 10 ? tens_sum - 10 : tens_sum
response = {tens[3:0],ones[3:0]}
""",
    "max_pool": """
left <- ctl[0] ? data_a : left
right <- ctl[0] ? data_b : right
peak_left = data_a > left ? data_a : left
peak_right = data_b > right ? data_b : right
best = peak_left > peak_right ? peak_left : peak_right
location = peak_left > peak_right ? (data_a > left ? 0 : 1) : (data_b > right ? 2 : 3)
record <- ctl[1] ? best : record
index_out <- ctl[1] ? location : index_out
response = ctl[2] ? index_out : record
""",
    # Storage
    "masked_bank": """
byte_mask = ctl[2] ? 240 : 15
incoming = data_a & byte_mask
left_merged = (left & ~byte_mask) | incoming
right_merged = (right & ~byte_mask) | incoming
left <- ctl[0] && !ctl[1] ? left_merged : left
right <- ctl[0] && ctl[1] ? right_merged : right
read_back = ctl[3] ? right : left
response = read_back ^ data_b
""",
    "write_forward": """
write_ptr = ctl[1:0]
read_ptr = ctl[3:2]
hit = ctl[4] && write_ptr == read_ptr
entry_a <- ctl[4] && write_ptr == 0 ? data_a : entry_a
entry_b <- ctl[4] && write_ptr == 1 ? data_a : entry_b
entry_c <- ctl[4] && write_ptr == 2 ? data_a : entry_c
entry_d <- ctl[4] && write_ptr == 3 ? data_a : entry_d
lower = read_ptr[0] ? entry_b : entry_a
upper = read_ptr[0] ? entry_d : entry_c
read_data = read_ptr[1] ? upper : lower
response = hit ? data_a : read_data
""",
    "two_word_stack": """
pop = ctl[0] && depth != 0
push = ctl[1] && (depth != 2 || pop)
replace = pop && push
depth <- depth + push - pop
bottom <- push && (depth == 0 || (replace && depth == 1)) ? data_a : bottom
top <- push && (depth == 2 || (depth == 1 && !pop)) ? data_a : top
surface = depth == 2 ? top : bottom
response = depth == 0 ? 0 : surface
""",
    "bypass_slot": """
full = occupied && !ctl[1]
can_write = !full && ctl[0]
consume = ctl[1] && (ctl[0] || occupied)
capture = can_write && (occupied || !ctl[1])
occupied <- capture || (occupied && !consume)
payload <- capture ? data_a : payload
selected = occupied ? payload : data_a
valid_out = occupied || ctl[0]
response = valid_out ? selected : 0
""",
    "shift_fifo": """
pop = ctl[1] && count != 0
space = count < 3 || pop
push = ctl[0] && space
tail = count - pop
count <- tail + push
first <- push && tail == 0 ? data_a : (pop ? second : first)
second <- push && tail == 1 ? data_a : (pop ? third : second)
third <- push && tail == 2 ? data_a : third
response = count == 0 ? 0 : first
""",
    "ping_pong": """
swap_req = ctl[0] && !ctl[1]
bank_select <- swap_req ? !bank_select : bank_select
write_a = ctl[2] && !bank_select
write_b = ctl[2] && bank_select
even_bank <- write_a ? data_a : even_bank
odd_bank <- write_b ? data_b : odd_bank
last = bank_select ? even_bank : odd_bank
current = bank_select ? odd_bank : even_bank
response = ctl[3] ? current : last
""",
    # Serial and framing
    "escaped_frame": """
escape = data_a[1:0] == 3
end_marker = data_a[1:0] == 2
consume = ctl[0] && !ctl[1]
quoted <- consume ? escape && !quoted : quoted
decode = quoted ? data_a ^ 32 : data_a
boundary = !quoted && end_marker
accum <- consume ? (boundary ? 0 : (escape && !quoted ? accum : accum + decode)) : accum
packet <- consume && boundary ? accum : packet
response = ctl[2] ? packet : accum
""",
    "parity_collector": """
enable = ctl[0] && !ctl[4]
last_bit = index_reg == 6
incoming = data_a[0] ^ ctl[2]
word_next = {data_buf[5:0],incoming[0]}
parity_next = parity ^ incoming
index_reg <- enable ? (last_bit ? 0 : index_reg + 1) : index_reg
parity <- enable ? (last_bit ? 0 : parity_next) : parity
data_buf <- enable ? word_next : data_buf
published <- enable && last_bit ? {parity_next[0],word_next[6:0]} : published
response = ctl[1] ? published : {parity[0],data_buf[6:0]}
""",
    "bit_destuff": """
one = data_a[0]
enable = ctl[0] || ctl[1]
stuff_slot = ones == 3
drop = enable && stuff_slot && !one
accept = enable && !drop
ones <- enable ? (one ? ones + 1 : 0) : ones
serial <- accept ? {serial[6:0],one[0]} : serial
removed <- drop ? removed + 1 : removed
response = ctl[2] ? removed : serial
""",
    "run_length": """
symbol = data_a[1:0]
enable = ctl[0] || ctl[1]
different = symbol != last_symbol
completed = different || length_reg == 63
last_symbol <- enable ? symbol : last_symbol
length_reg <- enable ? (completed ? 1 : length_reg + 1) : length_reg
emit = {last_symbol[1:0],length_reg[5:0]}
out_word <- enable && completed ? emit : out_word
response = ctl[2] ? emit : out_word
""",
    "serial_window": """
incoming = ctl[1] ? data_a[0] : data_b[0]
left = {shift_reg[6:0],incoming[0]}
right = {incoming[0],shift_reg[7:1]}
advanced = ctl[2] ? right : left
shift_reg <- ctl[0] ? advanced : shift_reg
mask = aux | 3
detected = (shift_reg & mask) == (data_b & mask)
hits <- detected && ctl[0] ? hits + 1 : hits
response = ctl[3] ? hits : shift_reg
""",
    "nibble_pack": """
take = ctl[0] && !ctl[4]
cancel = ctl[2] && ctl[3]
second_half <- cancel ? 0 : (take ? !second_half : second_half)
nibble = ctl[1] ? data_a[7:4] : data_a[3:0]
saved <- take && !second_half ? nibble : saved
assembled = {saved[3:0],nibble[3:0]}
commit_now = take && second_half && !cancel
packed_data <- commit_now ? assembled : packed_data
response = ctl[6] ? assembled : packed_data
"""
}
