# QA Audit — Job Application Automation System

**Audit date:** 2026-12-13  
**Repository:** `/Users/kunhu/Projects/job-application-agent`  
**Audited commit:** `684b8bc` (Milestone 2) plus the QA changes in this working tree  
**Scope:** Current implementation only. Planned features were not assumed to exist.

---

## Current acceptance result (2026-12-13)

**Milestone 4 acceptance audit:** independently re-run from the repository.

```text
Ran 302 tests in 4.629s
OK (skipped=3)
```

| Metric | Result |
|---|---:|
| Discovered | 302 |
| Passed | 299 |
| Failed | 0 |
| Errors | 0 |
| Skipped | 3 |
| Statement coverage | **89.36%** (3,845 / 4,303) |
| Branch coverage | **73.74%** (907 / 1,230) |
| Combined coverage | **85.88%** |

### Test-count reconciliation

- Milestone 3 baseline: 268 tests.
- Milestone 4A added 12 tests: 280 total.
- Milestone 4B added 10 tests: 290 total.
- Acceptance audit added 12 tests: **302 total**.

The 290 figure was not stale: all 4A and 4B tests were discovered and executed
at that point. The earlier confusion came from mixing milestone snapshots with
the current total. Historical sections below are labeled with their snapshot
numbers.

### Milestone 4 module coverage

| Module | Statement | Branch | Combined |
|---|---:|---:|---:|
| `candidate/validation.py` | 91.34% | 87.50% | 90.03% |
| `documents/generation.py` | 94.94% | 66.00% | 87.98% |
| `documents/render.py` | 100.00% | 100.00% | 100.00% |
| `documents/validation.py` | 87.20% | 75.51% | 82.82% |
| `applications/submission_service.py` | 87.44% | 67.65% | 82.40% |
| `database/repositories.py` | 95.61% | 85.94% | 94.09% |

### Acceptance verification

Confirmed:

- `CandidateFact` exists with `VERIFIED`, `USER_PROVIDED_UNVERIFIED`, `UNKNOWN`
  and `CONFLICTED` states.
- Candidate facts carry owner candidate ID, category, value, evidence IDs,
  evidence source, timestamps and profile version.
- Email/date validation, employment/education/research date order, concurrent
  employment, duplicate/conflicting facts and missing provenance are tested.
- `DocumentGenerationService` is the production generator; the test-only
  `SyntheticDocumentGenerator` is used only in tests.
- Resume and cover-letter generation produce structured claims.
- DOCX is a valid OOXML zip with Unicode text.
- PDF has a valid header/page structure; PDF is ASCII-safe by design.
- Generation is deterministic and preserves document versions.
- Candidate evidence changes invalidate every affected document version.
- Document changes invalidate previous human authorization.
- Unsupported numerical claims, cross-candidate evidence, missing evidence and
  malicious job descriptions are rejected.

Defects found and fixed during acceptance:

1. Production resume text included unclaimed employment summaries, degrees and
   research roles. Claim types `employment_summary`, `degree` and
   `research_role` were added and are now emitted/validated.
2. A stale OpenApply skip reason incorrectly said the MCP client was not
   implemented. The skip now explains that the mocked suite does not start a
   real MCP process.

Remaining acceptance findings:

- No production orchestrator currently calls `DocumentGenerationService`; the
  service exists as the production module and is exercised by tests. Wiring it
  into the application workflow remains future orchestration work.
- PDF is ASCII-safe: Unicode is preserved in DOCX but non-ASCII PDF characters
  become `?`. Rich PDF layout and CJK fonts remain outstanding.
- Candidate validation reports are generated on demand; no dedicated persisted
  candidate-validation review table/UI exists.
- DOCX is referenced from the document validation report rather than a
  separate document-asset table.
- No real browser/Gmail/employer-account/dashboard integration.

### Exact skipped tests

1. `test_live_gmail_oauth_is_not_enabled` —
   `Real Gmail OAuth and Email API integration are not implemented (Milestone 5).`
2. `test_real_openapply_mcp_is_not_started` —
   `Real OpenApply MCP process is not started in the mocked suite; use the opt-in live test.`
3. `test_read_only_handshake_and_stats` —
   `opt-in live OpenApply test not configured`

---

## P0 remediation update (2026-12-13)

This update records the fixes made after the first audit. The original defects
remain listed in section 4 with their new status.

### Implemented fixes

1. **Authoritative SubmissionService**
   - New `src/job_agent/applications/submission_service.py`.
   - Callers supply only an application ID; no policy-critical booleans or
     counters are accepted.
   - Loads application, job, candidate, latest score, documents, required
     answers, duplicate state and submission counters from SQLite.
   - Computes Stage A eligibility and candidate completeness from the
     knowledge base.
   - Validates application status, document validation reports, required
     answers, duplicate state, and monthly/daily/employer limits.
   - Records policy evaluations in `submission_permissions`.

2. **Persistent human authorization**
   - Migration `002_submission_authorization.sql` adds application versions,
     required-answer flags and authorization metadata.
   - Authorization is tied to a SHA-256 fingerprint of application ID/version,
     candidate version, policy version, document versions/content hashes/
     validation reports, and answer content/verification state.
   - `SubmissionService.authorize` rejects AI/system sources and requires an
     allowlisted human source and a named actor.
   - Approval is stored with approver, source, timestamp, fingerprint, document
     versions and an audit reference.
   - `AuditRepository` stores a `human_authorization` event.
   - Adding/changing documents or answers bumps the application version and
     invalidates the previous fingerprint. The policy then returns to review.

3. **Production document validation contract**
   - New `src/job_agent/documents/validation.py`.
   - Documents must submit structured `DocumentClaim` objects with evidence IDs.
   - Claims are checked against verified employment, achievements, skills,
     education and research.
   - Unknown evidence, unsupported claim types, unsupported numbers, missing
     document text, empty claims and unverified evidence fail validation.
   - `DocumentRepository.create`/`update_validation` reject `PASSED` unless the
     report contains `validated`, `claims_checked`, `validator_version` and
     `evidence_ids`.
   - The test-only `SyntheticDocumentGenerator` now runs the production
     validator; it remains explicitly separate from the missing production
     generator.

4. **Protected submission status**
   - `ApplicationRepository.create` rejects direct creation in `SUBMITTED`.
   - `ApplicationRepository.update_status` rejects direct transition to
     `SUBMITTED`.
   - Only `SubmissionService.record_submission_outcome` can confirm a
     submission, and only with `SubmissionOutcome.SUBMITTED`, valid human
     authorization, `APPLYING` status and non-empty confirmation evidence.
   - Failed, CAPTCHA, login, OTP and verification outcomes map to
     `FAILED`/`REVIEW_REQUIRED`, never `SUBMITTED`.
   - Repeated success outcomes cannot submit twice.
   - `AuditRepository.verify_chain` recomputes the append-only hash chain.

### Regression tests added

- `tests/test_submission_service_qa.py` (13 tests): normal evaluation,
  authorization, AI/source rejection, wrong fingerprint, material invalidation,
  missing score, invalid document report, unverified answer, direct submitted
  creation/transition, failed/CAPTCHA outcomes, interrupted-operation recovery,
  repeated success, submitted reopen, database-derived 300 limit.
- `tests/test_document_validation_contract_qa.py` (8 tests): valid claims,
  unsupported numbers, unknown evidence, missing document text, empty claims,
  unverified evidence, repository rejection of false PASSED reports, validated
  status update.
- Audit-chain verification and tamper detection added to
  `tests/test_retry_idempotency_qa.py`.
- Existing tests were updated to seed historical submitted rows through an
  explicit test-only SQL helper; production code now enforces the guard.

### Updated test result at P0

```text
Ran 226 tests in 3.442s
OK (skipped=3)
```

| Metric | Result |
|---|---:|
| Total | 226 |
| Passed | 223 |
| Failed | 0 |
| Skipped | 3 |
| Coverage overall | **86%** |

### Defect status after remediation

| ID | Status | Notes |
|---|---|---|
| D1 production submission executor missing | **Partially fixed** | SubmissionService now owns evaluation/authorization/status, but browser/OpenApply executor is still missing |
| D2 caller-supplied policy inputs | **Fixed at service layer** | SubmissionService derives all inputs from SQLite/KB; policy engine remains a pure evaluator |
| D3 boolean-only human authorization | **Fixed at service layer** | Persistent, fingerprinted, audited approval; no UI/CLI approval command yet |
| D4 no document validator | **Fixed** | Production claim validation and resume/cover-letter generation implemented; application-answer generation remains |
| D5 browser/CAPTCHA/login handoff missing | **Not fixed** | Outcome mapping exists; no Playwright implementation |
| D6 unprotected SUBMITTED status | **Fixed** | Repository guards, confirmation evidence and service path enforced |
| D7 OpenApply missing | **Partially fixed** | Read-only MCP client and discovery adapter implemented; application submission not included |
| D8 Gmail missing | **Not fixed** | Milestone 5 |
| D9 scheduler/retry missing | **Not fixed** | Authorization recovery tested, but no persistent worker |
| D10 discovery adapters missing | **Partially fixed** | Direct adapters implemented with mock tests; live validation pending |
| D11–D16 | **Partially fixed** | Candidate validation implemented; dedupe review UX, logging, permission history, encryption and live transport tests remain |
| D17–D21 | **Not fixed** | Status naming, Stage A AI cost, optional idempotency, country-code aliases, demo-only CLI |

### Remaining high-priority risks

- `SubmissionService.authorize` trusts the caller-supplied human source string.
  It rejects AI/system labels, but it cannot cryptographically prove a human
  made the call. A human-facing UI/CLI approval boundary is still required.
- Authorization audit and permission rows are written in separate transactions.
  A crash between them can leave an audit event without a permission row or a
  permission row without its audit event. Submission confirmation and its audit
  event have the same boundary. Transaction orchestration remains a P1 item.
- No production browser executor; the service can authorize but cannot perform
  a real submission.
- No application-answer generation; resume/cover-letter generation is implemented.
- No UI/CLI for approval; tests call the service directly.
- Auto-submit remains disabled and the monthly maximum remains 300.

### Updated risk assessment

The highest-risk bypass — arbitrary callers supplying verified/limit/duplicate
booleans directly to the policy — is closed for the production service path.
The highest-risk false-success path — direct `SUBMITTED` creation or transition
— is also closed at the repository layer. Document `PASSED` is now gated by a
real validation report.

The system is still **not ready for selective autonomy** because:

1. there is no browser/OpenApply submission executor;
2. there is no application-answer generator;
3. human approval has no authenticated UI/CLI boundary;
4. authorization/submission audit and state writes are not atomic;
5. scheduler/retry and real discovery/Gmail integrations are missing.

These are tracked as remaining P1/P2 work, not silently enabled.

---

## Milestone 3 update (2026-12-13)

Milestone 3 adds discovery and OpenApply integration without changing the
submission controls or enabling auto-submit.

### Implemented

- Async OpenApply MCP stdio client:
  - initialization and protocol negotiation
  - tool discovery and tool-name validation
  - per-call timeouts
  - process interruption and explicit reconnection
  - captured stderr and protocol errors
  - no submission/profile/pack tools used by the discovery adapter
- OpenApply discovery adapter using only `search_jobs`, `get_job` and
  `index_stats`; payload validation before normalization.
- Discovery adapters:
  - Greenhouse
  - Lever (US/EU fallback)
  - Ashby
  - Workable
  - SmartRecruiters
  - Workday discovery (discovery-only)
  - Company career pages via public JSON-LD
  - Chinese-platform user/authorized imports
  - LinkedIn-assisted user-record imports
- HTTP abstraction so all adapter tests use injected payloads, not network.
- `DiscoveryIngestionService` and Python SQLite as authoritative job store.
- Dedup policy correction:
  - definite merges only for canonical URL or same source job ID
  - employer/title/location matches become `AmbiguousGroup` review flags
  - ambiguous source records remain separate rows and traceable
  - migration `003_job_source_dedupe_key.sql` changes `dedupe_key` semantics
- Mock MCP server, adapter unit tests, malformed-response tests, timeout and
  reconnection tests, multi-adapter discovery E2E, and skippable opt-in live
  OpenApply smoke test.

### Updated test result at Milestone 3

```text
Ran 268 tests in 3.979s
OK (skipped=4)
```

| Metric | Result |
|---|---:|
| Total | 268 |
| Passed | 264 |
| Failed | 0 |
| Skipped | 4 |
| Coverage overall | **85%** |

The fourth skipped test is the opt-in live OpenApply handshake; it requires an
explicit MCP path and isolated `OPENAPPLY_HOME`.

### Remaining defects after Milestone 3

- D1 remains partially fixed: no Playwright/browser submission executor.
- D5 remains: CAPTCHA/login outcome mapping exists, no browser handoff.
- D8 Gmail remains unimplemented.
- D9 persistent scheduler/retry/restart worker remains unimplemented;
  repository idempotency and OpenApply reconnection are tested.
- D11–D16 remain: deeper candidate validation, dedup review UX, log redaction,
  permission history, encryption, live transport tests.
- Company career pages are JSON-LD only; no arbitrary page scraping.
- Chinese/LinkedIn adapters are import-only; no unauthorized scraping or
  browser automation.
- Workday is discovery-only and never presented as a fill adapter.
- OpenApply MCP is local/stdio-only; no HTTP transport.

### Commands

```bash
cd /Users/kunhu/Projects/job-application-agent
./scripts/run_tests.sh
./scripts/run_tests_with_coverage.sh
```

Optional live OpenApply read-only smoke test:

```bash
OPENAPPLY_LIVE=1 OPENAPPLY_MCP_PATH=/abs/path/to/openapply/dist/mcp.js OPENAPPLY_HOME=/tmp/openapply-qa-home PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_openapply_live_optin -v
```

---

## Milestone 4A update (2026-12-13)

### Implemented

- Deterministic candidate fact model:
  - `CandidateFact` with fact ID, category, value, verification state,
    evidence identifiers/source, timestamps and profile version.
- Explicit fact states:
  - `VERIFIED`
  - `USER_PROVIDED_UNVERIFIED`
  - `UNKNOWN`
  - `CONFLICTED`
- `CandidateKnowledgeBaseValidator` validates:
  - email format
  - date formats and chronological order
  - employment/education/research dates
  - overlapping employment, with explicit `allows_concurrent` support
  - duplicate record identifiers
  - duplicate/conflicting skills, employment and achievements
  - missing evidence for verified facts
  - duplicate evidence identifiers
  - missing/unknown source provenance
  - unknown and unverified facts without promotion
- `CandidateKnowledgeBase.validate_facts()` convenience API.
- Migration `004_candidate_fact_integrity.sql` adds explicit concurrent
  employment metadata.
- Candidate record timestamps are persisted/mapped for fact provenance.

### Tests added

`tests/test_candidate_validation_4a.py` covers valid/invalid email, invalid
dates, date ordering, education date order, overlapping employment, legitimate
concurrent roles, duplicate evidence IDs, conflicting facts, missing evidence,
unknown information, unverified facts, duplicate record IDs, and profile
version propagation.

### Current result at 4A

```text
Ran 280 tests in 4.545s
OK (skipped=4)
```

Coverage: **86%**.

---


## Milestone 4B update (2026-12-13)

### Implemented

- Production `DocumentGenerationService`:
  - selects only explicitly VERIFIED records with evidence
  - deterministic, reproducible resume and cover-letter templates
  - no LLM-generated claim text or LLM validation approval
  - job-specific selection/emphasis without inventing facts
- DOCX renderer: local OOXML package with Unicode text.
- PDF renderer: deterministic local Helvetica text PDF, no browser or external binary.
- Structured `DocumentClaim` output for employer, title, date range,
  achievement, skill, education and research facts.
- `DocumentValidationService` now records:
  - candidate version
  - job ID
  - generated timestamp
  - claim fingerprint
  - evidence IDs and validator version
- `DocumentRepository`:
  - next-version calculation
  - candidate-evidence-version invalidation
  - PASSED-report guard retained
- Regenerating or changing a document bumps the application version, which
  invalidates prior human approval through the existing SubmissionService
  fingerprint.
- Changing candidate evidence version invalidates affected document
  validation and returns it to PENDING.

### Tests added

`tests/test_document_generation_4b.py` covers:
- resume DOCX/PDF generation
- cover-letter generation
- deterministic reproducible output
- unsupported numerical claims
- insufficient evidence
- version history
- candidate evidence change invalidation
- document change invalidating prior human approval

### Current result at 4B

```text
Ran 290 tests in 5.041s
OK (skipped=3)
```

Coverage: **86%**.

---


## 1. Implementation inventory

### 1.1 Implemented modules

| Area | Files | Status |
|---|---|---|
| Configuration | `src/job_agent/config.py`, `config/settings.yaml`, `config/markets.yaml`, `config/submission_policy.yaml` | Implemented and validated |
| Domain models | `src/job_agent/models.py` | Implemented |
| Candidate knowledge base | `src/job_agent/candidate/knowledge_base.py`, `validation.py` | Completeness checks plus deterministic fact/evidence validation |
| SQLite schema | `src/job_agent/database/migrations/001_initial.sql` | Implemented |
| Migrations | `src/job_agent/database/migrations.py` | Implemented |
| Repositories | `src/job_agent/database/repositories.py` | Implemented for current entities |
| Immigration engine | `src/job_agent/eligibility/immigration.py` | Implemented with placeholder rules |
| Stage A eligibility | `src/job_agent/eligibility/engine.py` | Implemented |
| Submission policy | `src/job_agent/policies/submission.py` | Implemented |
| Job normalization | `src/job_agent/discovery/normalization.py` | Implemented |
| Job deduplication | `src/job_agent/discovery/deduplication.py` | Implemented |
| DeepSeek client | `src/job_agent/integrations/deepseek/client.py` | Implemented, disabled by default, no live API test |
| Scoring/explanation | `src/job_agent/evaluation/scoring.py` | Implemented |
| Ranking | `src/job_agent/evaluation/ranking.py` | Added during QA |
| Evaluation service | `src/job_agent/evaluation/service.py` | Implemented |
| Application state machine | `src/job_agent/applications/state_machine.py` | Implemented |
| Submission service | `src/job_agent/applications/submission_service.py` | Implemented (P0 remediation) |
| Submission outcome mapping | `src/job_agent/applications/outcomes.py` | Implemented; browser engine still missing |
| Human authorization migration | `src/job_agent/database/migrations/002_submission_authorization.sql` | Implemented (P0 remediation) |
| Document claim validation | `src/job_agent/documents/validation.py` | Implemented |
| Production document generation | `src/job_agent/documents/generation.py`, `render.py` | Implemented: resumes, cover letters, DOCX/PDF, versioning |
| CLI | `src/job_agent/main.py` | Implemented for config, init, seed, demo, dedupe, DeepSeek check |
| Synthetic fixtures | `data/candidate/*`, `data/jobs/*` | Implemented |
| QA fixtures | `tests/fixtures/qa_discovery_jobs.json` | Added during QA |
| Tests | `tests/` | 48 test files, 302 tests |

### 1.2 Partially implemented modules

| Area | Current state | Gap |
|---|---|---|
| Candidate validation | Completeness and verification-status checks only | No email-format, date-order, duplicate-ID, or evidence-quality validation |
| Discovery | `discovery/adapters/*`, `discovery/ingestion.py` | Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Workday discovery, career-page JSON-LD, Chinese/LinkedIn import adapters implemented; live validation pending |
| Documents | Production generator and claim validator implemented | Advanced PDF layout/CJK fonts and application-answer generation remain |
| Gmail | Read-only interface and `emails` table only | No OAuth, Gmail API client, message ingestion, or status update service |
| Browser automation | Interface and outcome mapping only | No Playwright implementation, form inspection, fill, screenshot, or CAPTCHA/OTP flow |
| OpenApply | `integrations/openapply/mcp_client.py`, `adapter.py` | Read-only MCP stdio client and discovery adapter implemented; no submission/profile tools used |
| Employer accounts | Interface plus schema only | No account lookup, registration, credential-reference workflow, or handoff |
| Scheduler/retry | Idempotency primitives only | No persistent worker, retry policy, cooldown scheduler, or restart recovery |
| Dashboard | Placeholder package only | No UI/API |
| Workflow agents | Placeholder package only | No orchestrator that binds discovery → evaluation → documents → policy → application |
| Submission execution | Policy decision only | No service that turns an allowed decision into a browser submission |

### 1.3 Missing modules

- Live validation of direct discovery adapters against real boards (opt-in;
  not run in this audit).
- Career-page adapters beyond JSON-LD and authorized API integrations.
- Gmail OAuth and read-only ingestion/classification service.
- Playwright browser automation and employer account manager.
- Application-answer generation beyond verified form answers.
- Persistent workflow scheduler, retry engine, and restart recovery.
- Dashboard.
- Live integration tests requiring opt-in credentials.

### 1.4 Existing tests

48 test files, including the retained pre-QA tests and the QA, Milestone 3
adapter/MCP, and Milestone 4 candidate/document/acceptance test files. Key
additions include:

- QA core: `test_candidate_profile_qa.py`, `test_immigration_qa.py`,
  `test_submission_authorization_qa.py`, `test_submission_service_qa.py`,
  `test_application_limits_qa.py`, `test_retry_idempotency_qa.py`,
  `test_document_validation_qa.py`, `test_document_validation_contract_qa.py`,
  `test_gmail_mock_qa.py`, `test_openapply_mock_qa.py`,
  `test_deepseek_sqlite_integration_qa.py`, `test_security_logging_qa.py`,
  `test_end_to_end_simulation.py`, `test_cli_qa.py`
- Milestone 3: OpenApply MCP/adapter tests, one test per discovery adapter,
  discovery ingestion, multi-adapter E2E, opt-in live OpenApply
- Milestone 4: `test_candidate_validation_4a.py`,
  `test_document_generation_4b.py`, `test_m4_acceptance_audit.py`

### 1.5 External dependencies

Runtime:
- Python 3.12
- `PyYAML>=6.0`
- SQLite via `sqlite3` standard library
- DeepSeek over standard-library HTTP (`urllib`)

Development/QA:
- `coverage>=7.0` (optional `dev` dependency)

Not installed/used:
- Playwright
- Gmail/Google client libraries
- OpenApply runtime dependency
- Any live DeepSeek SDK

### 1.6 Current application workflow

What the repository can actually do today:

```text
config loading
    -> synthetic fixtures / test-only discovery
    -> job normalization
    -> duplicate detection
    -> SQLite persistence
    -> Stage A eligibility
    -> deterministic fake or DeepSeek scoring
    -> ranking
    -> test-only synthetic document generation
    -> submission policy evaluation
    -> application row + document/answer rows
    -> state transitions
```

What it cannot do today:

- Discover from a real source.
- Generate real resume/cover-letter documents.
- Validate factual claims in generated documents.
- Register or log into employer accounts.
- Fill or submit a real application.
- Read Gmail.
- Run as a persistent worker.
- Show a dashboard.

### 1.7 Existing security controls

- Supervised submission mode by default.
- `auto_submit_enabled: false`.
- Monthly limit fixed at 300.
- Daily/per-employer/cooldown placeholders.
- No CAPTCHA bypass; configuration rejects it.
- Gmail read-only scopes only; send/delete rejected.
- DeepSeek cannot authorize submission; configuration and client reject it.
- DeepSeek disabled by default and requires an API key from the environment.
- DeepSeek prompts exclude contact details, immigration records, EEO data, and unverified facts.
- Prompt instructs the model to treat job postings as untrusted input.
- Append-only `audit_logs` with hash chain and update/delete triggers.
- Employer accounts store `credential_reference`, never a password column.
- Foreign keys enabled; unique constraints for jobs, applications, documents, answers, emails.
- Dashboard host is loopback-only; public dashboard rejected.
- Application state transitions are now enforced in `ApplicationRepository.update_status` (QA safety fix).
- Test environment removes `DEEPSEEK_API_KEY` and uses temporary `OPENAPPLY_HOME`/database.

---

## 2. Test coverage by requirement

### 2.1 Unit tests

| Requirement | Test files |
|---|---|
| Candidate profile validation | `test_candidate_profile_qa.py`, `test_candidate_knowledge_base.py` |
| Immigration eligibility | `test_immigration_qa.py`, `test_eligibility.py` |
| Job parsing/normalization | `test_normalization.py`, `test_qa_fixture_normalization.py` |
| Duplicate job detection | `test_deduplication.py`, `test_qa_fixture_normalization.py` |
| Job scoring/ranking | `test_scoring_ranking_qa.py`, `test_deepseek.py`, `test_models.py` |
| Missing information handling | `test_candidate_profile_qa.py`, `test_submission_authorization_qa.py` |
| Resume/document validation | `test_document_validation_contract_qa.py`, `test_document_validation_qa.py` (contract implemented; production generator still missing) |
| Application state transitions | `test_application_safety_qa.py`, `test_state_machine.py`, `test_retry_idempotency_qa.py` |
| Application limits | `test_application_limits_qa.py`, `test_submission_policy.py` |
| Submission authorization | `test_submission_authorization_qa.py`, `test_submission_policy.py` |
| Retry/idempotency | `test_retry_idempotency_qa.py` |

### 2.2 Integration tests

| Interaction | Test |
|---|---|
| Python services + SQLite | `test_application_limits_qa.py`, `test_repositories.py`, `test_end_to_end_simulation.py` |
| Discovery + normalization | `test_qa_fixture_normalization.py`, `test_end_to_end_simulation.py` |
| Scoring + eligibility | `test_deepseek_sqlite_integration_qa.py`, `test_evaluation_service.py` |
| Candidate profile + resume generation | `test_end_to_end_simulation.py` uses a **test-only** `SyntheticDocumentGenerator`; production generator is missing |
| Application preparation + tracking | `test_end_to_end_simulation.py` |
| Gmail mocked | `test_gmail_mock_qa.py` |
| DeepSeek mocked | `test_deepseek.py`, `test_deepseek_sqlite_integration_qa.py` |
| OpenApply mocked | `test_openapply_mock_qa.py` |

### 2.3 End-to-end simulation

`tests/test_end_to_end_simulation.py` covers:

1. Discovering synthetic raw jobs.
2. Normalizing them.
3. Detecting duplicates.
4. Evaluating eligibility.
5. Scoring with a deterministic fake evaluator.
6. Ranking and selecting suitable jobs.
7. Generating test-only application materials.
8. Validating answers through the policy.
9. Creating application/document/answer records.
10. Tracking status through `APPLYING` → `REVIEW_REQUIRED`.

The QA discovery fixture contains 17 raw jobs → 15 unique jobs across:

- China, Singapore, USA, Canada, Netherlands
- Data Engineering, Technical Product Management, Technical Program Management

It includes duplicates, a closed job, an excluded employer, a below-target salary, a Workday job, and a LinkedIn job.

### 2.4 Negative and safety tests

| Requirement | Test |
|---|---|
| Unknown immigration blocks automatic submission | `test_submission_authorization_qa.py`, `test_immigration_qa.py` |
| Missing candidate information blocks | `test_submission_authorization_qa.py`, `test_candidate_profile_qa.py` |
| Unsupported resume claims rejected | `test_document_validation_contract_qa.py`; production generator still missing |
| AI cannot authorize its own submission | `test_submission_authorization_qa.py`; `SubmissionContext` has no AI approval field |
| Duplicate applications blocked | `test_application_limits_qa.py`, `test_retry_idempotency_qa.py`, policy tests |
| Monthly/daily limits cannot be bypassed | `test_application_limits_qa.py`, `test_submission_policy.py`, `test_submission_authorization_qa.py` |
| Failed browser interactions do not produce false success | `test_application_safety_qa.py` via outcome mapping; real browser missing |
| CAPTCHA/login walls cause human handoff | `test_application_safety_qa.py` maps to `REVIEW_REQUIRED`; real browser missing |
| Retry cannot accidentally submit twice | `test_retry_idempotency_qa.py`; duplicate constraints, idempotency keys, state machine |
| Sensitive information not written to logs | `test_security_logging_qa.py`; no production logging exists yet |
| Real submission disabled during testing | `test_submission_authorization_qa.py`, configuration tests; no browser integration |

---

## 3. Test execution results

Command:

```bash
cd /Users/kunhu/Projects/job-application-agent
./scripts/run_tests.sh
```

Result:

```text
Ran 302 tests in 4.629s
OK (skipped=3)
```

| Metric | Result |
|---|---:|
| Total tests | 302 |
| Passed | 299 |
| Failed | 0 |
| Skipped | 3 |
| Errors | 0 |
| Statement coverage | **89.36%** |
| Branch coverage | **73.74%** |
| Combined coverage | **85.88%** |

Skipped tests:

1. `test_live_gmail_oauth_is_not_enabled` — no real Gmail integration or credentials (Milestone 5).
2. `test_real_openapply_mcp_is_not_started` — the mocked suite does not start a real OpenApply MCP process; use the opt-in live test.
3. `test_read_only_handshake_and_stats` — opt-in live OpenApply smoke test not configured.

Coverage command:

```bash
./scripts/run_tests_with_coverage.sh
```

Coverage is reduced by intentionally empty interface files and placeholder packages. The implemented core (models, repositories, eligibility, policy, normalization, dedupe, scoring, ranking, CLI) is roughly 73–100% covered.

---

## 4. Critical defects and security concerns

> Historical findings from the first audit. See the **P0 remediation update**
> at the top for current status.

### Critical

**D1. The production workflow cannot submit an application.**
There is no OpenApply MCP client, no Playwright browser engine, and no submission executor. The policy engine can return `ALLOWED`, but nothing in production consumes that decision.

**D2. Policy inputs are caller-supplied, not bound to the database.**
`SubmissionContext` accepts `candidate_profile_complete`, `candidate_information_verified`, `duplicate_exists`, `monthly_submissions`, `daily_submissions`, `employer_submissions_today`, and `explicit_authorization` directly. A buggy or malicious caller could pass zero counters or `duplicate_exists=False` and bypass controls. Tests prove the engine, but there is no production service that computes these values from SQLite and the knowledge base.

**D3. Explicit authorization is a boolean, not a verified human approval record.**
`SubmissionPermissionRepository` exists, but the policy does not consume a stored permission record or approval token. In selective mode, any caller that sets `explicit_authorization=True` can authorize automatic submission.

**D4. No document generation or factual claim validation.**
The policy only checks `DocumentRecord.validation_status`. There is no production generator and no validator that rejects unsupported resume claims. A caller could mark a document `PASSED` without validating it.

### High

**D5. Browser/CAPTCHA/login handoff is not implemented.**
`applications/outcomes.py` defines the correct mapping, but no real browser engine calls it. `ApplicationStatus` has no `needs_human` state; `REVIEW_REQUIRED` is the current handoff state.

**D6. Submitted status can be set without confirmation evidence.**
`ApplicationRepository.update_status` now enforces the state machine, but a caller can still move `APPLYING` → `SUBMITTED` without a browser confirmation. `ApplicationRepository.create` can also create an application directly in `SUBMITTED`. A submission service must require a `SubmissionOutcome.SUBMITTED` plus confirmation evidence.

**D7. OpenApply integration missing.**
Only `integrations/openapply/interfaces.py` and a test mock exist.

**D8. Gmail integration missing.**
Only a read-only interface and `emails` table exist. Application status updates and recruiter email tracking are manual.

**D9. Scheduler/retry/recovery engine missing.**
`WorkflowEventRepository` supports idempotency keys, and applications have unique constraints, but there is no persistent worker that enforces retries, cooldowns, restart recovery, or scheduled sync.

**D10. Concrete discovery adapters missing.**
No real Greenhouse, Lever, Ashby, Workday, career-page, LinkedIn-assisted, or Chinese-platform discovery.

### Medium

**D11. Candidate validation is incomplete.**
`CandidateKnowledgeBase.completeness_for_market` checks presence/verification, but not email format, date ordering, duplicate IDs, overlapping employment, or evidence quality.

**D12. Deduplication may merge distinct roles.**
The unique employer/title/location key can merge different teams or locations with identical text. The primary record can change based on description length/direct ATS, and there is no human review queue for ambiguous merges.

**D13. No production logging/redaction.**
There is no persistent application log with redaction. DeepSeek HTTP error bodies are retained in error messages; they may contain provider-side data. Tests only verify that API keys are not echoed.

**D14. Submission permissions can be overwritten.**
`SubmissionPermissionRepository.record` upserts by application/policy version. An earlier decision can be replaced without a separate audit entry.

**D15. No encryption-at-rest or retention policy.**
The SQLite database and generated documents rely on OS disk encryption. No automatic retention/deletion policy exists.

**D16. DeepSeek HTTP transport is not tested live.**
`UrllibTransport` is covered only structurally. There is no opt-in live test, no key storage in Keychain, and no response-size/timeout boundary tests beyond the configured timeout.

### Low

**D17. No `needs_human` application status.** `REVIEW_REQUIRED` is used for human handoff; semantics are workable but less explicit.
**D18. Stage A review cases still call the AI.** This is intentional for human scoring, but it increases cost and data exposure for uncertain jobs.
**D19. Idempotency keys are optional.** Callers can omit them.
**D20. Explicit country-code aliases are narrow.** `Market("USA")` is invalid; location inference works, but explicit `country_code: "USA"` would normalize to unknown.
**D21. CLI is demo-only.** It has no production `run`/`work` command that executes the full pipeline.

---

## 5. Missing functionality

1. OpenApply MCP stdio client and tool wiring.
2. Playwright browser automation, form inspection, fill, screenshot, confirmation detection.
3. Employer account registration/login and human handoff.
4. Gmail OAuth/read-only ingestion/classification.
5. Resume, cover-letter, DOCX/PDF generation.
6. Factual claim validator against the candidate knowledge base.
7. Persistent scheduler, retry policy, restart recovery.
8. Concrete discovery adapters for all target markets/platforms.
9. Dashboard.
10. Production orchestration service that binds all components and computes policy inputs from SQLite.
11. Opt-in live integration tests for DeepSeek, OpenApply, Gmail, and Playwright.

---

## 6. Recommended fixes, prioritized

### P0 — before any selective autonomy

1. **Build a `SubmissionService`** that constructs `SubmissionContext` from SQLite, the knowledge base, documents, answers, and counters. Do not accept policy-critical booleans from arbitrary callers.
2. **Bind explicit authorization to a stored `SubmissionPermissionRecord`** created by a human approval flow. The policy must read that record, not a bare boolean.
3. **Implement document generation + factual claim validation**; require `validation_status=PASSED` only after validating claims against verified facts.
4. **Require confirmed submission evidence** for `SUBMITTED`; forbid direct `create(status=SUBMITTED)` and require `SubmissionOutcome.SUBMITTED` plus confirmation.
5. **Implement the browser outcome pipeline** so CAPTCHA/login/OTP always produce `REVIEW_REQUIRED` and failed forms never produce success.

### P1 — core production integrations

6. OpenApply MCP client (Milestone 3).
7. Gmail read-only OAuth integration with sender/domain verification.
8. Persistent scheduler with retries, idempotency, restart recovery, and counters.
9. Concrete discovery adapters for Greenhouse, Lever, Ashby, Workday, career pages, LinkedIn-assisted discovery, and Chinese platforms.
10. Employer account manager with Keychain references and human handoff.

### P2 — hardening

11. Candidate validation: email format, date consistency, duplicate IDs, evidence quality.
12. Deduplication review queue for ambiguous employer/title/location merges.
13. Log redaction, retention, and secure document storage.
14. Keychain-backed DeepSeek key storage and opt-in live tests.
15. Encryption/retention policy for SQLite and generated documents.

### P3 — usability and clarity

16. Add `NEEDS_HUMAN` status or document that `REVIEW_REQUIRED` is the handoff state.
17. Validate review categories against configuration at runtime.
18. Broaden explicit country-code normalization.
19. Add a production CLI `run` command once the orchestrator exists.

---

## 7. Testing infrastructure added

| Item | Location |
|---|---|
| Shared temporary DB / fixtures / helpers | `tests/support.py` |
| External-service fakes | `tests/fakes.py` |
| QA discovery fixture (17 raw / 15 unique jobs) | `tests/fixtures/qa_discovery_jobs.json` |
| Test package marker | `tests/__init__.py` |
| Test command | `scripts/run_tests.sh` |
| Coverage command | `scripts/run_tests_with_coverage.sh` |
| Testing documentation | `docs/testing.md` |
| Coverage dependency | `pyproject.toml` optional `dev` extra |
| Coverage artifacts ignored | `.gitignore` |
| Submission service | `src/job_agent/applications/submission_service.py` |
| Human authorization migration | `src/job_agent/database/migrations/002_submission_authorization.sql` |
| Document claim validator | `src/job_agent/documents/validation.py` |

Test database isolation:

- Each test uses a temporary SQLite database via `tests/support.py::temporary_database`.
- Tests never use `data/job_agent.sqlite3`.
- `tests/support.py::test_environment` sets `JOB_AGENT_ENV=test`, points `OPENAPPLY_HOME` at a temporary directory, and removes `DEEPSEEK_API_KEY`.

External-service strategy:

- DeepSeek: injected `FakeDeepSeekTransport`; no network.
- OpenApply: `MockOpenApplyClient`.
- Gmail: `MockGmailClient` with read-only methods only.
- Browser: `CaptchaBrowser` and `FailingBrowser` contract fakes.
- Documents: `SyntheticDocumentGenerator` is explicitly test-only; production generator remains missing.

---

## 8. Exact reproduction commands

```bash
cd /Users/kunhu/Projects/job-application-agent

# Full suite
./scripts/run_tests.sh

# Coverage
./scripts/run_tests_with_coverage.sh

# Specific QA areas
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_end_to_end_simulation -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_submission_authorization_qa -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_application_limits_qa -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_retry_idempotency_qa -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_gmail_mock_qa -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_openapply_mock_qa -v
PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_deepseek_sqlite_integration_qa -v
```

Expected result:

```text
Ran 302 tests in ~4.8s
OK (skipped=3)
```

No command in this audit submits an application, contacts an employer, sends email, connects a real Gmail account, or uses a real API key.
