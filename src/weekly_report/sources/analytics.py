"""Google Analytics: users, time in the app and retention from the GA4 Data API.

Days are in the property's own time zone. Retention is counted from one report of users by their
first day and the day they were active, not from the API's cohort reports, whose counts for the
same people differ with the length of the cohort.
"""

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, timedelta
from itertools import batched

from googleapiclient.discovery import build

from weekly_report.config import AppConfig
from weekly_report.model import Analytics, Metric, Point, Retention, Unavailable
from weekly_report.periods import TREND_PERIODS, Coverage, Period
from weekly_report.sources.shared import reached, service_account_credentials

SOURCE = "Google Analytics"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
RANGES_PER_REPORT = 4
ROW_LIMIT = 250_000
RETENTION_DAYS = (1, 2, 3, 7, 14, 28)
RETENTION_WINDOW = 84
NEXT_DAY_WINDOW = 28
UPDATING_DAYS = 28
EARLIEST = date(2015, 8, 14)

type RowReader = Callable[[dict], list[dict]]
type FirstDays = dict[tuple[date, date], float]


def report_body(
    dimensions: Iterable[str], metrics: Iterable[str], ranges: dict[str, Period]
) -> dict:
    """One `runReport` body; `ranges` names each date range, four at most. The API refuses a day
    before `EARLIEST`, when nothing was measured yet, so earlier days are moved up to it."""
    return {
        "dimensions": [{"name": name} for name in dimensions],
        "metrics": [{"name": name} for name in metrics],
        "dateRanges": [
            {
                "name": name,
                "startDate": max(period.start, EARLIEST).isoformat(),
                "endDate": max(period.end, EARLIEST).isoformat(),
            }
            for name, period in ranges.items()
        ],
        "limit": str(ROW_LIMIT),
    }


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


def analytics(
    read: RowReader, today: date, period: Period | None, since: date | None = None
) -> Analytics | Unavailable:
    """Users and retention for `period`, or for the week that just ended.

    `since` is the day the app's first version with Analytics came out: everyone who had the
    app already counts as new when they update to it. Days before it, or before the first
    active day when it is not known, count as not measured.
    """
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
    )


def reader(app: AppConfig) -> RowReader:
    properties = build(
        "analyticsdata", "v1beta", credentials=service_account_credentials(app, SCOPE)
    ).properties()

    def read(body: dict) -> list[dict]:
        name = f"properties/{app.analytics_property}"
        return properties.runReport(property=name, body=body).execute().get("rows", [])

    return read


def section(
    app: AppConfig, today: date, period: Period | None
) -> Analytics | Unavailable | None:
    """None for an app whose config names no Analytics property."""
    if app.analytics_property is None:
        return None
    return analytics(reader(app), today, period, app.analytics_since)
