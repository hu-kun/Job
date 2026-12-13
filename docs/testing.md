# Testing and environment guide

## Test command

From the project root:

```bash
./scripts/run_tests.sh
```

Equivalent direct command:

```bash
PYTHONPATH=src:. .venv/bin/python -m unittest discover -s tests -v
```

## Coverage

```bash
./scripts/run_tests_with_coverage.sh
```

Coverage uses branch measurement over `src/job_agent`.

## Test database

Every test that needs persistence creates its own temporary SQLite database
through `tests/support.py::temporary_database`. It applies the real migrations,
then deletes the directory. Tests never open or mutate
`data/job_agent.sqlite3`.

## Synthetic fixtures

- `data/candidate/synthetic_candidate.json` — verified synthetic candidate
- `data/jobs/synthetic_jobs.json` — synthetic jobs and scores (Milestones 1–2)
- `tests/fixtures/qa_discovery_jobs.json` — 17 raw jobs covering all five
  target countries and all three target job families, including duplicates,
  closed jobs, excluded employers, low salary, Workday, and LinkedIn cases

No real candidate, employer, email, or job data is used.

## External services

No external service is contacted by the test suite.

| Service | Test strategy | Production status |
|---|---|---|
| DeepSeek | injected fake HTTP transport | client implemented, disabled by default |
| OpenApply MCP | `MockOpenApplyClient` contract fake | not implemented |
| Gmail | `MockGmailClient` contract fake | not implemented; read-only interface only |
| Playwright/browser | `CaptchaBrowser` / `FailingBrowser` contract fakes | not implemented |
| Employer accounts | schema/interface tests only | not implemented |
| Scheduler/retry | repository idempotency tests only | not implemented |

Tests that require a real integration are skipped with an explicit reason and
never create accounts, send email, or submit applications.

## Environment distinction

| Environment | Data | Configuration | External services |
|---|---|---|---|
| Development | `data/job_agent.sqlite3` | `config/settings.yaml` | disabled by default |
| Test | temporary SQLite per test | copied project config; `JOB_AGENT_ENV=test` | all mocked; no credentials |
| Production | dedicated `OPENAPPLY_HOME` / local data directory | reviewed settings and policy | explicitly enabled later |

No `.env`, API key, OAuth token, or credential is required for the test suite.
`tests/support.py::test_environment` removes `DEEPSEEK_API_KEY` from the test
process and points `OPENAPPLY_HOME` at a temporary directory.

## Safety boundaries in tests

- No real application submission.
- No real employer contact.
- No email sending or deletion.
- No real Gmail connection.
- No employer account registration.
- No CAPTCHA bypass.
- No API key exposure.
- No changes to production database.
- Policy thresholds and security controls are not weakened for tests.
