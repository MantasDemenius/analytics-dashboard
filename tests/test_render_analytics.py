import re
import unittest

from render_fixtures import (
    analytics,
    app,
    apps,
    cards,
    chart,
    part,
    render,
    report,
    weekly_trend,
)

from weekly_report.headlines import (
    ACTIVE_USERS,
    MINUTES_PER_USER,
    NEW_INSTALLS,
    NEW_USERS,
    NEXT_DAY_USERS,
)
from weekly_report.model import Failure, Metric, Retention

FOUR = (ACTIVE_USERS, NEW_USERS, NEXT_DAY_USERS, MINUTES_PER_USER)
UPDATED = "Includes existing users who updated"


def page(section, **kwargs):
    return render(report(app("first", analytics_section=section)), **kwargs)


class AnalyticsCardsTest(unittest.TestCase):
    def test_shows_the_four_numbers_with_their_changes(self):
        active, new, next_day, minutes = cards(page(analytics(), cards=FOUR))
        self.assertIn(">478<", active)
        self.assertIn("+17 (+3.7%)", active)
        self.assertIn(">36<", new)
        self.assertIn(">15.4%<", next_day)
        self.assertIn("+0.3 pts", next_day)
        self.assertIn("Of 28 days of new users", next_day)
        self.assertIn(">11.3<", minutes)
        self.assertIn(
            '<span class="d worse"><span class="arr">▼</span>−0.6 min', minutes
        )

    def test_next_day_with_nobody_to_count_shows_no_number(self):
        [card] = cards(page(analytics(next_day=None), cards=(NEXT_DAY_USERS,)))
        self.assertIn("not available for this range", card)
        self.assertNotIn("%", card)

    def test_next_day_says_so_while_existing_users_are_updating(self):
        [during] = cards(page(analytics(updating=True), cards=(NEXT_DAY_USERS,)))
        self.assertIn("including existing ones who updated", during)

    def test_a_short_trend_does_not_claim_12_weeks(self):
        short = Metric(9, 0, trend=weekly_trend(9)[-2:], comparable=False)
        [card] = cards(page(analytics(active=short), cards=(ACTIVE_USERS,)))
        self.assertNotIn("<span>12 weeks</span>", card)

    def test_new_users_say_so_while_existing_users_are_updating(self):
        during = cards(page(analytics(updating=True), cards=(NEW_USERS,)))[0]
        after = cards(page(analytics(), cards=(NEW_USERS,)))[0]
        self.assertIn(UPDATED, during)
        self.assertNotIn(UPDATED, after)


class AnalyticsSectionTest(unittest.TestCase):
    def test_stacks_new_users_on_returning_ones_per_day(self):
        config = chart(page(analytics()), "Active users per day, returning and new")
        self.assertEqual(
            [each["label"] for each in config["data"]["datasets"]], ["Returning", "New"]
        )
        self.assertTrue(config["options"]["scales"]["y"]["stacked"])
        self.assertEqual(config["data"]["labels"][0], "Mon 26 Oct")

    def test_every_retention_bar_says_how_many_users_it_is_of(self):
        found = (
            Retention(1, 120, 18),
            Retention(14, 0, 0),
            Retention(28, 0, 0, too_early=True),
        )
        config = chart(
            page(analytics(retention=found)),
            "Share of new users who came back, by days since their first",
        )
        self.assertEqual(
            config["data"]["labels"],
            [["Day 1", "of 120"], ["Day 14", "of nobody"], ["Day 28", "too early"]],
        )
        self.assertEqual(config["data"]["datasets"][0]["data"], [15.0, None, None])

    def test_every_retention_label_shows_however_narrow_the_page(self):
        config = chart(
            page(analytics()),
            "Share of new users who came back, by days since their first",
        )
        self.assertFalse(config["options"]["scales"]["x"]["ticks"]["autoSkip"])

    def test_warns_about_updating_users_only_while_they_count(self):
        warning = "Existing users count as new"
        during = part(
            page(analytics(updating=True)), 'id="app-0-analytics"', "<script>"
        )
        self.assertIn(warning, during)
        self.assertNotIn(warning, page(analytics()))


class AppWithoutAnalyticsTest(unittest.TestCase):
    def test_has_no_section_no_cards_and_no_link_to_it(self):
        html = render(
            report(app("first", analytics_section=analytics()), app("second")),
            cards=(NEW_INSTALLS, *FOUR),
        )
        first, second = apps(html)
        self.assertIn("Analytics: how people use the app", first)
        self.assertNotIn("Analytics: how people use the app", second)
        labels = re.findall(
            r'<span class="l">(.*?)</span>', part(second, '<div class="kpis">')
        )
        self.assertEqual(labels, ["New installs"])

    def test_is_not_a_problem(self):
        self.assertEqual(report(app("first")).problems, [])


class FailedAnalyticsTest(unittest.TestCase):
    def test_shows_its_error_and_leaves_the_rest_of_the_report(self):
        html = page(Failure("Google Analytics", "403 Forbidden"))
        self.assertIn("Google Analytics: 403 Forbidden", html)
        self.assertIn("Daily installs and uninstalls", html)


if __name__ == "__main__":
    unittest.main()
