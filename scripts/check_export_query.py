"""Proves the BigQuery export query on Google's public Firebase sample, a mobile game.

  check_export_query.py APP   APP names `config/apps/APP.toml`; its service account runs the
                              jobs, billed to its Firebase project

Runs the report's own query builder over three weeks of the sample for one user in some, works
the same rows out in Python from those users' raw events, and exits non-zero on a difference.
"""

import sys
from collections import Counter
from datetime import date

from weekly_report.config import (
    APPS_DIR,
    ConditionConfig,
    PathStepConfig,
    load_apps,
)
from weekly_report.model import NewUser, Step
from weekly_report.sources import analytics_export as export

PROJECT, DATASET, LOCATION = (
    "firebase-public-project",
    "analytics_153293282",
    "US",
)
FIRST, LAST = date(2018, 7, 1), date(2018, 7, 21)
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
WHERE _TABLE_SUFFIX BETWEEN '{FIRST:%Y%m%d}' AND '{LAST:%Y%m%d}'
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

    queried = export.new_users(
        rows(
            export.query_body(
                PROJECT, DATASET, LOCATION, STEPS, FIRST, LAST, one_in=ONE_IN
            )
        )
    )
    raw = rows(
        {
            "query": RAW,
            "useLegacySql": False,
            "location": LOCATION,
            "maximumBytesBilled": str(export.MAX_BYTES_BILLED),
        }
    )
    events = events_by_user(raw)
    expected = [found for each in events.values() if (found := worked_out(each))]

    kinds = Counter(step.kind for user in queried for step in user.steps)
    print(f"raw events {len(raw)} of {len(events)} users")
    print(f"new users: query {len(queried)}, Python {len(expected)}")
    print(f"came back: query {sum(user.came_back for user in queried)}")
    print(
        f"first session steps: {sum(kinds.values())}, by step {sorted(kinds.items())}"
    )
    difference = Counter(queried) - Counter(expected)
    missing = Counter(expected) - Counter(queried)
    if difference or missing:
        print(
            f"DIFFERENT: {difference.total()} rows only from the query, "
            f"{missing.total()} only from Python"
        )
        for label, found in (("query", difference), ("Python", missing)):
            for user in list(found)[:2]:
                print(f"  {label}: {user}")
        raise SystemExit(1)
    if len(queried) < FEWEST_USERS or len(kinds) < len(STEPS):
        raise SystemExit("too little compared to prove anything")
    print("SAME")


if __name__ == "__main__":
    main()
