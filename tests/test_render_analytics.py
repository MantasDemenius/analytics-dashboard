import re
import unittest
from datetime import date
from unittest.mock import patch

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

from weekly_report.formatting import long_day
from weekly_report.headlines import (
    ACTIVE_USERS,
    MINUTES_PER_USER,
    NEW_INSTALLS,
    NEW_USERS,
    NEXT_DAY_USERS,
)
from weekly_report.model import (
    Chip,
    Choices,
    Compared,
    Ending,
    Failure,
    FirstSession,
    Funnel,
    FunnelStep,
    Journey,
    Journeys,
    LastSteps,
    Link,
    Metric,
    NewUserFlow,
    Retention,
    SearchMisses,
    Share,
    Shares,
)
from weekly_report.periods import Coverage, Period
from weekly_report.sankey import WIDTH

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


DAYS = Period(date(2027, 2, 22), date(2027, 3, 21))
FUNNEL = Funnel(
    "Getting going",
    "new runners",
    "Where do they stop?",
    (
        FunnelStep("Opened", 1200, 100, 35),
        FunnelStep("Saved", 780, 65, 0),
        FunnelStep("Shared", 780, 65, None),
    ),
    DAYS,
)
MISSES = SearchMisses(
    "Route searches with no route",
    "Is an area missing?",
    tuple(point.day for point in weekly_trend(1)[-4:]),
    (("Phone only", (40.0, None, 36.04, None)), ("With a watch", (None,) * 4)),
)
CHOICES = Choices(
    "How they train",
    "runs saved",
    "By activity and ground",
    ("walk", "swim"),
    (("Road", (5, 2)),),
    Period(date(2026, 12, 28), date(2027, 3, 21)),
)


def section_of(**charts) -> str:
    html = page(analytics(**charts))
    return part(html, 'id="app-0-analytics"', "<script>")


def funnel_of(*steps: FunnelStep, **kwargs) -> str:
    return section_of(funnels=(Funnel("t", "w", "q", steps, DAYS, **kwargs),))


class ChartsTest(unittest.TestCase):
    def test_a_chart_left_out_of_the_config_leaves_no_card(self):
        html = section_of()
        self.assertEqual(html.count('<section class="card">'), 2)

    def test_a_funnel_shows_each_step_and_who_stops_between_them(self):
        html = section_of(funnels=(FUNNEL,))
        self.assertIn("Getting going", html)
        self.assertIn("Where do they stop?", html)
        self.assertIn(">1,200<", html)
        self.assertIn("width:65", html)
        self.assertEqual(html.count("stop here"), 2)
        self.assertIn(">35% stop here", html)
        self.assertIn(">0% stop here", html)
        self.assertNotIn("Existing users count as new", html)

    def test_a_funnel_says_which_days_it_covers(self):
        self.assertIn("4 weeks, 22 Feb to 21 Mar 2027", section_of(funnels=(FUNNEL,)))

    def test_a_few_users_are_never_none_or_all(self):
        html = funnel_of(
            FunnelStep("a", 1000, 100, 99.7),
            FunnelStep("b", 3, 0.3, 0.2),
            FunnelStep("c", 2, 0.2, None),
        )
        self.assertIn("<b>&lt;1%</b>", html)
        self.assertNotIn("<b>0%</b>", html)
        self.assertIn("&gt;99% stop here", html)
        self.assertIn("&lt;1% stop here", html)
        self.assertNotIn("100% stop here", html)

    def test_a_funnel_from_new_users_says_so_while_existing_ones_update(self):
        html = funnel_of(*FUNNEL.steps, includes_updates=True)
        self.assertIn("Existing users count as new", html)

    def test_a_funnel_with_nobody_says_so_instead_of_bars(self):
        html = funnel_of(FunnelStep("Opened", 0, 0, None))
        self.assertIn("Nobody took the first step", html)
        self.assertNotIn('class="hbars"', html)

    def test_features_are_judged_by_their_change(self):
        items = (
            Share("Saved", 46.4, 2),
            Share("Shared", 0.5, -1),
            Share("Printed", 0, 0),
            Share("Copied", 8, None),
        )
        html = section_of(features=Shares("What runners use", items))
        self.assertIn(">46%<", html)
        self.assertIn(">&lt;1%<", html)
        self.assertEqual(html.count(">0%<"), 1)
        self.assertIn('<span class="d better">', html)
        self.assertIn('<span class="d worse">', html)
        self.assertEqual(html.count(" pts<"), 3)

    def test_screens_are_not_judged_and_the_longest_fills_its_track(self):
        items = (Share("Map", 40, 2), Share("Plans", 10, -2))
        html = section_of(screens=Shares("Where the minutes go", items))
        self.assertIn("width:100.0%", html)
        self.assertIn("width:25.0%", html)
        self.assertNotIn("d better", html)
        self.assertNotIn("d worse", html)
        self.assertIn("Shares are of time on known screens.", html)

    def test_screens_with_no_time_say_so(self):
        html = section_of(screens=Shares("Where the minutes go", ()))
        self.assertIn("No time on a known screen", html)

    def test_searches_say_what_each_point_covers(self):
        self.assertIn("% of searches, per week", section_of(searches=MISSES))
        longer = Coverage(Period(date(2027, 3, 8), date(2027, 3, 21)))
        html = section_of(searches=MISSES, coverage=longer)
        self.assertIn("% of searches, per period of 14 days", html)

    def test_search_misses_are_lines_with_gaps_and_a_dot_on_lone_points(self):
        config = chart(
            page(analytics(searches=MISSES)),
            "Share of searches with no result, per kind of user",
        )
        one, more = config["data"]["datasets"]
        self.assertEqual(one["data"], [40.0, None, 36.0, None])
        self.assertEqual(one["pointRadius"], [3.5, 0, 3.5, 0])
        self.assertEqual(more["pointRadius"], [0, 0, 0, 0])

    def test_search_misses_without_searches_say_so(self):
        empty = SearchMisses("t", "q", MISSES.starts, (("a", (None,) * 4),))
        self.assertIn("Nobody searched", section_of(searches=empty))

    def test_choices_are_stacked_bars_naming_every_category_and_layer(self):
        html = page(analytics(choices=CHOICES))
        config = chart(html, "Counts per category, stacked")
        self.assertEqual(config["data"]["labels"], ["walk", "swim"])
        self.assertEqual(
            [each["data"] for each in config["data"]["datasets"]], [[5, 2]]
        )
        self.assertTrue(config["options"]["plugins"]["legend"]["display"])
        self.assertFalse(config["options"]["scales"]["x"]["ticks"]["autoSkip"])
        self.assertIn("12 weeks, 28 Dec 2026 to 21 Mar 2027", html)

    def test_a_layer_keeps_its_colour_and_other_is_grey(self):
        both = Choices(
            "t",
            "w",
            "q",
            ("walk",),
            (("Road", (0,)), ("Trail", (2,)), ("Other", (1,))),
            DAYS,
        )
        config = chart(page(analytics(choices=both)), "Counts per category, stacked")
        self.assertEqual(
            [each["backgroundColor"] for each in config["data"]["datasets"]],
            ["#2a78d6", "#d9622b", "#5b6b7b"],
        )

    def test_choices_with_nothing_say_so(self):
        empty = Choices("t", "w", "q", (), (), DAYS)
        self.assertIn(
            "None in 4 weeks, 22 Feb to 21 Mar 2027", section_of(choices=empty)
        )


class FailedChartTest(unittest.TestCase):
    failed = Failure("Google Analytics, How they train", "400 not registered")

    def test_shows_its_error_in_its_own_card_beside_the_others(self):
        html = section_of(funnels=(self.failed, FUNNEL), choices=self.failed)
        self.assertEqual(html.count("400 not registered"), 2)
        self.assertIn("Google Analytics, How they train", html)
        self.assertIn("Getting going", html)
        self.assertIn("Do new users come back?", html)

    def test_every_kind_of_chart_can_fail(self):
        html = section_of(
            features=self.failed, screens=self.failed, searches=self.failed
        )
        self.assertEqual(html.count("400 not registered"), 3)

    def test_is_listed_as_a_problem(self):
        section = analytics(funnels=(FUNNEL, self.failed), screens=self.failed)
        found = report(app("first", analytics_section=section))
        self.assertEqual(
            found.problems, [("first", self.failed), ("first", self.failed)]
        )
        self.assertIn("Google Analytics, How they train", render(found))


START = date(2027, 3, 1)
MONTH = Period(date(2027, 3, 1), date(2027, 3, 28))
OLDER = Period(date(2027, 2, 7), date(2027, 3, 13))


def flow_of(flow: NewUserFlow | Failure | None) -> str:
    return section_of(new_user_flow=flow)


class NewUserFlowTest(unittest.TestCase):
    def test_draws_the_flow_with_names_shares_and_colours(self):
        found = flow_of(
            NewUserFlow(
                FirstSession(
                    MONTH,
                    4,
                    (
                        Link(0, None, "<Map>", 3),
                        Link(0, None, None, 1),
                        Link(1, "<Map>", None, 3),
                    ),
                ),
                data_from=date(2027, 1, 1),
            )
        )
        self.assertIn("4 new users, first 4 steps", found)
        self.assertRegex(found, r"&lt;Map&gt;</tspan> <tspan[^>]*>75%</tspan>")
        self.assertNotIn("<Map>", found)
        self.assertRegex(found, r"Left the app</tspan> <tspan[^>]*>25%</tspan>")
        self.assertIn('fill="#d9622b"', found)
        self.assertIn("1 Mar to 28 Mar 2027", found)
        self.assertNotIn("The export starts on", found)

    def test_the_last_steps_are_bars_of_those_who_never_came_back(self):
        found = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, ()),
                LastSteps(OLDER, 10, 4, (("Saved a run", 3), ("<Found> none", 1))),
                date(2027, 1, 1),
            )
        )
        self.assertIn("Saved a run", found)
        self.assertIn("&lt;Found&gt; none", found)
        self.assertIn(
            'style="width:100.0%"></span></span><span class="hv"><b>75%', found
        )
        self.assertIn("4 of 10 new users", found)
        self.assertIn("No new users in these days.", found)

    def test_everyone_back_is_said_instead_of_bars(self):
        found = flow_of(
            NewUserFlow(FirstSession(MONTH, 0, ()), LastSteps(OLDER, 10, 0, ()), START)
        )
        self.assertIn("All 10 new users came back.", found)

    def test_an_export_with_no_data_is_said_in_both_cards_and_is_no_problem(self):
        section = analytics(new_user_flow=NewUserFlow())
        self.assertEqual(flow_of(NewUserFlow()).count("The export has no data yet."), 4)
        self.assertEqual(report(app("first", analytics_section=section)).problems, [])

    def test_a_missing_dataset_is_named(self):
        found = flow_of(NewUserFlow(missing_dataset="myapp-12345.analytics_1"))
        self.assertEqual(
            found.count("There is no export dataset myapp-12345.analytics_1 yet."), 4
        )

    def test_days_the_export_does_not_hold_are_not_called_no_data_yet(self):
        found = flow_of(NewUserFlow(data_from=START, not_held_until=MONTH.end))
        said = f"The export does not hold the days up to {long_day(MONTH.end)}."
        self.assertEqual(found.count(said), 4)
        self.assertEqual(found.count("There is data from 1 Mar 2027."), 4)
        self.assertNotIn("no data yet", found)

    def test_a_partly_covered_window_says_which_days_and_when_bars_show(self):
        found = flow_of(
            NewUserFlow(
                FirstSession(Period(START, date(2027, 3, 9)), 0, ()),
                data_from=START,
                shows_from=date(2027, 3, 16),
            )
        )
        self.assertIn("There is data from 1 Mar 2027, so this covers 9 of 28", found)
        self.assertIn("once the export reaches 16 Mar 2027.", found)
        self.assertNotIn("starts on", found)

    def test_no_date_is_promised_when_there_is_none(self):
        found = flow_of(NewUserFlow(FirstSession(MONTH, 0, ()), data_from=START))
        self.assertIn("14 full days of data", found)
        self.assertNotIn("once the export reaches", found)

    def test_missing_days_and_those_left_out_are_said(self):
        found = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, (), missing=1),
                LastSteps(OLDER, 3, 0, (), days=33, missing=4, left_out=5),
                date(2027, 1, 1),
            )
        )
        self.assertIn(
            "1 day in this window has no data, so this covers 27 of 28", found
        )
        self.assertIn("4 days have no data, so this covers 33 of 35 days", found)
        self.assertIn("5 new users are left out", found)
        self.assertEqual(found.count("covers 33 of 35 days"), 2)

    def test_a_partly_covered_second_window_says_how_many_of_35_days(self):
        period = Period(START, date(2027, 3, 3))
        found = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, ()),
                LastSteps(period, 0, 0, (), days=3),
                START,
            )
        )
        self.assertIn("covers 3 of 35 days", found)

    def test_one_new_user_is_not_users(self):
        everyone = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, ()),
                LastSteps(OLDER, 1, 0, (), days=35),
                START,
            )
        )
        self.assertIn("The one new user came back.", everyone)
        gone = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, ()),
                LastSteps(OLDER, 1, 1, (("Saved a run", 1),), days=35),
                START,
            )
        )
        self.assertIn("1 of 1 new user had", gone)

    def test_the_days_and_steps_counted_come_from_their_constants(self):
        with patch.dict("weekly_report.render.GLOBALS", back_days=9, drawn_steps=3):
            found = flow_of(
                NewUserFlow(
                    FirstSession(MONTH, 2, (Link(0, None, None, 2),)),
                    LastSteps(OLDER, 2, 1, (("Saved a run", 1),), days=35),
                    START,
                )
            )
        self.assertIn("first 3 steps", found)
        self.assertIn("in the 9 days after", found)

    def test_without_a_drawing_the_two_cards_share_a_row(self):
        for flow in (NewUserFlow(), NewUserFlow(FirstSession(MONTH, 0, ()))):
            self.assertIn('<section class="card flow">', flow_of(flow))

    def test_the_two_cards_are_kept_together(self):
        found = flow_of(NewUserFlow())
        self.assertRegex(
            found,
            r'(?s)<div class="newusers">\s*<section class="card flow">.*?'
            r"The last thing they did.*?</section>\s*</div>",
        )

    def test_a_failure_shows_and_is_a_problem(self):
        failed = Failure("Google Analytics, new users' first session", "403 Denied")
        self.assertIn("403 Denied", flow_of(failed))
        section = analytics(new_user_flow=failed)
        self.assertEqual(
            len(report(app("first", analytics_section=section)).problems), 1
        )

    def test_an_app_without_an_export_has_neither_card(self):
        found = flow_of(None)
        self.assertNotIn("first session", found)
        self.assertNotIn("The last thing they did", found)
        self.assertNotIn("Stayed or left", found)
        self.assertNotIn("Example journeys", found)


def stayed_of(back: int, gone: int, rows=(), unshown=(), **kwargs) -> str:
    gone_bars = (("Saved a run", gone),) if gone else ()
    steps = LastSteps(
        OLDER,
        back + gone,
        gone,
        gone_bars,
        days=35,
        compared=tuple(Compared(*row) for row in rows),
        unshown=unshown,
        **kwargs,
    )
    found = flow_of(NewUserFlow(FirstSession(MONTH, 0, ()), steps, START))
    return part(found, "Stayed or left", "</section>")


class StayedTest(unittest.TestCase):
    def test_shows_both_shares_per_step_with_the_group_sizes(self):
        found = stayed_of(20, 40, (("<Saved> a run", 15, 10),))
        self.assertIn("Came back within 14 days, 20 users", found)
        self.assertIn("Never came back, 40 users", found)
        self.assertIn("&lt;Saved&gt; a run", found)
        self.assertRegex(found, r'class="hf" style="width:75\.0%"')
        self.assertRegex(found, r'class="hf gone" style="width:25\.0%"')
        self.assertIn(">75%<", found)
        self.assertIn(">25%<", found)
        self.assertIn("not what causes it", found)
        self.assertNotIn("only a few people", found)

    def test_some_never_reads_as_none_and_none_of_a_group_reads_as_zero(self):
        found = stayed_of(300, 300, (("Saved a run", 1, 0),))
        self.assertIn("&lt;1%", found)
        self.assertIn(">0%<", found)

    def test_a_small_group_says_these_are_only_a_few_people(self):
        for back, gone in ((9, 40), (40, 9)):
            with self.subTest((back, gone)):
                self.assertIn("only a few people", stayed_of(back, gone))
        self.assertNotIn("only a few people", stayed_of(10, 10))

    def test_an_empty_group_has_no_bars_and_no_zero(self):
        nobody_back = stayed_of(0, 40, (("Saved a run", 0, 10),))
        self.assertNotIn('class="hf"', nobody_back)
        self.assertIn('class="hf gone"', nobody_back)
        self.assertNotIn(">0%<", nobody_back)
        self.assertIn("Nobody came back", nobody_back)
        all_back = stayed_of(12, 0, (("Saved a run", 6, 0),))
        self.assertNotIn('class="hf gone"', all_back)
        self.assertNotIn(">0%<", all_back)
        self.assertIn("Everybody came back", all_back)
        self.assertIn("1 user", stayed_of(1, 40))

    def test_no_new_users_is_said_instead_of_bars(self):
        found = stayed_of(0, 0)
        self.assertIn("No new users in these days.", found)
        self.assertNotIn("Never came back", found)

    def test_nobody_with_any_step_is_said(self):
        self.assertIn("took no step", stayed_of(12, 12))

    def test_what_is_left_out_is_named(self):
        found = stayed_of(
            12, 12, (("Saved a run", 6, 2),), ("Planned a week", "Set up gear")
        )
        self.assertIn("Not shown: Planned a week, Set up gear.", found)

    def test_before_14_days_are_over_it_says_when_it_shows(self):
        found = flow_of(
            NewUserFlow(
                FirstSession(MONTH, 0, ()),
                data_from=START,
                shows_from=date(2027, 3, 16),
            )
        )
        found = part(found, "Stayed or left", "</section>")
        self.assertIn("14 full days of data", found)
        self.assertIn("once the export reaches 16 Mar 2027.", found)


def journeys_of(*journeys: Journey, new_users: int | None = None, **kwargs) -> str:
    number = len(journeys) if new_users is None else new_users
    flow = NewUserFlow(
        FirstSession(MONTH, 0, ()),
        journeys=Journeys(MONTH, journeys, number, **kwargs),
    )
    return part(flow_of(flow), "Example journeys", "</section>")


def journey(*chips: str, ending=Ending.LEFT, minutes=4, steps=None, back_day=None):
    number = len(chips) if steps is None else steps
    return Journey(
        minutes, number, tuple(Chip(each) for each in chips), ending, back_day
    )


def text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class JourneysTest(unittest.TestCase):
    def test_a_row_has_its_size_its_chips_and_its_end(self):
        found = journeys_of(journey("<Map>", "Save 3 km", steps=6))
        self.assertIn("4 min, 6 steps", found)
        self.assertIn("&lt;Map&gt;", found)
        self.assertRegex(text(found), r"Map&gt; \u2192 Save 3 km \u2192 and 4 more")
        self.assertRegex(found, r'class="chip end left">Left<')

    def test_an_arrow_stays_with_the_chip_before_it(self):
        found = journeys_of(journey("Map"))
        self.assertRegex(
            found,
            r'<span class="hop"><span class="chip">Map</span>'
            r'<span class="to">\u2192</span></span>',
        )

    def test_trouble_is_marked(self):
        one = Journey(1, 1, (Chip("Sync failed", trouble=True),), Ending.LEFT)
        self.assertIn('class="chip trouble">Sync failed<', journeys_of(one))

    def test_each_way_to_end(self):
        cases = {
            (Ending.LEFT, None): 'left">Left<',
            (Ending.CAME_BACK, 6): 'back">Came back day 6<',
            (Ending.CAME_BACK, 0): 'back">Came back the same day<',
            (Ending.NOT_YET, None): 'open">Too early to tell<',
            (Ending.UNKNOWN, None): "open\">Can't tell, days are missing<",
        }
        for (ending, back_day), said in cases.items():
            with self.subTest(said):
                found = journeys_of(journey("Map", ending=ending, back_day=back_day))
                self.assertIn(said, found)
        self.assertNotIn(">Left<", journeys_of(journey("Map", ending=Ending.NOT_YET)))

    def test_under_a_minute_and_one_step(self):
        found = journeys_of(journey("Map", minutes=0))
        self.assertIn("under 1 min, 1 step<", found)
        self.assertNotIn("0 min", found)

    def test_says_how_many_were_picked_of_how_many(self):
        six = [journey("Map")] * 6
        self.assertIn(
            "6 new users picked at random of 40, no IDs",
            journeys_of(*six, new_users=40),
        )
        self.assertIn("all 2 new users, no IDs", journeys_of(*six[:2]))
        self.assertIn("the one new user, no ID", journeys_of(six[0]))

    def test_nobody_new_and_missing_days_are_said(self):
        self.assertIn("No new users in these days.", journeys_of())
        self.assertIn("2 days have no data", journeys_of(missing=2))

    def test_no_table_in_the_week_is_said(self):
        found = flow_of(NewUserFlow(FirstSession(MONTH, 0, ())))
        self.assertIn(
            "The export has no data for the report's days yet.",
            part(found, "Example journeys", "</section>"),
        )

    def test_is_full_width_when_there_are_journeys(self):
        flow = NewUserFlow(
            FirstSession(MONTH, 2, (Link(0, None, None, 2),)),
            journeys=Journeys(MONTH, (journey("Map"),), 1),
        )
        self.assertIn('<section class="card wide journeys">', flow_of(flow))
        self.assertIn('<section class="card journeys">', flow_of(NewUserFlow()))


class NewUserStyleTest(unittest.TestCase):
    css = page(analytics()).split("<style>")[1].split("</style>")[0]

    def test_the_last_step_bars_drop_the_empty_change_column(self):
        self.assertIn(
            ".hbars.gone .hb { grid-template-columns: var(--label) minmax(0, 1fr) 36px; }",
            self.css,
        )
        self.assertNotRegex(self.css, r"\.hbars\.gone \{[^}]*--label")

    def test_the_flow_labels_print_at_eight_and_a_half_points_or_more(self):
        narrow = self.css.split("@media screen and (max-width: 900px), print {")[1]
        size = float(
            re.search(r"\.flow text\.label \{ font-size: ([\d.]+)px", narrow)[1]
        )
        printed_card = 188 / 25.4 * 96 - 30
        self.assertGreaterEqual(size * printed_card / WIDTH * 0.75, 8.5)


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
