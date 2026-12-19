"""Translate the public VCS RTL compile configuration into slang options."""
from dataclasses import dataclass, asdict
import hashlib
from pathlib import Path
import re
import shlex


@dataclass
class CompileManifest:
    top: str
    files: list[str]
    defines: list[str]
    include_dirs: list[str]
    parameters: dict[str, str]
    timescale: str | None
    hashes: dict[str, str]

    @classmethod
    def from_vcs(cls, root, argv, top, *, rtl_files, parameters=None, timescale=None):
        root = Path(root).resolve()
        allowed = set(rtl_files)
        files, defines, includes, hashes = [], [], [], {}
        params = dict(parameters or {})

        def checked(name, directory=False):
            path = (root / name).resolve()
            if not path.is_relative_to(root) or not (path.is_dir() if directory else path.is_file()):
                raise ValueError(f"invalid compile input {name}")
            relative = path.relative_to(root).as_posix()
            if not directory:
                hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            return relative

        def parse(words, base="", stack=()):
            nonlocal timescale
            i = 0
            while i < len(words):
                word = words[i]
                i += 1
                if word in {"-f", "-F"}:
                    name = checked(Path(base) / words[i])
                    i += 1
                    if name in stack:
                        raise ValueError("recursive filelist")
                    content = re.sub(r"/\*.*?\*/|//[^\n]*", "", (root / name).read_text(), flags=re.S)
                    parse(shlex.split(content, comments=True), str(Path(name).parent) if word == "-F" else "", (*stack, name))
                elif word.startswith("+define+"):
                    defines.extend(word[len("+define+"):].split("+"))
                elif word.startswith("+incdir+"):
                    includes.extend(checked(Path(base) / d, True) for d in word[len("+incdir+"):].split("+"))
                elif word.startswith("-timescale="):
                    timescale = word.split("=", 1)[1]
                elif word in {"-timescale", "-pvalue", "-P"}:
                    value = words[i]
                    i += 1
                    if word == "-timescale":
                        timescale = value
                    else:
                        key, val = value.split("=", 1)
                        if "." in key and not key.startswith(top + "."):
                            raise ValueError(f"unsupported hierarchical parameter override {key}")
                        params[key.removeprefix(top + ".")] = val
                elif word.startswith("-pvalue+"):
                    key, val = word[len("-pvalue+"):].split("=", 1)
                    if "." in key and not key.startswith(top + "."):
                        raise ValueError(f"unsupported hierarchical parameter override {key}")
                    params[key.removeprefix(top + ".")] = val
                elif word in {"-y", "-v"} or word.startswith("+libext+"):
                    raise ValueError(f"external library option requires explicit RTL manifest: {word}")
                elif word.endswith((".v", ".sv")):
                    name = (Path(base) / word).as_posix()
                    if name in allowed:
                        files.append(checked(name))

        parse(argv)
        if set(files) != allowed:
            raise ValueError(f"RTL sources absent from compile command: {sorted(allowed - set(files))}")
        for directory in includes:
            for path in sorted((root / directory).rglob("*")):
                if path.is_file() and path.suffix in {".vh", ".svh", ".v", ".sv", ".h"}:
                    checked(path)
        return cls(top, files, defines, includes, params, timescale, hashes)

    def verify(self, root):
        root = Path(root).resolve()
        for name, digest in self.hashes.items():
            path = (root / name).resolve()
            if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"compile input changed: {name}")

    def to_dict(self):
        return asdict(self)
