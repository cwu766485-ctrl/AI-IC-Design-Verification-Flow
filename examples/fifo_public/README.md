# Synthetic FIFO

`fifo.sv` was written for this public example. `contract.json` binds an 8-bit, depth-three synchronous FIFO with a rising-edge clock, active-high synchronous reset, show-ahead data, full replacement and empty bypass.

The public controls are defined as source edits in `tools/fifo_cost.py`. They exercise data order, both simultaneous-operation policies, wrap and reset. The separately authored smoke bench in `tests/fixtures/fifo_independent.sv` checks a frozen specimen with fixed transactions. Both are public development fixtures.
