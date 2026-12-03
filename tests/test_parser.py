"""Regression tests for the parser bugs found in the 2026-12-03 review."""
import unittest

import build_site as b


class ParserTests(unittest.TestCase):
    def test_two_tables_drop_both_headers(self):
        rows = b.parse_table([
            "| time | way | act | note |", "|---|---|---|---|",
            "| 08:00 | A | first | n1 |",
            "| time2 | way2 | act2 | note2 |", "|---|---|---|---|",
            "| 09:00 | B | second | n2 |",
        ])
        self.assertEqual(rows, [["08:00", "A", "first", "n1"],
                                ["09:00", "B", "second", "n2"]])

    def test_meal_day_must_match(self):
        md = "- **Day 2 午餐｜大阪**：**店A**（類型｜說明）"
        self.assertEqual(b.parse_meals(md, 1), [])
        self.assertEqual(b.parse_meals(md, 2)[0]["items"][0]["name"], "店A")

    def test_extra_columns_are_kept_in_note(self):
        row = b.row_of(["08:00", "電車", "大阪", "北區", "備註"])
        self.assertIn("北區", row["note"])
        self.assertIn("備註", row["note"])

    def test_day_ten_is_parsed(self):
        m = b.DAY_RE.search("### Day 10｜2027-01-10（六）第十天")
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual(m.group(1), "10")

    def test_node_and_table_rows_merge(self):
        table = [{"time": "08:00", "activity": "table", "transport": "", "note": "", "map": ""}]
        nodes = [{"time": "09:00", "activity": "node", "transport": "walk", "note": "", "map": "", "details": []}]
        merged = b.merge_node_table_rows(table, nodes)
        self.assertEqual([r["activity"] for r in merged], ["table", "node"])


if __name__ == "__main__":
    unittest.main()
