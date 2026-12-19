"""Diagnostic examples of lexical contract selection, separate from benchmark scores.

These synthetic counterexamples are purpose-built to expose coverage boundaries.
They do not exercise sampling, promotion, ranking, repair or the trusted evaluator.
"""
import json

from runtime.localization.obligation_trace import spec_bindings

# family, public checker complaint, known mismatch mask, positive, paraphrase, contrary requirement
CASES = [
    ("command", "Data mismatch", 8,
     "At launch use the latched command parameters.",
     "Use the settings sampled when the operation starts.",
     "At launch do not use the latched command parameters. Use live inputs."),
    ("drain", "Completed with 2 accepted reads outstanding", 0,
     "Drain outstanding reads before completion.",
     "Wait for every read reply before reporting success.",
     "There is no requirement to drain outstanding reads before completion."),
    ("startup", "Early handshake", 0,
     "Do not accept transfers during reset.",
     "Keep the input blocked while reset is asserted.",
     "Accept transfers even during reset."),
    ("transport", "Data mismatch", 1,
     "The FIFO returns words in order and unchanged.",
     "The FIFO preserves sequence and every data bit.",
     "The FIFO need not return words in order or leave them unchanged."),
    ("residency", "Timeout", 0,
     "Preserve resident lines. Complete requests.",
     "Keep cached lines intact and finish each operation.",
     "The unit need not preserve resident lines or complete requests."),
]


def probe():
    results = {}
    for family, symptom, mask, *texts in CASES:
        results[family] = {
            label: family in spec_bindings(text, symptom, {"xor_mask": mask})
            for label, text in zip(("positive", "paraphrase", "contrary"), texts, strict=True)
        }
    return results


if __name__ == "__main__":
    print(json.dumps(probe(), indent=2))
