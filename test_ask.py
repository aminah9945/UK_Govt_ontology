"""Known facts, checked against the snapshot. Run: python3 -m unittest"""
import unittest
from ask import Data, judge

D = Data()
CASES = [  # person, claim, name, date, expected verdict, expected rule
    ("Keir Starmer", "pm", "", "2025-01-01", "SUPPORTED", None),
    ("Rishi Sunak", "pm", "", "2025-01-01", "CONTRADICTED", "R3"),
    ("Keir Starmer", "lord", "", "2025-01-01", "CONTRADICTED", "R1"),
    ("Boris Johnson", "mp", "", "2023-01-01", "SUPPORTED", None),
    ("Boris Johnson", "mp", "", "2025-01-01", "CONTRADICTED", "R2"),      # was wrong with the stale data
    ("Boris Johnson", "mp", "", "2010-01-01", "UNKNOWN", None),           # before the complete period
    ("David Cameron", "lord", "", "2024-01-15", "SUPPORTED", None),
    ("David Cameron", "mp", "", "2024-01-15", "CONTRADICTED", "R1"),
    ("Keir Starmer", "mp", "", "2024-06-15", "CONTRADICTED", "R5"),       # Parliament dissolved
    ("Boris Johnson", "lord", "", "2025-01-01", "UNKNOWN", None),         # no rule makes the Lords list complete
    ("Rishi Sunak", "party", "Labour", "2025-01-01", "CONTRADICTED", "R4"),
    ("Rishi Sunak", "party", "Conservative", "2025-01-01", "SUPPORTED", None),
    ("Rachel Reeves", "post", "Chancellor of the Exchequer", "2025-01-01", "SUPPORTED", None),
    ("Mel Stride", "post", "Chancellor of the Exchequer", "2025-01-01", "UNKNOWN", None),  # he was only the shadow
    ("Mel Stride", "post", "Shadow Chancellor", "2025-01-01", "SUPPORTED", None),
    ("Gordon Brown", "pm", "", "2010-05-08", "UNKNOWN", None),            # gap in Parliament's data
    ("Keir Starmer", "pm", "", "2099-01-01", "UNKNOWN", None),            # after the snapshot
    ("Keir Starmer", "mp", "", "2026-12-01", "CONTRADICTED", "R2"),       # seat changed hands in October 2026
    ("Sagal Abdi-Wali", "mp", "", "2026-12-01", "SUPPORTED", None),       # missing from the SPARQL service
    ("Andy Burnham", "mp", "", "2026-07-01", "SUPPORTED", None),
]


class Known(unittest.TestCase):
    def test_cases(self):
        for name, claim, value, on, want, rule in CASES:
            with self.subTest(f"{name} {claim} {value} {on}"):
                verdict, reason, recs, rules, _ = judge(D, D.find(name), claim, value, on)
                self.assertEqual(verdict, want, reason)
                if rule:
                    self.assertEqual(rules, [rule])

    def test_every_supported_answer_has_a_record(self):
        for r in D.recs[::200]:
            if r.kind in ("mp", "lord") and r.start <= D.snapshot and r.start <= (r.end or "9999"):
                verdict, _, recs, _, _ = judge(D, r.person, r.kind, "", r.start)
                self.assertEqual(verdict, "SUPPORTED")
                self.assertIn(r.id, [x.id for x in recs])

    def test_backwards_records_never_support_an_answer(self):
        bad = [r for r in D.recs if r.end and r.end < r.start]
        self.assertTrue(bad)
        for r in bad:
            self.assertFalse(r.touches(r.start) or r.touches(r.end))


if __name__ == "__main__":
    unittest.main()
