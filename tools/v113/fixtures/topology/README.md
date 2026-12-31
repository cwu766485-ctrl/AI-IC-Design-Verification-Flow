# V1.13 blind transfer fixture

The fixture contains 18 synthetic cases in 9 named and anonymous pairs. Each pair has identical inputs, observation packing and expected output across its two representations. Its public, private and stress datasets contain distinct stimuli. Qualification uses a Python behavioral model independently of the SystemVerilog implementation.

Run from this directory with Python 3.10 or newer and Icarus Verilog on `PATH`.

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 transfer.py generate --data rebuilt
python3 transfer.py verify --data rebuilt
python3 transfer.py qualify --data rebuilt --report rebuilt-preflight.json
```

`freeze.json` records the initial selection, portable recipe hashes and data hashes. `preflight.json` records independently simulated observable behavior for correct and faulty implementations in all splits. A separate `harness_preflight.py` checks compatibility with the existing repository evaluator and requires that repository and its dependencies on `PYTHONPATH`. Both evaluators leave the frozen fixture intact. The independent preflight reports named and anonymous equivalence for each split and each simulated implementation.
