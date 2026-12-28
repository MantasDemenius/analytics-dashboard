import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import httplib2
from googleapiclient.errors import HttpError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import smoke_check


def failing():
    raise RuntimeError("permission denied")


class RunChecksTest(unittest.TestCase):
    def run_quietly(self, checks):
        output = io.StringIO()
        with redirect_stdout(output):
            code = smoke_check.run_checks(checks)
        return code, output.getvalue()

    def test_all_passing_exits_zero(self):
        code, output = self.run_quietly({"a": lambda: "1 row", "b": lambda: "2 rows"})
        self.assertEqual(code, 0)
        self.assertIn("OK    a: 1 row", output)
        self.assertIn("OK    b: 2 rows", output)

    def test_one_failure_exits_non_zero_and_reports_the_error(self):
        code, output = self.run_quietly({"a": failing})
        self.assertEqual(code, 1)
        self.assertIn("FAIL  a: permission denied", output)

    def test_a_failure_does_not_stop_later_checks(self):
        code, output = self.run_quietly({"a": failing, "b": lambda: "ok"})
        self.assertEqual(code, 1)
        self.assertIn("OK    b: ok", output)

    def test_no_checks_exits_zero(self):
        code, output = self.run_quietly({})
        self.assertEqual(code, 0)
        self.assertEqual(output, "")


class BigQueryCheckTest(unittest.TestCase):
    def check(self, since: date) -> str:
        config = {
            "firebase_project": "myapp-12345",
            "package": "com.example.app",
            "service_account_key": "key.json",
            "analytics": {
                "property": "1",
                "since": since,
                "export": {
                    "project": "myapp-12345",
                    "dataset": "analytics_1",
                    "location": "US",
                },
            },
        }
        response = httplib2.Response(
            {"status": 404, "content-type": "application/json"}
        )
        missing = HttpError(
            response, b'{"error": {"message": "Not found: Dataset p:analytics_1"}}'
        )
        client = MagicMock()
        client.tables().list().execute.side_effect = missing
        with (
            patch.object(smoke_check, "service_account"),
            patch.object(smoke_check, "build", return_value=client),
        ):
            return smoke_check.app_checks(config)["BigQuery export"]()

    def test_a_missing_dataset_is_named(self):
        self.assertEqual(
            self.check(date.today()), "no dataset myapp-12345.analytics_1 yet"
        )

    def test_a_dataset_long_missing_fails(self):
        with self.assertRaisesRegex(RuntimeError, "myapp-12345.analytics_1"):
            self.check(date.today() - timedelta(days=8))


class LoadAppConfigTest(unittest.TestCase):
    def test_missing_app_names_the_expected_file(self):
        with self.assertRaises(SystemExit) as raised:
            smoke_check.load_app_config("no-such-app", Path("does/not/exist"))
        self.assertIn("no-such-app.toml", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
