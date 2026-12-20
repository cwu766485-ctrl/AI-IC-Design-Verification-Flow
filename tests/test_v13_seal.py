"""Synthetic coordinator tests. The replay stubs here do not run an agent."""
import json
from pathlib import Path

import pytest

from runtime.phase16 import digest, read
from tools.v12.offline import write
from tools.v12.transfer.packets import seal
from tools.v13 import isolate


NAME = 'ab' * 12


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / 'public' / NAME
    seal(root, 'module u(output wire z); assign z=0; endmodule', 'u', 'z', 'synthetic')
    write(root.parent / 'public.json', {NAME: digest(root / 'challenge.json')})
    write(tmp_path / 'truth.json', {NAME: {'target': 1}})
    return tmp_path


def fake_worker(cmd, *, env, check):
    assert check and cmd[0] == 'bwrap' and '--unshare-all' in cmd
    assert '--share-net' not in cmd
    stage, order = cmd[-2:]
    out = Path(cmd[cmd.index('--bind') + 1])
    assert out.name == order
    assert read(out.parent / 'preflight.json')['stage'] == stage
    assert not (out.parent / 'seal.json').exists()
    assert ('/code/tools/v13/portfolio.py' in cmd) == (stage == '5')
    assert '/code/runtime' not in cmd and '/code/tools/v13' not in cmd
    assert not any(f'/code/tools/v13/{x}.py' in cmd for x in
                   ('isolate', 'challenge', 'panel', 'write_score', 'write_cases', 'audit'))
    assert str(out.parent / 'truth.json') not in cmd
    write(out / (NAME + '.json'), {'synthetic': True})
    write(out / 'freeze.json', {NAME: digest(out / (NAME + '.json'))})
    write(out / 'perf.json', {NAME: [1 if order == 'forward' else 2, 123]})


@pytest.fixture
def mock_worker(monkeypatch):
    # No native isolation required to unit-test the coordinator.
    monkeypatch.setattr(isolate.sys, 'prefix', '/mock/venv')
    monkeypatch.setattr(isolate.subprocess, 'run', fake_worker)


@pytest.mark.parametrize('stage', '12345')
def test_preflight_and_replay(sample, mock_worker, stage):
    isolate.execute(sample, stage)
    receipt = isolate.verify(sample, stage)
    assert receipt['preflight'] == digest(sample / 'preflight.json')
    assert 'runtime/hardware/signal_dependency.py' in receipt['code']
    assert receipt['perf']['forward'] != receipt['perf']['reverse']
    with pytest.raises(ValueError, match='stage'):
        isolate.verify(sample, 'unrelated')


@pytest.mark.parametrize('bad', ['extra', 'source', 'link', 'wrong_digest', 'outside',
                                'unknown_even_if_listed', 'empty', 'duplicate', 'truth'])
def test_refuse_before_worker(sample, mock_worker, bad):
    public = sample / 'public'
    packet = public / NAME
    inventory = public / 'public.json'
    if bad == 'extra':
        (public / 'answer.txt').touch()
    elif bad == 'source':
        (packet / 'source' / 'spare.sv').touch()
    elif bad == 'link':
        (packet / 'trace.vcd').symlink_to(sample / 'truth.json')
    elif bad == 'wrong_digest':
        (packet / 'config.json').write_text('{}')
    elif bad in ('outside', 'unknown_even_if_listed'):
        challenge = packet / 'challenge.json'
        record = read(challenge)
        rel = '../../truth.json' if bad == 'outside' else 'oracle.txt'
        if bad == 'unknown_even_if_listed':
            (packet / rel).touch()
        record['inputs'][rel] = digest(packet / rel)
        challenge.write_text(json.dumps(record))
        inventory.write_text(json.dumps({NAME: digest(challenge)}))
    elif bad == 'empty':
        inventory.write_text('{}')
    elif bad == 'duplicate':
        inventory.write_text('{"x":1,"x":2}')
    elif bad == 'truth':
        (sample / 'truth.json').write_text('{"other":1}')
    with pytest.raises(ValueError):
        isolate.execute(sample, '5')
    assert not (sample / 'preflight.json').exists()


@pytest.mark.parametrize('rel', [
    'truth.json', 'preflight.json', 'seal.json', 'reverse/freeze.json',
    'forward/perf.json', 'forward/' + NAME + '.json', 'reverse/' + NAME + '.json',
    'public/' + NAME + '/source/unit.sv',
])
def test_tamper_after_replay(sample, mock_worker, rel):
    isolate.execute(sample, '5')
    (sample / rel).write_text('{"different":1}')
    with pytest.raises(ValueError):
        isolate.verify(sample, stage='5')


def test_code_drift(sample, mock_worker, monkeypatch):
    isolate.execute(sample, '5')
    target = isolate.ROOT / 'tools/v13/portfolio.py'
    monkeypatch.setattr(isolate, 'digest', lambda p: 'changed' if p == target else digest(p))
    with pytest.raises(ValueError, match='preflight'):
        isolate.verify(sample)


def test_drift_during_replay(sample, mock_worker, monkeypatch):
    def change(*args, **kwargs):
        fake_worker(*args, **kwargs)
        (sample / 'truth.json').write_text(json.dumps({NAME: {'target': 2}}))

    monkeypatch.setattr(isolate.subprocess, 'run', change)
    with pytest.raises(ValueError, match='changed during replay'):
        isolate.execute(sample, '5')
    assert not (sample / 'reverse').exists()
    assert not (sample / 'seal.json').exists()
