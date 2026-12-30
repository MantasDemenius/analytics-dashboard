"""What the sources have in common: their error, how far they reach, and how they sign in."""

import logging
from collections.abc import Callable
from datetime import date

from google.oauth2 import service_account

from weekly_report.config import AppConfig
from weekly_report.model import Failure, Unavailable
from weekly_report.periods import Coverage, Period, week_ending_by

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
EMULATOR_MODEL = "sdk_"

log = logging.getLogger("weekly_report")


class SourceError(Exception):
    pass


def attempt[T](source: str, build: Callable[[], T]) -> T | Failure:
    """Runs one source or chart; a failure takes its place instead of stopping the report."""
    try:
        return build()
    except Exception as error:
        log.exception("%s failed", source)
        return Failure(source, str(error) or type(error).__name__)


def reached(
    source: str, period: Period | None, data_to: date | None
) -> Coverage | Unavailable:
    """How far a source's data, which ends on `data_to`, reaches into `period`.

    With no `period` it is the newest Monday to Sunday week ending by `data_to`, which needs a
    `data_to`. A source with no data, or none reaching the period, is `Unavailable`.
    """
    chosen = period or week_ending_by(data_to)
    return Coverage.reaching(chosen, data_to) or Unavailable(source, chosen)


def service_account_credentials(
    app: AppConfig, scope: str
) -> service_account.Credentials:
    return service_account.Credentials.from_service_account_file(
        str(app.service_account_key), scopes=[scope]
    )
