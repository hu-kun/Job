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

## Milestone 3 discovery tests

- OpenApply MCP client: `tests/test_openapply_mcp_client_qa.py` with
  `tests/fixtures/mcp/mock_openapply_server.py`.
- OpenApply discovery adapter: `tests/test_openapply_discovery_adapter_qa.py`.
- Adapter unit tests:
  - `test_greenhouse_adapter_qa.py`
  - `test_lever_adapter_qa.py`
  - `test_ashby_adapter_qa.py`
  - `test_workable_smartrecruiters_adapters_qa.py`
  - `test_workday_adapter_qa.py`
  - `test_career_page_adapter_qa.py`
  - `test_chinese_linkedin_adapters_qa.py`
- Dedup/ingestion:
  - `test_deduplication.py`
  - `test_discovery_ingestion_qa.py`
  - `test_multi_adapter_discovery_e2e.py`

All adapter tests use injected HTTP/MCP fakes. No network calls are required.

### Optional live OpenApply read-only smoke test

The live test is skipped unless explicitly configured. It calls only
`initialize`, `tools/list`, `index_stats` and `search_jobs`; it never syncs,
fills, submits or reads a production profile:

```bash
OPENAPPLY_LIVE=1 \
OPENAPPLY_MCP_PATH=/abs/path/to/openapply/dist/mcp.js \
OPENAPPLY_HOME=/tmp/openapply-qa-home \
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_openapply_live_optin -v
```

Use an isolated `OPENAPPLY_HOME`; do not point it at a production profile.

## Milestone 4A tests

`tests/test_candidate_validation_4a.py` covers email validation, date formats,
employment/education date ordering, overlapping employment, legitimate
concurrent roles, duplicate evidence IDs, conflicting facts, missing evidence,
unknown information, unverified facts, duplicate record IDs, and profile
version propagation.

## Milestone 4B tests

`tests/test_document_generation_4b.py` covers DOCX/PDF creation, cover letters,
reproducible output, unsupported numeric claims, insufficient evidence,
document version history, candidate-evidence invalidation and document-change
approval invalidation.

## Milestone 4 acceptance audit tests

`tests/test_m4_acceptance_audit.py` independently verifies:

- evidence ownership across candidates
- unsupported numerical achievements
- immutable employment titles/dates during tailoring
- omission of UNKNOWN facts
- CONFLICTED fact review
- missing evidence rejection
- all-version invalidation after candidate evidence changes
- human authorization invalidation after document changes
- historical document/file preservation
- malicious job-description isolation
- actual DOCX structure/Unicode and PDF structure

The current suite has 328 discovered tests: 325 passed, 0 failed, 3 skipped.
Coverage is reported separately: 89.69% statement, 74.36% branch, 86.28%
combined. The pre-Milestone-5 baseline remains recorded in `QA_AUDIT.md` as
302 discovered / 299 passed / 3 skipped.

## Milestone 5 tests

`tests/test_transaction_integrity_m5.py` covers atomic authorization and
submission confirmation, injected failures, audit-chain rollback consistency,
application-version rollback consistency, concurrent authorization, concurrent
duplicate confirmation, idempotent authorization, and different-actor approval
conflict.

`tests/test_workflow_orchestrator_m5.py` covers the full synthetic workflow,
dry-run, discovery, ineligible jobs, unknown immigration, incomplete and
conflicted candidate facts, duplicate jobs, missing evidence, document
generation failure, successful resume/cover-letter generation, regeneration,
candidate evidence changes, approval invalidation, application-creation
failure, interruption/restart, idempotent repetition, the 300 monthly limit,
and the no-submission/no-employer-contact boundary.
