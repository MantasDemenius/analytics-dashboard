import contextlib
import io
import logging
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from render_fixtures import analytics, app, part, report

from weekly_report import __main__ as cli
from weekly_report.config import (
    AnalyticsConfig,
    AppConfig,
    ExportConfig,
    PathStepConfig,
    ReportConfig,
)
from weekly_report.periods import Coverage, Period
from weekly_report.sources import analytics as source
from weekly_report.sources.analytics_export import ExportReader

WEEK = Period(date(2027, 3, 22), date(2027, 3, 28))
TODAY = date(2027, 3, 29)
FIRST_DAY = "20270324"
STEPS = (
    PathStepConfig("Zigzag", "Zigzagged", events=("zig",), journey="Zigzag-journey"),
)
CONFIG = AnalyticsConfig(
    "1", export=ExportConfig("myapp-12345", "analytics_1", "US"), steps=STEPS
)
SECRETS = (
    "SECRET-user-id",
    "SECRET-device",
    "SECRET-country",
    "1803456789000000",
)


def cell(value):
    return {"v": value}


def row(first: str = FIRST_DAY, *extra: str) -> dict:
    step = cell({"f": [cell("0"), cell(None)], "user_pseudo_id": SECRETS[0]})
    return {
        "f": [cell(first), cell(None), cell("240"), cell([step]), *map(cell, extra)],
        "user_pseudo_id": SECRETS[0],
        "device": SECRETS[1],
        "geo": SECRETS[2],
        "event_timestamp": SECRETS[3],
    }


class PrivacyTest(unittest.TestCase):
    def run_report(self, rows: list[dict]) -> tuple[str, str, dict[str, str]]:
        """Runs the command line over `rows` in an empty folder: what it printed, the page, and
        every other file it left."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        tables = Period(date(2027, 1, 1), WEEK.end).days()
        read = ExportReader(lambda: tables, lambda body: rows)

        def built(*args):
            section = source.with_export(
                analytics(coverage=Coverage(WEEK)),
                CONFIG,
                lambda: read,
                TODAY,
                "first",
            )
            return report(app("first", analytics_section=section))

        printed = io.StringIO()
        before = Path.cwd()
        handlers = logging.root.handlers[:]
        logging.root.handlers = []
        os.chdir(folder)
        try:
            with (
                patch.object(
                    cli, "load_report", return_value=ReportConfig("a@b.c", "p")
                ),
                patch.object(cli, "load_apps", return_value=[AppConfig]),
                patch.object(cli, "build_report", built),
                patch.object(cli, "use_utf8_output"),
                contextlib.redirect_stdout(printed),
                contextlib.redirect_stderr(printed),
                self.assertRaises(SystemExit),
            ):
                cli.main(["--no-open"])
        finally:
            for handler in logging.root.handlers:
                handler.close()
            logging.root.handlers = handlers
            os.chdir(before)
        files = {
            path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
            for path in folder.rglob("*")
            if path.is_file()
        }
        return printed.getvalue(), files.pop("out/report.html"), files

    def assert_nowhere(self, words, *texts: str):
        for word in words:
            for each in texts:
                self.assertNotIn(word, each)

    def test_a_journey_is_in_the_page_and_nowhere_else(self):
        printed, page, others = self.run_report([row()])
        self.assertIn("Zigzag-journey", page)
        self.assert_nowhere(("Zigzag", "4 min"), printed, *others.values())
        self.assertEqual(others, {})

    def test_nothing_that_says_who_or_when_reaches_the_page(self):
        printed, page, others = self.run_report([row()])
        cards = part(page, "A new user's first session", "<script>")
        self.assert_nowhere((*SECRETS, FIRST_DAY), page, printed, *others.values())
        self.assert_nowhere(("2027-03-24", "24 Mar"), cards, printed, *others.values())

    def test_a_row_that_cannot_be_read_is_not_quoted_anywhere(self):
        for bad in (row("SECRET-user-id"), row(FIRST_DAY, "SECRET-device")):
            with self.subTest(bad["f"][0]):
                printed, page, others = self.run_report([bad])
                self.assertIn("unexpected row", page)
                self.assertIn("logs/weekly-report.log", others)
                self.assertEqual(list(others), ["logs/weekly-report.log"])
                self.assert_nowhere(
                    (*SECRETS, FIRST_DAY), page, printed, *others.values()
                )


if __name__ == "__main__":
    unittest.main()
