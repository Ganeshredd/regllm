"""Offline regression tests against the real bundled rule pack."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from regllm.cli import main as regllm_main
from regllm.graders import verdict_score
from regllm.schema import make_record_id, read_records

try:
    import carveout
except ModuleNotFoundError as exc:
    if exc.name != "carveout":
        raise
    raise unittest.SkipTest("optional Carveout dependency is not installed") from exc

# Pytest can add integrations/ to sys.path, making the local carveout/
# directory importable as an empty namespace when the real package is absent.
if carveout.__spec__.origin is None:
    raise unittest.SkipTest("optional Carveout dependency is not installed")

from scenarios_to_records import convert, main, record_for  # noqa: E402


class CarveoutIntegrationTests(unittest.TestCase):
    def test_bundled_rule_144(self):
        pack = carveout.load_pack("us-rule-144")
        # The actual pack and corpus are bundled in the installed dependency.
        # Block accidental network use during the conversion and validation.
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("socket.socket.connect", side_effect=AssertionError("network access")),
            patch("socket.create_connection", side_effect=AssertionError("network access")),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            root = Path(tmp)
            self.assertEqual(main(["us-rule-144", "-o", str(root / "first")]), 0)
            self.assertEqual(main(["us-rule-144", "-o", str(root / "second")]), 0)
            first = root / "first/records.jsonl"
            self.assertEqual(first.read_bytes(), (root / "second/records.jsonl").read_bytes())
            records = read_records(first)
            expected = {
                sc.name: sc
                for sc in pack.scenarios
                if sc.expect.verdict in ("compliant", "violation")
            }
            self.assertEqual(len(records), len(expected))
            self.assertTrue(records)
            self.assertIn("skipped escalate=", stdout.getvalue())
            self.assertIn("not_applicable=", stdout.getvalue())
            for record in records:
                sc = expected[record.metadata["scenario"]]
                decision = carveout.check(pack, sc.facts, require_approved=sc.require_approved)
                record.validate()
                self.assertEqual(record.split, "eval")
                self.assertEqual(record.generator, "template")
                self.assertEqual(record.task, "compliance_check")
                self.assertEqual(record.metadata["decision_id"], decision.decision_id)
                self.assertEqual(record.metadata["carveout_verdict"], sc.expect.verdict)
                self.assertEqual(verdict_score(record, record.reference), 1.0)
                self.assertEqual(
                    record.id,
                    make_record_id(
                        record.task, record.citations, record.prompt + "\n" + record.reference
                    ),
                )
                if decision.verdict.value == "violation":
                    citations = {
                        ref.id
                        for finding in decision.findings
                        if finding.kind == "violation"
                        for ref in finding.cites
                    }
                else:
                    citations = {
                        pid for rid in decision.rule_ids_evaluated for pid in pack.rule(rid).cites
                    }
                self.assertEqual(set(record.citations), citations)
                for pid in citations:
                    self.assertEqual(
                        record.provenance[pid], "sha256:" + pack.corpus_index.sha256_of(pid)
                    )
                for name, value in decision.inputs.items():
                    self.assertIn(f"[{name}]: {json.dumps(value)}", record.prompt)
                self.assertNotIn("]: null", record.prompt)

            # Exercise the real lexcore adapter over the cited vendored document,
            # keeping its manifest entry intact while avoiding unrelated documents.
            source = Path(pack.corpus_index.files["ecfr/17-CFR-230.144"])
            corpus = root / "corpus"
            path = Path("ecfr/17-CFR-230.144.jsonl")
            (corpus / path.parent).mkdir(parents=True)
            shutil.copyfile(source, corpus / path)
            manifest = json.loads((source.parents[1] / "MANIFEST.json").read_text())
            entries = [entry for entry in manifest["docs"] if entry["path"] == path.as_posix()]
            self.assertEqual(len(entries), 1)
            (corpus / "MANIFEST.json").write_text(
                json.dumps({"schema": manifest["schema"], "docs": entries}), encoding="utf-8"
            )
            self.assertEqual(
                regllm_main(
                    [
                        "fetch",
                        "--source",
                        "lexcore",
                        "--offline",
                        "--path",
                        str(corpus),
                        "-o",
                        str(root / "provisions"),
                    ]
                ),
                0,
            )
            self.assertEqual(
                regllm_main(
                    [
                        "validate",
                        str(first),
                        "--provisions",
                        str(root / "provisions/lexcore.jsonl"),
                    ]
                ),
                0,
            )
            self.assertIn(f"{len(records)}/{len(records)} records passed", stdout.getvalue())

    def test_stale_scenario_is_reported_and_skipped(self):
        pack = carveout.load_pack("us-rule-144")
        sc = next(sc for sc in pack.scenarios if sc.expect.verdict == "compliant")
        sc.expect.verdict = "violation"
        pack.scenarios = [sc]
        with (
            patch("carveout.load_pack", return_value=pack),
            contextlib.redirect_stderr(io.StringIO()) as stderr,
        ):
            records, counts = convert(["us-rule-144"])
        self.assertEqual(records, [])
        self.assertEqual(counts["mismatch"], 1)
        self.assertIn(sc.name, stderr.getvalue())

    def test_duplicate_records_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "duplicate record id"):
            convert(["us-rule-144", "us-rule-144"])

    def test_modified_cited_text_fails_closed(self):
        pack = carveout.load_pack("us-rule-144")
        sc = next(sc for sc in pack.scenarios if sc.expect.verdict == "violation")
        decision = carveout.check(pack, sc.facts, require_approved=sc.require_approved)
        finding = next(f for f in decision.findings if f.kind == "violation")
        provision = pack.corpus_index.get(finding.cites[0].id)
        provision.text += " Edited."
        with self.assertRaisesRegex(ValueError, "no verifiable text/hash"):
            record_for(pack, sc.name, decision)


if __name__ == "__main__":
    unittest.main()
