"""Renders a full report from made-up data to out/sample/, as HTML and as the printed PDF.

Every section ticket adds its section here, so the layout can be checked by eye without real
data. Covers a rise, a fall and no change, a section with data ending inside its range, a failed
source and a range a source cannot reach. The reviews cover every label, a translation, a review
only the report holds, a reply, a run too late for part of the range and a week with no ratings.
The vitals cover rates under Play's bad behaviour thresholds, a crash rate above its threshold,
both rates above theirs with data ending inside the range, and a rate with no change.
Crashlytics covers new, regressed, early, repetitive and plain issues of every kind and state,
60 issues so the table runs over pages, a range with data ending inside it, a range at the 90
day limit with no comparison, and a range with no issues.
Feedback covers bug reports with and without an email, app ID, error and message, feedback with
and without a message and liked items, every star level, a rise and a fall in each kind, a long
list, a range with data ending inside it and a range with no reports. The email and app ID show
on screen and are left out of the PDF.
AdMob is built from made-up API shaped rows through the real parser: several ad units of
different formats with unit days missing, a currency other than USD, a long unit list, data
ending inside the range, an account with no traffic and 24 months of earnings.
Analytics is built from made-up API shaped rows through the real source: a settled app, an app
whose existing users are still updating to its first version with Analytics, too new for the later
retention days and with data ending inside the range, an app with only some of the charts
and one chart that failed, a funnel nobody entered and a feature nobody used, and an app with no Analytics.
The export charts are built from made-up rows through the real source: a settled app, one whose
export reaches only part of the way and nobody's 14 days are over, one with no data yet and one
with too few new users to read much into, shown as an older week built again with a day missing
since. The settled app's example journeys are of six made-up users, one of them long, and
between them the two apps with journeys of their own end every way a journey can.

Run: uv run python scripts/render_sample.py
"""

import math
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from weekly_report import pdf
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
    AdMob,
    Analytics,
    AppReport,
    Crashlytics,
    ErrorKind,
    Failure,
    Feedback,
    Growth,
    Issue,
    IssueState,
    Label,
    Listing,
    Metric,
    NewUserFlow,
    Point,
    Report,
    ReportKind,
    Review,
    Reviews,
    Signal,
    Unavailable,
    UserReport,
    Vitals,
)
from weekly_report.periods import TREND_PERIODS, Coverage, Period
from weekly_report.render import render, write
from weekly_report.sources import admob, analytics, analytics_export
from weekly_report.sources.crashlytics import sorted_issues

OUT_DIR = Path("out/sample")
REPORT_WEEK = Period(date(2026, 10, 26), date(2026, 11, 1))
BUCKET_WEEK = REPORT_WEEK.previous()
LISTING_WEEK = BUCKET_WEEK.previous()
VITALS_WEEK = BUCKET_WEEK
CRASHLYTICS_WEEK = REPORT_WEEK
FEEDBACK_WEEK = REPORT_WEEK
ADMOB_WEEK = REPORT_WEEK
ADMOB_TODAY = date(2026, 11, 2)
ANALYTICS_WEEK = REPORT_WEEK
ANALYTICS_TODAY = date(2026, 11, 2)


def swinging(
    period: Period, base: float, slope: float, this_week: float
) -> dict[date, float]:
    """Made-up counts per day: a gentle trend with a slow swing, then `this_week` per day."""
    first = period.trend_start()
    daily = {}
    for offset in range((period.start - first).days):
        day = first + timedelta(days=offset)
        swing = 1 + 0.12 * math.sin(offset / 9) + 0.2 * math.sin(offset * 2.1)
        daily[day] = round((base + slope * offset) * swing)
    for offset, day in enumerate(period.days()):
        daily[day] = round(this_week * (0.85 + 0.05 * offset))
    return daily


def growth(
    installs: dict[date, float],
    uninstalls: dict[date, float],
    data_to: date | None = None,
) -> Growth:
    coverage = Coverage(BUCKET_WEEK, data_to)
    net = {day: installs.get(day, 0) - uninstalls.get(day, 0) for day in installs}
    return Growth(
        coverage,
        installs=Metric.summed(installs, coverage),
        uninstalls=Metric.summed(uninstalls, coverage),
        net=Metric.summed(net, coverage),
    )


def listing(
    visitors: dict[date, float], rate: float, data_to: date | None = None
) -> Listing:
    coverage = Coverage(LISTING_WEEK, data_to)
    acquisitions = {day: round(count * rate) for day, count in visitors.items()}
    visited = Metric.summed(visitors, coverage)
    acquired = Metric.summed(acquisitions, coverage)
    return Listing(
        coverage,
        visitors=visited,
        acquisitions=acquired,
        conversion=Metric.ratio(acquired, visited),
    )


def vital(now: float, before: float, coverage: Coverage) -> Metric:
    """A made-up rate that swings through the weeks before and sits at `now` after them."""
    last_week = VITALS_WEEK.previous().end

    def level(day: date) -> float:
        if day > last_week:
            return now
        return before * (1 + 0.18 * math.sin((last_week - day).days / 9))

    return Metric.level(level, coverage)


def vitals_section(
    crash: tuple[float, float],
    anr: tuple[float, float],
    data_to: date | None = None,
) -> Vitals:
    coverage = Coverage(VITALS_WEEK, data_to)
    return Vitals(
        coverage,
        crash_rate=vital(*crash, coverage),
        anr_rate=vital(*anr, coverage),
    )


def rating_wave(day: date) -> float:
    return 3.7 + 0.3 * math.sin(day.toordinal() / 17)


def reviews_section(
    new_ratings: dict[date, float],
    average: float,
    cards: tuple[Review, ...] = (),
    breakdown: dict[int, int] | None = None,
    uncovered: tuple[Period, ...] = (),
) -> Reviews:
    coverage = Coverage(REPORT_WEEK)
    stars = {day: count * average for day, count in new_ratings.items()}
    count = Metric.summed(new_ratings, coverage)
    return Reviews(
        coverage,
        store_rating=Metric.level(rating_wave, coverage),
        new_ratings=count,
        new_average=Metric.ratio(Metric.summed(stars, coverage), count, per=1),
        breakdown=breakdown or {5: 0, 4: 0, 3: 0, 2: 0, 1: 0},
        reviews=cards,
        uncovered=uncovered,
    )


def card(
    stars: int,
    text: str,
    day: int,
    label: Label = Label.NEW,
    title: str = "",
    original_text: str | None = None,
    language: str | None = None,
    reply: str | None = None,
) -> Review:
    return Review(
        stars,
        title,
        text,
        original_text,
        language,
        label,
        datetime(2026, 10, day, 14, 30),
        reply,
    )


EXAMPLE_REVIEWS = (
    card(
        5,
        "Exactly what I needed. The widgets are quick and the dark theme is easy on the eyes.",
        31,
        title="Exactly what I needed",
        reply="Thank you, we are glad it helps. More widgets are on the way.",
    ),
    card(1, "Crashes every time I open it after the update.", 30, title="Broken"),
    card(
        4,
        "Was missing a search before, the new version fixed that. Still wish it synced between my devices.",
        30,
        Label.EDITED,
    ),
    card(
        5,
        "Very easy to use, the widgets are great.\nI use them every day.",
        29,
        Label.NEW_OR_EDITED,
        title="Great",
        original_text="Super\nSehr einfach zu bedienen, die Widgets sind toll.\nIch nutze sie jeden Tag.",
    ),
    card(
        3,
        "Bom, mas poderia ter mais opções.",
        28,
        language="pt",
        reply="Obrigado pelo comentário!",
    ),
    card(2, "", 27, title="Too many ads"),
    card(
        4,
        "A very long review without a single line break, written by someone who wanted to explain "
        "every detail of how they use the app on their commute, at home, at work and on holiday, "
        "including a complaint about the notification sound that cannot be changed. "
        * 2,
        26,
    ),
)


def crash_free_wave(now: float, period: Period) -> list[Point]:
    """Made-up crash free percents that swing through the weeks before and end at `now`."""
    weeks = period.trailing(TREND_PERIODS)
    return [
        Point(
            week.start,
            now if week == period else now - 0.8 + 1.2 * math.sin(index / 2.2) ** 2,
        )
        for index, week in enumerate(weeks)
    ]


def crashlytics_section(
    now: float,
    before: float,
    issues: tuple[Issue, ...],
    data_to: date | None = None,
    trend: int = TREND_PERIODS,
) -> Crashlytics:
    coverage = Coverage(CRASHLYTICS_WEEK, data_to)
    points = crash_free_wave(now, CRASHLYTICS_WEEK)[-trend:]
    return Crashlytics(
        coverage,
        crash_free=Metric(now, before, trend=tuple(points)),
        issues=issues,
    )


def issue(
    title: str,
    subtitle: str,
    users: int,
    events: int,
    signals: tuple[Signal, ...] = (),
    kind: ErrorKind = ErrorKind.FATAL,
    state: IssueState = IssueState.OPEN,
    version: str | None = "2.4.0",
) -> Issue:
    return Issue(
        title,
        subtitle,
        kind,
        state,
        signals,
        users,
        events,
        version,
        f"https://console.example/issues/{title.replace(' ', '-')}",
    )


EXAMPLE_ISSUES = (
    issue(
        "MainActivity.onResume",
        "java.lang.IllegalStateException: Fragment not attached",
        41,
        96,
        (Signal.FRESH,),
        version="2.5.0",
    ),
    issue(
        "WidgetProvider.update",
        "java.lang.NullPointerException: Attempt to invoke virtual method on a null object",
        7,
        12,
        (Signal.REGRESSED, Signal.REPETITIVE),
        version="2.1.0",
    ),
    issue("Database.query", "android.database.sqlite.SQLiteException", 120, 410),
    issue(
        "SyncWorker.doWork",
        "java.net.SocketTimeoutException",
        88,
        1034,
        (Signal.REPETITIVE,),
        ErrorKind.NON_FATAL,
    ),
    issue(
        "SettingsFragment.onCreate",
        "java.lang.ClassCastException",
        25,
        31,
        (Signal.EARLY,),
    ),
    issue(
        "Input dispatching timed out",
        "Waiting to send non-key event because the touched window has not finished",
        14,
        20,
        kind=ErrorKind.ANR,
    ),
    issue(
        "LegacyExporter.write",
        "java.io.IOException: No space left on device",
        3,
        3,
        kind=ErrorKind.NON_FATAL,
        state=IssueState.CLOSED,
        version=None,
    ),
    issue(
        "ThemeLoader.apply",
        "android.content.res.Resources$NotFoundException",
        2,
        2,
        state=IssueState.MUTED,
        version="2.0.1",
    ),
)
MANY_ISSUES = sorted_issues(
    [
        issue(
            f"com.example.feature{number}.Handler.run",
            "java.lang.RuntimeException: unexpected state "
            + "in the handler " * (number % 4),
            max(1, 60 - number),
            max(1, 140 - 2 * number),
            (Signal.FRESH,)
            if number == 3
            else (Signal.REGRESSED,)
            if number == 9
            else (),
            ErrorKind.NON_FATAL if number % 5 == 0 else ErrorKind.FATAL,
        )
        for number in range(60)
    ]
)


def feedback_section(
    reports: tuple[UserReport, ...],
    counts: tuple[int, int, int, int],
    unhandled: int,
    data_to: date | None = None,
) -> Feedback:
    """`counts` are the range's bug reports and feedback, then the same two a period earlier."""
    bugs, suggestions, bugs_before, suggestions_before = counts
    return Feedback(
        Coverage(FEEDBACK_WEEK, data_to),
        new=Metric(bugs + suggestions, bugs_before + suggestions_before),
        bugs=Metric(bugs, bugs_before),
        suggestions=Metric(suggestions, suggestions_before),
        unhandled=unhandled,
        reports=reports,
    )


def bug_report(
    day: int,
    message: str,
    android: str | None = "14",
    error: str | None = None,
    email: str | None = None,
    app_id: str | None = None,
    hour: int = 10,
) -> UserReport:
    return UserReport(
        ReportKind.BUG,
        datetime(2026, 10, day, hour, 5, tzinfo=UTC),
        "2.4.0",
        message,
        android,
        error,
        email,
        app_id,
        None,
        (),
    )


def feedback_report(
    day: int,
    stars: int,
    message: str,
    liked: tuple[str, ...] = (),
    version: str = "2.4.0",
    hour: int = 16,
) -> UserReport:
    return UserReport(
        ReportKind.FEEDBACK,
        datetime(2026, 10, day, hour, 40, tzinfo=UTC),
        version,
        message,
        None,
        None,
        None,
        None,
        stars,
        liked,
    )


EXAMPLE_FEEDBACK = (
    bug_report(
        31,
        "After importing a file the list stays empty and I cannot add anything new.\nI tried twice.",
        email="reader@example.com",
        app_id="a1b2c3d4e5f6",
        error="FormatException: unexpected end of input (at character 412)",
        hour=18,
    ),
    feedback_report(
        31,
        5,
        "Love it. A search across everything would make it perfect.",
        ("speed", "design", "ease"),
        hour=9,
    ),
    bug_report(30, "", error="Import failed: file is not valid", email="x@example.com"),
    feedback_report(30, 3, "", ("design",), version="2.3.1"),
    bug_report(
        29, "The back button closes the app instead of the screen.", android="13"
    ),
    feedback_report(29, 1, "Too many ads.", ()),
    bug_report(
        28,
        "Widgets stop updating after a day.",
        android=None,
        app_id="f6e5d4c3b2a1",
    ),
    feedback_report(28, 4, "", ()),
    feedback_report(
        27,
        2,
        "A very long message without a single line break, written by someone who wanted to "
        "describe every detail of how they use the app and what they would change, including "
        "the notification sound that cannot be changed. " * 3,
        ("content", "filters", "speed", "design", "ease"),
    ),
    bug_report(27, "Crash on start.", email="late@example.com", app_id="0a0b0c0d0e0f"),
)


def many_feedback() -> tuple[UserReport, ...]:
    """Reports on every day of the range, 30 in all, newest first."""
    reports = [
        feedback_report(
            26 + number % 5,
            1 + number % 5,
            f"Message number {number}, with a few words of opinion about the app.",
            ("speed",) if number % 3 == 0 else (),
            hour=8 + number % 12,
        )
        if number % 2
        else bug_report(
            26 + number % 5,
            f"Bug number {number}, something went wrong.",
            email=f"user{number}@example.com" if number % 4 == 0 else None,
            hour=8 + number % 12,
        )
        for number in range(30)
    ]
    return tuple(sorted(reports, key=lambda each: each.at, reverse=True))


SAMPLE_UNITS = (
    ("banner", "Home banner", "banner", 0.9, 5200),
    ("level", "Level end", "interstitial", 11.5, 900),
    ("bonus", "Bonus coins", "rewarded", 21.0, 320),
    ("open", "App open", "app_open", 6.4, 480),
    ("list", "List native", "native", 3.1, 1400),
    ("detail", "Detail banner", "banner", 0.7, 2600),
    ("settings", "Settings banner", "banner", 0.5, 900),
    ("retry", "Retry rewarded", "rewarded", 17.0, 150),
    ("exit", "Exit interstitial", "interstitial", 9.0, 260),
)


def unit_rows_between(
    units: tuple, first: date, last: date, grows: float, gaps: bool
) -> list[dict]:
    """API shaped rows: a made-up traffic per unit and day, swinging, growing and, with
    `gaps`, leaving a day out of every few for each unit."""
    rows = []
    for index, (unit, name, format_, ecpm, base) in enumerate(units):
        for offset in range((last - first).days + 1):
            if gaps and (offset + index) % (3 + index % 3) == 0:
                continue
            day = first + timedelta(days=offset)
            swing = 1 + 0.25 * math.sin(offset / 5 + index) + grows * offset
            impressions = max(1, round(base * swing))
            micros = round(impressions * ecpm * (1 + 0.1 * math.sin(offset)) * 1000)
            rows.append(
                {
                    "row": {
                        "dimensionValues": {
                            "DATE": {"value": f"{day:%Y%m%d}"},
                            "AD_UNIT": {"value": unit, "displayLabel": name},
                            "FORMAT": {"value": format_},
                        },
                        "metricValues": {
                            "ESTIMATED_EARNINGS": {"microsValue": str(micros)},
                            "IMPRESSIONS": {"integerValue": str(impressions)},
                        },
                    }
                }
            )
    return rows


def month_rows_between(first: date, last: date, base: float) -> list[dict]:
    rows = []
    month = first
    for number in range(24):
        if month > last:
            break
        micros = round(base * (1 + 0.04 * number + 0.15 * math.sin(number / 2)) * 1e6)
        rows.append(
            {
                "row": {
                    "dimensionValues": {"MONTH": {"value": f"{month:%Y%m}"}},
                    "metricValues": {
                        "ESTIMATED_EARNINGS": {"microsValue": str(micros)},
                        "IMPRESSIONS": {"integerValue": "1000"},
                    },
                }
            }
        )
        month = (month + timedelta(days=32)).replace(day=1)
    return rows


def admob_section(
    units: tuple,
    currency: str,
    today: date = ADMOB_TODAY,
    grows: float = 0.004,
    gaps: bool = True,
    monthly_base: float = 1800,
) -> AdMob | Unavailable:
    def read(body: dict) -> list[dict]:
        spec = body["reportSpec"]
        first = date(**spec["dateRange"]["startDate"])
        last = date(**spec["dateRange"]["endDate"])
        rows = (
            unit_rows_between(units, first, last, grows, gaps)
            if "DATE" in spec["dimensions"]
            else month_rows_between(first, last, monthly_base)
        )
        header = {"localizationSettings": {"currencyCode": currency}}
        return [{"header": header}, *rows, {"footer": {}}]

    return admob.admob(read, today, ADMOB_WEEK)


EXAMPLE_FUNNELS = (
    FunnelConfig(
        "First run",
        "new runners",
        "Where do new runners give up?",
        (
            StepConfig("Installed", event="first_open"),
            StepConfig("Allowed location", event="location_allowed"),
            StepConfig("Started a run", event="run_started"),
            StepConfig("Finished a run", event="run_finished"),
        ),
        from_new_users=True,
    ),
    FunnelConfig(
        "Following a plan",
        "runners who opened Plans",
        "Do plans get past the first week?",
        (
            StepConfig("Opened Plans", screen="plans"),
            StepConfig("Picked a plan", event="plan_picked"),
            StepConfig("Finished week one", event="plan_week_done"),
        ),
    ),
)
EXAMPLE_FEATURES = (
    ("Saw the pace chart", 0.62, 0.58),
    ("Shared a route", 0.24, 0.27),
    ("Used audio cues", 0.17, 0.17),
    ("Paired a watch", 0.09, 0.07),
    ("Exported a run", 0.004, 0.02),
    ("Joined a challenge", 0, 0),
)
EXAMPLE_SCREENS = (
    ("Live run", 620, 590),
    ("Run history", 180, 210),
    ("Route map", 110, 90),
    ("Plans", 60, 60),
    ("Shoes and gear", 6, 8),
)
EXAMPLE_ACTIVITIES = (
    ("Easy run", 88, 41, 12),
    ("Intervals", 35, 4, 19),
    ("Long run", 29, 22, 1),
    ("Walk", 21, 9, 3),
    ("Race", 8, 2, 0),
)
EXAMPLE_GROUNDS = ("road", "trail", "treadmill")
EXAMPLE_CHARTS = {
    "funnels": EXAMPLE_FUNNELS,
    "features": FeaturesConfig(
        "What runners use",
        tuple(
            FeatureConfig(label, f"feature_{index}")
            for index, (label, *_) in enumerate(EXAMPLE_FEATURES)
        ),
    ),
    "screens": ScreensConfig(
        "Where the minutes go",
        tuple(ScreenGroupConfig(label, (label,)) for label, *_ in EXAMPLE_SCREENS),
    ),
    "searches": SearchesConfig(
        "Route searches with no route",
        "Is an area missing?",
        event="route_search",
        results_parameter="matches",
        count_property="device_count",
        baseline=1,
        baseline_label="Phone only",
        above_label="With a watch",
    ),
    "choices": ChoicesConfig(
        "How they train",
        "runs saved",
        "Activities, split by ground",
        event="run_saved",
        by="activity",
        split="ground",
        split_values=EXAMPLE_GROUNDS,
        labels={"road": "Road", "trail": "Trail", "treadmill": "Treadmill"},
    ),
}
FUNNEL_USERS = {
    "First run": (210, 168, 92, 77),
    "Following a plan": (143, 58, 1),
}


EXAMPLE_PATH = (
    PathStepConfig(
        "Save a run",
        "Saved a run",
        events=("run_saved",),
        count="km",
        journey_count="Save {count} km",
    ),
    PathStepConfig("Find a route", "Looked for a route", events=("route_search",)),
    PathStepConfig(
        "Find a route",
        "Found no route",
        events=("route_search",),
        journey="Find a route (none found)",
        trouble=True,
    ),
    PathStepConfig(
        "Plan a week",
        "Planned a week",
        events=("plan_saved",),
        count="runs",
        journey_count="Plan {count} runs",
        journey_one="Plan 1 run",
    ),
    PathStepConfig("Look at the map", "Looked at the map", screens=("map",)),
    PathStepConfig(
        "Settings and watch",
        "Settings or watch",
        screens=("settings",),
        journey="Settings",
    ),
    PathStepConfig("Read the tips", "Read the tips", screens=("tips",)),
    PathStepConfig(
        "Share a route",
        "Shared a route",
        events=("route_shared",),
        count="routes",
        journey_count="Share {count} routes",
        journey_one="Share 1 route",
    ),
    PathStepConfig(
        "Settings and watch",
        "Settings or watch",
        events=("sync_done",),
        count="runs",
        journey="Sync the watch",
        journey_count="Sync {count} runs from the watch",
    ),
    PathStepConfig(
        "Settings and watch",
        "Sync failed",
        events=("sync_failed",),
        journey="Watch sync failed",
        trouble=True,
    ),
)
START_WEIGHTS = (40, 8, 6, 4, 24, 9, 5, 2, 1, 1)
NEXT_WEIGHTS = (14, 18, 10, 22, 8, 8, 4, 10, 4, 3)
WEEK_JOURNEYS = (
    (1, None, 240, ((4, None), (2, None), (2, None), (5, None))),
    (1, 4, 720, ((0, 6), (3, 3), (3, 1), (7, 2))),
    (2, 0, 40, ((4, None),)),
    (3, None, 430, ((4, None), (2, None), (5, None), (8, None), (9, None))),
    (4, None, 75, ()),
    (
        1,
        1,
        1080,
        ((5, None), (8, 512), (0, 11), (3, 8), (4, None), (1, None), (7, 1))
        + ((6, None), (4, None), (0, 5), (2, None), (3, 1)),
    ),
)


OLDER_WEEK = Period(date(2026, 10, 5), date(2026, 10, 11))
NO_TABLE = date(2026, 10, 20)
OLDER_JOURNEYS = (
    (0, None, 200, ((4, None), (3, 2))),
    (1, None, 95, ((2, None),)),
    (2, 3, 380, ((0, 4), (7, 1))),
    (3, None, 50, ((9, None),)),
)


def export_flow(
    first_table: date | None,
    a_day: int,
    week: tuple = (),
    every: int = 1,
    covered: Period = ANALYTICS_WEEK,
    no_table: tuple[date, ...] = (),
) -> NewUserFlow:
    """Made-up new users, `a_day` of them each `every`th day, from `first_table` to two days
    before today, without `no_table`. `week` replaces those of the `covered` week, each as days
    into the week, days until they came back, seconds and (step, count) pairs."""
    draw = random.Random(7)
    last = ANALYTICS_TODAY - timedelta(days=2)
    tables = Period(first_table, last).days() if first_table else []
    tables = [day for day in tables if day not in no_table]

    def cell(value):
        return {"v": value}

    def row(day: date, back: int | None, seconds: int, taken) -> dict:
        steps = [
            cell({"f": [cell(str(kind)), cell(None if count is None else str(count))]})
            for kind, count in taken
        ]
        return {
            "f": [
                cell(f"{day:%Y%m%d}"),
                cell(None if back is None else str(back)),
                cell(str(seconds)),
                cell(steps),
            ]
        }

    def made_up(day: date) -> dict:
        kinds = []
        if draw.random() >= 0.13:
            kinds = draw.choices(range(len(EXAMPLE_PATH)), START_WEIGHTS)
            while draw.random() < 0.72 and len(kinds) < 9:
                kinds += draw.choices(range(len(EXAMPLE_PATH)), NEXT_WEIGHTS)
        keen = 0.45 if {0, 3} & set(kinds) else 0.12
        back = draw.randrange(1, 14) if draw.random() < keen else None
        if back and day + timedelta(days=back) > last:
            back = None
        counted = [
            (kind, draw.randrange(1, 9) if EXAMPLE_PATH[kind].count else None)
            for kind in kinds
        ]
        return row(day, back, draw.randrange(20, 900), counted)

    rows = [
        made_up(day)
        for day in tables
        if day.toordinal() % every == 0
        and not (week and covered.start <= day <= covered.end)
        for _ in range(a_day)
    ]
    rows += [
        row(covered.start + timedelta(days=into), back, seconds, taken)
        for into, back, seconds, taken in week
    ]

    def queried(body: dict) -> list[dict]:
        first = body["queryParameters"][0]["parameterValue"]["value"]
        return [each for each in rows if each["f"][0]["v"] >= first]

    return analytics_export.flow(
        analytics_export.ExportReader(lambda: tables, queried),
        ExportConfig("myapp-12345", "analytics_123456789", "US"),
        EXAMPLE_PATH,
        covered,
        ANALYTICS_TODAY,
        None,
        random.Random(f"sample {first_table}"),
    )


def analytics_section(
    users: int,
    new: int,
    since: date | None = None,
    today: date = ANALYTICS_TODAY,
    charts: dict = EXAMPLE_CHARTS,
    funnel_users: dict = FUNNEL_USERS,
) -> Analytics | Unavailable:
    """Made-up users from `since`, or from long before when there is none; about one new user
    in seven comes back the next day and fewer each day after."""

    def swing(day: date) -> float:
        return (
            1
            + 0.25 * math.sin(day.toordinal() / 1.1)
            + 0.1 * math.sin(day.toordinal() / 9)
        )

    def row(dimensions: list[str], *metrics: float) -> dict:
        return {
            "dimensionValues": [{"value": value} for value in dimensions],
            "metricValues": [{"value": str(round(value))} for value in metrics],
        }

    def chart_rows(names: list[str]) -> list[dict] | None:
        if names == ["eventName"]:
            return [
                row([f"feature_{index}", when], users * share)
                for index, (_, *shares) in enumerate(EXAMPLE_FEATURES)
                for when, share in zip(("now", "before"), shares, strict=True)
                if share
            ]
        if names == ["unifiedScreenName"]:
            return [
                row([screen, when], seconds)
                for screen, *both in (
                    *EXAMPLE_SCREENS,
                    ("Elsewhere", 16, 14),
                    ("(not set)", 900, 900),
                )
                for when, seconds in zip(("now", "before"), both, strict=True)
            ]
        if names == ["customEvent:activity", "customEvent:ground"]:
            return [
                row([activity, ground], count)
                for activity, *counts in EXAMPLE_ACTIVITIES
                for ground, count in zip(EXAMPLE_GROUNDS, counts, strict=True)
                if count
            ]
        if names == ["date", "customEvent:matches", "customUser:device_count"]:
            days = ANALYTICS_WEEK.days()[-1]
            return [
                row(
                    [f"{day:%Y%m%d}", results, owned],
                    100 * share * swing(day),
                )
                for day in (days - timedelta(days=back) for back in range(84))
                if since is None or day >= since
                for owned, missed in (("1", 0.39), ("3", 0.11))
                for results, share in (("0", missed), ("4", 1 - missed))
            ]
        return None

    def read_funnel(body: dict) -> list[dict]:
        steps = [each["name"] for each in body["funnel"]["steps"]]
        title = next(
            funnel.title
            for funnel in EXAMPLE_FUNNELS
            if funnel.steps[0].label == steps[0]
        )
        return [
            row([f"{number}. {label}"], count)
            for number, (label, count) in enumerate(
                zip(steps, funnel_users.get(title, ()), strict=False), start=1
            )
        ]

    def read(body: dict) -> list[dict]:
        names = [each["name"] for each in body["dimensions"]]
        if (found := chart_rows(names)) is not None:
            return found
        periods = [
            Period(
                max(date.fromisoformat(each["startDate"]), since or date.min),
                date.fromisoformat(each["endDate"]),
            )
            if since is None or date.fromisoformat(each["endDate"]) >= since
            else None
            for each in body["dateRanges"]
        ]
        if not body["dimensions"]:
            return [
                row([each["name"]], users * swing(period.end), users * 640)
                for each, period in zip(body["dateRanges"], periods, strict=True)
                if period
            ]
        days = periods[0].days()
        if len(body["dimensions"]) == 1:
            return [
                row([f"{day:%Y%m%d}"], users / 3 * swing(day), new * swing(day))
                for day in days
            ]
        return [
            row(
                [f"{first:%Y%m%d}", f"{first + timedelta(days=after):%Y%m%d}"],
                10 * new / (1 if after == 0 else 6 + after),
            )
            for first in days
            for after in range(29)
            if first + timedelta(days=after) <= days[-1]
        ]

    return analytics.analytics(
        read,
        today,
        ANALYTICS_WEEK,
        AnalyticsConfig("0", since, **charts),
        read_funnel,
    )


def flat_week() -> dict[date, float]:
    daily = swinging(BUCKET_WEEK, base=30, slope=0.05, this_week=34)
    previous = BUCKET_WEEK.previous().days()
    total = sum(daily[day] for day in BUCKET_WEEK.days())
    for day in previous:
        daily[day] = 0
    daily[previous[0]] = total
    return daily


def listing_visitors(this_week: float) -> dict[date, float]:
    return swinging(LISTING_WEEK, base=380, slope=0.2, this_week=this_week)


def sample() -> Report:
    return Report(
        period=REPORT_WEEK,
        generated=datetime(2026, 11, 2, 8, 0),
        apps=(
            AppReport(
                "Example App",
                growth(
                    swinging(BUCKET_WEEK, 120, 0.3, 190),
                    swinging(BUCKET_WEEK, 40, 0.1, 45),
                ),
                listing(listing_visitors(520), rate=0.31),
                reviews_section(
                    swinging(REPORT_WEEK, 4, 0.01, 5),
                    4.2,
                    EXAMPLE_REVIEWS,
                    {5: 14, 4: 9, 3: 5, 2: 2, 1: 3},
                ),
                vitals_section(crash=(0.42, 0.35), anr=(0.21, 0.24)),
                crashlytics_section(98.2, 97.4, EXAMPLE_ISSUES),
                feedback_section(EXAMPLE_FEEDBACK, (5, 5, 2, 7), unhandled=6),
                admob_section(SAMPLE_UNITS[:4], "EUR"),
                replace(
                    analytics_section(480, 5),
                    new_user_flow=export_flow(date(2026, 8, 1), 5, WEEK_JOURNEYS),
                ),
            ),
            AppReport(
                "Second App",
                growth(
                    swinging(BUCKET_WEEK, 60, 0.1, 40),
                    swinging(BUCKET_WEEK, 45, 0.05, 70),
                    data_to=date(2026, 10, 22),
                ),
                listing(listing_visitors(300), rate=0.18, data_to=date(2026, 10, 15)),
                reviews_section(
                    swinging(REPORT_WEEK, 2, 0.01, 2),
                    3.1,
                    EXAMPLE_REVIEWS[1:3],
                    {5: 1, 4: 2, 3: 3, 2: 4, 1: 4},
                    uncovered=(Period(date(2026, 10, 26), date(2026, 10, 27)),),
                ),
                vitals_section(
                    crash=(1.31, 0.98), anr=(0.52, 0.44), data_to=date(2026, 10, 22)
                ),
                crashlytics_section(
                    94.1, 96.3, MANY_ISSUES, data_to=date(2026, 10, 30)
                ),
                feedback_section(
                    many_feedback(),
                    (15, 15, 20, 9),
                    unhandled=41,
                    data_to=date(2026, 10, 30),
                ),
                admob_section(
                    SAMPLE_UNITS,
                    "SEK",
                    today=date(2026, 10, 31),
                    grows=-0.003,
                    monthly_base=95000,
                ),
                replace(
                    analytics_section(
                        60,
                        6,
                        since=date(2026, 10, 19),
                        today=date(2026, 10, 31),
                        funnel_users={
                            "First run": (23, 9, 4),
                            "Following a plan": (31,),
                        },
                    ),
                    new_user_flow=export_flow(date(2026, 10, 19), 6),
                ),
            ),
            AppReport(
                "Third App",
                growth(flat_week(), swinging(BUCKET_WEEK, 20, 0.02, 20)),
                listing(listing_visitors(380), rate=0.2),
                reviews_section({}, 0),
                vitals_section(crash=(1.09, 1.4), anr=(0.3, 0.3)),
                crashlytics_section(99.1, 0, (), trend=1),
                feedback_section((), (0, 0, 3, 1), unhandled=0),
                admob_section((), "USD"),
            ),
            AppReport(
                "Sixth App",
                growth(flat_week(), swinging(BUCKET_WEEK, 20, 0.02, 20)),
                listing(listing_visitors(380), rate=0.2),
                reviews_section({}, 0),
                vitals_section(crash=(1.09, 1.4), anr=(0.3, 0.3)),
                crashlytics_section(99.1, 0, (), trend=1),
                feedback_section((), (0, 0, 3, 1), unhandled=0),
                admob_section((), "USD"),
                replace(
                    analytics_section(
                        90,
                        4,
                        charts={
                            "funnels": EXAMPLE_FUNNELS[1:],
                            "features": EXAMPLE_CHARTS["features"],
                        },
                        funnel_users={},
                    ),
                    new_user_flow=export_flow(None, 0),
                    choices=Failure(
                        "Google Analytics, How they train",
                        "400 customEvent:activity is not a valid dimension",
                    ),
                ),
            ),
            AppReport(
                "Seventh App",
                growth(flat_week(), swinging(BUCKET_WEEK, 20, 0.02, 20)),
                listing(listing_visitors(380), rate=0.2),
                reviews_section({}, 0),
                vitals_section(crash=(1.09, 1.4), anr=(0.3, 0.3)),
                crashlytics_section(99.1, 0, (), trend=1),
                feedback_section((), (0, 0, 3, 1), unhandled=0),
                admob_section((), "USD"),
                replace(
                    analytics_section(12, 1, charts={}),
                    new_user_flow=export_flow(
                        date(2026, 8, 1),
                        1,
                        OLDER_JOURNEYS,
                        every=4,
                        covered=OLDER_WEEK,
                        no_table=(NO_TABLE,),
                    ),
                ),
            ),
            AppReport(
                "Fourth App",
                Failure("Play report bucket", "403 Forbidden"),
                Failure("Play report bucket", "403 Forbidden"),
                Failure("Play reviews", "403 Forbidden"),
                Failure("Play vitals", "403 Forbidden"),
                Failure("Crashlytics", "403 Forbidden"),
                Failure("Firestore feedback", "403 Forbidden"),
                Failure("AdMob", "403 Forbidden"),
                Failure("Google Analytics", "403 Forbidden"),
            ),
            AppReport(
                "Fifth App",
                Unavailable("Play report bucket", BUCKET_WEEK),
                Unavailable("Play report bucket", LISTING_WEEK),
                Unavailable("Play reviews", REPORT_WEEK),
                Unavailable("Play vitals", VITALS_WEEK),
                Unavailable("Crashlytics", CRASHLYTICS_WEEK),
                Unavailable("Firestore feedback", FEEDBACK_WEEK),
                Unavailable("AdMob", ADMOB_WEEK),
                Unavailable("Google Analytics", ANALYTICS_WEEK),
            ),
        ),
    )


def main() -> None:
    report = sample()
    html = write(render(report), OUT_DIR)
    pages = pdf.print_pdf(
        pdf.find_chrome(None), html, OUT_DIR / "report.pdf", len(report.apps)
    )
    print(f"HTML: {html}\nPDF:  {OUT_DIR / 'report.pdf'} ({pages} pages)")


if __name__ == "__main__":
    main()
