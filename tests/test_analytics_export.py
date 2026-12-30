import json
import random
import re
import unittest
from dataclasses import fields, replace
from datetime import date, timedelta
from unittest.mock import patch

import httplib2
from googleapiclient.errors import HttpError

from weekly_report.config import ConditionConfig, ExportConfig, PathStepConfig
from weekly_report.model import (
    Chip,
    Compared,
    Ending,
    Journey,
    NewUser,
    NewUserFlow,
    Step,
)
from weekly_report.periods import Period
from weekly_report.sources import analytics_export as export

LOOK, SAVE, FIND, MISSED, PLAN = range(5)
STEPS = (
    PathStepConfig("Look at the map", "Looked at the map", screens=("map",)),
    PathStepConfig("Save a run", "Saved a run", events=("run_saved",), count="km"),
    PathStepConfig("Find a route", "Looked for a route", events=("route_search",)),
    PathStepConfig(
        "Find a route",
        "Searched, no route",
        events=("route_search",),
        when=ConditionConfig("matches", "0"),
    ),
    PathStepConfig("Plan a week", "Planned a week", events=("plan_saved",)),
)
EXPORT = ExportConfig("myapp-12345", "analytics_1", "US")
LAST = date(2027, 3, 28)


def user(*kinds: int, first: date = LAST, back: int | None = None) -> NewUser:
    return NewUser(first, back, 60, tuple(Step(kind) for kind in kinds))


def month(start: date = LAST - timedelta(days=27)) -> Period:
    return Period(start, LAST)


def session(*users: NewUser):
    return export.first_session(users, STEPS, month())


def links(*users: NewUser) -> dict:
    return {
        (link.column, link.source, link.target): link.users
        for link in session(*users).links
    }


def bars(*users: NewUser):
    return export.last_steps(users, STEPS, month()).bars


class FirstSessionTest(unittest.TestCase):
    def test_one_user_goes_from_the_start_to_each_step_and_leaves(self):
        self.assertEqual(
            links(user(LOOK, SAVE)),
            {
                (0, None, "Look at the map"): 1,
                (1, "Look at the map", "Save a run"): 1,
                (2, "Save a run", None): 1,
            },
        )

    def test_somebody_with_no_configured_step_opened_and_left(self):
        self.assertEqual(links(user()), {(0, None, None): 1})

    def test_only_four_steps_are_drawn_and_a_fourth_is_not_followed_by_leaving(self):
        found = links(user(LOOK, SAVE, FIND, PLAN, LOOK, SAVE))
        self.assertEqual(max(column for column, _, _ in found), 3)
        self.assertEqual(found[3, "Find a route", "Plan a week"], 1)
        self.assertNotIn(None, [target for _, _, target in found])

    def test_repeats_count_once_and_both_searches_are_one_step(self):
        self.assertEqual(
            links(user(SAVE, SAVE, FIND, MISSED, FIND, SAVE)),
            {
                (0, None, "Save a run"): 1,
                (1, "Save a run", "Find a route"): 1,
                (2, "Find a route", "Save a run"): 1,
                (3, "Save a run", None): 1,
            },
        )

    def test_counts_the_users_and_those_taking_the_same_way_add_up(self):
        found = session(user(LOOK), user(LOOK), user())
        self.assertEqual(found.users, 3)
        self.assertIn(
            (0, None, "Look at the map", 2),
            [(e.column, e.source, e.target, e.users) for e in found.links],
        )

    def test_nobody_gives_no_links(self):
        self.assertEqual((session().users, session().links), (0, ()))

    def test_everyone_entering_a_step_goes_on_or_leaves(self):
        draw = random.Random(1)
        for round_number in range(50):
            users = [
                user(*(draw.randrange(5) for _ in range(draw.randrange(8))))
                for _ in range(draw.randrange(1, 60))
            ]
            found = session(*users).links
            with self.subTest(round_number):
                self.assertEqual(
                    sum(e.users for e in found if e.column == 0), len(users)
                )
                for column in (1, 2, 3):
                    entered, left = {}, {}
                    for e in found:
                        if e.column == column - 1 and e.target:
                            entered[e.target] = entered.get(e.target, 0) + e.users
                        if e.column == column:
                            left[e.source] = left.get(e.source, 0) + e.users
                    self.assertEqual(entered, left)


class LastStepsTest(unittest.TestCase):
    def test_shows_the_last_step_of_those_who_never_came_back(self):
        found = export.last_steps(
            [
                user(LOOK, SAVE),
                user(SAVE),
                user(SAVE, MISSED),
                user(SAVE, LOOK, back=2),
            ],
            STEPS,
            month(),
        )
        self.assertEqual(found.bars, (("Saved a run", 2), ("Searched, no route", 1)))
        self.assertEqual((found.new_users, found.never_back), (4, 3))

    def test_a_search_that_found_nothing_is_a_step_of_its_own(self):
        self.assertEqual(
            bars(user(MISSED, FIND), user(FIND, MISSED)),
            (("Looked for a route", 1), ("Searched, no route", 1)),
        )

    def test_somebody_with_no_configured_step_only_opened_the_app(self):
        self.assertEqual(bars(user()), ((export.ONLY_OPENED, 1),))

    def test_day_14_is_back_and_day_15_is_not(self):
        self.assertEqual(bars(user(SAVE, back=14)), ())
        self.assertEqual(bars(user(SAVE, back=15)), (("Saved a run", 1),))
        self.assertEqual(bars(user(SAVE, back=0)), ())


def compared(*users: NewUser):
    return export.compared(users, STEPS)


def shown(*users: NewUser) -> dict:
    rows, _ = compared(*users)
    return {row.label: (row.back, row.gone) for row in rows}


class ComparedTest(unittest.TestCase):
    def test_counts_who_did_each_step_in_each_group(self):
        found = shown(
            user(SAVE, SAVE, LOOK, back=1),
            user(SAVE, back=14),
            user(LOOK),
            user(LOOK, back=15),
        )
        self.assertEqual(found, {"Saved a run": (2, 0), "Looked at the map": (1, 2)})

    def test_a_special_step_has_its_own_row_and_counts_as_the_plain_one_too(self):
        found = shown(user(MISSED), user(FIND, back=1))
        self.assertEqual(
            found, {"Looked for a route": (1, 1), "Searched, no route": (0, 1)}
        )

    def test_the_biggest_difference_comes_first_and_ties_keep_config_order(self):
        rows, _ = compared(
            user(LOOK, SAVE, PLAN, back=1),
            user(SAVE, back=1),
            user(LOOK, PLAN),
            user(FIND),
        )
        self.assertEqual(
            [row.label for row in rows],
            [
                "Saved a run",
                "Looked for a route",
                "Looked at the map",
                "Planned a week",
            ],
        )

    def test_equal_differences_keep_config_order_whatever_floats_say(self):
        stayed = [user(*kinds, back=1) for kinds in [(SAVE, LOOK)] * 2]
        stayed += [user(LOOK, back=1), *[user(back=1)] * 7]
        left = [user(LOOK), *[user()] * 9]
        rows, _ = compared(*stayed, *left)
        self.assertEqual(
            [(row.label, row.back, row.gone) for row in rows],
            [("Looked at the map", 3, 1), ("Saved a run", 2, 0)],
        )

    def test_shares_are_compared_and_not_counts(self):
        stayed = [user(LOOK, back=1)]
        left = [user(SAVE), user(SAVE, LOOK), user(SAVE, LOOK), user(SAVE, LOOK)]
        rows, _ = compared(*stayed, *left)
        self.assertEqual(rows[0].label, "Saved a run")

    def test_with_an_empty_group_the_most_done_comes_first(self):
        rows, _ = compared(user(LOOK), user(SAVE), user(SAVE))
        self.assertEqual(
            [row.label for row in rows], ["Saved a run", "Looked at the map"]
        )

    def test_only_so_many_rows_and_the_rest_are_named(self):
        with patch.object(export, "STAYED_ROWS", 2):
            rows, unshown = compared(user(SAVE, LOOK, PLAN, back=1), user(SAVE))
        self.assertEqual(
            [row.label for row in rows], ["Looked at the map", "Planned a week"]
        )
        self.assertEqual(unshown, ("Saved a run",))

    def test_nobody_or_no_steps_gives_no_rows(self):
        self.assertEqual(compared(), ((), ()))
        self.assertEqual(compared(user(), user(back=1)), ((), ()))

    def test_rows_are_of_the_two_groups(self):
        rows, _ = compared(user(SAVE, back=1))
        self.assertEqual(rows, (Compared("Saved a run", 1, 0),))


ADD, PAGE, IMPORT, FAILED, QUERY_STEP = range(5)
JOURNEY_STEPS = (
    PathStepConfig(
        "Save a run",
        "Saved a run",
        events=("run_saved",),
        count="km",
        journey_count="Save {count} km",
        journey_one="Save 1 kilometre",
    ),
    PathStepConfig(
        "Gear", "Set up gear", events=("page",), journey="Open the shop page"
    ),
    PathStepConfig(
        "Gear",
        "Set up gear",
        events=("sync",),
        count="routes",
        journey="Sync routes",
        journey_count="Sync {count} routes",
    ),
    PathStepConfig(
        "Gear",
        "Sync failed",
        events=("sync_failed",),
        journey="Sync failed",
        trouble=True,
    ),
    PathStepConfig("Find a route", "Looked for a route", events=("route_search",)),
)


def journey_of(*steps: Step, seconds: int = 240, **kwargs) -> Journey:
    one = NewUser(LAST, seconds=seconds, steps=steps, **{"back_day": None} | kwargs)
    return export.journey(one, JOURNEY_STEPS, Ending.LEFT)


def labels(*steps: Step) -> list[str]:
    return [chip.label for chip in journey_of(*steps).chips]


class JourneyTest(unittest.TestCase):
    def test_words_each_step_and_marks_trouble(self):
        found = journey_of(Step(PAGE), Step(FAILED), Step(QUERY_STEP))
        self.assertEqual(
            found.chips,
            (
                Chip("Open the shop page"),
                Chip("Sync failed", trouble=True),
                Chip("Find a route"),
            ),
        )
        self.assertEqual((found.steps, found.more), (3, 0))

    def test_repeats_count_once_and_their_counts_add_up(self):
        found = journey_of(Step(ADD, 6), Step(ADD, 5), Step(PAGE), Step(PAGE))
        self.assertEqual(
            [chip.label for chip in found.chips], ["Save 11 km", "Open the shop page"]
        )
        self.assertEqual(found.steps, 2)

    def test_a_step_without_a_count_falls_back_to_its_wording_or_name(self):
        self.assertEqual(labels(Step(ADD)), ["Save a run"])
        self.assertEqual(labels(Step(IMPORT)), ["Sync routes"])
        self.assertEqual(labels(Step(ADD), Step(ADD, 3)), ["Save 3 km"])

    def test_one_of_something_has_its_own_wording_when_given(self):
        self.assertEqual(labels(Step(ADD, 1)), ["Save 1 kilometre"])
        self.assertEqual(labels(Step(IMPORT, 1)), ["Sync 1 routes"])
        self.assertEqual(labels(Step(ADD, 0)), ["Save 0 km"])

    def test_the_same_group_worded_apart_is_two_chips(self):
        self.assertEqual(
            labels(Step(PAGE), Step(IMPORT, 2)), ["Open the shop page", "Sync 2 routes"]
        )

    def test_no_step_is_only_opening_the_app(self):
        found = journey_of()
        self.assertEqual(found.chips, (Chip(export.ONLY_OPENED),))
        self.assertEqual((found.steps, found.more), (0, 0))

    def test_a_long_journey_is_capped_and_the_rest_counted(self):
        found = journey_of(*(Step(PAGE), Step(QUERY_STEP)) * 7)
        self.assertEqual(len(found.chips), export.MOST_CHIPS)
        self.assertEqual((found.steps, found.more), (14, 14 - export.MOST_CHIPS))

    def test_minutes_are_rounded_and_under_one_is_none(self):
        for seconds, minutes in ((0, 0), (59, 0), (60, 1), (89, 1), (90, 2), (750, 13)):
            with self.subTest(seconds):
                self.assertEqual(journey_of(seconds=seconds).minutes, minutes)

    def test_nothing_of_when_it_was_is_kept(self):
        kept = {each.name for each in fields(Journey)}
        self.assertEqual(kept, {"minutes", "steps", "chips", "ending", "back_day"})
        self.assertIsNone(journey_of(back_day=20).back_day)
        back = NewUser(LAST, 6, 60)
        self.assertEqual(
            export.journey(back, JOURNEY_STEPS, Ending.CAME_BACK).back_day, 6
        )


class EndingTest(unittest.TestCase):
    def ending(self, age: int, back: int | None = None, holes: tuple = ()) -> Ending:
        first = LAST - timedelta(days=age)
        have = {LAST - timedelta(days=day) for day in range(60)}
        have -= {first + timedelta(days=after) for after in holes}
        return export.ending(user(first=first, back=back), LAST, have)

    def test_left_only_once_all_14_days_are_over(self):
        self.assertEqual(self.ending(14), Ending.LEFT)
        self.assertEqual(self.ending(13), Ending.NOT_YET)
        self.assertEqual(self.ending(0), Ending.NOT_YET)

    def test_coming_back_is_known_at_once(self):
        self.assertEqual(self.ending(2, back=1), Ending.CAME_BACK)
        self.assertEqual(self.ending(20, back=14), Ending.CAME_BACK)
        self.assertEqual(self.ending(20, back=15), Ending.LEFT)

    def test_a_missing_day_among_the_14_says_nothing(self):
        self.assertEqual(self.ending(20, holes=(3,)), Ending.UNKNOWN)
        self.assertEqual(self.ending(5, holes=(3,)), Ending.NOT_YET)


class PickTest(unittest.TestCase):
    def pick(self, users, seed: str = "app week"):
        return export.journeys(users, STEPS, month(), LAST, set(), random.Random(seed))

    def users(self, number: int) -> list[NewUser]:
        return [NewUser(LAST, None, 60 * each, ()) for each in range(1, number + 1)]

    def test_picks_six_of_those_there_are(self):
        found = self.pick(self.users(40))
        self.assertEqual(len(found.journeys), 6)
        self.assertEqual(found.new_users, 40)
        self.assertEqual(len({each.minutes for each in found.journeys}), 6)

    def test_fewer_than_six_are_all_shown(self):
        self.assertEqual(
            sorted(each.minutes for each in self.pick(self.users(4)).journeys),
            [1, 2, 3, 4],
        )
        self.assertEqual(self.pick([]).journeys, ())

    def test_the_same_seed_picks_the_same_whatever_order_the_rows_come_in(self):
        users = self.users(40)
        self.assertEqual(self.pick(users), self.pick(users[::-1]))

    def test_another_week_picks_others(self):
        users = self.users(40)
        self.assertNotEqual(self.pick(users), self.pick(users, "app next week"))

    def test_the_random_source_is_the_one_given(self):
        class Last(random.Random):
            def sample(self, population, k):
                return list(population)[-k:]

        users = self.users(8)
        found = export.journeys(users, STEPS, month(), LAST, set(), Last())
        self.assertEqual(
            [each.minutes for each in found.journeys],
            [each.seconds // 60 for each in sorted(users, key=repr)[-6:]],
        )


class CollapsedTest(unittest.TestCase):
    def test_only_the_same_step_twice_in_a_row_counts_once(self):
        steps = user(SAVE, SAVE, LOOK, SAVE).steps
        self.assertEqual(
            export.collapsed(steps, lambda step: step.kind), [SAVE, LOOK, SAVE]
        )


def cell(value):
    return {"v": value}


def response_row(first: str, back: str | None, seconds: str, *steps) -> dict:
    return {
        "f": [
            cell(first),
            cell(back),
            cell(seconds),
            cell([cell({"f": [cell(kind), cell(tally)]}) for kind, tally in steps]),
        ]
    }


class RowsTest(unittest.TestCase):
    def test_reads_one_new_user_per_row(self):
        rows = [
            response_row("20270301", "3", "90", ("1", "6"), ("0", None)),
            response_row("20270302", None, "0"),
        ]
        self.assertEqual(
            export.new_users(rows),
            [
                NewUser(date(2027, 3, 1), 3, 90, (Step(1, 6), Step(0))),
                NewUser(date(2027, 3, 2), None, 0),
            ],
        )

    def test_keeps_reading_until_the_job_is_done_and_no_page_is_left(self):
        job = {"jobReference": {"jobId": "j"}}
        pages = [
            job | {"jobComplete": True, "rows": [1], "pageToken": "next"},
            job | {"jobComplete": True, "rows": [2]},
        ]
        asked = []

        def more(job_id, token):
            asked.append((job_id, token))
            return pages.pop(0)

        rows = export.all_rows(job | {"jobComplete": False}, more)
        self.assertEqual(rows, [1, 2])
        self.assertEqual(asked, [("j", None), ("j", "next")])

    def test_a_done_query_with_no_rows_is_empty(self):
        self.assertEqual(export.all_rows({"jobComplete": True}, None), [])

    def test_only_day_tables_count(self):
        names = [
            "events_20270302",
            "events_intraday_20270303",
            "pseudonymous_users_20270301",
            "events_20270301",
        ]
        self.assertEqual(export.day_tables(names), [date(2027, 3, 1), date(2027, 3, 2)])


def parts(query: str) -> dict[str, str]:
    """The query's named subqueries, and what follows them as `result`, spaces collapsed."""
    text = " ".join(query.split())
    pieces = re.split(r"(?:\bWITH|\),) (\w+) AS \(", text)
    found = dict(zip(pieces[1::2], pieces[2::2], strict=True))
    last = list(found)[-1]
    found[last], found["result"] = found[last].rsplit(") SELECT ", 1)
    return found


def query_values(body: dict) -> dict:
    found = {}
    for each in body["queryParameters"]:
        value = each["parameterValue"]
        if "value" in value:
            found[each["name"]] = value["value"]
        else:
            found[each["name"]] = [
                item.get("value")
                or {k: v["value"] for k, v in item["structValues"].items()}
                for item in value["arrayValues"]
            ]
    return found


class QueryTest(unittest.TestCase):
    def body(self, **kwargs):
        return export.query_body(
            "myapp-12345",
            "analytics_1",
            "US",
            STEPS,
            date(2027, 3, 1),
            date(2027, 3, 28),
            **kwargs,
        )

    def test_reads_the_day_tables_of_the_configured_dataset_with_a_cap(self):
        body = self.body()
        self.assertIn("`myapp-12345.analytics_1.events_*`", body["query"])
        self.assertEqual(body["location"], "US")
        self.assertFalse(body["useLegacySql"])
        self.assertGreater(int(body["maximumBytesBilled"]), 0)
        values = query_values(body)
        self.assertEqual(
            (values["first_table"], values["last_table"]), ("20270301", "20270328")
        )
        self.assertEqual(values["one_in"], "1")
        self.assertIn("app_remove", values["background"])

    def test_background_events_are_dropped_as_the_events_are_read(self):
        self.assertRegex(
            parts(self.body()["query"])["events"],
            r"event_name NOT IN UNNEST\(@background\)",
        )

    def test_emulators_are_dropped_as_the_events_are_read(self):
        body = self.body()
        self.assertIn(
            "NOT STARTS_WITH(IFNULL(device.mobile_os_hardware_model, ''), @emulator)",
            parts(body["query"])["events"],
        )
        self.assertEqual(query_values(body)["emulator"], "sdk_")

    def test_only_the_asked_day_tables_are_read(self):
        self.assertRegex(
            parts(self.body()["query"])["events"],
            r"_TABLE_SUFFIX BETWEEN @first_table AND @last_table",
        )

    def test_updated_users_are_found_and_left_out(self):
        body = self.body()
        found = parts(body["query"])
        self.assertIn("@update_flags", found["openings"])
        self.assertRegex(found["since_opening"], r"WHERE NOT [\w.]*updated\b")
        self.assertEqual(
            query_values(body)["update_flags"],
            ["update_with_analytics", "updated_with_analytics"],
        )

    def test_new_users_are_counted_only_to_the_last_day(self):
        found = parts(self.body()["query"])
        self.assertRegex(found["since_opening"], r"day <= @last_day")

    def test_only_a_later_session_is_coming_back(self):
        counted = re.search(
            r"MIN\((.*?)\) AS back\b", parts(self.body()["query"])["per_user"]
        )[1]
        self.assertRegex(counted, r"session > 0\b")
        self.assertIn("name = 'session_start'", counted)
        self.assertIn("day <= @back_to", counted)

    def test_steps_go_in_as_parameters_and_not_into_the_sql(self):
        body = self.body()
        for word in ("map", "run_saved", "route_search", "plan_saved", "matches"):
            self.assertNotIn(word, body["query"])
        rules = query_values(body)["rules"]
        self.assertEqual(
            rules[0],
            {
                "step": "0",
                "kind": "screen",
                "source": "map",
                "parameter": "",
                "value": "",
                "tally": "",
            },
        )
        self.assertEqual(rules[1]["tally"], "km")
        self.assertEqual(
            (rules[3]["step"], rules[3]["parameter"], rules[3]["value"]),
            ("3", "matches", "0"),
        )

    def test_only_the_allowed_fields_are_read_and_returned(self):
        found = parts(self.body()["query"])
        self.assertEqual(
            found["events"].split(" FROM ")[0].strip(),
            "SELECT user_pseudo_id AS id, event_name AS name, event_timestamp AS ts,"
            " IFNULL(event_bundle_sequence_id, 0) AS bundle, _TABLE_SUFFIX AS day,"
            " event_params AS params",
        )
        self.assertEqual(
            found["result"],
            "first_day, DATE_DIFF( PARSE_DATE('%Y%m%d', back),"
            " PARSE_DATE('%Y%m%d', first_day), DAY ) AS back_day, seconds, steps"
            " FROM per_user",
        )
        emulator = "IFNULL(device.mobile_os_hardware_model, '')"
        self.assertEqual(self.body()["query"].count(emulator), 1)
        rest = self.body()["query"].replace(emulator, "")
        for field in ("device", "geo", "user_id", "user_properties", "platform"):
            self.assertNotRegex(rest, rf"\b{field}\b")

    def test_selects_no_id_device_country_or_time(self):
        selected = self.body()["query"].rsplit("SELECT", 1)[1].split("FROM")[0]
        for column in ("first_day", "back_day", "seconds", "steps"):
            self.assertIn(column, selected)
        for word in ("id", "device", "geo", "ts", "opened"):
            self.assertNotRegex(selected, rf"\b{word}\b")


class FakeBigQuery:
    """Answers `tables.list`, `jobs.query` and `jobs.getQueryResults` from lists of pages."""

    def __init__(self, *pages):
        self.pages = list(pages)
        self.asked = []

    def tables(self):
        return self

    def jobs(self):
        return self

    def list(self, **kwargs):
        return self.answer(kwargs)

    def query(self, **kwargs):
        return self.answer(kwargs)

    def getQueryResults(self, **kwargs):
        return self.answer(kwargs)

    def answer(self, asked):
        self.asked.append(asked)
        page = self.pages.pop(0)

        class Call:
            def execute(self):
                if isinstance(page, Exception):
                    raise page
                return page

        return Call()


def refusal(status: int, message: str = "Denied") -> HttpError:
    content = json.dumps({"error": {"message": message}}).encode()
    response = httplib2.Response({"status": status, "content-type": "application/json"})
    return HttpError(response, content)


def listed(*names: str, **more) -> dict:
    return {"tables": [{"tableReference": {"tableId": name}} for name in names]} | more


class ClientTest(unittest.TestCase):
    def test_reads_every_page_of_tables(self):
        client = FakeBigQuery(
            listed("events_20270301", nextPageToken="next"),
            listed("events_20270302"),
        )
        self.assertEqual(
            export.table_days(client, "p", "d"),
            [date(2027, 3, 1), date(2027, 3, 2)],
        )
        self.assertEqual([each["pageToken"] for each in client.asked], [None, "next"])

    def test_a_missing_dataset_is_not_an_empty_one(self):
        missing = FakeBigQuery(refusal(404, "Not found: Dataset p:d"))
        self.assertIsNone(export.table_days(missing, "p", "d"))
        self.assertEqual(export.table_days(FakeBigQuery({}), "p", "d"), [])

    def test_a_missing_project_is_an_error(self):
        client = FakeBigQuery(refusal(404, "Project p is not found."))
        with self.assertRaises(HttpError):
            export.table_days(client, "p", "d")

    def test_no_permission_is_an_error(self):
        with self.assertRaises(HttpError):
            export.table_days(FakeBigQuery(refusal(403)), "p", "d")

    def test_a_query_waits_for_its_job_in_its_location(self):
        job = {"jobReference": {"jobId": "j"}}
        client = FakeBigQuery(
            job | {"jobComplete": False}, job | {"jobComplete": True, "rows": [1]}
        )
        self.assertEqual(export.query_rows(client, "p", {"location": "EU"}), [1])
        self.assertEqual(
            (client.asked[1]["jobId"], client.asked[1]["location"]), ("j", "EU")
        )


class FlowTest(unittest.TestCase):
    def flow(self, days, users=(), until=LAST, today=None, since=None):
        self.bodies = []

        def rows(body):
            self.bodies.append(body)
            values = query_values(body)
            back_to = values.get("back_to", values["last_day"])

            def read_back(each):
                if each.back_day is None:
                    return None
                day = each.first_day + timedelta(days=each.back_day)
                return str(each.back_day) if f"{day:%Y%m%d}" <= back_to else None

            return [
                response_row(
                    f"{each.first_day:%Y%m%d}",
                    read_back(each),
                    str(each.seconds),
                    *((str(step.kind), None) for step in each.steps),
                )
                for each in users
            ]

        read = export.ExportReader(lambda: None if days is None else list(days), rows)
        return export.flow(
            read,
            EXPORT,
            STEPS,
            Period(until - timedelta(days=6), until),
            today or until + timedelta(days=1),
            since,
            random.Random(1),
        )

    def days(self, first: date, last: date = LAST):
        return Period(first, last).days()

    def test_no_table_is_no_data_and_no_query(self):
        self.assertEqual(self.flow([]), NewUserFlow())
        self.assertEqual(self.bodies, [])

    def test_a_range_before_every_table_is_not_held(self):
        start = date(2027, 4, 1)
        found = self.flow(self.days(start, date(2027, 4, 3)))
        self.assertEqual(found, NewUserFlow(data_from=start, not_held_until=LAST))
        self.assertEqual(self.bodies, [])

    def test_missing_days_are_counted_in_each_window(self):
        holes = {LAST - timedelta(days=5), LAST - timedelta(days=30)}
        have = [day for day in self.days(date(2027, 1, 1)) if day not in holes]
        found = self.flow(have)
        self.assertEqual(found.first_session.missing, 1)
        self.assertEqual(found.last_steps.days, 34)
        self.assertEqual(found.last_steps.missing, 2)

    def test_somebody_whose_14_days_have_a_hole_is_left_out(self):
        hole = LAST - timedelta(days=10)
        have = [day for day in self.days(date(2027, 1, 1)) if day != hole]
        users = [
            user(SAVE, first=hole - timedelta(days=offset)) for offset in (5, 14, 15)
        ]
        found = self.flow(have, users)
        self.assertEqual(found.last_steps.new_users, 1)
        self.assertEqual(found.last_steps.left_out, 2)

    def test_when_every_14_days_have_a_hole_the_bars_wait(self):
        start = LAST - timedelta(days=20)
        hole = start + timedelta(days=7)
        have = [day for day in self.days(start) if day != hole]
        found = self.flow(have)
        self.assertIsNone(found.last_steps)
        self.assertEqual(found.shows_from, hole + timedelta(days=1 + 15))

    def test_no_date_is_promised_that_is_already_past(self):
        start = LAST - timedelta(days=5)
        stale = self.flow(self.days(start), today=LAST + timedelta(days=60))
        self.assertIsNone(stale.shows_from)
        reached = self.flow(self.days(start, start + timedelta(days=40)), until=start)
        self.assertIsNone(reached.shows_from)

    def test_the_day_after_the_window_is_read_only_to_finish_sessions(self):
        self.flow(self.days(date(2027, 3, 1), LAST + timedelta(days=3)))
        [first] = map(query_values, self.bodies)
        self.flow(self.days(date(2027, 3, 1)))
        [second] = map(query_values, self.bodies)
        self.assertEqual(
            (first["last_table"], first["last_day"], first["back_to"]),
            ("20270331", "20270328", "20270331"),
        )
        self.assertEqual(
            (second["last_table"], second["last_day"], second["back_to"]),
            ("20270328", "20270328", "20270328"),
        )

    def test_a_missing_dataset_is_named_for_a_week(self):
        since = LAST - timedelta(days=6)
        found = self.flow(None, since=since)
        self.assertEqual(found, NewUserFlow(missing_dataset="myapp-12345.analytics_1"))
        self.assertEqual(self.flow(None), found)

    def test_a_dataset_still_missing_after_a_week_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "myapp-12345.analytics_1"):
            self.flow(None, since=LAST - timedelta(days=7))

    def test_covers_up_to_the_newest_table_in_the_range(self):
        found = self.flow(self.days(date(2027, 1, 1), date(2027, 4, 9)), until=LAST)
        self.assertEqual(found.first_session.period.end, LAST)
        earlier = self.flow(self.days(date(2027, 1, 1), date(2027, 3, 26)))
        self.assertEqual(earlier.first_session.period.end, date(2027, 3, 26))

    def test_both_windows_in_full(self):
        found = self.flow(self.days(date(2027, 1, 1)))
        self.assertEqual(
            found.first_session.period,
            Period(LAST - timedelta(days=27), LAST),
        )
        self.assertEqual(
            found.last_steps.period,
            Period(LAST - timedelta(days=49), LAST - timedelta(days=15)),
        )
        [body] = self.bodies
        self.assertEqual(
            query_values(body)["first_table"],
            f"{LAST - timedelta(days=49):%Y%m%d}",
        )

    def test_a_window_the_export_does_not_fill_starts_with_it(self):
        start = LAST - timedelta(days=20)
        found = self.flow(self.days(start))
        self.assertEqual(found.first_session.period, Period(start, LAST))
        self.assertEqual(
            found.last_steps.period, Period(start, LAST - timedelta(days=15))
        )
        self.assertEqual(found.data_from, start)

    def test_journeys_are_of_those_new_in_the_reports_own_days(self):
        def aged(offset):
            return NewUser(LAST - timedelta(days=offset), None, 60 * (offset + 1))

        found = self.flow(
            self.days(date(2027, 1, 1)), [aged(offset) for offset in (0, 6, 7, 20)]
        )
        self.assertEqual(
            sorted(each.minutes for each in found.journeys.journeys), [1, 7]
        )
        self.assertEqual(found.journeys.period, Period(LAST - timedelta(days=6), LAST))
        self.assertEqual(found.journeys.new_users, 2)
        self.assertEqual(
            {each.ending for each in found.journeys.journeys}, {Ending.NOT_YET}
        )

    def test_journeys_count_missing_days_and_start_with_the_export(self):
        start = LAST - timedelta(days=3)
        have = [day for day in self.days(start) if day != start + timedelta(days=1)]
        found = self.flow(have)
        self.assertEqual(found.journeys.period, Period(start, LAST))
        self.assertEqual(found.journeys.missing, 1)

    def test_a_report_week_after_the_newest_table_has_no_journeys(self):
        found = self.flow(self.days(date(2027, 1, 1), LAST - timedelta(days=7)))
        self.assertIsNone(found.journeys)
        self.assertIsNotNone(found.first_session)

    def test_those_who_never_came_back_are_compared_with_those_who_did(self):
        first = LAST - timedelta(days=20)
        found = self.flow(
            self.days(date(2027, 1, 1)),
            [
                user(SAVE, first=first, back=2),
                user(LOOK, first=first),
                user(first=LAST),
            ],
        )
        self.assertEqual(
            found.last_steps.compared,
            (Compared("Looked at the map", 0, 1), Compared("Saved a run", 1, 0)),
        )

    def older(self, users=(), tables_to=LAST, holes=()):
        """The report of the week that ended 20 days before `LAST`."""
        have = [
            day for day in self.days(date(2027, 1, 1), tables_to) if day not in holes
        ]
        return self.flow(have, users, until=LAST - timedelta(days=20))

    def test_returns_are_read_up_to_14_days_past_the_reports_days(self):
        self.older(tables_to=LAST + timedelta(days=5))
        [values] = map(query_values, self.bodies)
        end = LAST - timedelta(days=6)
        self.assertEqual(
            (values["back_to"], values["last_table"], values["last_day"]),
            (f"{end:%Y%m%d}", f"{end:%Y%m%d}", f"{LAST - timedelta(days=20):%Y%m%d}"),
        )

    def test_a_return_after_the_reports_days_ends_a_journey(self):
        new = NewUser(LAST - timedelta(days=20), 9, 60)
        [found] = self.older([new]).journeys.journeys
        self.assertEqual((found.ending, found.back_day), (Ending.CAME_BACK, 9))

    def test_an_older_report_shows_who_left(self):
        new = NewUser(LAST - timedelta(days=20), None, 60)
        [found] = self.older([new]).journeys.journeys
        self.assertEqual(found.ending, Ending.LEFT)

    def test_days_over_with_one_missing_are_not_still_running(self):
        new = NewUser(LAST - timedelta(days=20), None, 60)
        hole = LAST - timedelta(days=6)
        [found] = self.older([new], holes=(hole,)).journeys.journeys
        self.assertEqual(found.ending, Ending.UNKNOWN)

    def test_reading_returns_further_changes_no_other_chart(self):
        users = [
            user(SAVE, first=LAST - timedelta(days=offset), back=back)
            for offset, back in ((20, 14), (35, 1), (35, None), (50, 3))
        ]
        short = self.older(users, tables_to=LAST - timedelta(days=20))
        long = self.older(users)
        self.assertEqual(replace(long, journeys=None), replace(short, journeys=None))

    def test_somebody_with_a_missing_day_is_not_compared(self):
        hole = LAST - timedelta(days=10)
        have = [day for day in self.days(date(2027, 1, 1)) if day != hole]
        users = [
            user(LOOK, first=hole - timedelta(days=5)),
            user(SAVE, first=hole - timedelta(days=15)),
        ]
        found = self.flow(have, users)
        self.assertEqual(found.last_steps.compared, (Compared("Saved a run", 0, 1),))

    def test_a_single_day_of_journeys_is_shown_as_the_reports_week(self):
        week = Period(LAST - timedelta(days=6), LAST)
        found = self.flow(self.days(date(2027, 1, 1), week.start))
        self.assertEqual((found.journeys.period, found.journeys.missing), (week, 6))

    def test_edges_of_both_windows(self):
        def first(offset):
            return user(SAVE, first=LAST - timedelta(days=offset))

        found = self.flow(
            self.days(date(2027, 1, 1)),
            [first(offset) for offset in (0, 14, 15, 27, 28, 49, 50)],
        )
        self.assertEqual(found.first_session.users, 4)
        self.assertEqual(found.last_steps.new_users, 4)

    def test_nobody_over_14_days_says_from_when_something_shows(self):
        start = LAST - timedelta(days=14)
        found = self.flow(self.days(start))
        self.assertIsNone(found.last_steps)
        self.assertEqual(found.shows_from, start + timedelta(days=15))
        later = self.flow(self.days(start, found.shows_from), until=found.shows_from)
        self.assertEqual(later.last_steps.period, Period(start, start))


if __name__ == "__main__":
    unittest.main()
