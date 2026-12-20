"""Generate a predeclared synthetic template-out corpus, independent of the parser."""
import json
from pathlib import Path

# Each tuple: ordinary proposition, its opposite, and a meaning-preserving
# alternative form. Each family has distinct scope and event relationships.
FAMILIES = {
    "command": ("use the latched command parameters at execution", "use live command inputs at execution", "execute with settings sampled at request acceptance"),
    "drain": ("drain all accepted reads before completion", "complete while reads remain outstanding", "wait for every read response before reporting completion"),
    "startup": ("block acceptance while reset is asserted", "accept requests during reset", "keep the input handshake disabled during active reset"),
    "transport": ("return FIFO words in order and unchanged", "reorder or modify FIFO words", "preserve the sequence and data of accepted FIFO words"),
    "residency": ("preserve resident lines until request completion", "evict resident lines before request completion", "retain cached lines through the end of the request"),
}
# Template families are assigned before implementation. The four scope forms
# vary the public interface context without implying new behavior.
SCOPES = ("Interface alpha", "Interface beta", "Interface gamma", "Interface delta")
TEMPLATES = {
    "positive": ("The unit must {p}.", "The controller shall {p}.", "It is required to {p}.", "Always {q}.", "The implementation is obliged to {q}."),
    "opposite": ("The unit must {n}.", "The controller shall {n}.", "It is required to {n}.", "Always {n}.", "The implementation is obliged to {n}."),
    "permission": ("The unit may {n}.", "It need not {p}.", "The controller is permitted to {n}.", "There is no obligation to {q}.", "Optionally {n}."),
    "exception": ("The unit must {p} unless cancellation is confirmed.", "The controller shall {p} except when cancellation is confirmed.", "The unit must {p} if cancellation is not confirmed.", "Always {q} unless cancellation is confirmed.", "When cancellation is absent, the implementation is obliged to {q}."),
    "unknown": ("The unit must {p}. The unit must {n}.", "Whether to {p} is unspecified.", "The unit may {p} or {n}.", "Always {q}. Always {n}.", "It is unclear whether to {q}."),
}


def generate():
    result = []
    for family, (p, n, q) in FAMILIES.items():
        for category, templates in TEMPLATES.items():
            for index, template in enumerate(templates):
                split = "development" if index < 3 else "challenge"
                for scope in SCOPES[:4 if category == "positive" else 2]:
                    result.append({"id": f"{family}-{category}-{index}-{scope.split()[-1]}", "family": family,
                        "category": category, "template_family": f"{family}-{category}-{index}", "split": split,
                        "text": f"{scope}: {template.format(p=p,n=n,q=q)}", "scope": scope.lower().split()[-1],
                        "expected": {"positive":"MUST", "opposite":"MUST_NOT", "permission":"PERMISSION", "exception":"CONDITIONAL", "unknown":"UNRESOLVED"}[category]})
    return result


if __name__ == "__main__":
    import sys
    with Path(sys.argv[1]).open("x") as stream:
        json.dump(generate(), stream, ensure_ascii=False, indent=2)
