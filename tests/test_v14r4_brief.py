import pytest

from tools.v14r4.brief import instrument, unpack, witnesses, render
from tools.v14r4.repair import materialize


def test_instrument_keeps_index_and_output():
    source='core dev (.*);\n#1 $display("OBS %0d %b",i,y);'
    result,ports=instrument(source,'core',[('payload',4)])
    assert ports==[('payload',4)] and '#1 $display("OBS %0d %b",i,{y,' in result
    assert 'dev.payload' in result
    assert instrument(source,'wrong',ports)==(source,[])


def test_unknown_inputs_survive_as_unknown():
    trace=unpack([0b011_110_00,0b101_011_10],8,[('bus',2),('flag',1)])
    assert trace==dict(width=3,values=[3,5],pins=[dict(bus=2,flag=None),dict(bus=None,flag=0)])


def test_neighborhood_and_mask_diversity():
    trace=dict(width=4,values=[0]*12,pins=[{}]*12)
    expected=[0]*6+[2,2,2,4,8,0]
    assert witnesses(expected,trace)==[3,4,5,6,9,10,11]
    assert witnesses([0]*12,trace)==[]


def test_brief_preserves_real_line_numbers():
    text=render(dict(observe='y',expected=[1]),dict(width=1,values=[0],pins=[dict(pin=None)]),
                '// header\n\n assign y=0;\n','Example')
    assert '3 assign y=0;' in text and '0 0 1 1 | ?' in text


def test_physical_line_edit_keeps_crlf():
    a=dict(root_cause='wrong source',edits=[dict(line=2,before='q <= a;',after='q <= b;')])
    assert materialize('a\r\n   q <= a;\r\n',a)=='a\r\n   q <= b;\r\n'


@pytest.mark.parametrize('edit',[
    dict(line=0,before='x',after='y'),dict(line=1,before='x',after='x'),
    dict(line=1,before='y',after='z'),dict(line=1,before='x',after='$display("a");'),
    dict(line=1,before='x',after='`include "foo"')])
def test_bad_submission_fails_closed(edit):
    with pytest.raises(ValueError):
        materialize('x\n',dict(root_cause='test',edits=[edit]))


def test_two_edits_cannot_reuse_same_reference():
    change=dict(line=1,before='x',after='y')
    with pytest.raises(ValueError):
        materialize('x\n',dict(root_cause='test',edits=[change,change]))
