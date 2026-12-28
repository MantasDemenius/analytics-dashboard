import unittest
from datetime import date, timedelta

from test_analytics import TODAY, WEEK, FakeProperty, day, row

from weekly_report.config import (
    AnalyticsConfig,
    ChoicesConfig,
    FeatureConfig,
    FeaturesConfig,
    FunnelConfig,
    ScreenGroupConfig,
    ScreensConfig,
    SearchesConfig,
    StepConfig,
)
from weekly_report.model import FunnelStep, Metric, Share
from weekly_report.periods import Coverage, Period
from weekly_report.sources import analytics

FUNNEL = FunnelConfig(
    "Getting going",
    "new users",
    "Where do they stop?",
    (
        StepConfig("Opened", event="first_open"),
        StepConfig("Looked at a list", screen="list"),
        StepConfig("Saved", event="item_saved"),
    ),
    from_new_users=True,
)
FEATURES = FeaturesConfig(
    "What people use",
    (FeatureConfig("Shared", "item_shared"), FeatureConfig("Saved", "item_saved")),
)
SCREENS = ScreensConfig(
    "Where the time goes",
    (
        ScreenGroupConfig("List", ("list",)),
        ScreenGroupConfig("Help", ("help", "help_topic")),
    ),
)
SEARCHES = SearchesConfig(
    "Searches that find nothing",
    "Is something missing?",
    event="search",
    results_parameter="results",
    count_property="own_count",
    one_label="One folder",
    more_label="More folders",
)
CHOICES = ChoicesConfig(
    "What they make",
    "lists created",
    "By colour and size",
    event="list_created",
    by="colour",
    split="size",
    labels={"s": "Small"},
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
                    "stringFilter": {"value": "list"},
                }
            },
        )


class FunnelTest(unittest.TestCase):
    def funnel(self, rows, since=None, start=WEEK.start):
        return analytics.funnel(FUNNEL, rows, start, since)

    def test_each_step_is_a_share_of_the_first_and_says_how_many_stopped(self):
        rows = [
            step_row("2. Looked at a list", 130),
            step_row("1. Opened", 200),
            step_row("3. Saved", 26),
        ]
        self.assertEqual(
            self.funnel(rows).steps,
            (
                FunnelStep("Opened", 200, 100, 35),
                FunnelStep("Looked at a list", 130, 65, 80),
                FunnelStep("Saved", 26, 13, None),
            ),
        )

    def test_a_step_nobody_reached_has_no_row_and_counts_zero(self):
        rows = [step_row("1. Opened", 4)]
        self.assertEqual(
            self.funnel(rows).steps,
            (
                FunnelStep("Opened", 4, 100, 100),
                FunnelStep("Looked at a list", 0, 0, None),
                FunnelStep("Saved", 0, 0, None),
            ),
        )

    def test_a_funnel_with_nobody_in_it_is_empty(self):
        found = self.funnel([])
        self.assertTrue(found.empty)
        self.assertEqual([each.users for each in found.steps], [0, 0, 0])

    def test_is_flagged_while_its_first_day_reaches_into_the_updates(self):
        since = date(2027, 3, 1)
        flagged = self.funnel([], since, since + timedelta(days=27))
        settled = self.funnel([], since, since + timedelta(days=28))
        self.assertTrue(flagged.includes_updates)
        self.assertFalse(settled.includes_updates)

    def test_a_funnel_that_does_not_start_from_new_users_is_never_flagged(self):
        other = FunnelConfig("t", "w", "q", FUNNEL.steps)
        found = analytics.funnel(other, [], WEEK.start, WEEK.start)
        self.assertFalse(found.includes_updates)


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
            row(["item_saved", "now"], 92),
            row(["item_saved", "before"], 44),
            row(["item_shared", "now"], 20),
            row(["item_shared", "before"], 12),
        ]
        self.assertEqual(
            self.shares(rows),
            (Share("Saved", 46, 2), Share("Shared", 10, -2)),
        )

    def test_an_event_that_never_happened_shows_zero(self):
        rows = [row(["item_saved", "now"], 92)]
        self.assertEqual(self.shares(rows)[-1], Share("Shared", 0, 0))

    def test_an_empty_response_is_every_feature_at_zero(self):
        self.assertEqual(self.shares([]), (Share("Shared", 0, 0), Share("Saved", 0, 0)))

    def test_has_no_change_without_a_measured_period_before(self):
        self.assertIsNone(self.shares([], comparable=False)[0].change)
        self.assertIsNone(self.shares([], active=Metric(5, 0))[0].change)


class ScreenSharesTest(unittest.TestCase):
    def shares(self, rows, comparable=True):
        return analytics.screen_shares(SCREENS, rows, comparable).items

    def test_is_each_groups_share_of_time_with_the_rest_as_other_last(self):
        rows = [
            row(["list", "now"], 30),
            row(["help", "now"], 40),
            row(["help_topic", "now"], 10),
            row(["elsewhere", "now"], 20),
            row(["list", "before"], 100),
        ]
        self.assertEqual(
            self.shares(rows),
            (Share("Help", 50, 50), Share("List", 30, -70), Share("Other", 20, 20)),
        )

    def test_time_on_no_known_screen_is_left_out_of_the_shares_and_the_total(self):
        rows = [row(["list", "now"], 10), row(["(not set)", "now"], 990)]
        self.assertEqual(self.shares(rows)[0], Share("List", 100, None))

    def test_no_other_when_every_screen_is_configured(self):
        labels = [each.label for each in self.shares([row(["list", "now"], 1)])]
        self.assertEqual(labels, ["List", "Help"])

    def test_nothing_measured_has_no_items(self):
        self.assertEqual(self.shares([]), ())
        self.assertEqual(self.shares([row(["(not set)", "now"], 5)]), ())

    def test_has_no_change_without_a_measured_period_before(self):
        rows = [row(["list", "now"], 1), row(["list", "before"], 1)]
        self.assertIsNone(self.shares(rows, comparable=False)[0].change)


def search(when: date, results: str, owned: str, count: int) -> dict:
    return row([f"{when:%Y%m%d}", results, owned], count)


class SearchMissesTest(unittest.TestCase):
    def misses(self, rows, measured_from=date(2026, 1, 1), coverage=THIS_WEEK):
        return analytics.search_misses(SEARCHES, rows, coverage, measured_from)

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
        self.assertEqual((one, more), ("One folder", "More folders"))
        self.assertEqual(ones[-2:], (100, 30))
        self.assertEqual(mores[-2:], (None, 10))

    def test_leaves_out_searches_whose_user_or_result_is_not_known(self):
        rows = [
            search(day(0), "(not set)", "1", 5),
            search(day(0), "0", "(not set)", 5),
            search(day(0), "0", "0", 5),
        ]
        self.assertTrue(self.misses(rows).empty)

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
    def test_counts_one_parameter_stacked_by_another_most_first(self):
        rows = [
            row(["red", "s"], 2),
            row(["blue", "s"], 5),
            row(["blue", "l"], 4),
            row(["red", "l"], 1),
            row(["green", "s"], 1),
        ]
        found = analytics.choice_counts(CHOICES, rows)
        self.assertEqual(found.categories, ("blue", "red", "green"))
        self.assertEqual(found.splits, (("l", (4, 1, 0)), ("Small", (5, 2, 1))))

    def test_leaves_out_values_that_are_not_set(self):
        rows = [row(["(not set)", "s"], 2), row(["red", "(not set)"], 3)]
        self.assertEqual(analytics.choice_counts(CHOICES, rows).categories, ())

    def test_an_empty_response_has_nothing(self):
        found = analytics.choice_counts(CHOICES, [])
        self.assertEqual((found.categories, found.splits), ((), ()))


class ChartsInAnalyticsTest(unittest.TestCase):
    def build(self, since=None, **charts):
        read = FakeProperty(
            daily={day(offset): (10, 1) for offset in range(14)},
            totals={WEEK.start: (20, 600), WEEK.previous().start: (10, 600)},
            events={
                ("eventName",): [
                    row(["item_saved", "now"], 5),
                    row(["item_saved", "before"], 5),
                ],
                ("unifiedScreenName",): [row(["list", "now"], 5)],
                ("customEvent:colour", "customEvent:size"): [row(["red", "s"], 2)],
                ("date", "customEvent:results", "customUser:own_count"): [
                    search(day(0), "0", "1", 1)
                ],
            },
        )
        asked = []

        def read_funnel(body):
            asked.append(body)
            return [step_row("1. Opened", 9)]

        config = AnalyticsConfig("1", since, **charts)
        return analytics.analytics(read, TODAY, None, config, read_funnel), read, asked

    def test_without_chart_config_there_are_no_charts_and_no_calls_for_them(self):
        found, read, asked = self.build()
        self.assertEqual(found.funnels, ())
        self.assertIsNone(found.features)
        self.assertIsNone(found.screens)
        self.assertIsNone(found.searches)
        self.assertIsNone(found.choices)
        self.assertEqual(asked, [])
        self.assertEqual(len(read.bodies), 5)

    def test_every_configured_chart_is_built_with_one_report_each(self):
        found, read, asked = self.build(
            funnels=(FUNNEL,),
            features=FEATURES,
            screens=SCREENS,
            searches=SEARCHES,
            choices=CHOICES,
        )
        self.assertEqual(found.funnels[0].steps[0].users, 9)
        self.assertEqual(found.features.items[0], Share("Saved", 25, -25))
        self.assertEqual(found.screens.items[0], Share("List", 100, None))
        self.assertEqual(found.searches.groups[0][1][-1], 100)
        self.assertEqual(found.choices.categories, ("red",))
        self.assertEqual(len(read.bodies), 9)
        [body] = asked
        self.assertEqual(
            body["dateRanges"], [{"startDate": "2027-02-22", "endDate": "2027-03-21"}]
        )

    def test_choices_cover_12_weeks(self):
        _, read, _ = self.build(choices=CHOICES)
        self.assertEqual(
            read.bodies[-1]["dateRanges"][0]["startDate"], day(83).isoformat()
        )


if __name__ == "__main__":
    unittest.main()
