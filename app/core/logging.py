"""Logging setup with phone-number masking on access and application logs."""

import logging
import re
from typing import TYPE_CHECKING

from loguru import logger as loguru_logger

if TYPE_CHECKING:
    from loguru import Message

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_PHONE_PATTERN = re.compile(r"(?:\+|%2[bB])([1-9][0-9]{7,14})")


def mask_phone_numbers(text: str) -> str:
    """Mask E.164 (and URL-encoded %2B) phone numbers, keeping only the last 4 digits."""

    def _replace(match: re.Match[str]) -> str:
        digits = match.group(1)
        prefix = "+**" if match.group(0).startswith("+") else "%2B**"
        return f"{prefix}{'*' * max(0, len(digits) - 6)}{digits[-4:]}"

    return _PHONE_PATTERN.sub(_replace, text)


def _mask_arg(value: object) -> object:
    if isinstance(value, str):
        return mask_phone_numbers(value)
    return value


class PhoneMaskingFilter(logging.Filter):
    """Mask caller phone numbers before log records are formatted or emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_phone_numbers(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_mask_arg(item) for item in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: _mask_arg(val) for key, val in record.args.items()}
        return True


def _forward_loguru(message: "Message") -> None:
    record = message.record
    logging.getLogger("pipecat").log(record["level"].no, "%s", record["message"])


def _route_loguru() -> None:
    """Pipecat logs through loguru. Send it through our handlers (and phone masking), never
    below INFO: its debug lines can hold what the caller or the AI said."""
    loguru_logger.remove()
    loguru_logger.add(_forward_loguru, level="INFO", format="{message}")


def setup_logging(level: str) -> None:
    """Configure root logging and attach phone masking to root and uvicorn access logs."""
    logging.basicConfig(level=level, format=LOG_FORMAT, force=True)
    phone_filter = PhoneMaskingFilter()

    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(phone_filter)

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, PhoneMaskingFilter) for f in access_logger.filters):
        access_logger.addFilter(phone_filter)

    _route_loguru()
