"""Pinned pyslang adapter for actual RTL elaboration."""
from pathlib import Path
import shlex
import hashlib
from contextvars import ContextVar

ALLOW_FORWARD_REFERENCES = ContextVar("allow_forward_references", default=False)


def compile_rtl(root, manifest):
    import pyslang
    from pyslang import driver

    root = Path(root).resolve()
    manifest.verify(root)
    d = driver.Driver()
    d.addStandardArgs()
    args = ["slang", "--top", manifest.top]
    if ALLOW_FORWARD_REFERENCES.get():
        args.append("--allow-use-before-declare")
    if manifest.timescale:
        args += ["--timescale", manifest.timescale]
    args += ["-D" + value for value in manifest.defines]
    args += ["-I" + str(root / name) for name in manifest.include_dirs]
    args += ["-G" + key + "=" + value for key, value in manifest.parameters.items()]
    args += [str(root / name) for name in manifest.files]
    if not (d.parseCommandLine(shlex.join(args)) and d.processOptions() and d.parseAllSources()):
        raise ValueError("slang compile setup failed")
    compilation = d.createCompilation()
    diagnostics = compilation.getAllDiagnostics()
    manifest.verify(root)
    for buffer in d.sourceManager.getAllBuffers():
        path = Path(str(d.sourceManager.getFullPath(buffer))).resolve()
        if path.is_file():
            if not path.is_relative_to(root):
                raise ValueError(f"elaboration read source outside snapshot: {path}")
            manifest.hashes[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    summary = {"pyslang_version": pyslang.__version__, "compile": manifest.to_dict(),
               "diagnostics": [{"code": str(diag.code), "error": diag.isError()} for diag in diagnostics],
               "errors": sum(diag.isError() for diag in diagnostics)}
    return d, compilation, summary


def source_span(manager, root, node):
    region = getattr(node, "sourceRange", None)
    location = region.start if region else getattr(node, "location", None)
    if location is None:
        return None
    location = manager.getFullyOriginalLoc(location)
    path = Path(str(manager.getFullPath(location.buffer))).resolve()
    if not path.is_relative_to(root):
        return None
    start = manager.getLineNumber(location)
    end = manager.getLineNumber(manager.getFullyOriginalLoc(region.end)) if region else start
    return {"path": path.relative_to(root).as_posix(), "start_line": start, "end_line": max(start, end)}
