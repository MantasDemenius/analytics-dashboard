"""Reads `config/apps/*.toml` (one per app) and `config/report.toml`; `config.example/` shows every key."""

import re
import tomllib
from collections.abc import Iterable
from dataclasses import MISSING, dataclass, field, fields
from datetime import date, datetime
from pathlib import Path

APPS_DIR = Path("config/apps")
REPORT_CONFIG = Path("config/report.toml")
OTHER = "Other"
APP_KEYS = [
    "firebase_project",
    "firebase_app_id",
    "package",
    "play_bucket",
    "feedback_collection",
]


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class StepConfig:
    """One funnel step: the users who sent `event`, or who saw `screen`."""

    label: str
    event: str | None = None
    screen: str | None = None


@dataclass(frozen=True)
class FunnelConfig:
    title: str
    who: str
    question: str
    steps: tuple[StepConfig, ...]
    from_new_users: bool = False


@dataclass(frozen=True)
class FeatureConfig:
    label: str
    event: str


@dataclass(frozen=True)
class FeaturesConfig:
    title: str
    items: tuple[FeatureConfig, ...]


@dataclass(frozen=True)
class ScreenGroupConfig:
    label: str
    screens: tuple[str, ...]


@dataclass(frozen=True)
class ScreensConfig:
    title: str
    items: tuple[ScreenGroupConfig, ...]


@dataclass(frozen=True)
class SearchesConfig:
    title: str
    question: str
    event: str
    results_parameter: str
    count_property: str
    baseline: int
    baseline_label: str
    above_label: str


@dataclass(frozen=True)
class ChoicesConfig:
    title: str
    what: str
    question: str
    event: str
    by: str
    split: str
    split_values: tuple[str, ...]
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExportConfig:
    """Where the property's daily BigQuery export lands."""

    project: str
    dataset: str
    location: str


@dataclass(frozen=True)
class ConditionConfig:
    parameter: str
    value: str


@dataclass(frozen=True)
class PathStepConfig:
    """One thing a new user can do, told by an event or a screen. `name` is what the flow calls
    it, and steps sharing a name are one there; `done` words it as the last thing somebody did.
    `when` narrows it to events carrying a parameter value, and `count` names the parameter
    holding how many things the event was about.

    Example journeys say `journey` in place of `name`, `journey_count` with its `{count}`
    filled in when there is a count, `journey_one` for a count of 1, and mark `trouble`."""

    name: str
    done: str
    events: tuple[str, ...] = ()
    screens: tuple[str, ...] = ()
    when: ConditionConfig | None = None
    count: str | None = None
    journey: str | None = None
    journey_count: str | None = None
    journey_one: str | None = None
    trouble: bool = False


@dataclass(frozen=True)
class AnalyticsConfig:
    """The app's Analytics property and its charts; a chart without config is left out.
    `stream` is the ID of the one data stream to count, or None to count them all."""

    property: str
    since: date | None = None
    stream: str | None = None
    funnels: tuple[FunnelConfig, ...] = ()
    features: FeaturesConfig | None = None
    screens: ScreensConfig | None = None
    searches: SearchesConfig | None = None
    choices: ChoicesConfig | None = None
    export: ExportConfig | None = None
    steps: tuple[PathStepConfig, ...] = ()


@dataclass(frozen=True)
class AppConfig:
    name: str
    firebase_project: str
    firebase_app_id: str
    package: str
    play_bucket: str
    feedback_collection: str
    service_account_key: Path
    analytics: AnalyticsConfig | None = None


@dataclass(frozen=True)
class ReportConfig:
    recipient: str
    admob_publisher: str
    chrome: Path | None = None


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}; run scripts/setup_app.sh first")


def _require(data: dict, keys: list[str], path: Path) -> None:
    missing = [key for key in keys if key not in data]
    if missing:
        raise ConfigError(f"{path} is missing {', '.join(missing)}")


@dataclass(frozen=True)
class Entry:
    """A table of the app config, named by its key in errors."""

    path: Path
    key: str
    values: dict

    @classmethod
    def of(cls, path: Path, key: str, value: object, kind: type) -> Entry:
        """`value` as a table holding `kind`'s fields: all without a default, and no others."""
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: {key} must be a table")
        missing = [
            each.name
            for each in fields(kind)
            if each.default is MISSING
            and each.default_factory is MISSING
            and each.name not in value
        ]
        if missing:
            raise ConfigError(f"{path}: {key} is missing {', '.join(missing)}")
        unknown = value.keys() - {each.name for each in fields(kind)}
        if unknown:
            raise ConfigError(f"{path}: {key} has unknown {', '.join(sorted(unknown))}")
        return cls(path, key, value)

    def error(self, name: str, needed: str) -> ConfigError:
        return ConfigError(f"{self.path}: {self.key}.{name} must be {needed}")

    def text(self, name: str) -> str:
        value = self.values[name]
        if not isinstance(value, str) or not value:
            raise self.error(name, "a non-empty string")
        return value

    def texts(self, *names: str) -> dict[str, str]:
        return {name: self.text(name) for name in names}

    def number(self, name: str) -> int:
        value = self.values[name]
        if type(value) is not int:
            raise self.error(name, "a whole number without quotes")
        return value

    def strings(self, name: str) -> tuple[str, ...]:
        values = self.items(name)
        if not all(isinstance(value, str) and value for value in values):
            raise self.error(name, "a list of non-empty strings")
        return tuple(values)

    def unique(self, name: str, values: Iterable[str]) -> None:
        seen = set()
        for value in values:
            if value in seen:
                raise ConfigError(f"{self.path}: {self.key}.{name} names {value} twice")
            seen.add(value)

    def items(self, name: str) -> list:
        value = self.values[name]
        if not isinstance(value, list) or not value:
            raise self.error(name, "a non-empty list")
        return value

    def entries(self, name: str, kind: type) -> list[Entry]:
        return [
            Entry.of(self.path, f"{self.key}.{name}[{index}]", value, kind)
            for index, value in enumerate(self.items(name))
        ]

    def table(self, name: str, kind: type) -> Entry | None:
        if name not in self.values:
            return None
        return Entry.of(self.path, f"{self.key}.{name}", self.values[name], kind)


def _step(entry: Entry) -> StepConfig:
    kinds = [name for name in ("event", "screen") if name in entry.values]
    if len(kinds) != 1:
        raise ConfigError(f"{entry.path}: {entry.key} needs one of event or screen")
    return StepConfig(**entry.texts("label", *kinds))


def _funnel(entry: Entry) -> FunnelConfig:
    steps = tuple(_step(each) for each in entry.entries("steps", StepConfig))
    entry.unique("steps", (step.label for step in steps))
    from_new_users = entry.values.get("from_new_users", False)
    if not isinstance(from_new_users, bool):
        raise entry.error("from_new_users", "true or false")
    return FunnelConfig(
        steps=steps,
        from_new_users=from_new_users,
        **entry.texts("title", "who", "question"),
    )


def _features(entry: Entry) -> FeaturesConfig:
    items = tuple(
        FeatureConfig(**each.texts("label", "event"))
        for each in entry.entries("items", FeatureConfig)
    )
    entry.unique("items", (item.label for item in items))
    entry.unique("items", (item.event for item in items))
    return FeaturesConfig(entry.text("title"), items)


def _screen_group(entry: Entry) -> ScreenGroupConfig:
    return ScreenGroupConfig(entry.text("label"), entry.strings("screens"))


def _screens(entry: Entry) -> ScreensConfig:
    items = tuple(
        _screen_group(each) for each in entry.entries("items", ScreenGroupConfig)
    )
    entry.unique("items", (OTHER, *(item.label for item in items)))
    entry.unique("items", (screen for item in items for screen in item.screens))
    return ScreensConfig(entry.text("title"), items)


def _searches(entry: Entry) -> SearchesConfig:
    found = SearchesConfig(
        baseline=entry.number("baseline"),
        **entry.texts(
            *(each.name for each in fields(SearchesConfig) if each.name != "baseline")
        ),
    )
    entry.unique("above_label", (found.baseline_label, found.above_label))
    return found


def _choices(entry: Entry) -> ChoicesConfig:
    labels = entry.values.get("labels", {})
    if not isinstance(labels, dict) or not all(
        isinstance(label, str) for label in labels.values()
    ):
        raise entry.error("labels", "a table of strings")
    split_values = entry.strings("split_values")
    entry.unique("split_values", split_values)
    return ChoicesConfig(
        split_values=split_values,
        labels=labels,
        **entry.texts("title", "what", "question", "event", "by", "split"),
    )


EXPORT_NAMES = {
    "project": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
    "dataset": r"[A-Za-z0-9_]+",
    "location": r"[A-Za-z0-9-]+",
}


def _export(entry: Entry) -> ExportConfig:
    found = entry.texts(*EXPORT_NAMES)
    for name, pattern in EXPORT_NAMES.items():
        if not re.fullmatch(pattern, found[name]):
            raise entry.error(name, f"written as {pattern}")
    return ExportConfig(**found)


def _plain(entry: Entry, name: str, wording: str) -> None:
    """Refuses a wording that is printed as written and holds a brace."""
    if set("{}") & set(wording):
        raise entry.error(name, f"a wording with no braces: {wording!r}")


def _path_step(entry: Entry) -> PathStepConfig:
    sources = {
        name: entry.strings(name)
        for name in ("events", "screens")
        if name in entry.values
    }
    if not sources:
        raise ConfigError(f"{entry.path}: {entry.key} needs events or screens")
    when = entry.table("when", ConditionConfig)
    texts = entry.texts("name", "done")
    for name, wording in texts.items():
        _plain(entry, name, wording)
    optional = {
        name: entry.text(name)
        for name in ("count", "journey", "journey_count", "journey_one")
        if name in entry.values
    }
    for name, wording in optional.items():
        if name == "journey":
            _plain(entry, name, wording)
        elif name != "count" and set("{}") & set(wording.replace("{count}", "")):
            raise entry.error(
                name, f"a wording with no braces but {{count}}: {wording!r}"
            )
    if "journey_count" in optional:
        if "count" not in optional:
            raise ConfigError(
                f"{entry.path}: {entry.key}.count is needed for journey_count"
            )
        if "{count}" not in optional["journey_count"]:
            raise entry.error("journey_count", "a wording holding {count}")
    if "journey_one" in optional and "journey_count" not in optional:
        raise ConfigError(
            f"{entry.path}: {entry.key}.journey_count is needed for journey_one"
        )
    trouble = entry.values.get("trouble", False)
    if not isinstance(trouble, bool):
        raise entry.error("trouble", "true or false")
    return PathStepConfig(
        when=ConditionConfig(**when.texts("parameter", "value")) if when else None,
        trouble=trouble,
        **optional,
        **sources,
        **texts,
    )


def _path(entry: Entry) -> tuple[PathStepConfig, ...]:
    steps = tuple(_path_step(each) for each in entry.entries("steps", PathStepConfig))
    entry.unique(
        "steps",
        (done for done, _ in dict.fromkeys((step.done, step.name) for step in steps)),
    )
    entry.unique(
        "steps",
        (
            f"{kind} {source}"
            + (f" when {step.when.parameter} is {step.when.value}" if step.when else "")
            for step in steps
            for kind, sources in (("event", step.events), ("screen", step.screens))
            for source in sources
        ),
    )
    return steps


def _analytics(value: object, path: Path) -> AnalyticsConfig:
    entry = Entry.of(path, "analytics", value, AnalyticsConfig)
    since = entry.values.get("since")
    if since is not None and (
        not isinstance(since, date) or isinstance(since, datetime)
    ):
        raise entry.error("since", "a date written as YYYY-MM-DD without quotes")
    funnels = (
        entry.entries("funnels", FunnelConfig) if "funnels" in entry.values else []
    )
    charts = {
        name: build(table)
        for name, kind, build in (
            ("features", FeaturesConfig, _features),
            ("screens", ScreensConfig, _screens),
            ("searches", SearchesConfig, _searches),
            ("choices", ChoicesConfig, _choices),
        )
        if (table := entry.table(name, kind))
    }
    export = entry.table("export", ExportConfig)
    if export or "steps" in entry.values:
        missing = [name for name in ("export", "steps") if name not in entry.values]
        if missing:
            raise ConfigError(f"{path}: analytics is missing {missing[0]}")
        charts |= {"export": _export(export), "steps": _path(entry)}
    return AnalyticsConfig(
        entry.text("property"),
        since,
        entry.text("stream") if "stream" in entry.values else None,
        tuple(_funnel(each) for each in funnels),
        **charts,
    )


def load_apps(apps_dir: Path = APPS_DIR) -> list[AppConfig]:
    paths = sorted(apps_dir.glob("*.toml"))
    if not paths:
        raise ConfigError(f"no app config in {apps_dir}; run scripts/setup_app.sh APP")
    apps = []
    for path in paths:
        data = _read(path)
        _require(data, ["service_account_key", *APP_KEYS], path)
        unknown = data.keys() - {"service_account_key", "analytics", *APP_KEYS}
        if unknown:
            raise ConfigError(f"{path} has unknown {', '.join(sorted(unknown))}")
        apps.append(
            AppConfig(
                name=path.stem,
                service_account_key=Path(data["service_account_key"]),
                analytics=(
                    _analytics(data["analytics"], path) if "analytics" in data else None
                ),
                **{key: data[key] for key in APP_KEYS},
            )
        )
    return apps


def load_report(path: Path = REPORT_CONFIG) -> ReportConfig:
    data = _read(path)
    _require(data, ["recipient", "admob_publisher"], path)
    chrome = data.get("chrome")
    return ReportConfig(
        recipient=data["recipient"],
        admob_publisher=data["admob_publisher"],
        chrome=Path(chrome) if chrome else None,
    )
