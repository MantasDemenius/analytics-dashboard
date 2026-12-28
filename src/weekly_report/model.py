"""Plain data the sources produce and the template reads."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from enum import Enum

from weekly_report.periods import TREND_PERIODS, Coverage, Period


@dataclass(frozen=True)
class Point:
    day: date
    value: float


@dataclass(frozen=True)
class Metric:
    """A number for a range and for the range before cut to the same days.

    `series` holds the covered days; `trend` holds the same measure for 12 periods of the
    range's length, oldest first, each dated by the day its period starts. `comparable` is
    False when `previous` stands for no data at all rather than for a value of zero.
    """

    value: float
    previous: float
    series: tuple[Point, ...] = ()
    trend: tuple[Point, ...] = ()
    comparable: bool = True

    @classmethod
    def summed(cls, daily: dict[date, float], coverage: Coverage) -> Metric:
        """Totals of `daily`, a missing day counting as zero."""
        covered = coverage.covered
        days = covered.length

        def total(period: Period) -> float:
            return sum(daily.get(day, 0) for day in period.cut(days).days())

        return cls(
            value=total(coverage.period),
            previous=total(coverage.period.previous()),
            series=tuple(Point(day, daily.get(day, 0)) for day in covered.days()),
            trend=tuple(
                Point(period.start, total(period))
                for period in coverage.period.trailing(TREND_PERIODS)
            ),
        )

    @classmethod
    def level(
        cls, level_on: Callable[[date], float | None], coverage: Coverage
    ) -> Metric:
        """The level on the last covered day, one period earlier, and at each period's end.

        `level_on` gives None for a day it has no data for, which reads as zero but, for the
        period before the range, leaves the metric not comparable.
        """
        period = coverage.period
        days = coverage.covered.length

        def at_end(of: Period) -> float | None:
            return level_on(of.cut(days).end)

        before = at_end(period.previous())
        return cls(
            value=at_end(period) or 0.0,
            previous=before or 0.0,
            trend=tuple(
                Point(each.start, at_end(each) or 0.0)
                for each in period.trailing(TREND_PERIODS)
            ),
            comparable=before is not None,
        )

    @classmethod
    def ratio(cls, part: Metric, whole: Metric, per: float = 100) -> Metric:
        """`part` per `per` of `whole` (a percent by default), from their sums, never an average of daily ratios."""

        def percent(numerator: float, denominator: float) -> float:
            return numerator / denominator * per if denominator else 0.0

        return cls(
            value=percent(part.value, whole.value),
            previous=percent(part.previous, whole.previous),
            trend=tuple(
                Point(each.day, percent(each.value, total.value))
                for each, total in zip(part.trend, whole.trend, strict=True)
            ),
        )

    @property
    def change(self) -> float:
        return self.value - self.previous

    @property
    def percent_change(self) -> float | None:
        if self.previous == 0:
            return None
        return self.change / abs(self.previous) * 100


@dataclass(frozen=True)
class Failure:
    """A section whose source failed; the report shows the error in its place."""

    source: str
    error: str


@dataclass(frozen=True)
class Unavailable:
    """A section whose source holds nothing for the range; shown as such, not a problem."""

    source: str
    period: Period


@dataclass(frozen=True)
class Growth:
    coverage: Coverage
    installs: Metric
    uninstalls: Metric
    net: Metric


@dataclass(frozen=True)
class Listing:
    coverage: Coverage
    visitors: Metric
    acquisitions: Metric
    conversion: Metric


class Label(Enum):
    NEW = "new"
    EDITED = "edited"
    NEW_OR_EDITED = "new or edited"


@dataclass(frozen=True)
class Review:
    """One review card. `text` is the English translation when there is one, shown above
    `original_text`; `language` is set only on a review the Reviews API did not return."""

    stars: int
    title: str
    text: str
    original_text: str | None
    language: str | None
    label: Label
    at: datetime
    reply: str | None

    @property
    def replied(self) -> bool:
        return self.reply is not None


@dataclass(frozen=True)
class Reviews:
    """The ratings and reviews of a range.

    `store_rating` is the 28 day average rating as of each period's last day. `uncovered`
    holds the days neither the Reviews API nor the reviews report can account for.
    """

    coverage: Coverage
    store_rating: Metric
    new_ratings: Metric
    new_average: Metric
    breakdown: dict[int, int]
    reviews: tuple[Review, ...]
    uncovered: tuple[Period, ...] = ()


CRASH_THRESHOLD = 1.09
ANR_THRESHOLD = 0.47


@dataclass(frozen=True)
class Vitals:
    """User-perceived crash and ANR rate as 28 day user weighted percents, each a level.

    Play's bad behaviour thresholds for them are `CRASH_THRESHOLD` and `ANR_THRESHOLD`.
    """

    coverage: Coverage
    crash_rate: Metric
    anr_rate: Metric


class Signal(Enum):
    """What Crashlytics' analyzer says about an issue; the order is the order a card shows them."""

    FRESH = "New"
    REGRESSED = "Regressed"
    EARLY = "Early"
    REPETITIVE = "Repetitive"


class ErrorKind(Enum):
    FATAL = "Crash"
    NON_FATAL = "Non-fatal"
    ANR = "ANR"


class IssueState(Enum):
    OPEN = "Open"
    CLOSED = "Closed"
    MUTED = "Muted"


@dataclass(frozen=True)
class Issue:
    """One Crashlytics issue, its counts being those of the range."""

    title: str
    subtitle: str
    kind: ErrorKind
    state: IssueState
    signals: tuple[Signal, ...]
    users: int
    events: int
    first_seen_version: str | None
    link: str | None

    @property
    def needs_attention(self) -> bool:
        return Signal.FRESH in self.signals or Signal.REGRESSED in self.signals


@dataclass(frozen=True)
class Crashlytics:
    """Crash free users over the range and every issue, new and regressed first.

    `crash_free` is a percent of the range's users; 0 means Crashlytics counted none, and a
    `previous` of 0 means the range before it lies past the 90 days Crashlytics keeps.
    """

    coverage: Coverage
    crash_free: Metric
    issues: tuple[Issue, ...]


class ReportKind(Enum):
    BUG = "Bug"
    FEEDBACK = "Feedback"


@dataclass(frozen=True)
class UserReport:
    """One report a user sent from the app. `at` is UTC.

    A bug carries `android_version`, `error`, and the reporter's `email` and `app_id`, which
    the printed PDF leaves out; feedback carries `rating` and `liked`. Anything the user left
    out is None, and an empty `message` is allowed.
    """

    kind: ReportKind
    at: datetime
    app_version: str
    message: str
    android_version: str | None
    error: str | None
    email: str | None
    app_id: str | None
    rating: int | None
    liked: tuple[str, ...]


@dataclass(frozen=True)
class Feedback:
    """Every report created in the range, newest first, and what is still unhandled.

    `bugs` and `suggestions` count the range's reports of each kind and `new` counts both;
    `unhandled` is the count of reports not yet marked handled, whenever they were made.
    """

    coverage: Coverage
    new: Metric
    bugs: Metric
    suggestions: Metric
    unhandled: int
    reports: tuple[UserReport, ...]


@dataclass(frozen=True)
class AdUnit:
    """One ad unit's earnings in the account currency, impressions and eCPM, over the days
    the whole account's report covers, a day without a row counting as zero."""

    name: str
    formats: tuple[str, ...]
    earnings: Metric
    impressions: Metric
    ecpm: Metric


@dataclass(frozen=True)
class AdMob:
    """The AdMob account's earnings in `currency`, in total and per ad unit.

    `ecpm` is earnings per 1000 impressions from the sums, never an average of daily values.
    `monthly` holds the earnings of the last complete calendar months, each dated by its first
    day, oldest first.
    """

    coverage: Coverage
    currency: str
    earnings: Metric
    impressions: Metric
    ecpm: Metric
    units: tuple[AdUnit, ...]
    monthly: tuple[Point, ...]


@dataclass(frozen=True)
class Retention:
    """Of `users` new users whose `day`th day after their first is over, those active on it.

    `too_early` says that no such day can have been measured yet."""

    day: int
    users: float
    returned: float
    too_early: bool = False

    @property
    def percent(self) -> float | None:
        return self.returned / self.users * 100 if self.users else None


@dataclass(frozen=True)
class FunnelStep:
    """`percent` is of the first step's users; `lost` is the percent of these who did not reach
    the next step, 0 when there is nobody here and None for the last step."""

    label: str
    users: float
    percent: float
    lost: float | None


@dataclass(frozen=True)
class Funnel:
    title: str
    who: str
    question: str
    steps: tuple[FunnelStep, ...]
    period: Period
    includes_updates: bool = False

    @property
    def empty(self) -> bool:
        return not any(step.users for step in self.steps)


@dataclass(frozen=True)
class Share:
    """A percent and its change in points, None when the period before was not measured."""

    label: str
    percent: float
    change: float | None


@dataclass(frozen=True)
class Shares:
    title: str
    items: tuple[Share, ...]


@dataclass(frozen=True)
class SearchMisses:
    """Per group of users, the percent of searches that found nothing in each period starting
    on `starts`; None where the group made no search."""

    title: str
    question: str
    starts: tuple[date, ...]
    groups: tuple[tuple[str, tuple[float | None, ...]], ...]

    @property
    def empty(self) -> bool:
        return all(value is None for _, values in self.groups for value in values)


@dataclass(frozen=True)
class Choices:
    """Counts per category over `period`, the most frequent first, in one layer per split
    value in the configured order."""

    title: str
    what: str
    question: str
    categories: tuple[str, ...]
    splits: tuple[tuple[str, tuple[float, ...]], ...]
    period: Period


BACK_DAYS = 14
DRAWN_STEPS = 4


@dataclass(frozen=True)
class Step:
    """A configured step somebody took, `kind` being its place in the config, and `count` the
    number its event carried, when the config names one."""

    kind: int
    count: int | None = None


@dataclass(frozen=True)
class NewUser:
    """What one new user did, with nothing that says who: the day of their first open, how many
    days later their next session began, the first session's length and its steps in order.

    `back_day` is 0 for a later session on the same day and None for no later session."""

    first_day: date
    back_day: int | None
    seconds: int
    steps: tuple[Step, ...] = ()

    @property
    def came_back(self) -> bool:
        return self.back_day is not None and self.back_day <= BACK_DAYS


@dataclass(frozen=True)
class Link:
    """Users going from the node of `source` in `column` to that of `target` in the next one."""

    column: int
    source: str | None
    target: str | None
    users: int


@dataclass(frozen=True)
class FirstSession:
    """`missing` days of `period` have no table."""

    period: Period
    users: int
    links: tuple[Link, ...]
    missing: int = 0


@dataclass(frozen=True)
class Compared:
    """How many of those who came back and of those who did not took one step."""

    label: str
    back: int
    gone: int


@dataclass(frozen=True)
class LastSteps:
    """Of `new_users` first seen in `period`, the `never_back` who did not return, counted in
    `bars` by the last thing they did.

    `days` of the period have a table. `missing` days have none, from its start to the last day
    read, and `left_out` new users are not counted because one of those is among their days to
    come back.

    `compared` counts the steps of all `new_users`, `unshown` naming those left out of it."""

    period: Period
    new_users: int
    never_back: int
    bars: tuple[tuple[str, int], ...]
    days: int = 0
    missing: int = 0
    left_out: int = 0
    compared: tuple[Compared, ...] = ()
    unshown: tuple[str, ...] = ()


class Ending(Enum):
    CAME_BACK = "came back"
    LEFT = "left"
    NOT_YET = "not yet"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Chip:
    label: str
    trouble: bool = False


@dataclass(frozen=True)
class Journey:
    """One new user's first session as the page shows it, with nothing that says who or when.

    `minutes` is 0 for under one minute, and `chips` holds the first of the `steps` taken."""

    minutes: int
    steps: int
    chips: tuple[Chip, ...]
    ending: Ending
    back_day: int | None = None

    @property
    def more(self) -> int:
        return max(self.steps - len(self.chips), 0)


@dataclass(frozen=True)
class Journeys:
    """Some of the `new_users` of `period`, `missing` of whose days have no table."""

    period: Period
    journeys: tuple[Journey, ...]
    new_users: int
    missing: int = 0


@dataclass(frozen=True)
class NewUserFlow:
    """The charts from the export. Both are None while there is nothing to draw them from, and
    `last_steps` also while nobody's days to come back are complete.

    `data_from` is the oldest day with a table, `shows_from` the day the export has to reach for
    `last_steps` to show, when one can be told. `missing_dataset` names a dataset that is not
    there, and `not_held_until` the end of a report range older than every table. `journeys` is
    None when no table falls in the report's range."""

    first_session: FirstSession | None = None
    last_steps: LastSteps | None = None
    data_from: date | None = None
    shows_from: date | None = None
    missing_dataset: str | None = None
    not_held_until: date | None = None
    journeys: Journeys | None = None


@dataclass(frozen=True)
class Analytics:
    """Who uses the app, how long, and whether new users come back.

    `new` holds the new users per day and `returning` everyone else active that day.
    `next_day` is a level: the percent of 28 days of new users who came back the day after, or
    None when there was nobody to count.
    `retention` covers 12 weeks of new users per day counted. The flags say that new users
    may still hold existing ones who updated to the app's first version with Analytics.
    A chart the app's config leaves out is empty or None; one whose report failed is a
    Failure.
    """

    coverage: Coverage
    active: Metric
    new: Metric
    returning: tuple[Point, ...]
    next_day: Metric | None
    minutes: Metric
    retention: tuple[Retention, ...]
    new_includes_updates: bool = False
    next_day_includes_updates: bool = False
    retention_includes_updates: bool = False
    funnels: tuple[Funnel | Failure, ...] = ()
    features: Shares | Failure | None = None
    screens: Shares | Failure | None = None
    searches: SearchMisses | Failure | None = None
    choices: Choices | Failure | None = None
    new_user_flow: NewUserFlow | Failure | None = None

    def failures(self) -> list[Failure]:
        charts = (
            *self.funnels,
            self.features,
            self.screens,
            self.searches,
            self.choices,
            self.new_user_flow,
        )
        return [chart for chart in charts if isinstance(chart, Failure)]


@dataclass(frozen=True)
class AppReport:
    """One app's sections. Every field after `app` is a section or the Failure that replaced it;
    `analytics` is None for an app that has none."""

    app: str
    growth: Growth | Unavailable | Failure
    listing: Listing | Unavailable | Failure
    reviews: Reviews | Unavailable | Failure
    vitals: Vitals | Unavailable | Failure
    crashlytics: Crashlytics | Unavailable | Failure
    feedback: Feedback | Unavailable | Failure
    admob: AdMob | Unavailable | Failure
    analytics: Analytics | Unavailable | Failure | None = None

    def failures(self) -> list[Failure]:
        sections = (getattr(self, f.name) for f in fields(self) if f.name != "app")
        found = []
        for section in sections:
            if isinstance(section, Failure):
                found.append(section)
            elif isinstance(section, Analytics):
                found.extend(section.failures())
        return found


@dataclass(frozen=True)
class Report:
    period: Period
    apps: tuple[AppReport, ...]
    generated: datetime = field(default_factory=datetime.now)

    @property
    def problems(self) -> list[tuple[str, Failure]]:
        return [(app.app, failure) for app in self.apps for failure in app.failures()]
