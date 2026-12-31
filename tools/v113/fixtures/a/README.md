# Historical RTL fixture group A

The group was preselected from anonymous public Git history and existing public mirrors. Selection required a functional hardware change on pinned first-parent history, an independently expressible black-box contract, and a distinct repository owner within the 0–M partition. The three V1.12 audit documents supplied the owner and lineage exclusion list. Qualification used the V1.10 evaluator and no repair trials.

`selection.json` and `selection.sha256` lock five candidates before simulation. The lock records each public commit, first parent, pinned head, exact blob receipts, test seed and license provenance. Where the historical snapshot predates the repository's license file, the receipt records the pinned public head that supplied it. A single upstream source rename uses the fixed basename in both packets while preserving the exact file bytes and both Git paths.

Run the fixture generator with Python and Git from this directory. Supply complete public bare mirrors arranged under `owner/repository` with the original GitHub URL as `origin`.

```sh
sha256sum -c selection.sha256
python3 rebuild.py --mirrors /path/to/public-mirrors --data /path/to/fresh-output
python3 rebuild.py --mirrors /path/to/public-mirrors --data /path/to/fresh-output --replay
```

The generator blocks Git network protocols, validates pinned first-parent membership, checks both Git's blob identity and SHA-256, and rebuilds the three deterministic stimuli and independent expected observations. It does not require access to the survey scripts. `blobs.json` records the exact historical source bytes, and `license-blobs.json` records the license bytes and ref used at generation.

`qualification-initial.json` contains the first completed qualification. `qualification.json` is byte-identical. All five candidates passed the strict profile for all three splits on the first completed run. A startup failure preceding the first simulation was corrected by renaming a local survey helper that shadowed Python's `inspect` module. No candidate, source blob, expected value, or testbench was changed after selection. The startup log preserves the failed invocation.
