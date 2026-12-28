"""Convert Carveout golden scenarios to deterministic, eval-only regllm records."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import carveout

from regllm.schema import Record, make_record_id, text_hash, write_jsonl

SYSTEM = (
    "Answer according to the cited draft rule pack, not as legal advice. "
    "These rules have not been legally reviewed."
)
BINARY_VERDICTS = {"compliant": "Yes.", "violation": "No."}


def record_for(pack: carveout.Pack, scenario_name: str, decision: carveout.Decision) -> Record:
    verdict = decision.verdict.value
    if verdict not in BINARY_VERDICTS:
        raise ValueError(f"cannot convert verdict {verdict!r}")

    # The decision's inputs are already flattened, validated, and omit nulls.
    # Use JSON rendering so false and zero are not mistaken for missing facts.
    specs = pack.all_fact_specs()
    facts = []
    for name, value in sorted(decision.inputs.items()):
        doc = specs[name].doc
        if not doc or not doc.strip():
            raise ValueError(f"{pack.pack}: known fact {name!r} has no documentation")
        facts.append(f"- {doc} [{name}]: {json.dumps(value, ensure_ascii=False)}")
    user = "\n".join(
        [
            f"Draft rule pack: {pack.title} ({pack.pack}, version {pack.version})",
            "Known facts:",
            *facts,
            "Does the action comply with the pack's provisions? "
            "Answer Yes or No first and cite the provision(s).",
        ]
    )

    if pack.corpus_index is None:
        raise ValueError(f"{pack.pack}: no citation corpus is attached")

    if verdict == "violation":
        rules = [
            (pack.rule(finding.rule), finding.cites)
            for finding in decision.findings
            if finding.kind == "violation"
            and (not decision.require_approved or finding.rule_status == "approved")
        ]
    else:
        rules = [
            (
                rule,
                [
                    carveout.CiteRef(id=pid, sha256=pack.corpus_index.sha256_of(pid))
                    for pid in rule.cites
                ],
            )
            for rule in (pack.rule(rid) for rid in decision.rule_ids_evaluated)
        ]

    provenance: dict[str, str] = {}
    titles = []
    evidence = []
    for rule, refs in rules:
        titles.append(f"{rule.title} ({', '.join(ref.id for ref in refs)})")
        for ref in refs:
            provision = pack.corpus_index.get(ref.id)
            if (
                provision is None
                or not provision.store_text
                or not provision.text.strip()
                or not ref.sha256
                or text_hash(provision.text) != f"sha256:{ref.sha256}"
            ):
                raise ValueError(f"{pack.pack}: citation {ref.id!r} has no verifiable text/hash")
            pin = f"sha256:{ref.sha256}"
            if ref.id in provenance:
                if provenance[ref.id] != pin:
                    raise ValueError(f"{pack.pack}: conflicting hashes for {ref.id}")
                continue
            provenance[ref.id] = pin
            # Brief source excerpts keep the template reference grounded in the
            # actual cited text rather than only in the rule authors' titles.
            excerpt = " ".join(provision.text.split()[:40])
            evidence.append(f"{ref.id}: {excerpt}")

    citations = sorted(provenance)
    if not citations:
        raise ValueError(f"{pack.pack}: {scenario_name!r} has no deciding rule citations")
    context = (
        "No violation found among the evaluated draft rules:"
        if verdict == "compliant"
        else "Violated draft rules:"
    )
    reference = "\n".join(
        [BINARY_VERDICTS[verdict], context, *titles, "Cited text:", *evidence]
    )
    record = Record(
        id=make_record_id("compliance_check", citations, user + "\n" + reference),
        task="compliance_check",
        split="eval",
        generator="template",
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
        reference=reference,
        citations=citations,
        provenance=provenance,
        metadata={
            "source": "carveout",
            "pack": pack.pack,
            "pack_version": pack.version,
            "scenario": scenario_name,
            "decision_id": decision.decision_id,
            "carveout_verdict": verdict,
        },
    )
    record.validate()
    return record


def convert(packs: list[str]) -> tuple[list[Record], Counter[str]]:
    records: list[Record] = []
    counts: Counter[str] = Counter()
    seen: set[str] = set()
    for pack_id in packs:
        pack = carveout.load_pack(pack_id)
        for scenario in pack.scenarios:
            decision = carveout.check(
                pack, scenario.facts, require_approved=scenario.require_approved
            )
            verdict = decision.verdict.value
            if verdict != scenario.expect.verdict:
                counts["mismatch"] += 1
                print(
                    f"Skipping {pack.pack}/{scenario.name}: expected "
                    f"{scenario.expect.verdict}, got {verdict}",
                    file=sys.stderr,
                )
                continue
            if verdict not in BINARY_VERDICTS:
                counts[verdict] += 1
                continue
            record = record_for(pack, scenario.name, decision)
            if record.id in seen:
                raise ValueError(f"duplicate record id {record.id}: {pack.pack}/{scenario.name}")
            seen.add(record.id)
            records.append(record)
            counts[verdict] += 1
    return records, counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packs", nargs="+", metavar="PACK", help="Carveout pack IDs or paths")
    parser.add_argument("-o", "--out", type=Path, required=True, help="Output directory")
    args = parser.parse_args(argv)
    try:
        records, counts = convert(args.packs)
        write_jsonl(args.out / "records.jsonl", records)
    except (ValueError, OSError) as exc:
        print(f"carveout converter: {exc}", file=sys.stderr)
        return 1
    print(
        f"Wrote {len(records)} eval records "
        f"(compliant={counts['compliant']}, violation={counts['violation']}); "
        f"skipped escalate={counts['escalate']}, "
        f"not_applicable={counts['not_applicable']}, mismatch={counts['mismatch']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
