from __future__ import annotations

import io
import logging
import os
from pathlib import Path
import stat
import tempfile
import unittest

from job_agent.security.logging import (
    REDACTED,
    RedactingFormatter,
    RedactionFilter,
    configure_redacting_logging,
    redact_headers,
    redact_text,
)


class LoggingRedactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.secret = "fake-secret-value-not-real"
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.handler.addFilter(RedactionFilter())
        self.handler.setFormatter(RedactingFormatter("%(message)s"))
        self.logger = logging.getLogger("job_agent.test.redaction")
        self.logger.handlers = []
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

    def output(self) -> str:
        self.handler.flush()
        return self.stream.getvalue()

    def test_api_key_and_bearer_token_are_redacted(self) -> None:
        self.logger.info("api_key=%s", self.secret)
        self.logger.info("Authorization: Bearer %s", self.secret)
        output = self.output()
        self.assertNotIn(self.secret, output)
        self.assertIn(REDACTED, output)

    def test_environment_json_url_and_space_formats_are_redacted(self) -> None:
        samples = [
            f"DEEPSEEK_API_KEY={self.secret}",
            f"GMAIL_CLIENT_SECRET={self.secret}",
            f"API_KEY={self.secret}",
            f"TOKEN={self.secret}",
            f"token {self.secret}",
            f'{{"api_key": "{self.secret}"}}',
            f"?api_key={self.secret}&x=1",
            f"?access_token={self.secret}",
        ]
        for sample in samples:
            redacted = redact_text(sample)
            self.assertNotIn(self.secret, redacted, sample)
            self.assertIn(REDACTED, redacted, sample)

    def test_nested_uppercase_secret_keys_are_redacted(self) -> None:
        from job_agent.security.logging import redact_value
        value = {"DEEPSEEK_API_KEY": self.secret, "nested": {"GMAIL_CLIENT_SECRET": self.secret}}
        self.assertNotIn(self.secret, str(redact_value(value)))

    def test_authorization_header_mapping_is_redacted(self) -> None:
        headers = redact_headers({"Authorization": f"Bearer {self.secret}", "X-Request-Id": "safe"})
        self.assertEqual(headers["Authorization"], REDACTED)
        self.assertEqual(headers["X-Request-Id"], "safe")

    def test_password_and_email_and_phone_are_redacted(self) -> None:
        self.logger.info("password=%s email=%s phone=%s", self.secret, "alex@example.test", "+86 100 0000 0000")
        output = self.output()
        self.assertNotIn(self.secret, output)
        self.assertNotIn("alex@example.test", output)
        self.assertNotIn("+86 100 0000 0000", output)

    def test_exception_text_is_redacted(self) -> None:
        try:
            raise RuntimeError(f"failed with api_key={self.secret}")
        except RuntimeError:
            self.logger.exception("request failed")
        output = self.output()
        self.assertNotIn(self.secret, output)
        self.assertIn(REDACTED, output)

    def test_redact_nested_values_and_headers(self) -> None:
        from job_agent.security.logging import redact_value
        value = {"api_key": self.secret, "items": [f"token={self.secret}", {"token": self.secret}]}
        redacted = redact_value(value)
        self.assertNotIn(self.secret, str(redacted))
        headers = redact_headers({"Cookie": self.secret, "X-Request-Id": "safe"})
        self.assertEqual(headers["Cookie"], REDACTED)
        self.assertEqual(headers["X-Request-Id"], "safe")

    def test_root_and_third_party_loggers_are_redacted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-log-") as directory:
            logger = configure_redacting_logging(directory)
            logger.info("DEEPSEEK_API_KEY=%s", self.secret)
            logging.getLogger("job_agent.child").info("token=%s", self.secret)
            logging.getLogger("thirdparty.library").info("GMAIL_CLIENT_SECRET=%s", self.secret)
            for handler in list(logger.handlers) + list(logging.getLogger().handlers):
                handler.flush()
            for name in ("job-agent.log", "job-agent-root.log"):
                text = (Path(directory) / name).read_text(encoding="utf-8")
                self.assertNotIn(self.secret, text)
                self.assertIn(REDACTED, text)

    def test_configure_filters_preexisting_root_handlers(self) -> None:
        root = logging.getLogger()
        existing = logging.StreamHandler(io.StringIO())
        root.addHandler(existing)
        try:
            with tempfile.TemporaryDirectory(prefix="job-agent-log-") as directory:
                configure_redacting_logging(directory)
            self.assertTrue(any(isinstance(item, RedactionFilter) for item in existing.filters))
        finally:
            root.removeHandler(existing)
            existing.close()

    def test_configure_replaces_existing_handlers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-log-") as directory:
            first = configure_redacting_logging(directory)
            second = configure_redacting_logging(directory)
            self.assertIs(first, second)
            self.assertEqual(len(second.handlers), 1)

    def test_secure_handler_empty_basename_delegates(self) -> None:
        from unittest.mock import patch
        from job_agent.security.logging import SecureRotatingFileHandler
        with tempfile.TemporaryDirectory(prefix="job-agent-log-") as directory:
            handler = SecureRotatingFileHandler(Path(directory) / "log.txt")
            handler.baseFilename = ""
            with patch("logging.handlers.RotatingFileHandler._open", return_value="delegated"):
                self.assertEqual(handler._open(), "delegated")
            handler.close()

    def test_redact_value_preserves_non_string_scalars(self) -> None:
        from job_agent.security.logging import redact_value
        self.assertEqual(redact_value(123), 123)
        self.assertIsNone(redact_value(None))

    def test_redact_text_is_idempotent(self) -> None:
        once = redact_text(f"api_key={self.secret}")
        twice = redact_text(once)
        self.assertNotIn(self.secret, once)
        self.assertNotIn(self.secret, twice)

    def test_configured_log_file_is_private_and_redacted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-log-") as directory:
            logger = configure_redacting_logging(directory)
            logger.info("token=%s", self.secret)
            for handler in logger.handlers:
                handler.flush()
            log_path = Path(directory) / "job-agent.log"
            self.assertTrue(log_path.exists())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)
            self.assertNotIn(self.secret, log_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
