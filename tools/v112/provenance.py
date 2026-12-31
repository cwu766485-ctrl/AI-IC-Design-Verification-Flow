#!/usr/bin/env python3
"""Rebuild the ten public V1.12 historical RTL provenance records offline.

Supply --cache-root a=PATH and --cache-root b=PATH for Git caches laid out
as OWNER/REPO. If py2hwsw lives separately, add --cache-root a-iobundle=PATH.
Optional --fixture-root a=PATH / b=PATH adds byte checks for each group's
public data and license sidecars. Supply --iverilog-dir PATH to replay those
public benches against Git-extracted parent and fix versions of the RTL.
No private fixture paths are opened.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


CASES = [{'group': 'a',
  'uid': 'd59ea99b929cdeef',
  'repo': 'BrunoLevy/learn-fpga',
  'default_ref': 'refs/heads/master',
  'tip': 'f5ada24ae6cca67d99889daec2c4ee44a6e59417',
  'parent': 'afda9161fa211ddf12c68528c69be6344906d102',
  'fix': 'ecfed6562666925a9e904f73ab50b625c7df8ca8',
  'paths': ['FemtoRV/RTL/PROCESSOR/femtorv32_quark.v'],
  'license_path': 'FemtoRV/LICENSE.md',
  'license_claim': 'BSD-3-Clause'},
 {'group': 'a',
  'uid': '9707cec036f63582',
  'repo': 'asicguy/gplgpu',
  'default_ref': 'refs/heads/master',
  'tip': '35a79805f5eb4c9da4d5928c2941ed09ca29fa47',
  'parent': '4df26645eead0e7249fb71af921ebfe4e702a90c',
  'fix': 'e85bb0065a2d9e05d344cc3c1301ad7dd49d34be',
  'paths': ['hdl/lucy_tc/de3d_tc_addr_in.v', 'hdl/lucy_tc/de3d_tc_clamp.v'],
  'license_path': 'LICENSE',
  'license_claim': 'GPL-3.0-or-later'},
 {'group': 'a',
  'uid': 'de03229f5acaa414',
  'repo': 'circuitvalley/mipi_csi_receiver_FPGA',
  'default_ref': 'refs/heads/master',
  'tip': 'dda15e9a03596b28d50d965b28df66a31de10ed7',
  'parent': '413bba9bda4424d61cbb2b329be895cb617b777c',
  'fix': 'a7a513150960b187d27331c5da0e363020a87693',
  'paths': ['FPGA/debayer_filter.v'],
  'license_path': 'README.md',
  'license_claim': 'CC-BY-3.0; source header'},
 {'group': 'a',
  'uid': '142b0a02eb8c2b39',
  'repo': 'enjoy-digital/litesdcard',
  'default_ref': 'refs/heads/master',
  'tip': '376330c56ab83362b2c01b409649c4acd2dda48c',
  'parent': '4fe169f3081d7b9eb8742ed7e5966b8391aabe92',
  'fix': '7d5ff2bd08c106f1aa972656ed47ecc915f47584',
  'paths': ['litesdcard/emulator/verilog/sd_link.v',
            'litesdcard/emulator/verilog/sd_common.v',
            'litesdcard/emulator/verilog/sd_params.vh',
            'litesdcard/emulator/verilog/sd_const.vh'],
  'license_path': 'LICENSE',
  'license_claim': 'Apache-2.0 source headers; BSD-2-Clause root'},
 {'group': 'a',
  'uid': '71983b2a6e8a35fd',
  'repo': 'IObundle/py2hwsw',
  'default_ref': 'refs/heads/main',
  'tip': '3fa0b626b14dbaac1897797e5e4e5be08d694eb9',
  'parent': 'd5da478713b8dac476f36bd94943d99e76822451',
  'fix': 'ad113d18ca234c882e006b3cd28dad3f5ea38249',
  'paths': ['py2hwsw/lib/hardware/memories/regfile/iob_regfile_at2p/hardware/src/iob_regfile_at2p.v'],
  'license_path': 'LICENSE',
  'license_claim': 'MIT'},
 {'group': 'b',
  'uid': '396e8559b7cf425b',
  'repo': 'regymm/quasiSoC',
  'default_ref': 'refs/heads/master',
  'tip': 'a5d2abefe7654a6f2d022b20807ca0b4862f732d',
  'parent': '69d9a68130f4718de4ae3a7a104eb667d578c58e',
  'fix': '504b1f3615e54fb2de4e12a0c6cd94abc172976a',
  'paths': ['rtl/QuasiSoC/interrupt/timer_interrupt.v', 'rtl/board-specific/squeakyboard/quasi.vh'],
  'license_path': 'LICENSE',
  'license_claim': 'GPL-3.0-or-later'},
 {'group': 'b',
  'uid': '10cfdae0d6e5a151',
  'repo': 'riscv-mcu/e203_hbirdv2',
  'default_ref': 'refs/heads/master',
  'tip': '9f3e34f337f5d0a1236a285871ffa2032491617a',
  'parent': 'c50ede9b2aff413f48fe6781c9571190ecfbdfa4',
  'fix': '0f9069302b63e968648ff60be6c8603420781bc8',
  'paths': ['rtl/e203/perips/apb_uart/uart_interrupt.v'],
  'license_path': 'LICENSE',
  'license_claim': 'SHL-0.51 (RTL header); Apache-2.0 (repository)'},
 {'group': 'b',
  'uid': '6e2a49f4baf642c3',
  'repo': 'rejunity/tt05-spiking-neural-net',
  'default_ref': 'refs/heads/main',
  'tip': '1b496c03dff053b283efb6b25eae6cb3a6f1ddb7',
  'parent': '58a1b044d6083aefd18623e83f30840d6241fd77',
  'fix': '7830546812beec8d653630601ccff9edc0fade87',
  'paths': ['src/tt_um_rejunity_snn.v',
            'src/neuron_lif.v',
            'src/membrane.v',
            'src/signed_clamped_adder.v',
            'src/adder_tree.v',
            'src/multiplier_accumulator.v'],
  'license_path': 'LICENSE',
  'license_claim': 'Apache-2.0'},
 {'group': 'b',
  'uid': 'e739a297bd4b56b4',
  'repo': 'styczynski/fpga-verilog',
  'default_ref': 'refs/heads/master',
  'tip': '840758a1130dd35d09338ef1c206db3c6d0b10bc',
  'parent': '6791a4116bd115f793ea3fce888edce0f98c8d93',
  'fix': 'a00085d604a825f2327387b97d5975dcf0601c00',
  'paths': ['components/FreqDivider/FreqDivider.v'],
  'license_path': 'LICENSE',
  'license_claim': 'MIT'},
 {'group': 'b',
  'uid': 'f285a8c3f58b6b67',
  'repo': 'Oak-Development-Technologies/ice40_spi_io_expander',
  'default_ref': 'refs/heads/main',
  'tip': '5d0f9aa4f3c26e9bdc29f24e79b73c93cfd54c1c',
  'parent': '6f5c7504636c301afe58110a9ae9f7eda5c225a3',
  'fix': '0e42aa3e8a967e7f5fd10e5e95afd44a8d3ee578',
  'paths': ['src/pwm.v'],
  'license_path': 'LICENSE',
  'license_claim': 'MIT'}]

SELECTION_SHA256 = {
    'a': 'c412f2058bafc472dec8e063cf9e226796a0381178c522daeca444f573b55f9c',
    'b': 'd47a55f614ee1a92298d9b8b4ad2ba5a9f45d6d370cbb6933c2940f3ae893244',
}
SHL_SHA256 = '3a8703a66bc3ac9a0c001549499b2528b01bc0e5a12c6fd968f7551e5b320448'

REVIEWS = {
    'd59ea99b929cdeef': {
        'mechanism': 'RV32 JALR target alignment',
        'history': 'The upstream commit states that JALR must clear target bit zero. The selected Quark hunk does exactly that. Analogous fixes to sibling cores are outside this fixture.',
        'testbench': 'Checks fetch addresses with even and odd indirect targets. One hierarchical write initializes dut.aluShamt to idle, so the setup is not strictly black-box.',
        'support_modules': [],
    },
    '9707cec036f63582': {
        'mechanism': 'Clocked texture tag-address assignment ordering',
        'history': 'The upstream commit identifies a simulation bug. Four tag-address updates in the affected format use blocking assignments on a clock edge and become nonblocking in the fix. The separate compare-module patch is outside this fixture.',
        'testbench': 'The bench samples four output ports in the inactive region via #0 and again at the falling edge. This tests HDL event ordering; it does not establish a synthesized datapath difference.',
        'support_modules': [],
    },
    'de03229f5acaa414': {
        'mechanism': 'Stale pending debayer valid flag after frame reset',
        'history': 'The historical diff adds a reset assignment to the pending data-valid register. The two other edits are comments correcting the documented color width.',
        'testbench': 'Checks the valid output port across frame boundaries, with a separate behavioral line RAM in the testbench. The vendor-generated RAM is outside the fixture.',
        'support_modules': ['line_ram_dp'],
        'license_note': 'The particular RTL file in both revisions explicitly states CC BY 3.0 Unported and credits Gaurav Singh. The repository README contains both 3.0 and 4.0 statements. Preserve the file attribution and the link to the 3.0 terms when distributing this RTL.',
    },
    '142b0a02eb8c2b39': {
        'mechanism': 'SD CMD6 capabilities lost to conditional-expression precedence',
        'history': 'The default-branch merge and its first-parent diff identify the same explicitly reported precedence bug. Only sd_link changes in the measured source closure; the capabilities base must survive at either high-speed setting.',
        'testbench': 'Drives SD link commands and checks a packed subset of payload and transfer control through ports.',
        'support_modules': [],
        'license_note': 'sd_link.v and sd_common.v expressly use Apache-2.0 and carry Google and Micah Elizabeth Scott notices. The two included headers have no separate license notice. The root LICENSE is BSD-2-Clause and the staged root copy does not contain the Apache-2.0 text. Carry both sets of notices and include the full Apache-2.0 license with redistributed sources.',
    },
    '71983b2a6e8a35fd': {
        'mechanism': 'Extra read latency from synchronizing an entire register array',
        'history': 'The upstream fix removes the additional synchronizer from the register-file read path and retains the output register. This verifies the historical digital timing change without claiming CDC safety.',
        'testbench': 'Verifies enabled reads and separate reset behavior at the output port using three local behavioral models for generated dependency modules.',
        'support_modules': ['iob_reg', 'iob_reg_e', 'iob_sync'],
    },
    '396e8559b7cf425b': {
        'mechanism': 'Timer divider cannot reach a divider period beyond 16 cycles',
        'history': 'The mixed upstream timer-fix commit widens tic_reg from four to sixteen bits. The board header changes only by a commented macro, and the same commit also changes the unused IRQ interface.',
        'testbench': 'Uses a period of 19 and observes the timer bus output. Named connections omit both spellings of the changed IRQ port so the same bench tests both revisions.',
        'support_modules': [],
    },
    '10cfdae0d6e5a151': {
        'mechanism': 'UART interrupt decode and idle IIR consistency',
        'history': 'The explicit upstream UART interrupt bug fix corrects the IIR reset value and checks the cause bits when driving interrupt_o.',
        'testbench': 'Drives causes, clears, priority, and reset through ports and observes the IRQ and IIR outputs.',
        'support_modules': [],
        'license_note': 'The selected RTL header states Solderpad Hardware License 0.51, which differs from the root Apache-2.0 text. The staged Solderpad supplement is checked separately by digest.',
    },
    '6e2a49f4baf642c3': {
        'mechanism': 'Third-layer weights overlap second-layer weights',
        'history': 'The upstream commit explicitly fixes overlapping weights by using the cumulative third-layer offset. Its same-file delta also reverses upload byte order and changes reset thresholds. The fixture qualifies the coupled historical revisions and its result cannot be attributed solely to the overlap.',
        'testbench': 'Loads weights over the input ports and observes the final-layer spike output. The public bench uses eight input bits and tests the combined revision behavior.',
        'support_modules': [],
    },
    'e739a297bd4b56b4': {
        'mechanism': 'Divider enable pulses twice per full divided-clock period',
        'history': 'The upstream commit explicitly reports the doubled enable frequency. The selected divider hunk gates the enable at only one clock phase. Companion UART changes are outside the selected closure.',
        'testbench': 'Tests the square-wave and clock-enable ports with integer rates and reset/restart stimuli.',
        'support_modules': [],
    },
    'f285a8c3f58b6b67': {
        'mechanism': 'PWM period and startup duty inconsistent with a six-bit duty field',
        'history': 'The upstream top already extracts and documents a six-bit duty field. The historical commit corrects the PWM counter to six bits and default duty to zero, as part of a combined port-width and board-integration change. The commit subject is generic; the preexisting six-bit field and actual delta provide the technical evidence.',
        'testbench': 'Checks the output waveform through the PWM port. Its six-bit duty signal is zero-extended when connected to the historical seven-bit input, so the qualification includes an interface-width transition.',
        'support_modules': [],
    },
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(repo, *args):
    return subprocess.run(
        ['git', '--no-replace-objects', '-C', str(repo), *args],
        env={**os.environ, 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout


def git_text(repo, *args):
    return git(repo, *args).decode('utf-8').strip()


def blob(repo, commit, path):
    revision = f'{commit}:{path}'
    object_id = git_text(repo, 'rev-parse', '--verify', revision)
    require(git_text(repo, 'cat-file', '-t', object_id) == 'blob', f'{revision} is not a blob')
    data = git(repo, 'cat-file', 'blob', object_id)
    object_hash = hashlib.new('sha1' if len(object_id) == 40 else 'sha256')
    object_hash.update(f'blob {len(data)}\0'.encode('ascii'))
    object_hash.update(data)
    require(object_hash.hexdigest() == object_id, f'Git blob content is inconsistent for {revision}')
    return {'blob': object_id, 'bytes': len(data), 'sha256': sha256(data)}


def read_fixture(root, relative_path):
    path = root / relative_path
    require(path.resolve() == path.absolute(), f'Symlink in fixture path {relative_path}')
    return path.read_bytes()


def verify_public(root, case, records, licenses, review):
    uid, group = case['uid'], case['group']
    public = Path('data') / uid / 'public'
    actual_names = {file.name for file in (root / public).iterdir()}
    sources = {Path(path).name: path for path in case['paths']}
    require(len(sources) == len(case['paths']), f'{uid}: colliding upstream file basenames')
    require(actual_names == sources.keys() | {'bench.sv', 'case.json'}, f'{uid}: unexpected public directory entries')
    metadata_data = read_fixture(root, public / 'case.json')
    metadata = json.loads(metadata_data)
    require(sorted(metadata['files'] + metadata['headers']) == sorted(sources), f'{uid}: public compilation list differs from selected Git paths')
    for name, path in sources.items():
        data = read_fixture(root, public / name)
        require(sha256(data) == records['parent'][path]['sha256'], f'{uid}: {name} differs from parent blob')
    bench_data = read_fixture(root, public / 'bench.sv')
    bench = re.sub(r'//[^\n]*|/\*.*?\*/', '', bench_data.decode('utf-8'), flags=re.DOTALL)
    modules = re.findall(r'\bmodule\s+(\w+)', bench)
    require(modules == ['tb', *review['support_modules']], f'{uid}: unexpected modules in public bench')
    allowed_tasks = {'$display', '$finish', '$fatal'}
    require(set(re.findall(r'\$\w+', bench)) <= allowed_tasks, f'{uid}: unexpected system task in public bench')
    require(not re.search(r'`include\b|\b(?:force|release|import)\b', bench), f'{uid}: unexpected dependency or forced state in public bench')
    references = sorted(set(re.findall(r'\bdut\s*\.\s*(\w+)', bench)))
    require(references == (['aluShamt'] if uid == 'd59ea99b929cdeef' else []), f'{uid}: unexpected hierarchical DUT reference')
    for side in ['parent', 'fix']:
        filename = f'{uid}-{side}.txt' if group == 'a' else f'{uid}.txt'
        license_data = read_fixture(root, Path('data/licenses') / filename)
        require(sha256(license_data) == licenses[side]['sha256'], f'{uid}: license export differs from {side} Git blob')
    details = {
        'public_rtl_matches_parent': True,
        'bench_sha256': sha256(bench_data),
        'case_json_sha256': sha256(metadata_data),
        'public_observations': len(metadata['expected']),
        'hierarchical_dut_references': references,
        'license_exports_match_git': True,
    }
    if uid == '10cfdae0d6e5a151':
        supplement = read_fixture(root, Path('solderpad-0.51.txt'))
        require(sha256(supplement) == SHL_SHA256, f'{uid}: Solderpad supplement hash differs')
        details['solderpad_supplement'] = {
            'sha256': SHL_SHA256,
            'source': 'https://raw.githubusercontent.com/spdx/license-list-data/v3.27.0/text/SHL-0.51.txt',
        }
    return details


def replay_public(repo, root, case, records, simulator):
    uid = case['uid']
    public = Path('data') / uid / 'public'
    metadata = json.loads(read_fixture(root, public / 'case.json'))
    bench_data = read_fixture(root, public / 'bench.sv')
    expected = metadata['expected']
    results = {}
    for side in ['parent', 'fix']:
        with tempfile.TemporaryDirectory(prefix='history-provenance-') as directory:
            run_root = Path(directory)
            (run_root / 'bench.sv').write_bytes(bench_data)
            for path, entry in records[side].items():
                (run_root / Path(path).name).write_bytes(git(repo, 'cat-file', 'blob', entry['blob']))
            compile_result = subprocess.run(
                [str(simulator / 'iverilog'), '-g2012', '-s', 'tb', '-I', '.', '-o', 'bench.vvp', 'bench.sv', *metadata['files']],
                cwd=run_root, capture_output=True, text=True, timeout=30,
            )
            require(compile_result.returncode == 0, f'{uid}: {side} simulation failed to compile: {compile_result.stderr}')
            run_result = subprocess.run(
                [str(simulator / 'vvp'), '-n', 'bench.vvp'],
                cwd=run_root, capture_output=True, text=True, timeout=30,
            )
            require(run_result.returncode == 0, f'{uid}: {side} simulation failed: {run_result.stderr}')
        samples = re.findall(r'^OBS (\d+) ([01xzXZ]+)$', run_result.stdout, flags=re.MULTILINE)
        require([int(index) for index, _ in samples] == list(range(len(expected))), f'{uid}: {side} observations are missing, reordered, or duplicated')
        actual = [int(bits, 2) if re.fullmatch('[01]+', bits) else bits for _, bits in samples]
        results[side] = {
            'observations': len(actual),
            'mismatches': sum(observed != reference for observed, reference in zip(actual, expected)),
            'compile_warning_count': compile_result.stderr.lower().count('warning:'),
        }
    require(results['parent']['mismatches'] > 0 and results['fix']['mismatches'] == 0, f'{uid}: public observations do not qualify both historical revisions')
    return results


def audit_case(case, cache_roots, fixture_roots, simulator):
    uid, group = case['uid'], case['group']
    root = cache_roots[group]
    if case['repo'] == 'IObundle/py2hwsw':
        root = cache_roots.get('a-iobundle', root)
    repo = root / case['repo']
    remote = git_text(repo, 'config', '--local', '--get', 'remote.origin.url')
    canonical_remote = f'https://github.com/{case["repo"]}.git'
    origin = re.sub(r'^git@github\.com:|^ssh://git@github\.com/', 'https://github.com/', remote)
    require(origin.lower().removesuffix('.git') == canonical_remote.lower().removesuffix('.git'), f'{uid}: origin differs from the declared public project')
    require(git_text(repo, 'symbolic-ref', 'HEAD') == case['default_ref'], f'{uid}: cached default ref differs from the declared ref')
    tip = git_text(repo, 'rev-parse', '--verify', case['tip'] + '^{commit}')
    parents = git_text(repo, 'show', '-s', '--format=%P', case['fix']).split()
    require(parents and parents[0] == case['parent'], f'{uid}: claimed parent is not the fix first parent')
    require(case['fix'] in git_text(repo, 'rev-list', '--first-parent', tip).splitlines(), f'{uid}: fix is not on the pinned tip first-parent chain')
    records = {}
    licenses = {}
    for side in ['parent', 'fix']:
        records[side] = {path: blob(repo, case[side], path) for path in case['paths']}
        licenses[side] = blob(repo, case[side], case['license_path'])
    changed = [path for path in case['paths'] if records['parent'][path] != records['fix'][path]]
    require(changed, f'{uid}: no selected RTL or headers changed')
    review = REVIEWS[uid]
    details = {
        **case,
        **review,
        'origin': canonical_remote,
        'commit_date': git_text(repo, 'show', '-s', '--format=%cI', case['fix']),
        'commit_subject': git_text(repo, 'show', '-s', '--format=%s', case['fix']),
        'parents': parents,
        'fix_on_pinned_first_parent_chain': True,
        'changed_fixture_paths': changed,
        'license_objects': licenses,
    }
    if group in fixture_roots:
        details['public_fixture'] = verify_public(fixture_roots[group], case, records, licenses, review)
    if simulator:
        details['public_replay'] = replay_public(repo, fixture_roots[group], case, records, simulator)
    if group == 'a':
        records['license'] = licenses['fix']
    return records, details


def parse_roots(pairs, accepted):
    roots = {}
    for pair in pairs:
        key, separator, value = pair.partition('=')
        require(separator and key in accepted and value and key not in roots, f'Invalid or repeated root mapping {pair!r}')
        roots[key] = Path(value).resolve(strict=True)
    return roots


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-root', action='append', required=True, metavar='GROUP=PATH')
    parser.add_argument('--fixture-root', action='append', default=[], metavar='GROUP=PATH')
    parser.add_argument('--iverilog-dir', type=Path, help='directory with Icarus Verilog iverilog and vvp binaries')
    parser.add_argument('--out', type=Path, default=Path.cwd(), help='directory for the three JSON outputs')
    args = parser.parse_args()
    try:
        cache_roots = parse_roots(args.cache_root, {'a', 'a-iobundle', 'b'})
        fixture_roots = parse_roots(args.fixture_root, {'a', 'b'})
        require({'a', 'b'} <= cache_roots.keys(), 'Supply cache roots for both cohorts a and b')
        simulator = args.iverilog_dir.resolve(strict=True) if args.iverilog_dir else None
        if simulator:
            require({'a', 'b'} <= fixture_roots.keys(), 'Supply fixture roots for both cohorts to replay the public benches')
            version = subprocess.run(
                [str(simulator / 'iverilog'), '-V'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, timeout=30, check=True,
            ).stdout.splitlines()[0].strip()
        for group, root in fixture_roots.items():
            require(sha256(read_fixture(root, Path('selection.json'))) == SELECTION_SHA256[group], f'{group}: selection receipt hash differs')
        ledgers = {'a': {}, 'b': {}}
        notes = {}
        owners = {}
        shared = set()
        for case in CASES:
            uid, group = case['uid'], case['group']
            records, details = audit_case(case, cache_roots, fixture_roots, simulator)
            ledgers[group][uid] = records
            notes[uid] = details
            for side in ['parent', 'fix']:
                for entry in records[side].values():
                    digest = entry['sha256']
                    owner = owners.setdefault(digest, uid)
                    if owner != uid:
                        shared.add((owner, uid, digest))
        require(len({case['repo'].lower() for case in CASES}) == len(CASES), 'Repeated repository in the cohorts')
        args.out.mkdir(parents=True, exist_ok=True)
        for group, ledger in ledgers.items():
            write_json(args.out / f'{group}-blobs.json', ledger)
        audit = {
            'audit_scope': 'Pinned public Git objects and optional staged public fixtures. Fixed hashes come from Git objects. Private DUT, hidden benches, solver code and results are outside this audit.',
            'selection_sha256': SELECTION_SHA256,
            'cases': notes,
            'distinct_public_repositories': len(CASES),
            'cross_case_identical_rtl_sha256': sorted(shared),
            'related_cases': 'QuasiSoC and FreqDivider both use dividers, but their bugs concern counter reachability and enable phase respectively. QuasiSoC and Hbirdv2 both contain interrupt logic, but the selected timer fixture observes only bus timekeeping. No duplicate selected source blob or evident copied affected implementation was found among the ten.',
            'fixture_validation': 'No third-party project scripts or copied private fixed fixtures were run or inspected.',
        }
        if simulator:
            audit['public_replay'] = {
                'simulator': version,
                'compile': ['iverilog', '-g2012', '-s', 'tb', '-I', '.', '-o', 'bench.vvp', 'bench.sv', '<case.json files>'],
                'run': ['vvp', '-n', 'bench.vvp'],
                'inputs': 'Original public bench and expected values, plus parent and fixed RTL and headers extracted directly from verified Git objects into separate temporary directories.',
            }
        write_json(args.out / 'audit-notes.json', audit)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
