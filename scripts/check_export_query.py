"""Proves the BigQuery export query on Google's public Firebase sample, a mobile game.

  check_export_query.py APP   APP names `config/apps/APP.toml`; its service account runs the
                              jobs, billed to its Firebase project

Runs the report's own query builder twice and exits non-zero on a difference: over a few made
up events written into the query, one user per edge case, against rows worked out by hand; then
over three weeks of the sample for one user in some, against the same rows worked out in Python
from those users' raw events. Both are also run reading `BACK_DAYS` days further for returns,
as the journeys need, which must change nothing but returns after the window.
"""

import sys
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta

from weekly_report.config import (
    APPS_DIR,
    ConditionConfig,
    PathStepConfig,
    load_apps,
)
from weekly_report.model import BACK_DAYS, NewUser, Step
from weekly_report.sources import analytics_export as export

PROJECT, DATASET, LOCATION = (
    "firebase-public-project",
    "analytics_153293282",
    "US",
)
FIRST, LAST = date(2018, 7, 1), date(2018, 7, 21)
RETURNS_TO = LAST + timedelta(days=BACK_DAYS)
ONE_IN = 2
FEWEST_USERS = 150
STEPS = (
    PathStepConfig("Play", "Started a level", events=("level_start_quickplay",)),
    PathStepConfig("Finish", "Finished a level", events=("level_end_quickplay",)),
    PathStepConfig("Score", "Posted a score", events=("post_score",), count="score"),
    PathStepConfig("Choose", "Chose something", events=("select_content",)),
    PathStepConfig(
        "Choose",
        "Chose a board",
        events=("select_content",),
        when=ConditionConfig("content_type", "board"),
    ),
    PathStepConfig(
        "Ad",
        "Saw an ad",
        screens=("game_over/Interstitial", "extra_steps/Rewarded"),
    ),
)

EDGE_FIRST, EDGE_LAST = date(2027, 3, 1), date(2027, 3, 10)
EDGE_THROUGH = EDGE_LAST + timedelta(days=1)
EDGE_STEPS = (
    PathStepConfig("Save", "Saved", events=("saved",), count="things"),
    PathStepConfig("Find", "Looked", events=("find",)),
    PathStepConfig(
        "Find",
        "Found nothing",
        events=("find",),
        when=ConditionConfig("found", "0"),
    ),
    PathStepConfig("Alpha", "Alpha", events=("alpha",)),
    PathStepConfig("Beta", "Beta", events=("beta",)),
)
SAVE, FIND, NOTHING, ALPHA, BETA = range(len(EDGE_STEPS))


def event(
    name: str, day: int, minute: int = 0, bundle: int = 1, **params: object
) -> tuple:
    """`day` counts from `EDGE_FIRST` as day 1; `minute` from that day's midnight."""
    return name, day, minute, bundle, params


EMULATOR = "an emulator is nobody"


def edge_cases() -> dict[str, tuple[list[tuple], NewUser | None]]:
    """Each case's events and the row they should give, no two rows alike."""

    def row(day: int, back: int | None, seconds: int, *steps: Step) -> NewUser:
        return NewUser(EDGE_FIRST + timedelta(days=day - 1), back, seconds, steps)

    def opened(day: int, *rest: tuple, minute: int = 0, **params) -> list[tuple]:
        return [event("first_open", day, minute, **params), *rest]

    return {
        "an update is not a new user": (
            opened(1, event("saved", 1, 1), update_with_analytics=1),
            None,
        ),
        "nor under the documented spelling": (
            opened(1, event("saved", 1, 2), updated_with_analytics=1),
            None,
        ),
        EMULATOR: (opened(1, event("saved", 1, 6)), None),
        "29 minutes are one session": (
            opened(1, event("session_start", 1), event("saved", 1, 29)),
            row(1, None, 29 * 60, Step(SAVE)),
        ),
        "31 minutes are two sessions": (
            opened(
                1,
                event("user_engagement", 1, 1),
                event("session_start", 1, 32),
                event("saved", 1, 32),
            ),
            row(1, 0, 60),
        ),
        "a session runs over midnight into the day after the window": (
            opened(10, event("saved", 11, 5), minute=23 * 60 + 50),
            row(10, None, 15 * 60, Step(SAVE)),
        ),
        "somebody new after the window is not counted": (
            opened(11, event("saved", 11, 3)),
            None,
        ),
        "nor is a return after it": (
            opened(
                10, event("user_engagement", 10, 2), event("session_start", 11, 600)
            ),
            row(10, None, 120),
        ),
        "a day before the first table is not read": (
            opened(0, event("saved", 0, 4)),
            None,
        ),
        "background events neither lengthen a session nor come back": (
            opened(
                2,
                event("user_engagement", 2, 3),
                event("app_update", 2, 20),
                event("app_remove", 4),
                event("os_update", 5),
                event("user_engagement", 6),
            ),
            row(2, None, 180),
        ),
        "a later session comes back": (
            opened(2, event("user_engagement", 2, 4), event("session_start", 5)),
            row(2, 3, 240),
        ),
        "a tie in time goes by bundle, then name": (
            opened(
                3,
                event("alpha", 3, 6, bundle=3),
                event("beta", 3, 6, bundle=2),
                event("beta", 3, 7, bundle=5),
                event("alpha", 3, 7, bundle=5),
            ),
            row(3, None, 7 * 60, Step(BETA), Step(ALPHA), Step(ALPHA), Step(BETA)),
        ),
        "a condition and a count hold for any type of number": (
            opened(
                4,
                event("find", 4, 1, found=0.0),
                event("find", 4, 2, found=0),
                event("find", 4, 3, found="0"),
                event("find", 4, 4, found=2.0),
                event("saved", 4, 8, things=3.0),
            ),
            row(
                4,
                None,
                8 * 60,
                Step(NOTHING),
                Step(NOTHING),
                Step(NOTHING),
                Step(FIND),
                Step(SAVE, 3),
            ),
        ),
    }


def literal(value: object, kind: type) -> str:
    sql = {str: "STRING", int: "INT64", float: "FLOAT64"}[kind]
    return repr(value) if isinstance(value, kind) else f"CAST(NULL AS {sql})"


def literal_events(cases: dict) -> str:
    """The cases' events as a subquery shaped like a day table, with `table_day` for the table
    suffix, a name BigQuery does not reserve."""
    selects = []
    for user, (case, (events, _)) in enumerate(cases.items()):
        model = "sdk_gphone64_x86_64" if case == EMULATOR else "Phone 1"
        for name, day, minute, bundle, params in events:
            table = EDGE_FIRST + timedelta(days=day - 1)
            at = ((day - 1) * 24 * 60 + minute) * 60 * 1_000_000
            values = ", ".join(
                f"STRUCT({key!r} AS key, STRUCT("
                f"{literal(value, str)} AS string_value, "
                f"{literal(value, int)} AS int_value, "
                f"{literal(value, float)} AS double_value) AS value)"
                for key, value in params.items()
            )
            kind = (
                "ARRAY<STRUCT<key STRING, value STRUCT<string_value STRING, "
                "int_value INT64, double_value FLOAT64>>>"
            )
            selects.append(
                f"SELECT 'user{user}' AS user_pseudo_id, {name!r} AS event_name, "
                f"STRUCT({model!r} AS mobile_os_hardware_model) AS device, "
                f"{at} AS event_timestamp, {bundle} AS event_bundle_sequence_id, "
                f"'{table:%Y%m%d}' AS table_day, {kind}[{values}] AS event_params"
            )
    return "\nUNION ALL\n".join(selects)


def edge_body(cases: dict, returns_to: date | None = None) -> dict:
    """The report's own query, reading the cases' events in place of the day tables."""
    body = export.query_body(
        "made-up",
        "events",
        LOCATION,
        EDGE_STEPS,
        EDGE_FIRST,
        EDGE_LAST,
        through=EDGE_THROUGH,
        returns_to=returns_to,
    )
    query = body["query"]
    for old, new in (
        ("`made-up.events.events_*`", "made_up"),
        ("_TABLE_SUFFIX", "table_day"),
        ("WITH events AS", f"WITH made_up AS ({literal_events(cases)}),\nevents AS"),
    ):
        if old not in query:
            raise SystemExit(f"the query no longer holds {old!r}")
        query = query.replace(old, new)
    return body | {"query": query}


def known_by(users: list[NewUser], last: date) -> list[NewUser]:
    """`users` as the days up to `last` tell them: a later return is not one yet."""
    return [
        replace(user, back_day=None)
        if user.back_day is not None
        and user.first_day + timedelta(days=user.back_day) > last
        else user
        for user in users
    ]


def check_edges(rows) -> None:
    cases = edge_cases()
    found = Counter(export.new_users(rows(edge_body(cases))))
    expected = Counter(row for _, row in cases.values() if row)
    missing = [name for name, (_, row) in cases.items() if row and row not in found]
    extra = found - expected
    if missing or extra:
        for name in missing:
            print(f"EDGE CASE FAILED: {name}")
        for user in extra:
            print(f"  not expected: {user}")
        raise SystemExit(1)
    print(f"edge cases: {len(cases)} held")
    further = export.new_users(rows(edge_body(cases, returns_to=EDGE_THROUGH)))
    later = Counter(further) - found
    if Counter(known_by(further, EDGE_LAST)) != found or later.total() != 1:
        raise SystemExit("EDGE CASE FAILED: reading returns further")
    print("edge cases reading a day further for returns: 1 return more, rest the same")


RAW = f"""
SELECT user_pseudo_id, event_name, event_timestamp, IFNULL(event_bundle_sequence_id, 0),
  _TABLE_SUFFIX,
  ARRAY(
    SELECT AS STRUCT key, value.string_value AS text, value.int_value AS number,
      value.double_value AS fraction
    FROM UNNEST(event_params)
    WHERE key IN UNNEST(['update_with_analytics', 'firebase_screen', 'content_type', 'score'])
  )
FROM `{PROJECT}.{DATASET}.events_*`
WHERE _TABLE_SUFFIX BETWEEN '{FIRST:%Y%m%d}' AND '{RETURNS_TO:%Y%m%d}'
  AND user_pseudo_id IS NOT NULL
  AND MOD(FARM_FINGERPRINT(user_pseudo_id), {ONE_IN}) = 0
  AND user_pseudo_id IN (
    SELECT user_pseudo_id FROM `{PROJECT}.{DATASET}.events_*`
    WHERE _TABLE_SUFFIX BETWEEN '{FIRST:%Y%m%d}' AND '{LAST:%Y%m%d}'
      AND event_name = 'first_open'
  )
"""


def events_by_user(rows: list[dict]) -> dict[str, list[tuple]]:
    users: dict[str, list[tuple]] = {}
    for row in rows:
        user, name, at, bundle, day, params = (cell["v"] for cell in row["f"])
        values = {}
        for each in params:
            key, text, number, fraction = (cell["v"] for cell in each["v"]["f"])
            if number is None and fraction is not None:
                number = str(int(float(fraction)))
            values[key] = (text, number)
        users.setdefault(user, []).append((int(at), int(bundle), name, day, values))
    return users


def steps_of(name: str, values: dict) -> list[tuple[bool, int]]:
    """Every step an event can be, the conditional ones sorting first."""
    found = []
    for index, step in enumerate(STEPS):
        seen = name in step.events or (
            name == "screen_view"
            and values.get("firebase_screen", (None, None))[0] in step.screens
        )
        if step.when:
            text, number = values.get(step.when.parameter, (None, None))
            seen = seen and step.when.value in (text, number)
        if seen:
            found.append((step.when is None, index))
    return sorted(found)


def worked_out(events: list[tuple]) -> NewUser | None:
    """One user's row, told from their events the way the query is meant to tell it."""
    events = sorted(
        (each for each in events if each[2] not in export.BACKGROUND_EVENTS),
        key=lambda each: each[:3],
    )
    opens = [each for each in events if each[2] == "first_open"]
    if not opens:
        return None
    opened = opens[0]
    if opened[4].get("update_with_analytics", (None, None))[1] == "1":
        return None
    gap = export.SESSION_GAP_MINUTES * 60 * 1_000_000
    first, later = [], []
    for event in events:
        if event[0] < opened[0] - gap:
            continue
        if later or (first and event[0] - first[-1][0] > gap):
            later.append(event)
        else:
            first.append(event)
    first_day = date.fromisoformat(opened[3])
    back = [date.fromisoformat(each[3]) for each in later if each[2] == "session_start"]
    taken = []
    for at, bundle, name, _, values in first:
        if found := steps_of(name, values):
            index = found[0][1]
            counted = STEPS[index].count
            number = values.get(counted, (None, None))[1] if counted else None
            tally = None if number is None else int(number)
            taken.append(((at, bundle, name, index, tally or 0), Step(index, tally)))
    return NewUser(
        first_day,
        (min(back) - first_day).days if back else None,
        (first[-1][0] - first[0][0]) // 1_000_000,
        tuple(step for _, step in sorted(taken, key=lambda each: each[0])),
    )


def carried(users: list[NewUser]) -> tuple[list[int], int]:
    """The counts the steps carry, and the first sessions' seconds in all."""
    counts = [
        step.count for user in users for step in user.steps if step.count is not None
    ]
    return counts, sum(user.seconds for user in users)


def agree(what: str, one: list[NewUser], other: list[NewUser]) -> None:
    only_one = Counter(one) - Counter(other)
    only_other = Counter(other) - Counter(one)
    if only_one or only_other:
        print(
            f"DIFFERENT, {what}: {only_one.total()} rows only in the first, "
            f"{only_other.total()} only in the second"
        )
        for user in (*list(only_one)[:2], *list(only_other)[:2]):
            print(f"  {user}")
        raise SystemExit(1)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    [app] = [app for app in load_apps(APPS_DIR) if app.name == sys.argv[1]]
    client = export.build(
        "bigquery",
        "v2",
        credentials=export.service_account_credentials(app, export.SCOPE),
    )
    job_project = app.firebase_project

    def rows(body: dict) -> list[dict]:
        return export.query_rows(client, job_project, body)

    check_edges(rows)

    def sample(returns_to: date) -> list[NewUser]:
        body = export.query_body(
            PROJECT,
            DATASET,
            LOCATION,
            STEPS,
            FIRST,
            LAST,
            one_in=ONE_IN,
            through=LAST + timedelta(days=1),
            returns_to=returns_to,
        )
        return export.new_users(rows(body))

    queried = sample(LAST)
    further = sample(RETURNS_TO)
    raw = rows(
        {
            "query": RAW,
            "useLegacySql": False,
            "location": LOCATION,
            "maximumBytesBilled": str(export.MAX_BYTES_BILLED),
        }
    )
    events = events_by_user(raw)
    expected_further = [
        found
        for each in events.values()
        if (found := worked_out(each)) and found.first_day <= LAST
    ]
    through = f"{LAST + timedelta(days=1):%Y%m%d}"
    expected = known_by(
        [
            found
            for each in events.values()
            if (found := worked_out([event for event in each if event[3] <= through]))
            and found.first_day <= LAST
        ],
        LAST,
    )

    kinds = Counter(step.kind for user in queried for step in user.steps)
    print(f"raw events {len(raw)} of {len(events)} users")
    print(f"new users: query {len(queried)}, Python {len(expected)}")
    print(f"came back: query {sum(user.came_back for user in queried)}")
    print(
        f"first session steps: {sum(kinds.values())}, by step {sorted(kinds.items())}"
    )
    counts, seconds = carried(queried)
    other_counts, other_seconds = carried(expected)
    print(f"counts carried: query {len(counts)} adding up to {sum(counts)}, ", end="")
    print(f"Python {len(other_counts)} adding up to {sum(other_counts)}")
    print(f"first session seconds: query {seconds}, Python {other_seconds}")
    later = (Counter(further) - Counter(queried)).total()
    print(
        f"reading returns to {RETURNS_TO}: new users {len(further)}, "
        f"came back {sum(user.came_back for user in further)}, rows changed {later}"
    )
    agree("query and Python", queried, expected)
    agree("reading further, query and Python", further, expected_further)
    agree("the other charts' rows", known_by(further, LAST), queried)
    if not later:
        raise SystemExit("no later return, so reading further proves nothing")
    if len(queried) < FEWEST_USERS or len(kinds) < len(STEPS) or not counts:
        raise SystemExit("too little compared to prove anything")
    print("SAME")


if __name__ == "__main__":
    main()
