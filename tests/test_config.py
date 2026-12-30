import tempfile
import unittest
from datetime import date
from pathlib import Path

from weekly_report.config import (
    AnalyticsConfig,
    AppConfig,
    ChoicesConfig,
    ConditionConfig,
    ConfigError,
    ExportConfig,
    FeatureConfig,
    FeaturesConfig,
    FunnelConfig,
    PathStepConfig,
    ReportConfig,
    ScreenGroupConfig,
    ScreensConfig,
    SearchesConfig,
    StepConfig,
    load_apps,
    load_report,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example"
EXAMPLE_PATH = (
    PathStepConfig("Find a route", "Looked for a route", events=("route_search",)),
    PathStepConfig(
        "Find a route",
        "Found no route",
        events=("route_search",),
        when=ConditionConfig("matches", "0"),
        journey="Find a route (none found)",
        trouble=True,
    ),
    PathStepConfig(
        "Share a route",
        "Shared a route",
        events=("route_shared",),
        count="routes",
        journey_count="Share {count} routes",
        journey_one="Share 1 route",
    ),
    PathStepConfig("Plan a week", "Looked at plans", screens=("plans", "plan_week")),
)
EXAMPLE_ANALYTICS = AnalyticsConfig(
    property="123456789",
    since=date(2026, 1, 15),
    stream="1234567890",
    funnels=(
        FunnelConfig(
            "First run",
            "new runners",
            "Where do new runners give up?",
            (
                StepConfig("Installed", event="first_open"),
                StepConfig("Looked at the map", screen="map"),
                StepConfig("Finished a run", event="run_finished"),
            ),
            from_new_users=True,
        ),
    ),
    features=FeaturesConfig(
        "What runners use",
        (
            FeatureConfig("Finished a run", "run_finished"),
            FeatureConfig("Shared a route", "route_shared"),
        ),
    ),
    screens=ScreensConfig(
        "Where the minutes go",
        (
            ScreenGroupConfig("Map", ("map",)),
            ScreenGroupConfig("Plans", ("plans", "plan_week")),
        ),
    ),
    searches=SearchesConfig(
        "Route searches with no route",
        "Is an area missing?",
        event="route_search",
        results_parameter="matches",
        count_property="device_count",
        baseline=1,
        baseline_label="Phone only",
        above_label="With a watch",
    ),
    choices=ChoicesConfig(
        "How they train",
        "runs saved",
        "Activities, split by ground",
        event="run_saved",
        by="activity",
        split="ground",
        split_values=("road", "trail"),
        labels={"road": "Road", "trail": "Trail"},
    ),
    export=ExportConfig("myapp-12345", "analytics_123456789", "US"),
    steps=EXAMPLE_PATH,
)


SEARCHES = (
    '[analytics.searches]\ntitle = "t"\nquestion = "q"\nevent = "e"\n'
    'results_parameter = "r"\ncount_property = "c"\n'
    'baseline_label = "Base"\nabove_label = "Above"\n'
)
CHOICE = (
    '[analytics.choices]\ntitle = "t"\nwhat = "w"\nquestion = "q"\n'
    'event = "e"\nby = "b"\nsplit = "s"\n'
)


EXPORT = (
    '[analytics.export]\nproject = "myapp-12345"\ndataset = "analytics_1"\n'
    'location = "US"\n'
)


def path_step(
    done: str = "Did it", rest: str = 'events = ["e"]', name: str = "n"
) -> str:
    return f'[[analytics.steps]]\nname = "{name}"\ndone = "{done}"\n{rest}\n'


class ExampleConfigTest(unittest.TestCase):
    def test_the_example_app_config_loads(self):
        self.assertEqual(
            load_apps(EXAMPLE / "apps"),
            [
                AppConfig(
                    name="myapp",
                    firebase_project="myapp-12345",
                    firebase_app_id="1:123456789012:android:0123456789abcdef",
                    package="com.example.myapp",
                    play_bucket="pubsite_prod_rev_01234567890123456789",
                    feedback_collection="feedback",
                    service_account_key=Path("config/apps/myapp-service-account.json"),
                    analytics=EXAMPLE_ANALYTICS,
                )
            ],
        )

    def test_the_example_report_config_loads_without_a_chrome_override(self):
        self.assertEqual(
            load_report(EXAMPLE / "report.toml"),
            ReportConfig(
                recipient="author@example.com",
                admob_publisher="pub-XXXXXXXXXXXXXXXX",
                chrome=None,
            ),
        )


class LoadAppsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.apps = Path(self.directory.name)

    def write_app(self, name: str, text: str) -> None:
        (self.apps / f"{name}.toml").write_text(text, encoding="utf-8")

    def example_text(self) -> str:
        return (EXAMPLE / "apps" / "myapp.toml").read_text(encoding="utf-8")

    def test_every_app_file_loads_in_name_order(self):
        self.write_app("second", self.example_text())
        self.write_app("first", self.example_text())
        self.assertEqual(
            [app.name for app in load_apps(self.apps)], ["first", "second"]
        )

    def test_files_other_than_toml_are_ignored(self):
        self.write_app("first", self.example_text())
        (self.apps / "first.env").write_text("PACKAGE=x", encoding="utf-8")
        self.assertEqual([app.name for app in load_apps(self.apps)], ["first"])

    def test_a_missing_key_names_the_key_and_the_file(self):
        self.write_app("first", self.example_text().replace("play_bucket", "#"))
        with self.assertRaises(ConfigError) as raised:
            load_apps(self.apps)
        self.assertIn("play_bucket", str(raised.exception))
        self.assertIn("first.toml", str(raised.exception))

    def test_analytics_is_optional(self):
        self.write_app("first", self.without_analytics())
        [app] = load_apps(self.apps)
        self.assertIsNone(app.analytics)

    def without_analytics(self) -> str:
        return self.example_text().split("[analytics]")[0]

    def load_analytics(self, text: str) -> AnalyticsConfig:
        self.write_app("first", self.without_analytics() + text)
        [app] = load_apps(self.apps)
        return app.analytics

    def test_every_chart_is_optional(self):
        self.assertEqual(
            self.load_analytics('[analytics]\nproperty = "1"\n'),
            AnalyticsConfig("1"),
        )

    def test_a_stream_without_quotes_is_refused(self):
        self.assertIn("analytics.stream", self.refused("stream = 1234567890\n"))

    def refused(self, text: str) -> str:
        with self.assertRaises(ConfigError) as raised:
            self.load_analytics('[analytics]\nproperty = "1"\n' + text)
        return str(raised.exception)

    def test_a_screen_in_two_places_is_refused_by_name(self):
        screens = '[analytics.screens]\ntitle = "t"\nitems = ['
        for items in (
            '{label = "a", screens = ["map"]}, {label = "b", screens = ["map"]}]\n',
            '{label = "a", screens = ["map", "map"]}]\n',
        ):
            self.assertIn("map twice", self.refused(screens + items))

    def test_a_feature_event_named_twice_is_refused(self):
        text = (
            '[analytics.features]\ntitle = "t"\n'
            'items = [{label = "a", event = "e"}, {label = "b", event = "e"}]\n'
        )
        self.assertIn("e twice", self.refused(text))

    def test_a_label_used_twice_in_one_chart_is_refused(self):
        cases = (
            (
                '[analytics.features]\ntitle = "t"\n'
                'items = [{label = "Same", event = "a"}, {label = "Same", event = "b"}]\n'
            ),
            (
                '[analytics.screens]\ntitle = "t"\n'
                'items = [{label = "Same", screens = ["a"]},'
                ' {label = "Same", screens = ["b"]}]\n'
            ),
            (
                '[[analytics.funnels]]\ntitle = "t"\nwho = "w"\nquestion = "q"\n'
                'steps = [{label = "Same", event = "a"}, {label = "Same", event = "b"}]\n'
            ),
            SEARCHES.replace("Above", "Same").replace("Base", "Same")
            + "baseline = 1\n",
            (
                '[analytics.screens]\ntitle = "t"\n'
                'items = [{label = "Other", screens = ["a"]}]\n'
            ),
        )
        for text in cases:
            with self.subTest(text):
                self.assertIn("twice", self.refused(text))

    def test_an_unknown_top_level_key_is_refused_by_name(self):
        self.write_app("first", 'analytics_property = "1"\n' + self.example_text())
        with self.assertRaises(ConfigError) as raised:
            load_apps(self.apps)
        self.assertIn("analytics_property", str(raised.exception))
        self.assertIn("first.toml", str(raised.exception))

    def test_one_event_may_tell_two_steps_apart_by_its_condition(self):
        found = self.load_analytics(
            '[analytics]\nproperty = "1"\n'
            + EXPORT
            + path_step()
            + path_step(
                "Missed", 'events = ["e"]\nwhen = {parameter = "p", value = "0"}'
            )
        )
        self.assertEqual(
            found.steps,
            (
                PathStepConfig("n", "Did it", events=("e",)),
                PathStepConfig(
                    "n", "Missed", events=("e",), when=ConditionConfig("p", "0")
                ),
            ),
        )
        self.assertEqual(found.export, ExportConfig("myapp-12345", "analytics_1", "US"))

    def test_tables_of_one_name_may_share_done_and_word_journeys_apart(self):
        found = self.load_analytics(
            '[analytics]\nproperty = "1"\n'
            + EXPORT
            + path_step(
                rest='events = ["e"]\ncount = "c"\njourney = "Ran"\n'
                'journey_count = "Ran {count} km"\njourney_one = "Ran 1 km"'
            )
            + path_step(rest='events = ["f"]\ntrouble = true')
        )
        self.assertEqual(
            found.steps,
            (
                PathStepConfig(
                    "n",
                    "Did it",
                    events=("e",),
                    count="c",
                    journey="Ran",
                    journey_count="Ran {count} km",
                    journey_one="Ran 1 km",
                ),
                PathStepConfig("n", "Did it", events=("f",), trouble=True),
            ),
        )

    def test_a_bad_export_or_step_is_refused_by_name(self):
        condition = 'events = ["e"]\nwhen = {parameter = "p", value = "0"}'
        cases = {
            path_step(): "missing export",
            EXPORT: "missing steps",
            EXPORT.replace("myapp-12345", "my`app") + path_step(): "export.project",
            EXPORT.replace("analytics_1", "a.b") + path_step(): "export.dataset",
            EXPORT.replace('"US"', '"U S"') + path_step(): "export.location",
            EXPORT.replace('location = "US"\n', "") + path_step(): "location",
            EXPORT + path_step(rest=""): "events or screens",
            EXPORT + path_step(rest="events = []"): "steps[0].events",
            EXPORT + path_step(rest='events = ["e"]\ncolour = 1'): "colour",
            EXPORT + path_step(rest='events = ["e"]\ncount = 1'): "count",
            EXPORT + path_step(rest='events = ["e"]\nwhen = {parameter = "p"}'): (
                "missing value"
            ),
            EXPORT + path_step("a") + path_step("b"): "event e twice",
            EXPORT + path_step("a", condition) + path_step("b", condition): (
                "event e when p is 0 twice"
            ),
            EXPORT + path_step(rest='screens = ["s", "s"]'): "screen s twice",
            EXPORT
            + path_step()
            + path_step(rest='events = ["f"]').replace('"n"', '"m"'): "Did it twice",
            EXPORT + path_step(rest='events = ["e"]\njourney = 1'): "journey",
            EXPORT + path_step(rest='events = ["e"]\ntrouble = "yes"'): "trouble",
            EXPORT + path_step(rest='events = ["e"]\njourney_count = "{count} km"'): (
                "steps[0].count"
            ),
            EXPORT
            + path_step(rest='events = ["e"]\ncount = "c"\njourney_count = "km"'): (
                "steps[0].journey_count"
            ),
            EXPORT
            + path_step(rest='events = ["e"]\ncount = "c"\njourney_one = "1 km"'): (
                "steps[0].journey_count"
            ),
        }
        for text, named in cases.items():
            with self.subTest(named):
                self.assertIn(named, self.refused(text))

    def test_a_stray_brace_or_placeholder_is_refused_with_its_text(self):
        counted = 'events = ["e"]\ncount = "c"\n'
        cases = (
            ("journey_count", "A {count} {total} }", counted),
            ("journey_count", "{count} km }", counted),
            (
                "journey_one",
                "1 {total}",
                counted + 'journey_count = "{count} km"\n',
            ),
            ("journey", "Ran {count}", 'events = ["e"]\n'),
        )
        for key, wording, rest in cases:
            with self.subTest(wording):
                found = self.refused(
                    EXPORT + path_step(rest=f'{rest}{key} = "{wording}"')
                )
                self.assertIn(f"steps[0].{key}", found)
                self.assertIn(wording, found)
                self.assertIn(".toml", found)
        for key in ("name", "done"):
            with self.subTest(key):
                text = path_step(**{key: "Ran {count}"})
                self.assertIn("Ran {count}", self.refused(EXPORT + text))

    def test_a_bad_chart_entry_names_the_file_and_the_key(self):
        funnel = '[[analytics.funnels]]\ntitle = "t"\nwho = "w"\nquestion = "q"\n'
        cases = {
            "": "property",
            "property = 1\n": "analytics.property",
            'property = "1"\nsince = "2026-01-15"\n': "analytics.since",
            'property = "1"\nfunel = 1\n': "funel",
            'property = "1"\nfunnels = 1\n': "analytics.funnels",
            'property = "1"\n' + funnel: "steps",
            'property = "1"\n' + funnel + "steps = []\n": "analytics.funnels[0].steps",
            'property = "1"\n' + funnel + 'steps = [{label = "a"}]\n': (
                "analytics.funnels[0].steps[0]"
            ),
            'property = "1"\n'
            + funnel
            + 'steps = [{label = "a", event = "e", screen = "s"}]\n': "screen",
            'property = "1"\n'
            + funnel
            + 'from_new_users = "yes"\nsteps = [{label = "a", event = "e"}]\n': (
                "from_new_users"
            ),
            'property = "1"\n[analytics.features]\ntitle = "t"\n': "items",
            'property = "1"\n[analytics.features]\ntitle = "t"\n'
            'items = [{label = "a"}]\n': "analytics.features.items[0] is missing event",
            'property = "1"\n[analytics.screens]\ntitle = "t"\n'
            'items = [{label = "a", screens = "x"}]\n': "screens",
            'property = "1"\n[analytics.searches]\ntitle = "t"\n': "question",
            'property = "1"\n' + SEARCHES + 'baseline = "1"\n': (
                "analytics.searches.baseline"
            ),
            'property = "1"\n[analytics.choices]\ntitle = "t"\n': "analytics.choices",
            'property = "1"\n' + CHOICE + 'split_values = "a"\n': "split_values",
            'property = "1"\n' + CHOICE + 'split_values = ["a", "a"]\n': "a twice",
            'property = "1"\n' + CHOICE + 'split_values = ["a"]\nlabels = {a = 1}\n': (
                "analytics.choices.labels"
            ),
        }
        for text, named in cases.items():
            with self.subTest(named):
                with self.assertRaises(ConfigError) as raised:
                    self.load_analytics("[analytics]\n" + text)
                self.assertIn("first.toml", str(raised.exception))
                self.assertIn(named, str(raised.exception))

    def test_no_app_files_is_an_error(self):
        with self.assertRaises(ConfigError) as raised:
            load_apps(self.apps)
        self.assertIn("setup_app.sh", str(raised.exception))


class LoadReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "report.toml"

    def test_a_chrome_override_is_a_path(self):
        self.path.write_text(
            'recipient = "a@example.com"\nadmob_publisher = "pub-0"\n'
            'chrome = "D:/Apps/Chrome/chrome.exe"\n',
            encoding="utf-8",
        )
        self.assertEqual(
            load_report(self.path).chrome, Path("D:/Apps/Chrome/chrome.exe")
        )

    def test_a_missing_recipient_is_named(self):
        self.path.write_text('admob_publisher = "pub-0"\n', encoding="utf-8")
        with self.assertRaises(ConfigError) as raised:
            load_report(self.path)
        self.assertIn("recipient", str(raised.exception))

    def test_a_missing_file_is_named(self):
        with self.assertRaises(ConfigError) as raised:
            load_report(self.path)
        self.assertIn("report.toml", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
