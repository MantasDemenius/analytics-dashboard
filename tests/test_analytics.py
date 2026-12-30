import copy
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from weekly_report.config import AnalyticsConfig, AppConfig
from weekly_report.model import Analytics, Point, Retention, Unavailable
from weekly_report.periods import Period
from weekly_report.sources import analytics

TODAY = date(2027, 3, 22)
WEEK = Period(date(2027, 3, 15), date(2027, 3, 21))


def day(offset: int) -> date:
    """A day counted back from the last one of `WEEK`."""
    return WEEK.end - timedelta(days=offset)


def row(dimensions: list[str], *metrics: float) -> dict:
    return {
        "dimensionValues": [{"value": value} for value in dimensions],
        "metricValues": [{"value": str(value)} for value in metrics],
    }


def asked(body: dict) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """A report's dimensions, metrics and the events it keeps, which together pick an answer."""
    kept = body.get("dimensionFilter")
    return (
        tuple(each["name"] for each in body["dimensions"]),
        tuple(each["name"] for each in body["metrics"]),
        tuple(kept["filter"]["inListFilter"]["values"]) if kept else (),
    )


class FakeProperty:
    """Answers `runReport` bodies the way the API does, from per day and per first day counts."""

    def __init__(self, daily=None, first_days=None, totals=None, events=None):
        self.events = events or {}
        self.daily = daily or {}
        self.first_days = first_days or {}
        self.totals = totals or {}
        self.bodies = []

    def __call__(self, body: dict) -> list[dict]:
        self.bodies.append(body)
        names = [each["name"] for each in body["dimensions"]]
        ranges = {
            each["name"]: Period(
                date.fromisoformat(each["startDate"]),
                date.fromisoformat(each["endDate"]),
            )
            for each in body["dateRanges"]
        }
        if asked(body) in self.events:
            return self.events[asked(body)]
        if names == ["date"]:
            days = ranges["days"].days()
            return [
                row([f"{when:%Y%m%d}"], *counts)
                for when, counts in self.daily.items()
                if when in days
            ]
        if names == ["firstSessionDate", "date"]:
            days = ranges["days"].days()
            return [
                row([f"{first:%Y%m%d}", f"{active:%Y%m%d}"], count)
                for (first, active), count in self.first_days.items()
                if active in days
            ]
        return [
            row([name], *self.totals[period.start])
            for name, period in ranges.items()
            if period.start in self.totals
        ]


def build(read, period=None, today=TODAY, since=None):
    return analytics.analytics(read, today, period, AnalyticsConfig("1", since))


class ReportBodyTest(unittest.TestCase):
    def test_names_the_dimensions_the_metrics_and_each_inclusive_range(self):
        body = analytics.report_body(["date"], ["activeUsers"], {"days": WEEK})
        self.assertEqual(body["dimensions"], [{"name": "date"}])
        self.assertEqual(body["metrics"], [{"name": "activeUsers"}])
        self.assertEqual(
            body["dateRanges"],
            [{"name": "days", "startDate": "2027-03-15", "endDate": "2027-03-21"}],
        )

    def test_asks_for_more_rows_than_the_default_ten_thousand(self):
        body = analytics.report_body([], [], {"days": WEEK})
        self.assertEqual(body["limit"], "250000")


NO_EMULATORS = {
    "notExpression": {
        "filter": {
            "fieldName": "deviceModel",
            "stringFilter": {"matchType": "BEGINS_WITH", "value": "sdk_"},
        }
    }
}
ONE_STREAM = {"filter": {"fieldName": "streamId", "stringFilter": {"value": "42"}}}


class RealUsersTest(unittest.TestCase):
    def kept(self, body: dict, stream: str | None) -> list[dict]:
        found = analytics.real_users(body, stream)["dimensionFilter"]
        return found["andGroup"]["expressions"]

    def test_leaves_out_emulators_and_other_streams(self):
        body = analytics.report_body(["date"], ["activeUsers"], {"days": WEEK})
        self.assertEqual(self.kept(body, "42"), [NO_EMULATORS, ONE_STREAM])

    def test_counts_every_stream_when_none_is_configured(self):
        body = analytics.report_body(["date"], ["activeUsers"], {"days": WEEK})
        self.assertEqual(self.kept(body, None), [NO_EMULATORS])

    def test_keeps_the_events_a_report_asks_for_and_the_rest_of_it(self):
        body = analytics.report_body([], [], {"days": WEEK}, ["run_finished"])
        before = copy.deepcopy(body)
        found = analytics.real_users(body, "42")
        self.assertEqual(
            self.kept(body, "42"), [NO_EMULATORS, ONE_STREAM, body["dimensionFilter"]]
        )
        self.assertEqual(
            found | {"dimensionFilter": None}, body | {"dimensionFilter": None}
        )
        self.assertEqual(body, before)


class ReadersTest(unittest.TestCase):
    """Every request that leaves for Google goes through one of the two readers."""

    def sent(self, reader, method: str) -> dict:
        app = Mock(analytics=AnalyticsConfig("1", stream="42"))
        with (
            patch.object(analytics, "build") as build_client,
            patch.object(analytics, "service_account_credentials"),
        ):
            ask = getattr(build_client.return_value.properties.return_value, method)
            ask.return_value.execute.return_value = {}
            self.assertEqual(reader(app)({"limit": "1"}), [])
        return ask.call_args.kwargs["body"]

    def test_reports_and_funnels_ask_for_real_users_only(self):
        expected = analytics.real_users({"limit": "1"}, "42")
        self.assertEqual(self.sent(analytics.reader, "runReport"), expected)
        self.assertEqual(
            self.sent(analytics.funnel_reader, "runFunnelReport"), expected
        )


class FirstDaysTest(unittest.TestCase):
    def test_reads_users_by_first_and_active_day(self):
        rows = [row(["20270315", "20270316"], 4)]
        self.assertEqual(
            analytics.first_days(rows), {(date(2027, 3, 15), date(2027, 3, 16)): 4}
        )

    def test_leaves_out_users_whose_first_day_is_not_known(self):
        rows = [row(["(not set)", "20270316"], 4), row(["(other)", "20270316"], 2)]
        self.assertEqual(analytics.first_days(rows), {})

    def test_no_rows_is_nobody(self):
        self.assertEqual(analytics.first_days([]), {})


class RetentionTest(unittest.TestCase):
    def test_counts_only_new_users_whose_day_is_over(self):
        users = {
            (day(1), day(1)): 10,
            (day(1), day(0)): 3,
            (day(0), day(0)): 50,
        }
        self.assertEqual(
            analytics.retention(users, 1, day(0), 28, day(83)), Retention(1, 10, 3)
        )

    def test_leaves_out_new_users_older_than_the_window(self):
        users = {
            (day(28), day(28)): 5,
            (day(28), day(27)): 1,
            (day(29), day(29)): 100,
            (day(29), day(28)): 100,
        }
        self.assertEqual(
            analytics.retention(users, 1, day(0), 28, day(83)), Retention(1, 5, 1)
        )

    def test_a_visit_on_another_day_does_not_count(self):
        users = {(day(9), day(9)): 10, (day(9), day(3)): 4, (day(9), day(2)): 2}
        self.assertEqual(
            analytics.retention(users, 7, day(0), 84, day(83)), Retention(7, 10, 2)
        )

    def test_nobody_to_count_has_no_percent(self):
        self.assertIsNone(analytics.retention({}, 28, day(0), 84, day(83)).percent)

    def test_nobody_came_back_is_zero_percent(self):
        users = {(day(5), day(5)): 10}
        self.assertEqual(analytics.retention(users, 1, day(0), 28, day(83)).percent, 0)


class AnalyticsTest(unittest.TestCase):
    def normal_week(self) -> FakeProperty:
        daily = {day(offset): (20 + offset, 4) for offset in range(14)}
        return FakeProperty(
            daily=daily,
            first_days={
                (day(3), day(3)): 20,
                (day(3), day(2)): 3,
                (day(10), day(10)): 10,
                (day(10), day(9)): 1,
                (day(10), day(3)): 2,
            },
            totals={
                WEEK.start: (60, 60 * 60 * 5),
                WEEK.previous().start: (50, 50 * 60 * 4),
            },
        )

    def test_with_no_period_it_is_the_week_that_just_ended(self):
        found = build(self.normal_week())
        self.assertIsInstance(found, Analytics)
        self.assertEqual(found.coverage.period, WEEK)

    def test_active_users_are_the_periods_own_count_and_never_a_sum_of_days(self):
        found = build(self.normal_week(), since=day(200))
        self.assertEqual((found.active.value, found.active.previous), (60, 50))
        self.assertEqual(len(found.active.trend), 12)
        self.assertEqual(found.active.trend[-1], Point(WEEK.start, 60))
        self.assertEqual(found.active.trend[0].value, 0)

    def test_minutes_per_user_is_the_time_in_the_app_over_the_active_users(self):
        found = build(self.normal_week())
        self.assertAlmostEqual(found.minutes.value, 5)
        self.assertAlmostEqual(found.minutes.previous, 4)

    def test_new_users_add_up_and_the_rest_of_each_day_is_returning(self):
        found = build(self.normal_week())
        self.assertEqual((found.new.value, found.new.previous), (28, 28))
        self.assertEqual([point.value for point in found.new.series], [4] * 7)
        self.assertEqual(
            [point.value for point in found.returning], [22, 21, 20, 19, 18, 17, 16]
        )

    def test_more_new_than_active_users_leaves_no_negative_bar(self):
        found = build(FakeProperty(daily={day(0): (3, 5)}))
        self.assertEqual(found.returning[-1].value, 0)

    def test_next_day_is_over_28_days_of_new_users_and_against_a_week_earlier(self):
        found = build(self.normal_week())
        self.assertAlmostEqual(found.next_day.value, 4 / 30 * 100)
        self.assertAlmostEqual(found.next_day.previous, 1 / 10 * 100)
        self.assertTrue(found.next_day.comparable)

    def test_next_day_with_no_new_users_before_is_not_compared(self):
        read = FakeProperty(
            daily={day(3): (20, 20)},
            first_days={(day(3), day(3)): 20, (day(3), day(2)): 3},
        )
        self.assertFalse(build(read).next_day.comparable)

    def test_retention_has_every_day_counted_and_none_where_it_is_too_early(self):
        found = build(self.normal_week()).retention
        self.assertEqual([each.day for each in found], [1, 2, 3, 7, 14, 28])
        by_day = {each.day: each for each in found}
        self.assertEqual(by_day[7], Retention(7, 10, 2))
        self.assertIsNone(by_day[28].percent)

    def test_no_report_asks_for_more_than_four_ranges(self):
        read = self.normal_week()
        build(read)
        sizes = [len(body["dateRanges"]) for body in read.bodies]
        self.assertEqual(sizes, [1, 1, 4, 4, 4])

    def test_the_first_day_report_reaches_the_oldest_user_any_number_needs(self):
        read = self.normal_week()
        build(read)
        [body] = [each for each in read.bodies if len(each["dimensions"]) == 2]
        self.assertEqual(body["dateRanges"][0]["startDate"], (day(28 + 83)).isoformat())

    def test_a_range_still_running_is_cut_and_compared_over_the_same_days(self):
        read = self.normal_week()
        running = Period(WEEK.start, WEEK.end + timedelta(days=7))
        found = build(read, period=running)
        self.assertEqual(found.coverage.data_to, WEEK.end)
        ranges = read.bodies[-1]["dateRanges"]
        self.assertEqual(
            [(each["startDate"], each["endDate"]) for each in ranges[-2:]],
            [("2027-03-01", "2027-03-07"), ("2027-03-15", "2027-03-21")],
        )

    def test_a_range_that_has_not_started_is_unavailable(self):
        ahead = Period(TODAY, TODAY + timedelta(days=6))
        self.assertEqual(
            build(self.normal_week(), period=ahead),
            Unavailable(analytics.SOURCE, ahead),
        )

    def test_no_data_is_unavailable(self):
        self.assertEqual(build(FakeProperty()), Unavailable(analytics.SOURCE, WEEK))

    def test_a_failed_call_is_not_swallowed(self):
        def failing(body):
            raise RuntimeError("403 Forbidden")

        with self.assertRaisesRegex(RuntimeError, "403"):
            build(failing)


class FirstWeeksTest(unittest.TestCase):
    """Analytics came out on the Thursday of the week, with a tester's visits before it."""

    since = day(3)

    def first_week(self, **kwargs) -> Analytics:
        read = FakeProperty(
            daily={day(7): (2, 0), day(3): (5, 5), day(0): (9, 4)},
            first_days={(day(3), day(3)): 5, (day(3), day(2)): 1},
            totals={WEEK.start: (12, 3600), WEEK.previous().start: (2, 600)},
        )
        return build(read, **({"since": self.since} | kwargs))

    def test_a_week_before_analytics_is_not_a_week_with_nobody(self):
        found = self.first_week()
        for metric in (found.active, found.new, found.minutes):
            self.assertFalse(metric.comparable)

    def test_the_trends_start_with_the_first_week_measured(self):
        found = self.first_week()
        for metric in (found.active, found.new, found.minutes, found.next_day):
            self.assertEqual([point.day for point in metric.trend], [WEEK.start])

    def test_without_a_first_version_date_the_first_active_day_decides(self):
        found = self.first_week(since=None)
        self.assertFalse(found.active.comparable)
        self.assertEqual(len(found.active.trend), 2)

    def test_the_second_full_week_is_compared(self):
        found = self.first_week(since=WEEK.previous().start)
        self.assertTrue(found.active.comparable)

    def test_next_day_is_missing_and_not_zero_when_nobody_can_be_counted(self):
        read = FakeProperty(daily={day(0): (4, 4)}, first_days={(day(0), day(0)): 4})
        self.assertIsNone(build(read).next_day)

    def test_a_retention_day_is_too_early_only_before_it_could_be_measured(self):
        by_day = {each.day: each for each in self.first_week().retention}
        self.assertFalse(by_day[1].too_early)
        self.assertTrue(by_day[7].too_early)

    def test_a_quiet_app_is_not_too_early(self):
        read = FakeProperty(daily={day(offset): (3, 0) for offset in range(84)})
        self.assertFalse(any(each.too_early for each in build(read).retention))


class EarliestDayTest(unittest.TestCase):
    def test_no_report_asks_for_days_before_the_api_accepts_them(self):
        read = FakeProperty(daily={day(0): (3, 1)})
        year = Period(date(2026, 3, 22), WEEK.end)
        found = build(read, period=year)
        starts = [
            each["startDate"] for body in read.bodies for each in body["dateRanges"]
        ]
        self.assertGreaterEqual(min(starts), "2015-08-14")
        self.assertIsInstance(found, Analytics)


class UpdatingUsersTest(unittest.TestCase):
    def test_next_day_is_flagged_while_its_28_days_reach_into_the_updates(self):
        def flagged(since: date) -> bool:
            read = FakeProperty(daily={day(0): (3, 1)})
            return build(read, since=since).next_day_includes_updates

        oldest = day(28)
        self.assertTrue(flagged(oldest - timedelta(days=27)))
        self.assertFalse(flagged(oldest - timedelta(days=28)))

    def flags(self, since: date | None) -> tuple[bool, bool]:
        found = build(FakeProperty(daily={day(0): (3, 1)}), since=since)
        return found.new_includes_updates, found.retention_includes_updates

    def test_nothing_is_flagged_without_a_first_version_date(self):
        self.assertEqual(self.flags(None), (False, False))

    def test_both_are_flagged_in_the_weeks_after_the_first_version(self):
        self.assertEqual(self.flags(WEEK.start - timedelta(days=27)), (True, True))

    def test_new_users_settle_after_28_days_while_the_chart_still_reaches_back(self):
        self.assertEqual(self.flags(WEEK.start - timedelta(days=28)), (False, True))

    def test_the_chart_settles_once_its_oldest_new_users_came_later(self):
        oldest = day(28 + 83)
        self.assertEqual(self.flags(oldest - timedelta(days=27)), (False, True))
        self.assertEqual(self.flags(oldest - timedelta(days=28)), (False, False))


class SectionTest(unittest.TestCase):
    def test_an_app_without_a_property_has_no_section(self):
        app = AppConfig("a", "p", "i", "com.example", "b", "f", Path("no-key.json"))
        self.assertIsNone(analytics.section(app, TODAY, None))


if __name__ == "__main__":
    unittest.main()
