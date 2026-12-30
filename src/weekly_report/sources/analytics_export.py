"""New users' first sessions, from Google Analytics' daily BigQuery export.

The query returns one row per new user and nothing that says who: the first table day, the day
of the first later session, the first session's length and its configured steps. Days are the
export's table days, which are the property's own, as in the rest of the Analytics section.
"""

import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import groupby

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from weekly_report.config import AppConfig, ExportConfig, PathStepConfig
from weekly_report.model import (
    BACK_DAYS,
    DRAWN_STEPS,
    Chip,
    Compared,
    Ending,
    FirstSession,
    Journey,
    Journeys,
    LastSteps,
    Link,
    NewUser,
    NewUserFlow,
    Step,
)
from weekly_report.periods import Period
from weekly_report.sources.shared import EMULATOR_MODEL, service_account_credentials

SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
FIRST_SESSION_DAYS = 28
LAST_STEPS_FROM = 49
LAST_STEPS_TO = BACK_DAYS + 1
DATASET_GRACE_DAYS = 7
SESSION_GAP_MINUTES = 30
MAX_BYTES_BILLED = 10_000_000_000
QUERY_WAIT_MS = 30_000
ONLY_OPENED = "Only opened the app"
STAYED_ROWS = 8
JOURNEYS = 6
MOST_CHIPS = 8
UPDATE_FLAGS = ("update_with_analytics", "updated_with_analytics")
BACKGROUND_EVENTS = (
    "app_clear_data",
    "app_exception",
    "app_remove",
    "app_store_refund",
    "app_store_subscription_cancel",
    "app_store_subscription_convert",
    "app_store_subscription_renew",
    "app_update",
    "dynamic_link_app_update",
    "error",
    "firebase_campaign",
    "notification_dismiss",
    "notification_foreground",
    "notification_receive",
    "os_update",
)
RULE_FIELDS = ("step", "kind", "source", "parameter", "value", "tally")

QUERY = r"""
WITH events AS (
  SELECT
    user_pseudo_id AS id,
    event_name AS name,
    event_timestamp AS ts,
    IFNULL(event_bundle_sequence_id, 0) AS bundle,
    _TABLE_SUFFIX AS day,
    event_params AS params
  FROM `{table}`
  WHERE _TABLE_SUFFIX BETWEEN @first_table AND @last_table
    AND REGEXP_CONTAINS(_TABLE_SUFFIX, r'^[0-9]+$')
    AND user_pseudo_id IS NOT NULL
    AND NOT STARTS_WITH(IFNULL(device.mobile_os_hardware_model, ''), @emulator)
    AND MOD(FARM_FINGERPRINT(user_pseudo_id), @one_in) = 0
    AND event_name NOT IN UNNEST(@background)
),
openings AS (
  SELECT
    id,
    ARRAY_AGG(
      STRUCT(
        ts,
        day,
        EXISTS(
          SELECT 1 FROM UNNEST(params) AS p
          WHERE p.key IN UNNEST(@update_flags) AND p.value.int_value = 1
        ) AS updated
      )
      ORDER BY ts, bundle
      LIMIT 1
    )[OFFSET(0)] AS found
  FROM events
  WHERE name = 'first_open'
  GROUP BY id
),
since_opening AS (
  SELECT
    e.*,
    o.found.day AS first_day,
    e.ts - LAG(e.ts) OVER (PARTITION BY e.id ORDER BY e.ts) > @gap AS breaks
  FROM events AS e
  JOIN openings AS o USING (id)
  WHERE NOT o.found.updated
    AND o.found.day <= @last_day
    AND e.ts >= o.found.ts - @gap
),
sessions AS (
  SELECT
    *,
    COUNTIF(breaks) OVER (
      PARTITION BY id ORDER BY ts RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS session
  FROM since_opening
),
hits AS (
  SELECT
    id, first_day, name, ts, bundle, day, session,
    IF(session = 0, (
      SELECT AS STRUCT
        r.step,
        (
          SELECT COALESCE(
            p.value.int_value,
            SAFE_CAST(p.value.string_value AS INT64),
            CAST(p.value.double_value AS INT64)
          )
          FROM UNNEST(params) AS p
          WHERE p.key = r.tally
          LIMIT 1
        ) AS tally
      FROM UNNEST(@rules) AS r
      WHERE IF(
          r.kind = 'event',
          r.source = sessions.name,
          sessions.name = 'screen_view' AND EXISTS(
            SELECT 1 FROM UNNEST(params) AS p
            WHERE p.key = 'firebase_screen' AND p.value.string_value = r.source
          )
        )
        AND (r.parameter = '' OR EXISTS(
          SELECT 1 FROM UNNEST(params) AS p
          WHERE p.key = r.parameter AND COALESCE(
            p.value.string_value,
            CAST(p.value.int_value AS STRING),
            CAST(p.value.double_value AS STRING)
          ) = r.value
        ))
      ORDER BY r.parameter = '', r.step
      LIMIT 1
    ), NULL) AS hit
  FROM sessions
),
per_user AS (
  SELECT
    ANY_VALUE(first_day) AS first_day,
    MIN(IF(
      session > 0 AND name = 'session_start' AND day <= @back_to, day, NULL
    )) AS back,
    DIV(
      MAX(IF(session = 0, ts, NULL)) - MIN(IF(session = 0, ts, NULL)), 1000000
    ) AS seconds,
    ARRAY_AGG(
      IF(hit.step IS NULL, NULL, hit) IGNORE NULLS
      ORDER BY ts, bundle, name, hit.step, hit.tally
    ) AS steps
  FROM hits
  GROUP BY id
)
SELECT
  first_day,
  DATE_DIFF(
    PARSE_DATE('%Y%m%d', back), PARSE_DATE('%Y%m%d', first_day), DAY
  ) AS back_day,
  seconds,
  steps
FROM per_user
"""


@dataclass(frozen=True)
class ExportReader:
    """`days` lists the days that have a table, oldest first, or is None when the dataset is
    not there; `rows` runs one `jobs.query` body."""

    days: Callable[[], list[date] | None]
    rows: Callable[[dict], list[dict]]


def step_rules(steps: Sequence[PathStepConfig]) -> list[tuple[str, ...]]:
    """One rule per event or screen of each step, in `RULE_FIELDS` order."""
    return [
        (
            str(index),
            kind,
            source,
            step.when.parameter if step.when else "",
            step.when.value if step.when else "",
            step.count or "",
        )
        for index, step in enumerate(steps)
        for kind, sources in (("event", step.events), ("screen", step.screens))
        for source in sources
    ]


def scalar(name: str, kind: str, value: object) -> dict:
    return {
        "name": name,
        "parameterType": {"type": kind},
        "parameterValue": {"value": str(value)},
    }


def strings(name: str, values: Iterable[str]) -> dict:
    return {
        "name": name,
        "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
        "parameterValue": {"arrayValues": [{"value": value} for value in values]},
    }


def rules_parameter(steps: Sequence[PathStepConfig]) -> dict:
    kinds = ["INT64" if name == "step" else "STRING" for name in RULE_FIELDS]
    return {
        "name": "rules",
        "parameterType": {
            "type": "ARRAY",
            "arrayType": {
                "type": "STRUCT",
                "structTypes": [
                    {"name": name, "type": {"type": kind}}
                    for name, kind in zip(RULE_FIELDS, kinds, strict=True)
                ],
            },
        },
        "parameterValue": {
            "arrayValues": [
                {
                    "structValues": {
                        name: {"value": value}
                        for name, value in zip(RULE_FIELDS, rule, strict=True)
                    }
                }
                for rule in step_rules(steps)
            ]
        },
    }


def query_body(
    project: str,
    dataset: str,
    location: str,
    steps: Sequence[PathStepConfig],
    first: date,
    last: date,
    one_in: int = 1,
    through: date | None = None,
    returns_to: date | None = None,
) -> dict:
    """The `jobs.query` body over the day tables `first` to `last`, for users new in those days.
    A later `through` reads on to it, only to finish their sessions, and a later `returns_to`
    also to see them come back up to that day. `project` and `dataset` go into the SQL, as a
    table name cannot be a parameter; the config has checked both. `one_in` keeps a fixed one in
    so many users, for checking the query on a large export."""
    return {
        "query": QUERY.replace("{table}", f"{project}.{dataset}.events_*"),
        "useLegacySql": False,
        "location": location,
        "maximumBytesBilled": str(MAX_BYTES_BILLED),
        "timeoutMs": QUERY_WAIT_MS,
        "parameterMode": "NAMED",
        "queryParameters": [
            scalar("first_table", "STRING", f"{first:%Y%m%d}"),
            scalar(
                "last_table",
                "STRING",
                f"{max(through or last, returns_to or last):%Y%m%d}",
            ),
            scalar("last_day", "STRING", f"{last:%Y%m%d}"),
            scalar("back_to", "STRING", f"{returns_to or last:%Y%m%d}"),
            scalar("gap", "INT64", SESSION_GAP_MINUTES * 60 * 1_000_000),
            scalar("one_in", "INT64", one_in),
            scalar("emulator", "STRING", EMULATOR_MODEL),
            strings("background", BACKGROUND_EVENTS),
            strings("update_flags", UPDATE_FLAGS),
            rules_parameter(steps),
        ],
    }


def all_rows(
    response: dict, more: Callable[[str, str | None], dict] | None
) -> list[dict]:
    """Every row of a `jobs.query` answer. `more` asks `getQueryResults` for a job's page, and
    is called while the job is not done or a page is left."""
    rows = []
    while True:
        token = None
        if response["jobComplete"]:
            rows += response.get("rows", [])
            token = response.get("pageToken")
            if token is None:
                return rows
        response = more(response["jobReference"]["jobId"], token)


def new_users(rows: list[dict]) -> list[NewUser]:
    """One NewUser per response row. A row that does not read is not quoted in the error,
    as errors reach the log and the page."""
    try:
        return [new_user(row) for row in rows]
    except KeyError, TypeError, ValueError:
        raise ValueError("unexpected row from the export") from None


def new_user(row: dict) -> NewUser:
    def number(value: str | None) -> int | None:
        return None if value is None else int(value)

    first, back, seconds, steps = (cell["v"] for cell in row["f"])
    taken = []
    for step in steps or ():
        kind, tally = (cell["v"] for cell in step["v"]["f"])
        taken.append(Step(int(kind), number(tally)))
    return NewUser(date.fromisoformat(first), number(back), int(seconds), tuple(taken))


def day_tables(names: Iterable[str]) -> list[date]:
    """The days with a finished table, oldest first; intraday and other tables do not count."""
    found = (re.fullmatch(r"events_(\d{8})", name) for name in names)
    return sorted(date.fromisoformat(match[1]) for match in found if match)


def collapsed[T](steps: Iterable[Step], key: Callable[[Step], T]) -> list[T]:
    """`key` of each step, the same one twice in a row counting once."""
    return [value for value, _ in groupby(map(key, steps))]


def first_session(
    users: Sequence[NewUser], steps: Sequence[PathStepConfig], period: Period
) -> FirstSession:
    """Who went from where to where in the first `DRAWN_STEPS` steps. A source of None is the
    start and a target of None is leaving; nobody is followed past the last drawn step."""
    counts: dict[tuple[int, str | None, str | None], int] = {}
    for user in users:
        names = collapsed(user.steps, lambda step: steps[step.kind].name)
        way = [None, *names[:DRAWN_STEPS]]
        if len(names) < DRAWN_STEPS:
            way.append(None)
        for column in range(len(way) - 1):
            link = column, way[column], way[column + 1]
            counts[link] = counts.get(link, 0) + 1
    return FirstSession(
        period,
        len(users),
        tuple(Link(*link, count) for link, count in counts.items()),
    )


def last_steps(
    users: Sequence[NewUser], steps: Sequence[PathStepConfig], period: Period
) -> LastSteps:
    """The last first session step of those in `users` who never came back, the most first."""
    gone = [user for user in users if not user.came_back]
    counts: dict[str, int] = {}
    for user in gone:
        done = steps[user.steps[-1].kind].done if user.steps else ONLY_OPENED
        counts[done] = counts.get(done, 0) + 1
    bars = sorted(counts.items(), key=lambda bar: (-bar[1], bar[0]))
    return LastSteps(period, len(users), len(gone), tuple(bars))


def compared(
    users: Sequence[NewUser], steps: Sequence[PathStepConfig]
) -> tuple[tuple[Compared, ...], tuple[str, ...]]:
    """Who did each step, among those who came back and those who did not, the biggest
    difference in shares first, and the steps left out past `STAYED_ROWS`.

    The first configured `done` of a name counts every step of that name; each other one
    counts only its own."""
    plain: dict[str, str] = {}
    for step in steps:
        plain.setdefault(step.name, step.done)

    def did(user: NewUser) -> set[str]:
        configs = [steps[step.kind] for step in user.steps]
        return {
            done for config in configs for done in (config.done, plain[config.name])
        }

    back = [did(user) for user in users if user.came_back]
    gone = [did(user) for user in users if not user.came_back]
    rows = [
        Compared(
            done, sum(done in each for each in back), sum(done in each for each in gone)
        )
        for done in dict.fromkeys(step.done for step in steps)
    ]

    def difference(row: Compared) -> int:
        """The gap between the two shares, in whole numbers so that equal gaps tie."""
        return abs(row.back * max(len(gone), 1) - row.gone * max(len(back), 1))

    ordered = sorted(
        (row for row in rows if row.back or row.gone), key=difference, reverse=True
    )
    return (
        tuple(ordered[:STAYED_ROWS]),
        tuple(row.label for row in ordered[STAYED_ROWS:]),
    )


def chips(user: NewUser, steps: Sequence[PathStepConfig]) -> list[Chip]:
    """The session's steps as journeys word them, a repeat counting once and adding its
    counts up."""

    def worded(step: Step) -> tuple[str, str | None, str | None]:
        config = steps[step.kind]
        return config.journey or config.name, config.journey_count, config.journey_one

    found = []
    for (label, counting, one), group in groupby(user.steps, worded):
        run = list(group)
        counts = [step.count for step in run if step.count is not None]
        if counting and counts:
            total = sum(counts)
            wording = one if one and total == 1 else counting
            label = wording.replace("{count}", str(total))
        found.append(Chip(label, any(steps[step.kind].trouble for step in run)))
    return found


def journey(user: NewUser, steps: Sequence[PathStepConfig], ending: Ending) -> Journey:
    taken = chips(user, steps)
    return Journey(
        minutes=(user.seconds + 30) // 60 if user.seconds >= 60 else 0,
        steps=len(taken),
        chips=tuple(taken[:MOST_CHIPS]) or (Chip(ONLY_OPENED),),
        ending=ending,
        back_day=user.back_day if ending is Ending.CAME_BACK else None,
    )


def ending(user: NewUser, newest: date, have: set[date]) -> Ending:
    """Somebody has left only when all their days to come back are read and none holds a
    session."""
    if user.came_back:
        return Ending.CAME_BACK
    days = followed(user.first_day)
    if days[-1] > newest:
        return Ending.NOT_YET
    return Ending.LEFT if have.issuperset(days) else Ending.UNKNOWN


def journeys(
    users: Sequence[NewUser],
    steps: Sequence[PathStepConfig],
    period: Period,
    newest: date,
    have: set[date],
    draw: random.Random,
) -> Journeys:
    """`JOURNEYS` of `users` as `draw` picks them. They are sorted first, as the export
    returns rows in no set order."""
    picked = draw.sample(sorted(users, key=repr), min(JOURNEYS, len(users)))
    return Journeys(
        period,
        tuple(journey(user, steps, ending(user, newest, have)) for user in picked),
        len(users),
    )


def no_dataset(name: str, since: date | None, today: date) -> str:
    """`name`, when the export may still create it; an error once Analytics has been on for
    more than `DATASET_GRACE_DAYS`."""
    if since is not None and (today - since).days > DATASET_GRACE_DAYS:
        raise RuntimeError(
            f"no dataset {name}, though Analytics has been on since {since}; "
            "check the export's project and dataset"
        )
    return name


def followed(day: date) -> list[date]:
    return [day + timedelta(days=after) for after in range(1, BACK_DAYS + 1)]


def promised(tables: Sequence[date], today: date) -> date | None:
    """The day the export must reach for somebody's days to be complete, going by the tables
    there are. None when that day is already reached or past, as it then says nothing."""
    newest = tables[-1]
    have = set(tables)
    for first in (*tables, newest + timedelta(days=1)):
        if all(day in have or day > newest for day in followed(first)):
            found = first + timedelta(days=LAST_STEPS_TO)
            return found if found > newest and found >= today else None
    return None


def flow(
    read: ExportReader,
    export: ExportConfig,
    steps: Sequence[PathStepConfig],
    week: Period,
    today: date,
    since: date | None,
    draw: random.Random,
    report: Period | None = None,
) -> NewUserFlow:
    """The charts, up to the newest day with a table that is not after the end of `week`,
    the days the report covers.

    The last steps are of new users whose `BACK_DAYS` days are over and all have a table,
    and the journeys of those new in `week`, read on for `BACK_DAYS` days past it to see them
    come back. Journeys of a single day are labelled with `report`, the whole period asked for.
    """
    until = week.end
    tables = read.days()
    if tables is None:
        name = f"{export.project}.{export.dataset}"
        return NewUserFlow(missing_dataset=no_dataset(name, since, today))
    if not tables:
        return NewUserFlow()
    reached = [day for day in tables if day <= until]
    if not reached:
        return NewUserFlow(data_from=tables[0], not_held_until=until)
    have = set(tables)
    last = reached[-1]

    def back(days: int) -> date:
        return last - timedelta(days=days)

    def lacking(period: Period) -> int:
        return sum(day not in have for day in period.days())

    scan_from = max(tables[0], back(LAST_STEPS_FROM))
    next_day = last + timedelta(days=1)
    returns_to = max(
        day for day in tables if day <= week.end + timedelta(days=BACK_DAYS)
    )
    body = query_body(
        export.project,
        export.dataset,
        export.location,
        steps,
        scan_from,
        last,
        through=next_day if next_day in have else last,
        returns_to=returns_to,
    )
    users = new_users(read.rows(body))

    def among(period: Period) -> list[NewUser]:
        return [user for user in users if period.start <= user.first_day <= period.end]

    def complete(first: date) -> bool:
        return all(day in have for day in followed(first))

    recent = Period(max(tables[0], back(FIRST_SESSION_DAYS - 1)), last)
    first = replace(
        first_session(among(recent), steps, recent), missing=lacking(recent)
    )
    gone = None
    if scan_from <= back(LAST_STEPS_TO):
        old = Period(scan_from, back(LAST_STEPS_TO))
        if any(complete(day) for day in old.days() if day in have):
            counted = [user for user in among(old) if complete(user.first_day)]
            rows, unshown = compared(counted, steps)
            gone = replace(
                last_steps(counted, steps, old),
                compared=rows,
                unshown=unshown,
                days=old.length - lacking(old),
                missing=lacking(Period(old.start, last)),
                left_out=len(among(old)) - len(counted),
            )
    shows_from = None if gone else promised(tables, today)
    examples = None
    start = max(week.start, scan_from)
    if start <= last:
        own = Period(start, last)
        shown, unread = own, lacking(own)
        if own.length == 1:
            shown = report or week
            unread = sum(day not in have or day > last for day in shown.days())
        examples = replace(
            journeys(among(own), steps, shown, tables[-1], have, draw), missing=unread
        )
    return NewUserFlow(first, gone, tables[0], shows_from, journeys=examples)


def table_days(client, project: str, dataset: str) -> list[date] | None:
    """None when the project is there and the dataset is not; any other refusal is raised."""
    names, token = [], None
    try:
        while True:
            page = (
                client.tables()
                .list(
                    projectId=project,
                    datasetId=dataset,
                    maxResults=1000,
                    pageToken=token,
                )
                .execute()
            )
            names += [
                table["tableReference"]["tableId"] for table in page.get("tables", [])
            ]
            token = page.get("nextPageToken")
            if not token:
                return day_tables(names)
    except HttpError as error:
        if error.status_code == 404 and error.reason.startswith("Not found: Dataset "):
            return None
        raise


def query_rows(client, project: str, body: dict) -> list[dict]:
    """Runs `body` as `project`'s job and reads every page of it."""
    jobs = client.jobs()

    def more(job_id: str, token: str | None) -> dict:
        return jobs.getQueryResults(
            projectId=project,
            jobId=job_id,
            location=body["location"],
            pageToken=token,
            timeoutMs=QUERY_WAIT_MS,
        ).execute()

    return all_rows(jobs.query(projectId=project, body=body).execute(), more)


def reader(app: AppConfig) -> ExportReader:
    export = app.analytics.export
    client = build(
        "bigquery", "v2", credentials=service_account_credentials(app, SCOPE)
    )
    return ExportReader(
        lambda: table_days(client, export.project, export.dataset),
        lambda body: query_rows(client, export.project, body),
    )
