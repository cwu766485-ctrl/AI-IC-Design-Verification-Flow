"""Bit provenance is structural only. Unknown, sequential or ambiguous paths abstain."""
import pytest

from tools.v15.packing import observe_bits


def resolve(tmp_path, sample, width, mask, *, extra='', seq=None, connection='x'):
    (tmp_path/'design.sv').write_text('''module core(output [0:7] f, output [5:2] g);
assign f = 0;
assign g = 0;
endmodule
module aux(output [0:7] f);
assign f = 0;
endmodule
''')
    (tmp_path/'bench.sv').write_text(f'''module tb;
wire [7:0] x, z;
wire [2:5] y;
integer i;
core selected({connection}, y);
aux other(z);
{sample}
{extra}
initial begin
 i=0;
 #1 $display("OBS %0d %b",i,o);
end
endmodule
''')
    seq = seq or [mask]
    return observe_bits(tmp_path, dict(top='core', files=['design.sv'], expected=[0]*len(seq)),
                        dict(width=width, values=seq))


def test_first_failure_and_endian(tmp_path):
    assert resolve(tmp_path, 'wire [7:0] o=x;', 8, 0, seq=[0, 3, 128]) == {'f': [6, 7]}


def test_alias_concat_and_partial_mapping(tmp_path):
    # Only bits connected to the selected instance are attributed.
    assert resolve(tmp_path, '''wire [6:0] bits={z[0], x[4:2], y[2:4]};
wire [0:6] o;
assign o=bits;''', 7, 0b1111111) == {'f': [3, 4, 5], 'g': [3, 4, 5]}


@pytest.mark.parametrize('expression,bits', [
    ('x[3+:3]', [2, 3, 4]), ('x[3-:3]', [4, 5, 6]),
    ('y[2+:3]', [3, 4, 5]), ('y[5-:3]', [2, 3, 4]),
])
def test_indexed_slices(tmp_path, expression, bits):
    assert resolve(tmp_path, f'wire [2:0] o={expression};', 3, 7) == {
        'f' if expression.startswith('x') else 'g': bits}


@pytest.mark.parametrize('expression', [
    'wire o=x[i];', 'wire o=z[5];', 'wire o=x[4]^x[3];',
    'reg o; initial o=x[1];', 'wire o=x[0]; assign x[0]=0;',
    'wire o=x[0]; assign x=0;', 'wire o=x[0]; assign o=x[0];',
    'wire o=x[0]; initial #1 $display("OBS %0d %b",i,o);',
    'wire o; assign #1 o=x[0];', 'wire o; assign o=o;',
    'wire o=x[0]; aux another(x);',
])
def test_abstain(tmp_path, expression):
    assert resolve(tmp_path, expression, 1, 1) == {}


def test_mixed_unknown_and_known(tmp_path):
    assert resolve(tmp_path, 'wire [1:0] o={x[1],z[0]^x[0]};', 2, 3) == {'f': [6]}


def test_width_mismatch(tmp_path):
    assert resolve(tmp_path, 'wire [7:0] o=x;', 1, 1) == {}


def test_no_failure_does_not_require_elaboration(tmp_path):
    assert observe_bits(tmp_path, {'expected': [1]}, {'values': [1], 'width': 1}) == {}
