"""Google Analytics: users, retention, funnels and what people do, from the GA4 Data API.

Days are in the property's own time zone. Retention is counted from one report of users by their
first day and the day they were active, not from the API's cohort reports, whose counts for the
same people differ with the length of the cohort.
"""

import random
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, timedelta
from functools import cache, partial
from itertools import batched

from googleapiclient.discovery import build

from weekly_report.config import (
    OTHER,
    AnalyticsConfig,
    AppConfig,
    ChoicesConfig,
    FeaturesConfig,
    FunnelConfig,
    ScreensConfig,
    SearchesConfig,
)
from weekly_report.model import (
    Analytics,
    Choices,
    Failure,
    Funnel,
    FunnelStep,
    Metric,
    Point,
    Retention,
    SearchMisses,
    Share,
    Shares,
    Unavailable,
)
from weekly_report.periods import TREND_PERIODS, Coverage, Period
from weekly_report.sources import analytics_export
from weekly_report.sources.shared import (
    EMULATOR_MODEL,
    attempt,
    reached,
    service_account_credentials,
)

SOURCE = "Google Analytics"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
RANGES_PER_REPORT = 4
ROW_LIMIT = 250_000
RETENTION_DAYS = (1, 2, 3, 7, 14, 28)
RETENTION_WINDOW = 84
NEXT_DAY_WINDOW = 28
UPDATING_DAYS = 28
EARLIEST = date(2015, 8, 14)
FUNNEL_DAYS = 28
CHOICE_DAYS = 84
NOT_SET = ("(not set)", "")
UNKNOWN = (*NOT_SET, "(other)")

type RowReader = Callable[[dict], list[dict]]
type FirstDays = dict[tuple[date, date], float]


def date_range(period: Period) -> dict:
    """The API refuses a day before `EARLIEST`, when nothing was measured yet, so earlier days
    are moved up to it."""
    return {
        "startDate": max(period.start, EARLIEST).isoformat(),
        "endDate": max(period.end, EARLIEST).isoformat(),
    }


def report_body(
    dimensions: Iterable[str],
    metrics: Iterable[str],
    ranges: dict[str, Period],
    events: Iterable[str] = (),
) -> dict:
    """One `runReport` body; `ranges` names each date range, four at most. `events`, when
    given, are the only events counted."""
    body = {
        "dimensions": [{"name": name} for name in dimensions],
        "metrics": [{"name": name} for name in metrics],
        "dateRanges": [
            {"name": name} | date_range(period) for name, period in ranges.items()
        ],
        "limit": str(ROW_LIMIT),
    }
    if names := list(events):
        body["dimensionFilter"] = {
            "filter": {"fieldName": "eventName", "inListFilter": {"values": names}}
        }
    return body


def funnel_body(config: FunnelConfig, period: Period) -> dict:
    """One `runFunnelReport` body, each step named by its label."""

    def matches(step):
        if step.event:
            return {"funnelEventFilter": {"eventName": step.event}}
        return {
            "funnelFieldFilter": {
                "fieldName": "unifiedScreenName",
                "stringFilter": {"value": step.screen},
            }
        }

    return {
        "dateRanges": [date_range(period)],
        "funnel": {
            "steps": [
                {"name": step.label, "filterExpression": matches(step)}
                for step in config.steps
            ]
        },
    }


def real_users(body: dict, stream: str | None) -> dict:
    """`body`, a report or a funnel, counting only `stream`, when given, and no emulators."""
    keep = [
        {
            "notExpression": {
                "filter": {
                    "fieldName": "deviceModel",
                    "stringFilter": {
                        "matchType": "BEGINS_WITH",
                        "value": EMULATOR_MODEL,
                    },
                }
            }
        }
    ]
    if stream:
        keep.append(
            {"filter": {"fieldName": "streamId", "stringFilter": {"value": stream}}}
        )
    if "dimensionFilter" in body:
        keep.append(body["dimensionFilter"])
    return body | {"dimensionFilter": {"andGroup": {"expressions": keep}}}


def row_values(row: dict) -> tuple[list[str], list[float]]:
    return (
        [dimension["value"] for dimension in row["dimensionValues"]],
        [float(metric["value"]) for metric in row["metricValues"]],
    )


def daily_users(rows: list[dict]) -> tuple[dict[date, float], dict[date, float]]:
    """Active and new users per day."""
    active, new = {}, {}
    for row in rows:
        [day], [active_users, new_users] = row_values(row)
        active[date.fromisoformat(day)] = active_users
        new[date.fromisoformat(day)] = new_users
    return active, new


def first_days(rows: list[dict]) -> FirstDays:
    """Users per first day and active day, without those whose first day is not known."""
    users = {}
    for row in rows:
        [first, active], [count] = row_values(row)
        if first.isdigit():
            users[date.fromisoformat(first), date.fromisoformat(active)] = count
    return users


def retention(
    users: FirstDays, day: int, last: date, window: int, measured_from: date
) -> Retention:
    """How many of `window` days of new users were active `day` days later, over the newest
    such days whose `day`th day after is over by `last`."""
    newest = last - timedelta(days=day)
    came = [newest - timedelta(days=offset) for offset in range(window)]
    return Retention(
        day,
        users=sum(users.get((first, first), 0) for first in came),
        returned=sum(
            users.get((first, first + timedelta(days=day)), 0) for first in came
        ),
        too_early=newest < measured_from,
    )


def period_totals(
    read: RowReader, metrics: tuple[str, ...], coverage: Coverage
) -> list[Metric]:
    """One Metric per name in `metrics`, each period asked for as a whole: a user active on
    three days is one active user, so days cannot be added up. With several ranges in one report
    the API names each row's range by itself."""
    days = coverage.covered.length
    periods = coverage.period.trailing(TREND_PERIODS)
    found: dict[str, list[float]] = {}
    named = {f"p{index}": period.cut(days) for index, period in enumerate(periods)}
    for group in batched(named.items(), RANGES_PER_REPORT):
        for row in read(report_body([], metrics, dict(group))):
            [range_name], values = row_values(row)
            found[range_name] = values
    totals = []
    for index in range(len(metrics)):
        trend = tuple(
            Point(period.start, found[name][index] if name in found else 0.0)
            for name, period in zip(named, periods, strict=True)
        )
        totals.append(Metric(trend[-1].value, trend[-2].value, trend=trend))
    return totals


def next_day(
    users: FirstDays, coverage: Coverage, measured_from: date
) -> Metric | None:
    """The percent of 28 days of new users who came back the day after, as of each period's last
    covered day; None when there is nobody to count for this period."""
    days = coverage.covered.length
    levels = [
        (
            period.start,
            retention(
                users, 1, period.cut(days).end, NEXT_DAY_WINDOW, measured_from
            ).percent,
        )
        for period in coverage.period.trailing(TREND_PERIODS)
    ]
    before, now = levels[-2][1], levels[-1][1]
    if now is None:
        return None
    return Metric(
        now,
        before or 0.0,
        trend=tuple(
            Point(start, percent) for start, percent in levels if percent is not None
        ),
        comparable=before is not None,
    )


def since_measured(metric: Metric, coverage: Coverage, measured_from: date) -> Metric:
    """`metric` without the periods before `measured_from`, which are unknown and not zero, and
    not comparable when the period before was not measured from its first day."""
    periods = coverage.period.trailing(TREND_PERIODS)
    return replace(
        metric,
        trend=tuple(
            point
            for point, period in zip(metric.trend, periods, strict=True)
            if period.end >= measured_from
        ),
        comparable=coverage.period.previous().start >= measured_from,
    )


def still_updating(first: date, since: date | None) -> bool:
    """Whether new users from `first` on may be existing ones who updated: most update within
    `UPDATING_DAYS` of the first version with Analytics."""
    return since is not None and first < since + timedelta(days=UPDATING_DAYS)


def funnel(
    config: FunnelConfig, rows: list[dict], days: Period, since: date | None
) -> Funnel:
    """A funnel over `days`. The API names a step's row "2. Label" and sends
    none for a step nobody reached."""
    reached_step = {}
    for row in rows:
        names, values = row_values(row)
        reached_step[int(names[0].split(".")[0])] = values[0]
    users = [reached_step.get(number, 0) for number in range(1, len(config.steps) + 1)]
    steps = []
    for index, (step, count) in enumerate(zip(config.steps, users, strict=True)):
        last = index == len(users) - 1
        lost = None
        if not last:
            lost = (count - users[index + 1]) / count * 100 if count else 0
        steps.append(
            FunnelStep(
                step.label, count, count / users[0] * 100 if users[0] else 0, lost
            )
        )
    return Funnel(
        config.title,
        config.who,
        config.question,
        tuple(steps),
        days,
        includes_updates=config.from_new_users and still_updating(days.start, since),
    )


def last_days(end: date, days: int) -> Period:
    return Period(end - timedelta(days=days - 1), end)


def now_and_before(coverage: Coverage) -> dict[str, Period]:
    days = coverage.covered.length
    return {
        "now": coverage.period.cut(days),
        "before": coverage.period.previous().cut(days),
    }


def two_range_values(rows: list[dict]) -> dict[tuple[str, str], float]:
    """A report's one dimension over `now_and_before`, as value by name and range."""
    found = {}
    for row in rows:
        [name, range_name], [value] = row_values(row)
        found[name, range_name] = value
    return found


def share(label: str, now: float, before: float | None) -> Share:
    """`now` and `before` as fractions; the change is between the percents as they are shown."""
    change = None if before is None else round(now * 100) - round(before * 100)
    return Share(label, now * 100, change)


def feature_shares(
    config: FeaturesConfig, rows: list[dict], active: Metric, comparable: bool
) -> Shares:
    """Each event's users over the active users, the most used first."""
    users = two_range_values(rows)

    def of(event: str, range_name: str, whole: float) -> float:
        return users.get((event, range_name), 0) / whole if whole else 0.0

    items = [
        share(
            item.label,
            of(item.event, "now", active.value),
            of(item.event, "before", active.previous)
            if comparable and active.previous
            else None,
        )
        for item in config.items
    ]
    return Shares(
        config.title, tuple(sorted(items, key=lambda item: item.percent, reverse=True))
    )


def screen_shares(config: ScreensConfig, rows: list[dict], comparable: bool) -> Shares:
    """Each group's share of the time on known screens, the largest first and the screens not
    in any group last, as Other. No items when no time on a known screen was measured."""
    seconds = {
        key: value
        for key, value in two_range_values(rows).items()
        if key[0] not in NOT_SET
    }
    grouped = {screen for item in config.items for screen in item.screens}

    def total(range_name: str, wanted: Callable[[str], bool]) -> float:
        return sum(
            value
            for (screen, found), value in seconds.items()
            if found == range_name and wanted(screen)
        )

    now_total = total("now", bool)
    before_total = total("before", bool)
    if not now_total:
        return Shares(config.title, ())

    def of(label: str, wanted: Callable[[str], bool]) -> Share:
        before = None
        if comparable and before_total:
            before = total("before", wanted) / before_total
        return share(label, total("now", wanted) / now_total, before)

    items = sorted(
        (of(item.label, item.screens.__contains__) for item in config.items),
        key=lambda item: item.percent,
        reverse=True,
    )

    def ungrouped(screen: str) -> bool:
        return screen not in grouped

    if total("now", ungrouped) or total("before", ungrouped):
        items.append(of(OTHER, ungrouped))
    return Shares(config.title, tuple(items))


def search_misses(
    config: SearchesConfig,
    rows: list[dict],
    coverage: Coverage,
    measured_from: date,
) -> SearchMisses:
    """From searches by day, result count and the user's count."""
    days = coverage.covered.length
    periods = [
        period.cut(days)
        for period in coverage.period.trailing(TREND_PERIODS)
        if period.end >= measured_from
    ]
    searches: list[tuple[date, bool, bool, float]] = []
    for row in rows:
        [day, results, owned], [count] = row_values(row)
        if results in UNKNOWN or not owned.isdigit() or int(owned) < config.baseline:
            continue
        searches.append(
            (
                date.fromisoformat(day),
                int(owned) == config.baseline,
                results == "0",
                count,
            )
        )

    def percent(period: Period, baseline: bool) -> float | None:
        made = [
            (missed, count)
            for day, at_baseline, missed, count in searches
            if at_baseline == baseline and period.start <= day <= period.end
        ]
        total = sum(count for _, count in made)
        if not total:
            return None
        return sum(count for missed, count in made if missed) / total * 100

    return SearchMisses(
        config.title,
        config.question,
        tuple(period.start for period in periods),
        tuple(
            (label, tuple(percent(period, baseline) for period in periods))
            for label, baseline in (
                (config.baseline_label, True),
                (config.above_label, False),
            )
        ),
    )


def choice_counts(config: ChoicesConfig, rows: list[dict], days: Period) -> Choices:
    """Events per label of `by`, the most first, in one layer per label of `split_values`,
    in their order, and one for the values it does not name. Values sharing a label add up."""

    def label(value: str) -> str:
        return config.labels.get(value, value)

    layers = list(dict.fromkeys(label(value) for value in config.split_values))
    counts: dict[tuple[str, str], float] = {}
    for row in rows:
        [category, split], [count] = row_values(row)
        if category in UNKNOWN or split in UNKNOWN:
            continue
        layer = label(split) if split in config.split_values else OTHER
        key = label(category), layer
        counts[key] = counts.get(key, 0) + count
    totals: dict[str, float] = {}
    for (category, _), count in counts.items():
        totals[category] = totals.get(category, 0) + count
    categories = sorted(totals, key=lambda category: (-totals[category], category))
    if OTHER not in layers and any(layer == OTHER for _, layer in counts):
        layers.append(OTHER)
    return Choices(
        config.title,
        config.what,
        config.question,
        tuple(categories),
        tuple(
            (layer, tuple(counts.get((category, layer), 0) for category in categories))
            for layer in layers
        ),
        days,
    )


def chart[T](title: str, build: Callable[[], T]) -> T | Failure:
    return attempt(f"{SOURCE}, {title}", build)


def analytics(
    read: RowReader,
    today: date,
    period: Period | None,
    config: AnalyticsConfig,
    read_funnel: RowReader | None = None,
) -> Analytics | Unavailable:
    """Users, retention and `config`'s charts for `period`, or for the week that just ended.

    `config.since` is the day the app's first version with Analytics came out: everyone who had
    the app already counts as new when they update to it. Days before it, or before the first
    active day when it is not known, count as not measured. `read_funnel` runs a funnel report
    and is needed only for an app with funnels.
    """
    since = config.since
    coverage = reached(SOURCE, period, today - timedelta(days=1))
    if isinstance(coverage, Unavailable):
        return coverage
    covered = coverage.covered
    first = coverage.period.trend_start()
    active_daily, new_daily = daily_users(
        read(
            report_body(
                ["date"],
                ["activeUsers", "newUsers"],
                {"days": Period(first, covered.end)},
            )
        )
    )
    if not active_daily:
        return Unavailable(SOURCE, coverage.period)
    measured_from = since or min(active_daily)

    oldest_level = first + timedelta(days=covered.length - 1)
    retention_from = covered.end - timedelta(
        days=max(RETENTION_DAYS) + RETENTION_WINDOW - 1
    )
    oldest = min(oldest_level - timedelta(days=NEXT_DAY_WINDOW), retention_from)
    users = first_days(
        read(
            report_body(
                ["firstSessionDate", "date"],
                ["activeUsers"],
                {"days": Period(oldest, covered.end)},
            )
        )
    )
    active, seconds = period_totals(
        read, ("activeUsers", "userEngagementDuration"), coverage
    )
    comparable = coverage.period.previous().start >= measured_from

    funnel_days = last_days(covered.end, FUNNEL_DAYS)
    choice_days = last_days(covered.end, CHOICE_DAYS)

    def build_funnel(each: FunnelConfig) -> Funnel:
        rows = read_funnel(funnel_body(each, funnel_days))
        return funnel(each, rows, funnel_days, since)

    def build_features(wanted: FeaturesConfig) -> Shares:
        body = report_body(
            ["eventName"],
            ["activeUsers"],
            now_and_before(coverage),
            [item.event for item in wanted.items],
        )
        return feature_shares(wanted, read(body), active, comparable)

    def build_screens(wanted: ScreensConfig) -> Shares:
        body = report_body(
            ["unifiedScreenName"],
            ["userEngagementDuration"],
            now_and_before(coverage),
        )
        return screen_shares(wanted, read(body), comparable)

    def build_searches(wanted: SearchesConfig) -> SearchMisses:
        body = report_body(
            [
                "date",
                f"customEvent:{wanted.results_parameter}",
                f"customUser:{wanted.count_property}",
            ],
            ["eventCount"],
            {"days": Period(first, covered.end)},
            [wanted.event],
        )
        return search_misses(wanted, read(body), coverage, measured_from)

    def build_choices(wanted: ChoicesConfig) -> Choices:
        body = report_body(
            [f"customEvent:{wanted.by}", f"customEvent:{wanted.split}"],
            ["eventCount"],
            {"days": choice_days},
            [wanted.event],
        )
        return choice_counts(wanted, read(body), choice_days)

    def optional(wanted, build):
        return wanted and chart(wanted.title, partial(build, wanted))

    funnels = tuple(
        chart(each.title, partial(build_funnel, each)) for each in config.funnels
    )
    features = optional(config.features, build_features)
    screens = optional(config.screens, build_screens)
    searches = optional(config.searches, build_searches)
    choices = optional(config.choices, build_choices)
    return Analytics(
        coverage,
        active=since_measured(active, coverage, measured_from),
        new=since_measured(Metric.summed(new_daily, coverage), coverage, measured_from),
        returning=tuple(
            Point(day, max(active_daily.get(day, 0) - new_daily.get(day, 0), 0))
            for day in covered.days()
        ),
        next_day=next_day(users, coverage, measured_from),
        minutes=since_measured(
            Metric.ratio(seconds, active, per=1 / 60), coverage, measured_from
        ),
        retention=tuple(
            retention(users, day, covered.end, RETENTION_WINDOW, measured_from)
            for day in RETENTION_DAYS
        ),
        new_includes_updates=still_updating(covered.start, since),
        next_day_includes_updates=still_updating(
            covered.end - timedelta(days=NEXT_DAY_WINDOW), since
        ),
        retention_includes_updates=still_updating(retention_from, since),
        funnels=funnels,
        features=features,
        screens=screens,
        searches=searches,
        choices=choices,
    )


def funnel_rows(response: dict) -> list[dict]:
    return response.get("funnelTable", {}).get("rows", [])


def reader(app: AppConfig) -> RowReader:
    properties = build(
        "analyticsdata",
        "v1beta",
        credentials=service_account_credentials(app, SCOPE),
    ).properties()
    name = f"properties/{app.analytics.property}"

    def read(body: dict) -> list[dict]:
        asked = real_users(body, app.analytics.stream)
        return properties.runReport(property=name, body=asked).execute().get("rows", [])

    return read


def funnel_reader(app: AppConfig) -> RowReader:
    """Funnel reports exist only in `v1alpha`, which the bundled API descriptions lack."""
    properties = build(
        "analyticsdata",
        "v1alpha",
        credentials=service_account_credentials(app, SCOPE),
        static_discovery=False,
    ).properties()
    name = f"properties/{app.analytics.property}"

    def read(body: dict) -> list[dict]:
        asked = real_users(body, app.analytics.stream)
        return funnel_rows(
            properties.runFunnelReport(property=name, body=asked).execute()
        )

    return read


def section(
    app: AppConfig, today: date, period: Period | None
) -> Analytics | Unavailable | None:
    """None for an app whose config names no Analytics property."""
    if app.analytics is None:
        return None
    funnels = cache(partial(funnel_reader, app))
    found = analytics(
        reader(app), today, period, app.analytics, lambda body: funnels()(body)
    )
    read_export = partial(analytics_export.reader, app)
    return with_export(found, app.analytics, read_export, today, app.name)


def with_export[T](
    found: T,
    config: AnalyticsConfig,
    read_export: Callable[[], analytics_export.ExportReader],
    today: date,
    app: str,
) -> T:
    """`found` with the charts from the BigQuery export, for an app whose config names one.

    The example journeys are picked anew for each app and report period, and the same when a
    report is built again."""
    if config.export is None or not isinstance(found, Analytics):
        return found
    flow = chart(
        "new users' first session",
        lambda: analytics_export.flow(
            read_export(),
            config.export,
            config.steps,
            found.coverage.covered,
            today,
            config.since,
            random.Random(
                f"{app} {found.coverage.period.start} {found.coverage.period.end}"
            ),
            found.coverage.period,
        ),
    )
    return replace(found, new_user_flow=flow)
