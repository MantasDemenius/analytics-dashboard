import tempfile
import unittest
from datetime import date
from pathlib import Path

from weekly_report.config import (
    AnalyticsConfig,
    AppConfig,
    ChoicesConfig,
    ConfigError,
    FeatureConfig,
    FeaturesConfig,
    FunnelConfig,
    ReportConfig,
    ScreenGroupConfig,
    ScreensConfig,
    SearchesConfig,
    StepConfig,
    load_apps,
    load_report,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example"
EXAMPLE_ANALYTICS = AnalyticsConfig(
    property="123456789",
    since=date(2026, 1, 15),
    funnels=(
        FunnelConfig(
            "First steps",
            "new users",
            "Where do new users stop?",
            (
                StepConfig("Opened the app", event="first_open"),
                StepConfig("Looked at the list", screen="list"),
                StepConfig("Saved an item", event="item_saved"),
            ),
            from_new_users=True,
        ),
    ),
    features=FeaturesConfig(
        "What people use",
        (
            FeatureConfig("Saved an item", "item_saved"),
            FeatureConfig("Shared an item", "item_shared"),
        ),
    ),
    screens=ScreensConfig(
        "Where the time goes",
        (
            ScreenGroupConfig("List", ("list",)),
            ScreenGroupConfig("Help", ("help", "help_topic")),
        ),
    ),
    searches=SearchesConfig(
        "Searches that find nothing",
        "Do people think things are missing?",
        event="search",
        results_parameter="results",
        count_property="own_count",
        one_label="Never added any",
        more_label="Added their own",
    ),
    choices=ChoicesConfig(
        "What they make",
        "lists created",
        "Colours, split by size",
        event="list_created",
        by="colour",
        split="size",
        labels={"s": "Small", "l": "Large"},
    ),
)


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
            'property = "1"\n[analytics.choices]\ntitle = "t"\n': "analytics.choices",
            'property = "1"\n[analytics.choices]\ntitle = "t"\nwhat = "w"\n'
            'question = "q"\nevent = "e"\nby = "b"\nsplit = "s"\n'
            "labels = {a = 1}\n": "analytics.choices.labels",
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
