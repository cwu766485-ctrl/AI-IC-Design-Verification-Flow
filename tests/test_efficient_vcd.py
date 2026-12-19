"""Differential tests against the frozen reader, using generated VCDs only."""
import hashlib

import pytest

pytest.importorskip("vcd.reader")

from runtime.waveform.vcd_reader import read_vcd as reference
from tools.efficient import fast_vcd


HEADER = b"""$date synthetic $end
$timescale 10 ps $end
$scope module top $end
$var wire 1 ! clk $end
$var wire 4 $$ data [0:3] $end
$var wire 4 $$ mirror [3:0] $end
$var wire 1 # pin [2] $end
$var wire 8 a9 unobserved $end
$upscope $end
$enddefinitions $end
"""
BODY = b"""#0
$dumpvars
0!
B00000011 $$
Z#
b100 a9
$end
#1
1!
1!
bZx $$
b0010 a9
#2
0!
0#
b01 $$
#2
   1!
b1 $$
#3
$dumpoff
$end
#4
$dumpon
0!
b1 $$
$end
#8
X!
"""
TICK = 10000


def no_fallback(*args, **kwargs):
    pytest.fail("ordinary VCD unexpectedly fell back to reference")


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
@pytest.mark.parametrize("options", [
    {}, {"signals": []}, {"signals": ["top.clk", "top.data[1:2]", "top.pin[2]"]},
    {"signals": ["top.mirror[2:0]", "top.absent"], "allow_missing": True},
    {"start_fs": 2 * TICK, "end_fs": 3 * TICK},
    {"start_fs": 2 * TICK + 1, "end_fs": 7 * TICK},
    {"start_fs": 0, "end_fs": 0}, {"start_fs": 8 * TICK},
])
def test_projection_exact_index_and_citations(tmp_path, monkeypatch, eol, options):
    path = tmp_path / "trace.vcd"
    data = (HEADER + BODY).replace(b"\n", eol)
    path.write_bytes(data)
    monkeypatch.setattr(fast_vcd, "_reference", no_fallback)
    expected = reference(path, **options)
    actual = fast_vcd.read_vcd(path, **options)
    assert vars(actual) == vars(expected)
    assert actual.sha256 == hashlib.sha256(data).hexdigest()
    for name in actual.signals:
        for at in range(0, 9 * TICK, TICK):
            for before in (True, False):
                assert actual.value(name, at, before=before) == expected.value(name, at, before=before)
                assert actual.citation(name, at, before=before) == expected.citation(name, at, before=before)


@pytest.mark.parametrize("tail", [
    b"1! b10 $$\n", b"$comment other form $end\n", b"b1\n$$\n",
    b"#10.00\n1!\n", b"r3.14 ignored\n", b"H!\n", b"b101q $$\n",
    b"@invalid\n", b"#7\n", b"#9\n1!",
])
def test_mixed_syntax_or_error_equivalence(tmp_path, tail):
    path = tmp_path / "mixed.vcd"
    path.write_bytes(HEADER + BODY + tail)

    def read(reader):
        return reader(path, signals=iter(["top.clk", "top.data"]))

    try:
        expected = read(reference)
    except Exception as exc:
        with pytest.raises(type(exc)) as error:
            read(fast_vcd.read_vcd)
        assert str(error.value) == str(exc)
    else:
        assert vars(read(fast_vcd.read_vcd)) == vars(expected)


@pytest.mark.parametrize("options", [
    {"start_fs": -1}, {"end_fs": -1}, {"signals": ["top.absent"]},
    {"signals": ["top.data[9]"]}, {"start_fs": 10 * TICK},
])
def test_bounds_and_missing_projection_errors(tmp_path, options):
    path = tmp_path / "invalid.vcd"
    path.write_bytes(HEADER + BODY)
    with pytest.raises((ValueError, KeyError)) as expected:
        reference(path, **options)
    with pytest.raises(type(expected.value)) as error:
        fast_vcd.read_vcd(path, **options)
    assert str(error.value) == str(expected.value)


def test_cutoff_still_hashes_tail_without_decoding_it(tmp_path, monkeypatch):
    path = tmp_path / "cut.vcd"
    path.write_bytes(HEADER + BODY + b"#10\n@corrupt\n")
    monkeypatch.setattr(fast_vcd, "_reference", no_fallback)
    assert vars(fast_vcd.read_vcd(path, end_fs=8 * TICK)) == vars(reference(path, end_fs=8 * TICK))
