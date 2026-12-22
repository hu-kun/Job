from __future__ import annotations

from dataclasses import replace
import os
import unittest
from unittest.mock import patch

from job_agent.config import load_project_config
from job_agent.integrations.deepseek import DeepSeekClient, DeepSeekConfigurationError
from job_agent.security.credentials import CredentialReference, InMemoryCredentialStore
from tests.support import ROOT


class FakeTransport:
    def __init__(self):
        self.headers = None
        self.calls = []

    def post_json(self, url, headers, payload, timeout):
        self.headers = headers
        self.calls.append(payload)
        return {
            "choices": [{
                "message": {
                    "content": '{"subscores":{"technical_skills":90,"role_responsibilities":90,"seniority_career":90,"compensation":90,"location_work_arrangement":90,"industry_company":90},"explanation":"fake"}'
                }
            }]
        }


class DeepSeekCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = load_project_config(ROOT)
        cls.config = replace(config.settings.deepseek, enabled=True)
        cls.reference = CredentialReference(cls.config.credential_service, cls.config.credential_account)
        cls.candidate = None
        cls.job = None

    def test_credential_store_retrieval(self) -> None:
        store = InMemoryCredentialStore()
        store.set_secret(self.reference, "fake-deepseek-secret")
        transport = FakeTransport()
        client = DeepSeekClient.from_credential_store(self.config, store, transport=transport)
        self.assertEqual(transport.headers, None)
        # Exercise the client path without a network request.
        self.assertIn("fake-deepseek-secret", client._api_key)

    def test_missing_credential_fails_without_env_fallback(self) -> None:
        store = InMemoryCredentialStore()
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fake-env-secret"}, clear=False):
            with self.assertRaises(DeepSeekConfigurationError) as captured:
                DeepSeekClient(self.config, credential_store=store)
        self.assertNotIn("fake-env-secret", str(captured.exception))

    def test_no_store_fails_even_if_environment_is_set(self) -> None:
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fake-env-secret"}, clear=False):
            with self.assertRaises(DeepSeekConfigurationError) as captured:
                DeepSeekClient(self.config)
        self.assertNotIn("fake-env-secret", str(captured.exception))
        self.assertIn("OS credential store", str(captured.exception))

    def test_direct_api_key_requires_test_seam(self) -> None:
        with self.assertRaises(DeepSeekConfigurationError):
            DeepSeekClient(self.config, api_key="fake-secret-value")
        client = DeepSeekClient(
            self.config,
            api_key="fake-secret-value",
            transport=FakeTransport(),
            allow_direct_api_key=True,
        )
        self.assertNotIn("fake-secret-value", repr(client))

    def test_from_env_is_disabled(self) -> None:
        with self.assertRaises(DeepSeekConfigurationError):
            DeepSeekClient.from_env(self.config)

    def test_repr_does_not_contain_secret(self) -> None:
        store = InMemoryCredentialStore()
        secret = "fake-deepseek-secret-repr"
        store.set_secret(self.reference, secret)
        client = DeepSeekClient.from_credential_store(self.config, store)
        self.assertNotIn(secret, repr(client))
        self.assertNotIn(secret, str(client))


if __name__ == "__main__":
    unittest.main()
