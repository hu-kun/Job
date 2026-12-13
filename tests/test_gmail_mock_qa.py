from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.database import EmailRepository
from job_agent.models import EmailRecord, new_id
from tests.fakes import MockGmailClient
from tests.support import ROOT, temporary_database


class GmailMockQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.messages = [
            EmailRecord(
                id=new_id("email"),
                gmail_message_id="qa-msg-1",
                from_address="no-reply@synthetic-employer.example.test",
                subject="Application received",
                received_at="2026-12-13T01:00:00Z",
                snippet="We have received your application.",
            ),
            EmailRecord(
                id=new_id("email"),
                gmail_message_id="qa-msg-2",
                from_address="recruiter@synthetic-employer.example.test",
                subject="Interview invitation",
                received_at="2026-12-13T02:00:00Z",
                snippet="We would like to invite you to an interview.",
            ),
            EmailRecord(
                id=new_id("email"),
                gmail_message_id="qa-msg-3",
                from_address="no-reply@synthetic-employer.example.test",
                subject="Unfortunately, we are not moving forward",
                received_at="2026-12-13T03:00:00Z",
                snippet="We are not moving forward with your application.",
            ),
        ]
        cls.client = MockGmailClient(cls.messages)

    def test_read_only_contract(self) -> None:
        self.assertFalse(hasattr(self.client, "send_message"))
        self.assertFalse(hasattr(self.client, "delete_message"))
        self.assertFalse(self.config.settings.gmail.auto_send_messages)
        self.assertFalse(self.config.settings.gmail.auto_delete_messages)
        self.assertTrue(all("gmail.readonly" in scope for scope in self.config.settings.gmail.scopes))

    def test_mocked_classification(self) -> None:
        classified = [self.client.classify_message(message) for message in self.messages]
        self.assertEqual(
            [message.category for message in classified],
            ["confirmation", "interview", "rejection"],
        )
        self.assertTrue(
            self.client.verify_sender(
                self.messages[0],
                "synthetic-employer.example.test",
            )
        )
        self.assertFalse(
            self.client.verify_sender(
                self.messages[0],
                "other-employer.example.test",
            )
        )

    def test_messages_persist_to_sqlite(self) -> None:
        with temporary_database() as db:
            repo = EmailRepository(db)
            for message in self.messages:
                repo.create(self.client.classify_message(message))
            with db.connect() as conn:
                count = conn.execute("SELECT count(*) FROM emails").fetchone()[0]
                categories = {
                    row[0]
                    for row in conn.execute("SELECT category FROM emails").fetchall()
                }
        self.assertEqual(count, 3)
        self.assertEqual(categories, {"confirmation", "interview", "rejection"})

    @unittest.skip("Real Gmail OAuth and Email API integration are not implemented; deferred beyond Milestone 5.")
    def test_live_gmail_oauth_is_not_enabled(self) -> None:
        raise AssertionError("Do not connect a real Gmail account in the QA suite.")


if __name__ == "__main__":
    unittest.main()
