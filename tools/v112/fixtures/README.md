# V1.12 fixture replay

These recipes regenerate the V1.12 historical cohorts A, B, RA and RB, the four injected timing fixtures derived from public upstream projects, and the seven synthetic topology controls with their named and anonymous variants. Each command generates a new output directory and verifies its complete file set and SHA-256 digests against the corresponding `files` map in `docs/v1.12/*-preflight.json`.

Run the commands from the repository root. Use Python 3.12 with the repository's evaluator dependencies, including pyslang. The challenge derives its expected observations from the pinned public upstream RTL and requires Icarus Verilog 12.0 on `PATH` and a host that allows Bubblewrap to create an isolated namespace. The other generation commands use their Python reference models.

For the historical and challenge groups, obtain public Git mirrors containing the revisions in each `selection.json`. Arrange the mirrors under an `owner/project` layout. The CLI defaults to a `repos` directory alongside each recipe and accepts repeated `--repos` arguments for mirrors spread across several roots. A mirror used by cohort A must have its declared public GitHub URL configured as `origin`.

```bash
export PYTHONDONTWRITEBYTECODE=1
replay_dir=$(mktemp -d)
public_repos=public-git-mirrors

python3 -m tools.v112.fixtures.a.history_a \
  --out "$replay_dir/a" --repos "$public_repos"
python3 -m tools.v112.fixtures.b.history_b generate \
  --out "$replay_dir/b" --repos "$public_repos"
python3 -m tools.v112.fixtures.challenge.run \
  --out "$replay_dir/challenge" --repos "$public_repos"
python3 -m tools.v112.fixtures.topology.topologies generate \
  --out "$replay_dir/topology"
python3 -m tools.v112.fixtures.ra.history_a \
  --data "$replay_dir/ra" --mirrors "$public_repos"
python3 -m tools.v112.fixtures.rb.history_b generate \
  --out "$replay_dir/rb" --mirror-root "$public_repos"
```

The published preflight inventories cover 65 files for A, 65 for B, 44 for challenge, 128 for topology, 57 for RA and 55 for RB. RA and RB use their own selection.sha256 files. Use bare mirrors for RA. RB accepts multiple --mirror-root arguments. Qualification also requires Icarus and Bubblewrap. To save a fresh qualification receipt outside the dataset, pass `--report` when generating A or challenge. For B and topology, use the `qualify` action with `--out` pointing to the rebuilt dataset and `--report` pointing to a separate file.

[selection-digests.json](selection-digests.json) records the original selection artifact and its SHA-256 alongside the SHA-256 of the portable selection. The A and challenge lists replace source-machine location fields with command-line lookup. B's original selection bytes are unchanged. The topology selection was originally encoded in its generator. Its portable selection JSON records the design order, variants and seed schedule, and the digest record preserves the original generator and freeze-manifest hashes.
