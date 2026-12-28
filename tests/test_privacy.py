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
from weekly_report.sources.analytics_export import ExportReader, query_body

WEEK = Period(date(2027, 3, 22), date(2027, 3, 28))
TODAY = date(2027, 3, 29)
FIRST_DAY = "20270324"
STEPS = (
    PathStepConfig("Zigzag", "Zigzagged", events=("zig",), journey="Zigzag-journey"),
)
CONFIG = AnalyticsConfig(
    "1", export=ExportConfig("myapp-12345", "analytics_1", "US"), steps=STEPS
)
SECRETS = ("SECRET-user-id", "SECRET-device", "SECRET-country")


def cell(value):
    return {"v": value}


def row(first: str = FIRST_DAY, seconds: str = "240", kind: str = "0") -> dict:
    step = cell({"f": [cell(kind), cell(None)]})
    return {"f": [cell(first), cell(None), cell(seconds), cell([step])]}


def with_extra_cell(value: str) -> dict:
    return {"f": [*row()["f"], cell(value)]}


def selected(query: str) -> list[str]:
    """The names of the columns the query returns."""
    columns = query.rsplit("\nSELECT\n", 1)[1].rsplit("\nFROM per_user", 1)[0]
    depth, found, column = 0, [], ""
    for letter in columns:
        depth += {"(": 1, ")": -1}.get(letter, 0)
        if letter == "," and not depth:
            found.append(column)
            column = ""
        else:
            column += letter
    return [each.split()[-1] for each in (*found, column)]


class PrivacyTest(unittest.TestCase):
    def run_report(
        self, rows: list[dict], *flags: str
    ) -> tuple[str, str, dict[str, str]]:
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
                cli.main(["--no-open", *flags])
        finally:
            for handler in logging.root.handlers:
                handler.close()
            logging.root.handlers = handlers
            os.chdir(before)
        files = {
            path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
            for path in folder.rglob("*")
            if path.is_file() and path.suffix != ".pdf"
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

    def test_the_query_returns_only_the_allowed_fields(self):
        body = query_body(
            "myapp-12345",
            "analytics_1",
            "US",
            STEPS,
            date(2027, 1, 1),
            WEEK.end,
        )
        self.assertEqual(
            selected(body["query"]), ["first_day", "back_day", "seconds", "steps"]
        )

    def test_nothing_that_says_when_somebody_was_new_reaches_the_page(self):
        printed, page, others = self.run_report([row()])
        _, other_day, _ = self.run_report([row("20270326")])
        self.assertEqual(page, other_day)
        cards = part(page, "A new user's first session", "<script>")
        self.assert_nowhere((FIRST_DAY,), page, printed, *others.values())
        self.assert_nowhere(
            ("2027-03-24", "24 Mar", "24 March", "March 24", "Wed"),
            cards,
            printed,
            *others.values(),
        )

    def test_a_row_with_one_more_cell_is_refused_and_leaves_no_trace(self):
        printed, page, others = self.run_report([with_extra_cell("SECRET-user-id")])
        self.assertIn("unexpected row from the export", page)
        self.assertNotIn("Zigzag-journey", page)
        self.assert_nowhere(("SECRET-user-id",), page, printed, *others.values())

    def test_a_row_that_cannot_be_read_is_not_quoted_anywhere(self):
        bad = {
            "first day": row(first="SECRET-user-id"),
            "seconds": row(seconds="SECRET-device"),
            "step": row(kind="SECRET-country"),
        }
        for cell_, each in bad.items():
            with self.subTest(cell_):
                printed, page, others = self.run_report([each])
                self.assertIn("unexpected row from the export", page)
                self.assertEqual(list(others), ["logs/weekly-report.log"])
                self.assert_nowhere(SECRETS, page, printed, *others.values())

    def test_no_journey_is_in_the_emails_subject_or_body(self):
        sent = []

        def printed_pdf(chrome, html, path, min_pages):
            path.write_bytes(b"%PDF made up")
            return 1

        with (
            patch.object(cli.pdf, "find_chrome"),
            patch.object(cli.pdf, "print_pdf", printed_pdf),
            patch.object(cli.mail, "send", sent.append),
        ):
            _, page, _ = self.run_report([row()], "--email")
        [email] = sent
        self.assertIn("Zigzag-journey", page)
        self.assert_nowhere(
            ("Zigzag", "4 min", "Not back yet"),
            email["Subject"],
            email.get_body().get_content(),
        )


if __name__ == "__main__":
    unittest.main()
