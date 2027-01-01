"""Run the upstream HWE evaluator with run-scoped Docker cleanup labels."""

import os
from unittest.mock import patch


def main():
    from docker.models.containers import ContainerCollection
    from hwe_bench.harness.evaluator import CliArgs, get_parser

    label = os.environ["AICFLOW_HWE_LABEL"]
    original = ContainerCollection.create

    def label_container(collection, image, command=None, **kwargs):
        kwargs["labels"] = {**(kwargs.get("labels") or {}), "aicflow.experiment": label}
        kwargs["network_disabled"] = True
        return original(collection, image, command, **kwargs)

    args = get_parser().parse_args()
    with patch.object(ContainerCollection, "create", label_container):
        CliArgs.from_dict(vars(args)).run()


if __name__ == "__main__":
    main()
