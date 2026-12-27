"""Offline token aggregation tests using only in-memory usage results."""
from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.token_activity import AccountTokens, route_text, token_text, token_totals

SUNDAY = date(2026, 1, 4)
MAX_COUNT = 2**53 - 1


def bucket(day, tokens):
    return {"startDate": day, "tokens": tokens}


class TokenActivity(unittest.TestCase):
    def test_missing_today_uses_last_reported_week_across_new_year(self):
        rows = [bucket("2026-01-02", 7), bucket("2025-12-27", 3),
                bucket("2026-01-05", 99), bucket("2025-12-28", 5)]
        result = {"dailyUsageBuckets": rows, "summary": {"lifetimeTokens": 100}}
        self.assertEqual(token_totals(result, SUNDAY), {
            "date": "2026-01-02", "weekStart": "2025-12-28",
            "day": 7, "week": 12, "cumulative": 15, "lifetime": 100,
        })
        rows.append(bucket("2026-01-04", 0))
        self.assertEqual(token_totals(result, SUNDAY), {
            "date": "2026-01-04", "weekStart": "2026-01-04",
            "day": 0, "week": 0, "cumulative": 15, "lifetime": 100,
        })

    def test_window_drops_oldest_week_on_sunday_even_without_new_reports(self):
        result = {"dailyUsageBuckets": [bucket("2025-01-04", 99), bucket("2025-01-05", 2),
                                        bucket("2025-01-11", 3)]}
        self.assertEqual(token_totals(result, date(2026, 1, 3)), {
            "date": "2025-01-11", "weekStart": "2025-01-05",
            "day": 3, "week": 5, "cumulative": 5, "lifetime": None,
        })
        self.assertIsNone(token_totals(result, SUNDAY))
        result["summary"] = {"lifetimeTokens": 0}
        self.assertEqual(token_totals(result, SUNDAY), {
            "date": None, "weekStart": None, "day": None,
            "week": None, "cumulative": None, "lifetime": 0,
        })

    def test_private_calendar(self):
        today = date(2026, 1, 5)
        rows = [bucket("2026-01-04", 11), bucket("2026-01-04", 9), bucket("2026-01-05", 0),
                bucket("2026-01-06", 120), bucket("2025-01-05", 33)]
        result = {"dailyUsageBuckets": rows, "accountId": "PRIVATE"}
        values = token_totals(result, today, calendar=True)
        calendar = values.pop("calendar")
        self.assertEqual(values, token_totals(result, today))
        self.assertEqual(calendar["first"], "2025-01-12")
        self.assertEqual(calendar["days"], [None] * 357 + [20, 0] + [None] * 5)
        self.assertEqual(set(calendar), {"first", "days"})
        self.assertNotIn("calendar", token_totals({"summary": {"lifetimeTokens": 12}}, today, calendar=True))

    def test_duplicates_and_private_details(self):
        private = "PRIVATE_FIXTURE"
        result = {
            "accountId": private,
            "summary": {"lifetimeTokens": 50, "email": private},
            "dailyUsageBuckets": [
                dict(bucket("2026-01-05", 4), model=private),
                bucket("2026-01-04", 8), bucket("2026-01-05", 2),
            ],
        }
        self.assertEqual(token_totals(result, date(2026, 1, 5)), {
            "date": "2026-01-05", "weekStart": "2026-01-04",
            "day": 6, "week": 14, "cumulative": 14, "lifetime": 50,
        })
        self.assertIsNone(token_totals({"result": result}, SUNDAY))

    def test_default_today_and_zero(self):
        today = date.today().isoformat()
        totals = token_totals({"dailyUsageBuckets": [bucket(today, 0)]})
        self.assertEqual(totals["date"], today)
        self.assertEqual((totals["day"], totals["week"], totals["cumulative"]), (0, 0, 0))
        self.assertIsNone(totals["lifetime"])

    def test_invalid_shapes_and_alternate_fields(self):
        row = bucket("2026-01-04", 5)
        for result in (None, [], {}, {"dailyUsageBuckets": row, "summary": []},
                       {"dailyUsageBuckets": [None, [], {}, {"date": "2026-01-04", "tokens": 1},
                                              {"startDate": "2026-01-04", "totalTokens": 1}]},
                       {"lifetimeTokens": 1, "summary": {"totalTokens": 2, "dailyUsageBuckets": [row]}}):
            with self.subTest(result=result):
                self.assertIsNone(token_totals(result, SUNDAY))

    def test_invalid_dates(self):
        for day in (None, 0, [], "2025-02-29", "20260104", "2026-W01-7", "2026-01-04T00:00:00Z"):
            with self.subTest(day=day):
                self.assertIsNone(token_totals({"dailyUsageBuckets": [bucket(day, 1)]}, SUNDAY))

    def test_invalid_counts_are_discarded_individually(self):
        for value in (None, False, True, -1, 1.0, 1.5, "2", [], {}, MAX_COUNT + 1):
            with self.subTest(value=value):
                result = {"dailyUsageBuckets": [bucket("2026-01-04", value), bucket("2026-01-03", MAX_COUNT)],
                          "summary": {"lifetimeTokens": value}}
                self.assertEqual(token_totals(result, SUNDAY), {
                    "date": "2026-01-03", "weekStart": "2025-12-28",
                    "day": MAX_COUNT, "week": MAX_COUNT, "cumulative": MAX_COUNT, "lifetime": None,
                })

    def test_only_overflowing_totals_are_null(self):
        for day, daily, weekly in (("2026-01-05", None, None), ("2026-01-04", 1, None), ("2026-01-03", 1, 1)):
            with self.subTest(day=day):
                result = {"dailyUsageBuckets": [bucket(day, MAX_COUNT), bucket("2026-01-05", 1)],
                          "summary": {"lifetimeTokens": MAX_COUNT}}
                self.assertEqual(token_totals(result, date(2026, 1, 5)), {
                    "date": "2026-01-05", "weekStart": "2026-01-04",
                    "day": daily, "week": weekly, "cumulative": None, "lifetime": MAX_COUNT,
                })


class DisplayAndPrivacy(unittest.TestCase):
    def test_absence_and_explicit_zero(self):
        self.assertIn("未报告", token_text(None))
        self.assertIn("总计 0", token_text(token_totals({"summary": {"lifetimeTokens": 0}})))
        row = token_totals({"dailyUsageBuckets": [bucket("2026-01-04", 0)]}, SUNDAY)
        self.assertIn("01/04", token_text(row))
        self.assertIn("日 0", token_text(row))
        self.assertIn("累计52周 0", token_text(row))

    def test_route_and_sampling_labels(self):
        item = {"sampledModel": "gpt-6.3-astra"}
        self.assertEqual(route_text({}), "未报告")
        self.assertEqual(route_text(item), "未报告 · 采样 gpt-6.3-astra")
        item["reportedModel"] = "gpt-5.2"
        self.assertEqual(route_text(item), "gpt-6.3-astra → gpt-5.2")
        item["sampledModel"] = "gpt-5.2"
        self.assertEqual(route_text(item), "gpt-5.2")

    def test_paused_and_missing_binary_hide_prior_counts(self):
        cache = AccountTokens()
        cache.current = {"day": 5}
        self.assertIsNone(cache.refresh(None))
        self.assertIsNone(cache.current)
        cache.current = {"day": 6}
        self.assertIsNone(cache.refresh(Path(__file__) / "nonexistent-program"))
        self.assertGreater(cache.due, 0)


if __name__ == "__main__":
    unittest.main()
