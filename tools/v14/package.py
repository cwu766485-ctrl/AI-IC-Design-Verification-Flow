"""Package only a verified public allowlist. Reopen and recheck every archived byte."""
from hashlib import sha256
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from tools.v13.isolate import ROOT
from tools.v12.transfer.score import require

FILES = set('''REPORT_CN.md reproduce.md protocol.json gates.json admission.csv lost24.csv paired.csv
projects.csv cost.csv ablation.csv simulation.json training_receipt.json tests.json model.json trainer_raw.json
source_audit.json method.json historical_replay.json perturbation.json mechanism.json diagnostic_audit.json
diagnostic.csv corpus.json perturb.json contract.json summary.csv leave_one_out.csv'''.split())


def safe(payload):
    text = payload.decode('utf-8')
    return not re.search(r'/(?:home|tmp|var/tmp|mnt|root|Users)/|[A-Za-z]:[\\/]|'
                         r'gh[pousr]_[A-Za-z0-9]{25,}|sk-[A-Za-z0-9_-]{24,}|BEGIN .*PRIVATE KEY|'
                         r'(?i:authorization:\s*bearer)|"(?:target|source_code|patch|stimulus)"\s*:',text)


def manifest(payloads):
    return ''.join(f'{sha256(payloads[k]).hexdigest()}  {k}\n' for k in sorted(payloads)).encode()


def verify_zip(path):
    with ZipFile(path) as archive, tempfile.TemporaryDirectory() as tmp:
        require(len(archive.namelist())==len(FILES)+1 and set(archive.namelist())==FILES|{'SHA256SUMS'}
                and archive.testzip() is None, 'unexpected zip scope or damaged entries')
        archive.extractall(tmp)
        data = {k:(Path(tmp)/k).read_bytes() for k in FILES}
        require(all(safe(b) for b in data.values()) and manifest(data)==(Path(tmp)/'SHA256SUMS').read_bytes(),
                'archive audit failed')
    return len(data)


def package(source, out):
    # A fresh reproduction uses its own receipts. Narrative describes the archived R1 only.
    docs = ROOT/'docs/v1.4/r1'
    files = {k:((docs if k.endswith('.md') else source)/k).read_bytes() for k in FILES}
    for name, payload in files.items():
        require(safe(payload), 'unsafe export '+name)
    files['SHA256SUMS'] = manifest(files)
    with ZipFile(out, 'x') as archive:
        for name in sorted(files):
            info = ZipInfo(name)
            info.external_attr = 0o600 << 16
            archive.writestr(info, files[name], compress_type=ZIP_DEFLATED)
    return verify_zip(out)
