"""DeepSeek API client.

The client is intentionally narrow: it scores jobs and drafts text from
verified facts. It has no submission, browser, email, or policy methods. API
keys are read from the configured environment variable and never stored in
YAML, SQLite, logs, or prompts.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ...config import DeepSeekConfig
from ...evaluation.scoring import (
    JOB_FIT_PROMPT_VERSION,
    EvaluationResponseError,
    build_job_fit_messages,
    parse_job_fit_response,
)
from ...models import CandidateProfile, Job, JobScore


class DeepSeekError(RuntimeError):
    pass


class DeepSeekConfigurationError(DeepSeekError):
    pass


class DeepSeekHTTPError(DeepSeekError):
    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body[:500]
        super().__init__(f"DeepSeek HTTP {status}: {self.body}")


class DeepSeekResponseError(DeepSeekError):
    pass


class DeepSeekTransport(Protocol):
    def post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        ...


class UrllibTransport:
    """Standard-library HTTP transport. Tests inject a fake transport."""

    def post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        request = Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise DeepSeekHTTPError(exc.code, body) from exc
        except URLError as exc:
            raise DeepSeekError(f"DeepSeek network error: {exc.reason}") from exc
        try:
            value = json.loads(body)
        except json.JSONDecodeError as exc:
            raise DeepSeekResponseError("DeepSeek returned non-JSON HTTP body") from exc
        if not isinstance(value, dict):
            raise DeepSeekResponseError("DeepSeek HTTP response must be a JSON object")
        return value


class DeepSeekClient:
    def __init__(
        self,
        config: DeepSeekConfig,
        api_key: str | None = None,
        transport: DeepSeekTransport | None = None,
    ):
        if not config.enabled:
            raise DeepSeekConfigurationError(
                "DeepSeek integration is disabled; set deepseek.enabled: true in settings.yaml"
            )
        if config.allow_submission_authorization:
            raise DeepSeekConfigurationError(
                "DeepSeek must never authorize submissions; disable allow_submission_authorization"
            )
        key = api_key or os.environ.get(config.api_key_env, "")
        if not key.strip():
            raise DeepSeekConfigurationError(
                f"DeepSeek API key is not set; export {config.api_key_env} or pass api_key explicitly"
            )
        self.config = config
        self.model_name = config.model
        self.prompt_version = JOB_FIT_PROMPT_VERSION
        self._api_key = key
        self._transport = transport or UrllibTransport()

    @classmethod
    def from_env(cls, config: DeepSeekConfig, transport: DeepSeekTransport | None = None) -> "DeepSeekClient":
        return cls(config, transport=transport)

    def _endpoint(self) -> str:
        return self.config.base_url.rstrip("/") + "/chat/completions"

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                return self._transport.post_json(
                    self._endpoint(),
                    headers,
                    payload,
                    self.config.timeout_seconds,
                )
            except DeepSeekHTTPError as exc:
                last_error = exc
                if exc.status in {429, 500, 502, 503, 504} and attempt < self.config.max_retries:
                    time.sleep(0.5 * (2 ** attempt))
                    continue
                raise
            except (DeepSeekResponseError, DeepSeekError):
                raise
        raise last_error or DeepSeekError("DeepSeek request failed")

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int = 4_000,
    ) -> str:
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        response = self._post(payload)
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise DeepSeekResponseError("DeepSeek response has no choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise DeepSeekResponseError("DeepSeek response has no message content")
        return content

    def score_job(self, job: Job, candidate: CandidateProfile) -> JobScore:
        messages = build_job_fit_messages(
            job,
            candidate,
            max_description_chars=self.config.max_job_description_chars,
        )
        content = self.chat(messages, temperature=self.config.temperature)
        try:
            return parse_job_fit_response(
                content,
                job,
                scoring_model=self.config.model,
                prompt_version=self.prompt_version,
            )
        except EvaluationResponseError as exc:
            raise DeepSeekResponseError(str(exc)) from exc

    def evaluate(self, job: Job, candidate: CandidateProfile) -> JobScore:
        """Alias implementing evaluation.JobEvaluator."""
        return self.score_job(job, candidate)

    def draft_text(self, *, task: str, verified_facts: str, instructions: str) -> str:
        """Draft text from verified facts only. No tools, no side effects."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You write job-application text from verified facts only. "
                    "Never invent employers, titles, dates, numbers, skills, or "
                    "education. Return plain text without markdown fences."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"TASK:\n{task}\n\nVERIFIED FACTS:\n{verified_facts}\n\n"
                    f"INSTRUCTIONS:\n{instructions}"
                ),
            },
        ]
        return self.chat(messages)
