# Carveout scenarios as regllm evaluation records

[Carveout](https://github.com/esploro-group/carveout) ships golden scenarios
with facts, expected verdicts and rules citing SHA-256-pinned lexcore
provisions. This optional integration converts the scenarios into deterministic
`compliance_check` records so a tuned model can be evaluated on a separate
set of hand-written test cases.

**Every bundled Carveout rule is a draft with no legal review.** These records
measure agreement with a draft rulebook, not legal correctness, and are not
legal advice. In particular, a Rule 144 violation means the modelled safe
harbour is not available, not that the transaction is necessarily unlawful.

## Run

From a regllm checkout:

```bash
cd integrations/carveout
uv sync
uv run --offline python scenarios_to_records.py us-rule-144 -o ../../out/carveout
uv run --offline pytest
```

The first dependency installation may need network access. The converter itself
does not fetch anything. Carveout is pinned to a tested revision; regllm is
installed from this checkout. You can pass multiple pack IDs or local pack
directories, e.g. `us-rule-144 uk-financial-promotion`. Keep outputs from
different pack versions separate.

The converter reruns every scenario with its own `require_approved` setting.
It skips and reports any mismatch with the expected verdict, and counts
`escalate` and `not_applicable` without writing them. Only matching
`compliant` (Yes) and `violation` (No) cases are written, to
`records.jsonl`, always with `split: eval` and `generator: template`.
Unknown facts are omitted; false and zero are retained. Each reference includes
the deciding rule titles with provision IDs and brief excerpts from their
pinned sources to support regllm's grounding check. For a compliant decision,
the listed evaluated rules are not findings of violations.

The script checks cited text against its pin and refuses to write records with
unverifiable citations or duplicate record IDs. Carveout's decision ID (which
excludes the decision timestamp) and regllm's content-derived record ID make
repeated conversions byte-for-byte reproducible for fixed pack and code
versions. Treat the records as eval-only; do not train on them. Follow the
corpus's source-specific redistribution terms (the records take regllm's
conservative default redistribution position).

## Validate against the same lexcore corpus

Use the vendored corpus from a Carveout checkout at the pinned revision above
(the installed wheel also bundles that corpus). From the regllm root, with
`CARVEOUT_CORPUS` set to the path to `vendor/lexcore/corpus` in that checkout:

```bash
uv run --offline regllm fetch --source lexcore --path "$CARVEOUT_CORPUS" \
  --offline -o out/carveout-provisions
uv run --offline regllm validate out/carveout \
  --provisions out/carveout-provisions/lexcore.jsonl
uv run --offline regllm stats out/carveout
uv run --offline regllm eval predictions.jsonl --records out/carveout/records.jsonl
```

The local lexcore adapter checks the manifest, exact citation IDs, and hashes.
The integration's offline regression test validates against the Rule 144
document from that corpus using the manifest's original document entry.

The root package still has no Carveout dependency; root integration tests
skip these tests if Carveout is not installed. The standalone environment
above installs it and runs them without network access.
