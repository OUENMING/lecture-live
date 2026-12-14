"""record_ref.py 跑共用判据 contracts/record-ref.cases.json（与 web/tests/misc/record-ref.test.ts 同一份）。"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import record_ref  # noqa: E402

with open(os.path.join(ROOT, "contracts", "record-ref.cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)


class RecordRefContract(unittest.TestCase):
    def test_format_and_parse_round_trip(self):
        for c in CASES["format"]:
            self.assertEqual(record_ref.format_ref(c["ref"]), c["uri"])
            self.assertEqual(record_ref.parse_ref(c["uri"]), c["ref"])

    def test_parse_rejects(self):
        for s in CASES["parse_bad"]:
            self.assertIsNone(record_ref.parse_ref(s), s)

    def test_resolve(self):
        for c in CASES["resolve"]:
            status, seq = record_ref.resolve_ref(c["ref"], CASES["lines"])
            self.assertEqual((status, seq), (c["status"], c["seq"]), c["name"])

    def test_quote_for(self):
        for c in CASES["quote"]:
            q = record_ref.quote_for(CASES["lines"], c["a"], c["b"])
            self.assertEqual(q, {k: c[k] for k in ("exact", "prefix", "suffix")})

    def test_quote_then_resolve_is_verified(self):
        q = record_ref.quote_for(CASES["lines"], 2, 3)
        ref = {"kind": "session", "sid": "s", "seq": [2, 3], "quote": q}
        self.assertEqual(record_ref.resolve_ref(ref, CASES["lines"])[0], "verified")


if __name__ == "__main__":
    unittest.main()
