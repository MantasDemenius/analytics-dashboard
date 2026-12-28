import unittest
from dataclasses import replace
from datetime import date, timedelta
from unittest.mock import patch

from test_analytics import TODAY, WEEK, FakeProperty, build, day, row

from weekly_report.config import (
    AnalyticsConfig,
    ChoicesConfig,
    ExportConfig,
    FeatureConfig,
    FeaturesConfig,
    FunnelConfig,
    PathStepConfig,
    ScreenGroupConfig,
    ScreensConfig,
    SearchesConfig,
    StepConfig,
)
from weekly_report.model import (
    Failure,
    FunnelStep,
    Metric,
    NewUserFlow,
    Share,
)
from weekly_report.periods import Coverage, Period
from weekly_report.sources import analytics
from weekly_report.sources.analytics_export import ExportReader

FUNNEL = FunnelConfig(
    "Getting going",
    "new runners",
    "Where do they stop?",
    (
        StepConfig("Opened", event="first_open"),
        StepConfig("Looked at the map", screen="map"),
        StepConfig("Finished a run", event="run_finished"),
    ),
    from_new_users=True,
)
FEATURES = FeaturesConfig(
    "What runners use",
    (
        FeatureConfig("Shared a route", "route_shared"),
        FeatureConfig("Finished a run", "run_finished"),
    ),
)
SCREENS = ScreensConfig(
    "Where the minutes go",
    (
        ScreenGroupConfig("Map", ("map",)),
        ScreenGroupConfig("Plans", ("plans", "plan_week")),
    ),
)
SEARCHES = SearchesConfig(
    "Route searches with no route",
    "Is an area missing?",
    event="route_search",
    results_parameter="matches",
    count_property="device_count",
    baseline=1,
    baseline_label="Phone only",
    above_label="With a watch",
)
CHOICES = ChoicesConfig(
    "How they train",
    "runs saved",
    "By activity and ground",
    event="run_saved",
    by="activity",
    split="ground",
    split_values=("trail", "road"),
    labels={"road": "Road", "jog": "Running", "run": "Running"},
)
ACTIVE = Metric(200, 100)
THIS_WEEK = Coverage(WEEK)


def step_row(name: str, users: int) -> dict:
    return row([name], users)


class FunnelBodyTest(unittest.TestCase):
    def test_asks_for_events_and_screens_by_step_label(self):
        body = analytics.funnel_body(FUNNEL, WEEK)
        self.assertEqual(
            body["dateRanges"], [{"startDate": "2027-03-15", "endDate": "2027-03-21"}]
        )
        first, second, _ = body["funnel"]["steps"]
        self.assertEqual(
            first,
            {
                "name": "Opened",
                "filterExpression": {"funnelEventFilter": {"eventName": "first_open"}},
            },
        )
        self.assertEqual(
            second["filterExpression"],
            {
                "funnelFieldFilter": {
                    "fieldName": "unifiedScreenName",
                    "stringFilter": {"value": "map"},
                }
            },
        )


class FunnelTest(unittest.TestCase):
    def funnel(self, rows, since=None, days=WEEK):
        return analytics.funnel(FUNNEL, rows, days, since)

    def test_each_step_is_a_share_of_the_first_and_says_how_many_stopped(self):
        rows = [
            step_row("2. Looked at the map", 130),
            step_row("1. Opened", 200),
            step_row("3. Finished a run", 26),
        ]
        self.assertEqual(
            self.funnel(rows).steps,
            (
                FunnelStep("Opened", 200, 100, 35),
                FunnelStep("Looked at the map", 130, 65, 80),
                FunnelStep("Finished a run", 26, 13, None),
            ),
        )

    def test_a_step_nobody_reached_has_no_row_and_counts_zero(self):
        rows = [step_row("1. Opened", 4)]
        self.assertEqual(
            self.funnel(rows).steps,
            (
                FunnelStep("Opened", 4, 100, 100),
                FunnelStep("Looked at the map", 0, 0, 0),
                FunnelStep("Finished a run", 0, 0, None),
            ),
        )

    def test_keeps_the_days_it_covers(self):
        self.assertEqual(self.funnel([]).period, WEEK)

    def test_a_funnel_with_nobody_in_it_is_empty(self):
        found = self.funnel([])
        self.assertTrue(found.empty)
        self.assertEqual([each.users for each in found.steps], [0, 0, 0])

    def test_is_flagged_while_its_first_day_reaches_into_the_updates(self):
        since = WEEK.start - timedelta(days=27)
        self.assertTrue(self.funnel([], since).includes_updates)
        self.assertFalse(self.funnel([], since - timedelta(days=1)).includes_updates)

    def test_a_funnel_that_does_not_start_from_new_users_is_never_flagged(self):
        other = FunnelConfig("t", "w", "q", FUNNEL.steps)
        found = analytics.funnel(other, [], WEEK, WEEK.start)
        self.assertFalse(found.includes_updates)


class FunnelRowsTest(unittest.TestCase):
    def test_reads_the_rows_of_the_funnel_table(self):
        rows = [step_row("1. Opened", 3)]
        response = {"funnelTable": {"rows": rows}, "funnelVisualization": {}}
        self.assertEqual(analytics.funnel_rows(response), rows)

    def test_an_empty_response_has_no_rows(self):
        self.assertEqual(analytics.funnel_rows({}), [])
        self.assertEqual(analytics.funnel_rows({"funnelTable": {}}), [])


class FilteredReportTest(unittest.TestCase):
    def test_can_keep_only_some_events(self):
        body = analytics.report_body(["eventName"], [], {"now": WEEK}, ["a", "b"])
        self.assertEqual(
            body["dimensionFilter"],
            {
                "filter": {
                    "fieldName": "eventName",
                    "inListFilter": {"values": ["a", "b"]},
                }
            },
        )

    def test_has_no_filter_otherwise(self):
        self.assertNotIn(
            "dimensionFilter", analytics.report_body([], [], {"now": WEEK})
        )


class FeatureSharesTest(unittest.TestCase):
    def shares(self, rows, active=ACTIVE, comparable=True):
        return analytics.feature_shares(FEATURES, rows, active, comparable).items

    def test_is_each_events_users_over_active_users_most_used_first(self):
        rows = [
            row(["run_finished", "now"], 92),
            row(["run_finished", "before"], 44),
            row(["route_shared", "now"], 20),
            row(["route_shared", "before"], 12),
        ]
        self.assertEqual(
            self.shares(rows),
            (Share("Finished a run", 46, 2), Share("Shared a route", 10, -2)),
        )

    def test_an_event_that_never_happened_shows_zero(self):
        rows = [row(["run_finished", "now"], 92)]
        self.assertEqual(self.shares(rows)[-1], Share("Shared a route", 0, 0))

    def test_an_empty_response_is_every_feature_at_zero(self):
        self.assertEqual(
            [(each.percent, each.change) for each in self.shares([])],
            [(0, 0), (0, 0)],
        )

    def test_has_no_change_without_a_measured_period_before(self):
        self.assertIsNone(self.shares([], comparable=False)[0].change)
        self.assertIsNone(self.shares([], active=Metric(5, 0))[0].change)


class ScreenSharesTest(unittest.TestCase):
    def shares(self, rows, comparable=True):
        return analytics.screen_shares(SCREENS, rows, comparable).items

    def test_is_each_groups_share_of_time_with_the_rest_as_other_last(self):
        rows = [
            row(["map", "now"], 30),
            row(["plans", "now"], 40),
            row(["plan_week", "now"], 10),
            row(["elsewhere", "now"], 20),
            row(["map", "before"], 100),
        ]
        self.assertEqual(
            self.shares(rows),
            (Share("Plans", 50, 50), Share("Map", 30, -70), Share("Other", 20, 20)),
        )

    def test_time_on_no_known_screen_is_left_out_of_the_shares_and_the_total(self):
        rows = [row(["map", "now"], 10), row(["(not set)", "now"], 990)]
        self.assertEqual(self.shares(rows)[0], Share("Map", 100, None))

    def test_no_other_when_every_screen_is_configured(self):
        labels = [each.label for each in self.shares([row(["map", "now"], 1)])]
        self.assertEqual(labels, ["Map", "Plans"])

    def test_nothing_measured_has_no_items(self):
        self.assertEqual(self.shares([]), ())
        self.assertEqual(self.shares([row(["(not set)", "now"], 5)]), ())

    def test_has_no_change_without_a_measured_period_before(self):
        rows = [row(["map", "now"], 1), row(["map", "before"], 1)]
        self.assertIsNone(self.shares(rows, comparable=False)[0].change)


def search(when: date, matches: str, devices: str, count: int) -> dict:
    return row([f"{when:%Y%m%d}", matches, devices], count)


class SearchMissesTest(unittest.TestCase):
    def misses(
        self, rows, measured_from=date(2026, 1, 1), coverage=THIS_WEEK, config=SEARCHES
    ):
        return analytics.search_misses(config, rows, coverage, measured_from)

    def test_is_the_share_of_searches_with_no_result_per_kind_of_user(self):
        rows = [
            search(day(0), "0", "1", 3),
            search(day(1), "12", "1", 7),
            search(day(0), "0", "2", 1),
            search(day(0), "5", "7", 9),
            search(day(7), "0", "1", 1),
        ]
        found = self.misses(rows)
        self.assertEqual(len(found.starts), 12)
        self.assertEqual(found.starts[-1], WEEK.start)
        (one, ones), (more, mores) = found.groups
        self.assertEqual((one, more), ("Phone only", "With a watch"))
        self.assertEqual(ones[-2:], (100, 30))
        self.assertEqual(mores[-2:], (None, 10))

    def test_the_config_says_which_count_divides_the_users(self):
        rows = [
            search(day(0), "0", "2", 1),
            search(day(0), "3", "3", 1),
            search(day(0), "0", "1", 1),
        ]
        found = self.misses(rows, config=replace(SEARCHES, baseline=2))
        self.assertEqual([values[-1] for _, values in found.groups], [100, 0])

    def test_leaves_out_searches_whose_user_or_result_is_not_known(self):
        rows = [
            search(day(0), "(not set)", "1", 5),
            search(day(0), "(other)", "1", 5),
            search(day(0), "0", "(not set)", 5),
            search(day(0), "0", "0", 5),
        ]
        self.assertTrue(self.misses(rows).empty)

    def test_an_unknown_result_is_in_neither_number(self):
        rows = [
            search(day(0), "0", "1", 1),
            search(day(0), "4", "1", 1),
            search(day(0), "(other)", "1", 8),
            search(day(0), "(not set)", "1", 8),
        ]
        self.assertEqual(self.misses(rows).groups[0][1][-1], 50)

    def test_starts_with_the_first_period_measured(self):
        found = self.misses([], measured_from=day(3))
        self.assertEqual(found.starts, (WEEK.start,))
        self.assertTrue(found.empty)

    def test_a_range_still_running_counts_the_same_days_of_each_period(self):
        running = Period(WEEK.start, WEEK.end + timedelta(days=7))
        coverage = Coverage(running, WEEK.end)
        later = running.previous().start + timedelta(days=8)
        rows = [search(later, "0", "1", 1), search(day(0), "0", "1", 1)]
        found = self.misses(rows, coverage=coverage)
        self.assertEqual(found.groups[0][1][-2:], (None, 100))


class ChoiceCountsTest(unittest.TestCase):
    def counts(self, rows):
        return analytics.choice_counts(CHOICES, rows, WEEK)

    def test_counts_one_parameter_stacked_in_the_configured_order(self):
        rows = [
            row(["swim", "road"], 2),
            row(["walk", "road"], 5),
            row(["walk", "trail"], 4),
            row(["swim", "trail"], 1),
            row(["ride", "road"], 1),
        ]
        found = self.counts(rows)
        self.assertEqual(found.categories, ("walk", "swim", "ride"))
        self.assertEqual(found.splits, (("trail", (4, 1, 0)), ("Road", (5, 2, 1))))
        self.assertEqual(found.period, WEEK)

    def test_every_configured_split_keeps_its_place_when_it_has_no_counts(self):
        found = self.counts([row(["walk", "road"], 5)])
        self.assertEqual(found.splits, (("trail", (0,)), ("Road", (5,))))

    def test_splits_the_config_does_not_name_are_added_up_as_other_last(self):
        rows = [
            row(["walk", "sand"], 1),
            row(["walk", "snow"], 2),
            row(["walk", "road"], 3),
        ]
        self.assertEqual(
            self.counts(rows).splits,
            (("trail", (0,)), ("Road", (3,)), ("Other", (3,))),
        )

    def test_values_with_one_label_are_one_bar(self):
        rows = [
            row(["jog", "road"], 2),
            row(["run", "road"], 3),
            row(["walk", "road"], 4),
        ]
        found = self.counts(rows)
        self.assertEqual(found.categories, ("Running", "walk"))
        self.assertEqual(found.splits[1], ("Road", (5, 4)))

    def test_leaves_out_values_that_are_not_known(self):
        rows = [
            row(["(not set)", "road"], 2),
            row(["walk", "(not set)"], 3),
            row(["(other)", "road"], 2),
        ]
        self.assertEqual(self.counts(rows).categories, ())

    def test_an_empty_response_has_nothing(self):
        self.assertEqual(self.counts([]).categories, ())


FEATURE_REPORT = (("eventName",), ("activeUsers",), ("route_shared", "run_finished"))
SCREEN_REPORT = (("unifiedScreenName",), ("userEngagementDuration",), ())
CHOICE_REPORT = (
    ("customEvent:activity", "customEvent:ground"),
    ("eventCount",),
    ("run_saved",),
)
SEARCH_REPORT = (
    ("date", "customEvent:matches", "customUser:device_count"),
    ("eventCount",),
    ("route_search",),
)
ANSWERS = {
    FEATURE_REPORT: [
        row(["run_finished", "now"], 5),
        row(["run_finished", "before"], 5),
    ],
    SCREEN_REPORT: [row(["map", "now"], 5), row(["map", "before"], 5)],
    CHOICE_REPORT: [row(["walk", "road"], 2)],
    SEARCH_REPORT: [search(day(0), "0", "1", 1)],
}
EVERY_CHART = {
    "funnels": (FUNNEL,),
    "features": FEATURES,
    "screens": SCREENS,
    "searches": SEARCHES,
    "choices": CHOICES,
}


class ChartsInAnalyticsTest(unittest.TestCase):
    def build(self, since=None, period=None, answers=ANSWERS, funnel=None, **charts):
        read = FakeProperty(
            daily={day(offset): (10, 1) for offset in range(14)},
            totals={WEEK.start: (20, 600), WEEK.previous().start: (10, 600)},
            events=answers,
        )
        asked = []

        def read_funnel(body):
            asked.append(body)
            return [step_row("1. Opened", 9)]

        config = AnalyticsConfig("1", since, **charts)
        found = analytics.analytics(read, TODAY, period, config, funnel or read_funnel)
        return found, read, asked

    def test_without_chart_config_there_are_no_charts_and_no_calls_for_them(self):
        found, read, asked = self.build()
        self.assertEqual(found.funnels, ())
        self.assertIsNone(found.features)
        self.assertIsNone(found.screens)
        self.assertIsNone(found.searches)
        self.assertIsNone(found.choices)
        self.assertEqual(found.failures(), [])
        self.assertEqual(asked, [])
        self.assertEqual(len(read.bodies), 5)

    def test_every_configured_chart_is_built_with_one_report_each(self):
        found, read, asked = self.build(**EVERY_CHART)
        self.assertEqual(found.funnels[0].steps[0].users, 9)
        self.assertEqual(found.features.items[0], Share("Finished a run", 25, -25))
        self.assertEqual(found.screens.items[0], Share("Map", 100, 0))
        self.assertEqual(found.searches.groups[0][1][-1], 100)
        self.assertEqual(found.choices.categories, ("walk",))
        self.assertEqual(found.failures(), [])
        self.assertEqual(len(read.bodies), 9)
        [body] = asked
        self.assertEqual(
            body["dateRanges"], [{"startDate": "2027-02-22", "endDate": "2027-03-21"}]
        )

    def test_shares_have_no_change_when_the_week_before_was_not_measured(self):
        found, _, _ = self.build(since=day(9), **EVERY_CHART)
        self.assertIsNone(found.features.items[0].change)
        self.assertIsNone(found.screens.items[0].change)

    def test_a_funnel_is_flagged_while_its_days_reach_into_the_updates(self):
        found, _, _ = self.build(since=day(40), funnels=(FUNNEL,))
        self.assertTrue(found.funnels[0].includes_updates)

    def test_a_funnel_ends_on_the_last_day_with_data(self):
        running = Period(WEEK.start, WEEK.end + timedelta(days=7))
        found, _, asked = self.build(period=running, funnels=(FUNNEL,))
        self.assertEqual(
            asked[0]["dateRanges"],
            [{"startDate": "2027-02-22", "endDate": "2027-03-21"}],
        )
        self.assertEqual(found.funnels[0].period, Period(day(27), WEEK.end))

    def test_choices_cover_their_own_days(self):
        found, read, _ = self.build(choices=CHOICES)
        self.assertEqual(
            read.bodies[-1]["dateRanges"][0]["startDate"], day(83).isoformat()
        )
        self.assertEqual(found.choices.period, Period(day(83), WEEK.end))

    def test_a_failing_funnel_costs_only_its_own_card(self):
        def funnel(body):
            raise RuntimeError("400 funnel refused")

        with self.assertLogs("weekly_report", "ERROR"):
            found, _, _ = self.build(funnel=funnel, **EVERY_CHART)
        self.assertEqual(
            found.funnels,
            (Failure("Google Analytics, Getting going", "400 funnel refused"),),
        )
        self.assertEqual(found.failures(), list(found.funnels))
        self.assertEqual(found.features.items[0].percent, 25)
        self.assertEqual(found.choices.categories, ("walk",))

    def test_each_failing_report_costs_only_its_own_chart(self):
        for name, report, title in (
            ("features", FEATURE_REPORT, FEATURES.title),
            ("screens", SCREEN_REPORT, SCREENS.title),
            ("searches", SEARCH_REPORT, SEARCHES.title),
            ("choices", CHOICE_REPORT, CHOICES.title),
        ):
            with self.subTest(name), self.assertLogs("weekly_report", "ERROR"):
                broken = dict(ANSWERS) | {report: None}
                found, _, _ = self.build(answers=broken, **EVERY_CHART)
                [failure] = found.failures()
                self.assertEqual(failure.source, f"Google Analytics, {title}")
                self.assertIs(getattr(found, name), failure)
                self.assertEqual(found.active.value, 20)


class ExportTest(unittest.TestCase):
    config = AnalyticsConfig(
        "1",
        export=ExportConfig("myapp-12345", "analytics_1", "US"),
        steps=(PathStepConfig("Save", "Saved", events=("run_saved",)),),
    )

    def found(self):
        return build(FakeProperty(daily={day(0): (1, 1)}))

    def test_the_flow_ends_with_the_covered_days(self):
        read = ExportReader(lambda: [day(30), day(2), TODAY], lambda body: [])
        flow = analytics.with_export(
            self.found(), self.config, lambda: read, TODAY, "myapp"
        )
        self.assertEqual(flow.new_user_flow.first_session.period.end, day(2))

    def test_a_refused_export_costs_only_its_own_charts(self):
        def refused():
            raise RuntimeError("403 Access Denied")

        before = self.found()
        with self.assertLogs("weekly_report"):
            after = analytics.with_export(
                before, self.config, lambda: ExportReader(refused, None), TODAY, "first"
            )
        self.assertIsInstance(after.new_user_flow, Failure)
        self.assertEqual(replace(after, new_user_flow=None), before)

    def draws(self, app: str, coverage: Coverage) -> float:
        """The first number of the random source the journeys are picked with."""
        with patch.object(
            analytics.analytics_export, "flow", return_value=NewUserFlow()
        ) as flow:
            analytics.with_export(
                replace(self.found(), coverage=coverage),
                self.config,
                lambda: None,
                TODAY,
                app,
            )
        return flow.call_args.args[6].random()

    def test_the_pick_is_the_same_for_the_same_app_and_report_period(self):
        week = Period(day(8), day(2))
        short = Period(day(8), day(3))
        cut = Coverage(week, day(4))
        self.assertEqual(self.draws("first", cut), self.draws("first", cut))
        self.assertNotEqual(self.draws("first", cut), self.draws("second", cut))
        self.assertNotEqual(
            self.draws("first", cut),
            self.draws("first", Coverage(short, day(4))),
        )

    def test_an_app_without_an_export_is_not_asked(self):
        before = self.found()
        self.assertIs(
            analytics.with_export(before, AnalyticsConfig("1"), None, TODAY, "myapp"),
            before,
        )


if __name__ == "__main__":
    unittest.main()
