"""Elaborated port contracts, compiler diagnostics and parameter sweeps."""
from graphlib import CycleError, TopologicalSorter

from runtime.hardware.compile_manifest import CompileManifest
from runtime.hardware.rtl_ast import compile_rtl, source_span
from runtime.hardware_checkers import Finding, Status

DIAGNOSTICS = {
    "WIDTH": {"WidthExpand", "WidthTruncate", "SignConversion", "ArithOpMismatch",
              "SignCompare", "PortWidthExpand", "PortWidthTruncate", "ConstantConversion",
              "SignedIntegerOverflow"},
    "COMBINATIONAL": {"InferredLatch", "MultipleAlwaysAssigns", "MultipleContAssigns",
                      "MultipleUWireDrivers", "MultipleUDNTDrivers", "MixedVarAssigns"},
    "PARAMETERIZATION": {"IndexOOB", "RangeOOB", "RangeWidthOOB", "RangeSelectReversed",
                         "ValueMustBePositive", "ValueMustBeNonNegative"},
}


def inspect(root, top, files, *, defines=(), parameters=None, include_dirs=()):
    from pyslang.analysis import AnalysisManager
    from runtime.hardware.signal_dependency import build

    argv = [*files, *("+define+" + value for value in defines),
            *("+incdir+" + directory for directory in include_dirs)]
    manifest = CompileManifest.from_vcs(root, argv, top, rtl_files=files, parameters=parameters)
    driver, compilation, summary = compile_rtl(root, manifest)
    instances = [instance for instance in compilation.getRoot().topInstances if instance.name == top]
    ports = {}
    if len(instances) == 1 and not summary["errors"]:
        for port in instances[0].body.portList:
            port_type = getattr(port, "type", None)
            ports[port.name] = {
                "direction": getattr(getattr(port, "direction", None), "name", None),
                "width": getattr(port_type, "bitWidth", None),
                "signed": getattr(port_type, "isSigned", None),
                "type": str(port_type),
                "location": source_span(driver.sourceManager, root, port),
            }
    diagnostics = list(compilation.getAllDiagnostics())
    cycle = None
    if not summary["errors"]:
        analysis = AnalysisManager()
        analysis.analyze(compilation)
        diagnostics += list(analysis.getDiagnostics())
        cycle = combinational_cycle(build(compilation, driver.sourceManager, root))
    diagnostics = [{"code": str(item.code), "error": item.isError(),
                    "location": source_span(driver.sourceManager, root, item)} for item in diagnostics]
    return {"ports": ports, "errors": summary["errors"], "diagnostics": diagnostics,
            "parameters": dict(parameters or {}), "pyslang_version": summary["pyslang_version"],
            "cycle": cycle}


def optional_inspect(*args, **kwargs):
    try:
        return inspect(*args, **kwargs)
    except ModuleNotFoundError as error:
        if error.name != "pyslang":
            raise
        return None


def snapshot_findings(before, after, location=None):
    if after is None:
        return [Finding("ELABORATION", Status.TOOL_UNAVAILABLE, "info", location,
                        {"module": "pyslang"}, "The static front-end is unavailable.")]
    findings = static_findings(after, location)
    if before is not None:
        findings = compare_ports(before, after, location) + findings
    return findings


def combinational_cycle(graph):
    sorter = TopologicalSorter()
    locations = {}
    for edge in graph.edges:
        identifier = edge.get("assignment")
        if identifier is None or edge["kind"] not in {"DATA", "CONTROL"}:
            continue
        if graph.constructs[identifier]["sequential"]:
            continue
        source, target = edge["source"], edge["target"]
        sorter.add(target, source)
        locations[(source, target)] = edge["location"]
    try:
        sorter.prepare()
    except CycleError as error:
        cycle = error.args[1]
        return {"signals": cycle,
                "locations": [locations[pair] for pair in zip(cycle, cycle[1:])]}
    return None


def compare_ports(before, after, location=None):
    assumptions = ("The declared module port contract is frozen for this repair.",)
    if before["errors"] or after["errors"]:
        return [Finding("INTERFACE", Status.INCONCLUSIVE, "info", location, {},
                        "The port comparison requires two valid elaborations.", assumptions)]
    changes = []
    before_order, after_order = list(before["ports"]), list(after["ports"])
    if before["ports"].keys() == after["ports"].keys() and before_order != after_order:
        changes.append(Finding("INTERFACE.ORDER", Status.STATIC_WARNING, "error", location,
                               {"before": before_order, "after": after_order},
                               "The frozen positional port order changed.", assumptions))
    for name in sorted(before["ports"].keys() | after["ports"].keys()):
        old, new = before["ports"].get(name, {}), after["ports"].get(name, {})
        fields = ("direction", "width", "signed", "type")
        if not old or not new or any(old.get(field) != new.get(field) for field in fields):
            span = new.get("location") or old.get("location") or location
            # Renamed typedefs and representation-only changes require follow-up.
            incompatible = not old or not new or any(
                old.get(field) != new.get(field) for field in fields[:3])
            changes.append(Finding("INTERFACE.PORT", Status.STATIC_WARNING,
                                   "error" if incompatible else "warning", span,
                                   {"port": name, "before": old, "after": new},
                                   "The elaborated module port declaration changed.", assumptions))
    return changes or [Finding("INTERFACE", Status.INCONCLUSIVE, "info", location,
                               {"ports_compared": len(before["ports"])},
                               "Declared ports match. Signal roles require a semantic contract.", assumptions)]


def static_findings(result, location=None):
    findings = []
    cycle = result.get("cycle")
    if cycle:
        findings.append(Finding("COMBINATIONAL.CYCLE", Status.STATIC_WARNING, "warning",
                                next((span for span in cycle["locations"] if span), location), cycle,
                                "The signal-level dependency graph contains a combinational cycle.",
                                ("Bit selections and mutually exclusive guards can break a graph cycle.",)))
    for group, codes in DIAGNOSTICS.items():
        matches = [row for row in result["diagnostics"]
                   if row["code"].removeprefix("DiagCode(").removesuffix(")") in codes]
        for row in matches:
            findings.append(Finding(group + ".SLANG", Status.STATIC_WARNING, "warning",
                                    row["location"] or location, row,
                                    "Review the elaboration diagnostic under the selected parameters."))
        if not matches:
            findings.append(Finding(group, Status.INCONCLUSIVE, "info", location,
                                    {"parameters": result["parameters"]},
                                    "The selected diagnostic codes did not establish a violation."))
    return findings


def parameter_sweep(inspect_variant, profiles, location=None):
    if not profiles:
        return [Finding("PARAMETERIZATION.SWEEP", Status.NOT_APPLICABLE, "info", location,
                        {}, "No supported parameter profiles were supplied.")]
    findings = []
    for profile in profiles:
        result = inspect_variant(profile)
        errors = result["errors"]
        findings.append(Finding(
            "PARAMETERIZATION.SWEEP", Status.STATIC_WARNING if errors else Status.INCONCLUSIVE,
            "error" if errors else "info", location,
            {"parameters": profile, "errors": errors, "diagnostics": result["diagnostics"]},
            "Elaboration failed for a supported profile." if errors
            else "Elaboration completed. Behavioral parameter coverage requires simulation.",
            ("Every supplied profile is a supported public configuration.",),
        ))
    return findings
