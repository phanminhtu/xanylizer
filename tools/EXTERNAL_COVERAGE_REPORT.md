# External coverage reports (opt-in, read-only)

After independently generating a Python external usage sidecar, compare it to
the exact Roslyn oracle and adjacent semantic manifest:

```console
python tools/report-external-coverage.py analysis-out/external-member-oracle.json \
  --usage external-member-usage.json --output external-coverage
```

Use `--roslyn-manifest PATH` if the Roslyn manifest is stored elsewhere.
The comparator validates exact project, source and compilation fingerprints,
preprocessor symbols, source inventories, all reference hashes/aliases,
and the complete independent catalog before classifying any edge. Invalid
evidence fails without producing a report. Wrong or unverified Python emissions
are exported but the command exits nonzero.

An oracle without a Python sidecar can be inventoried, **not compared**:

```console
python tools/report-external-coverage.py external-member-oracle.json \
  --inventory-only --output oracle-inventory
```

This mode validates internal observed reference/target identities; it does not
verify the adjacent semantic manifest or Python inputs. Its precision, recall
and supported-missing fields are null. An exact oracle-only observation is not
a missing Python member.

Outputs (new directory only):

- `summary.json`: source/oracle identities, exact comparison metrics (if
  available), counts by cause, and top exact groups, separated from unresolved
  catalog groups. No vacuous precision or recall for empty denominators.
- `groups.csv` and `groups.json`: all exact owner/member/assembly/token/MVID
  groups, operation, cause, catalog unresolved reason (including forwarders),
  raw/normalized edge counts, distinct files and one coordinate.
- `positions.csv`: each raw oracle position-target coordinate and any
  unmatched Python emissions separately. Exact normalized identities may
  appear multiple times under different Roslyn target ordinals; the
  `unique_semantic_edge` flag identifies one occurrence of that identity at the
  same file/line/column/operation. Unverified targets retain their original
  ordinal and observed metadata, never a fabricated binary SHA.

Only `matched` + `supported_missing` **unique** semantic edges form the
bounded supported recall denominator. Unsupported operations, unresolved
catalog groups, outside-catalog targets and unknown oracle attribution never
become missing supported edges. Raw observation counts are still preserved
so large groups can guide the next proof. No source text, DLL payloads or
project modifications are produced.
