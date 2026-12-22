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

After the CV-primary workflow update the suite has 553 discovered tests:
550 passed, 0 failed, 3 skipped. Coverage is reported separately: 89.69% statement, 77.41% branch,
86.99% combined (the onboarding scripts are exercised through their public
entry points; coverage was measured on the pre-Phase-6.5 application suite). The pre-Milestone-5 baseline remains
recorded in `QA_AUDIT.md` as 302 discovered / 299 passed / 3 skipped.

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

## Phase 6.0 security-foundation tests

New tests:

- `tests/test_credentials_6a.py`
- `tests/test_deepseek_credentials_6a.py`
- `tests/test_logging_redaction_6a.py`
- `tests/test_permissions_6a.py`
- `tests/test_environment_isolation_6a.py`
- `tests/test_sensitive_storage_6a.py`

They cover credential references, in-memory behavior, fake keyring backends,
platform selection, WSL2 fail-closed behavior, no environment fallback, no
SQLite/plaintext persistence, DeepSeek credential retrieval, log redaction,
POSIX permissions, mocked Windows ACL command behavior, OpenApply environment
allowlisting, raw-stderr suppression, symlink rejection, Windows ACL failure
cleanup, root/third-party logger redaction, strict sensitive-storage root
containment, and sanitized stderr retention.

Platform status:

- macOS Keychain code is implemented; automated tests use a fake keyring
  backend. No real macOS Keychain secret was read or written.
- Native Windows Credential Manager code is implemented; it was not executed on
  Windows in this environment. Automated tests use a fake backend.
- WSL2 credential access is not supported in Phase 6.0 and fails closed.
- No real credentials, live API requests, Gmail, browser or application
  submission were used.


## Phase 6.1 candidate provenance and evidence tests

`tests/test_candidate_provenance_6_1.py` covers immutable profile versions,
persisted validation reports, import downgrade behavior, evidence ownership,
SHA-256 integrity, type/size/symlink validation, evidence links, evidence-change
document invalidation, deletion, export path hygiene, and filesystem/database
rollback recovery.

`tests/test_sensitive_storage_6a.py` additionally covers race-resistant POSIX
dir-fd writes/reads, no-overwrite content addressing, hash mismatch rejection,
missing files, symlink components, and fail-closed behavior without a POSIX
root descriptor.


## Phase 6.1 remediation tests

Additional tests cover the VERIFIED-state invariant, evidence-validated
verification, durable evidence deletion and reconciliation, shared
content-addressed artifacts, canonical verification vocabulary, candidate audit
events, audit-chain rollback, and transactional profile writes.

Migrations now include:

- `005_candidate_provenance_evidence.sql`
- `006_evidence_deletion_lifecycle.sql`
- `007_verification_vocabulary.sql`
- `008_candidate_audit_events.sql`
- `009_deletion_idempotency.sql`
- `010_preparation_tasks.sql`
- `011_job_assessments_and_packages.sql`
- `012_field_evidence_review.sql`
- `013_support_hong_kong_market.sql`


## Phase 6.2 preparation queue tests

`tests/test_preparation_queue_6_2.py` covers task persistence, idempotency,
conflict detection, successful execution, retry/backoff/failure, recovery of
RUNNING tasks, graceful shutdown, concurrent claim exclusion, production
document generation, package preparation through the orchestrator, monthly
limit enforcement, missing evaluator failure, and absence of submission task
types. CLI queue add/list/show/cancel is covered by `test_cli_qa.py`.


## Phase 6.3 assessment and package tests

`tests/test_assessment_package_6_3.py` covers deterministic assessment,
mocked DeepSeek assessment, disabled-DeepSeek fallback, cache reuse, UNKNOWN
immigration handling, structured response validation, one-call mocked client
behavior, package document generation/validation, document reuse, missing
information, and no submission authorization.

The queue tests additionally cover assessment-backed `score_job` and package
preparation tasks.


## Phase 6.4 evidence integrity tests

`tests/test_structured_evidence_generation_6_3.py` covers field-level evidence:
one reviewed field does not authorize another, employer/title verification does
not authorize summaries or dates, malformed or corrupted artifacts are rejected,
mixed valid/invalid links use only valid evidence, and unlink/deletion removes
field eligibility.

`tests/test_phase_6_4_enforcement.py` covers orchestrator, package and queue
EvidenceService injection; generation provenance reuse rules; rejection of
corrupted evidence during reuse; transaction rollback for failed evidence links;
and audit-chain preservation.

Document reuse is allowed only when the stored validation report matches the
current candidate version, job content hash, generation policy version, and,
for structured candidates, the current artifact integrity set.


## Phase 6.5 onboarding script tests

`tests/test_onboarding_scripts_6_5.py` covers validation without database
writes, invalid JSON, candidate-ID and profile-version refusal, duplicate email
refusal, dry-run behavior, successful import with verification downgrade,
evidence ingestion without links, explicit review confirmation, foreign,
deleted and corrupted evidence rejection, one-field review isolation,
read-only inspection, sensitive-output redaction, and fail-closed behavior when
migration 012 is absent.

The scripts live under `scripts/onboarding/` and are intentionally outside the
application CLI. They do not run `init-db`, generate documents, submit
applications, or place real candidate data in tracked directories.


`tests/test_create_real_candidate_6_5.py` additionally covers the project-local
profile generator: identity values, career-priority ordering, employment and
education records, all-unverified facts, absent salary values, unknown
immigration status, project-root-relative default output, Git ignore checks,
permissions, overwrite refusal and `--force`, validation-before-write, and the
absence of database writes.


## Hong Kong market tests

`tests/test_hong_kong_market_6_5.py` verifies the HK enum/config entry,
Hong Kong location aliases, unknown and human-review-only immigration rules,
and that the migration allows HK candidate immigration profiles and job rows.
The migration is not applied to the development database by onboarding scripts.


## Atomic migration hardening tests

`tests/test_migration_atomicity_6_5.py` covers transactional 012/013
application, failure injection, exact schema/data/index/foreign-key/trigger and
migration-history rollback, retry after failure without manual repair, HK row
insertion after success, foreign-key checks, PRAGMA restoration, no-op reruns,
and fail-closed detection of pre-existing partial migration state.


The migration runner now executes each file and its `schema_migrations` insert
inside one explicit `BEGIN IMMEDIATE` transaction. It parses statements with
`sqlite3.complete_statement` instead of using `executescript`, manages
`foreign_keys` and `legacy_alter_table` outside the transaction where required,
restores the connection PRAGMAs afterward, checks `foreign_key_check` before
commit, and fails closed on pre-existing partial migration state.


## Canonical evidence root tests

`tests/test_evidence_root_6_5.py` verifies that the configured evidence root is
`data/private/evidence`, that an evidence root outside the configured private
root is rejected, that evidence can flow through onboarding-style private
storage into document generation, and that identical bytes cannot be silently
re-ingested as a new record after deletion.
