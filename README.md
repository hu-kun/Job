# Job Agent — Milestone 2

A local-first, Python-owned job application automation system for **China,
Singapore, the United States, Canada, and the Netherlands**.

Milestones 1–5 implement:

- project configuration and documentation
- SQLite schema, migrations, and repositories
- core candidate, job, evaluation, eligibility, and application models
- country-specific immigration schema and deterministic assessment
- Stage A hard-eligibility engine
- deterministic submission-policy engine
- job normalization, market inference, and salary parsing
- job deduplication by URL, source identifier, and employer/title/location
- DeepSeek API client with injectable transport
- weighted AI job-fit scoring with explanations and persistence
- OpenApply MCP stdio client with timeouts, reconnection and validation
- incrementally implemented discovery adapters
- definite/ambiguous job deduplication with source traceability
- DiscoveryIngestionService with Python SQLite as the authoritative job store
- synthetic candidate, job, and score fixtures
- unit and integration tests

It does **not** use Playwright for application forms, access Gmail, create
employer accounts, or submit real applications. The DeepSeek client is
implemented but disabled by default and requires an explicit API key.

## Safety boundaries

- No real candidate data. All fixtures are synthetic.
- No production OpenApply data.
- No real Gmail account or OAuth flow.
- No real employer accounts.
- No real applications or submissions.
- No CAPTCHA bypass.
- Supervised mode is the default.
- The AI score is never sufficient to authorize a submission.

## Quick start

```bash
cd /Users/kunhu/Projects/job-application-agent

# Python 3.12 environment
~/.pyenv/versions/3.12.11/bin/python3 -m venv .venv
.venv/bin/python -m pip install -e .

# Validate configuration
PYTHONPATH=src .venv/bin/python -m job_agent check-config

# Create data directories and apply migrations
PYTHONPATH=src .venv/bin/python -m job_agent init-db

# Load synthetic candidate, jobs, and scores into SQLite
PYTHONPATH=src .venv/bin/python -m job_agent seed-synthetic

# Run deterministic Stage A + submission-policy demo
PYTHONPATH=src .venv/bin/python -m job_agent demo

# Run normalization/deduplication demo
PYTHONPATH=src .venv/bin/python -m job_agent dedupe-demo

# Check DeepSeek configuration without network calls
PYTHONPATH=src .venv/bin/python -m job_agent deepseek-check

# Run tests
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

`PYTHONPATH=src` is only needed if the package is not installed with
`pip install -e .`.

## Target markets and job families

Markets: `CN`, `SG`, `US`, `CA`, `NL`.

Initial job-family priorities:

- Data Engineering
- Technical Product Management
- Technical Program Management

The data model is generic; additional job families are configuration and
fixture changes, not schema changes.

## Architecture

Python owns the workflow. Claude Code is a development tool, not a production
dependency. DeepSeek is an inference service, not an orchestrator. OpenApply is
an integration, not the owner of candidate facts, immigration rules, or
submission policy.

```
config/ + data/
      |
      v
+------------------- Python workflow -------------------+
| candidate knowledge base -> eligibility -> policy      |
| discovery -> normalization/dedup -> AI evaluation      |
| documents -> accounts -> browser -> Gmail              |
| SQLite repositories + audit logs                       |
+--------------------------------------------------------+
      |
      v
OpenApply MCP, DeepSeek, Playwright, Gmail (later milestones)
```

Component interfaces are defined in:

- `src/job_agent/discovery/interfaces.py`
- `src/job_agent/evaluation/interfaces.py`
- `src/job_agent/documents/interfaces.py`
- `src/job_agent/accounts/interfaces.py`
- `src/job_agent/integrations/deepseek/interfaces.py`
- `src/job_agent/integrations/openapply/interfaces.py`
- `src/job_agent/integrations/gmail/interfaces.py`
- `src/job_agent/integrations/browser/interfaces.py`
- `src/job_agent/database/protocols.py`

Detailed design: [docs/architecture.md](docs/architecture.md).
Decisions and trade-offs: [docs/decisions.md](docs/decisions.md).
Security and privacy: [docs/security.md](docs/security.md).

## Implemented in Milestones 1–2

### Candidate knowledge base

Separate records for identity, education, employment, achievements, skills,
research, career preferences, salary expectations by market, immigration
profiles, resumes, cover-letter templates, and verified application answers.

Every important career claim carries a verification status and source
evidence. AI may select, summarize, and rephrase verified achievements, but
cannot add facts.

Milestone 4A adds deterministic candidate-fact validation:
`candidate/validation.py` derives `CandidateFact` records with explicit
`VERIFIED`, `USER_PROVIDED_UNVERIFIED`, `UNKNOWN`, and `CONFLICTED` states.
It validates email format, date order, overlapping employment (with explicit
`allows_concurrent` support), duplicate/conflicting facts, missing evidence,
duplicate evidence IDs, and profile-version provenance. Unverified information
is never promoted automatically; conflicts remain visible for human review.

Milestone 4B adds production document generation:
`documents/generation.py` selects only VERIFIED facts with evidence, emits
structured `DocumentClaim` objects, validates every claim through
`DocumentValidationService`, renders local DOCX and PDF files, stores versioned
documents, and rejects unsupported claims. Changing candidate evidence
invalidates document validation; changing a document bumps the application
version and invalidates prior human approval. The test-only
`SyntheticDocumentGenerator` remains separate.

Milestone 5 adds:
- atomic SQLite transactions for human authorization permission + audit
- atomic submission confirmation + audit
- concurrent authorization/confirmation safety and rollback tests
- a production-shaped `WorkflowOrchestrator` connecting discovery, ingestion,
  candidate validation, eligibility, scoring/ranking, application creation,
  document generation/validation and submission-policy evaluation
- dry-run orchestration without application/document/permission writes
- a documented development-only human approval boundary

### Immigration

Five country-specific profiles. `None` means unknown. Boolean fields are
nullable and never default to `false`. Placeholder market rules are in
`config/markets.yaml`; the engine returns `review_required` rather than making
a legal conclusion from a placeholder.

### Eligibility

Stage A is deterministic and checks:

- job availability
- country/location preference
- employer exclusion
- duplicate application
- employment type
- work arrangement
- seniority
- salary expectation by market/currency
- immigration/work authorization/sponsorship
- listed qualifications against verified facts

Each check returns `pass`, `fail`, or `review`.

### Job normalization and deduplication

Milestone 2 adds a source-agnostic normalizer:

- field aliases for employer, title, description, location, URL, salary
- market inference for CN/SG/US/CA/NL from location aliases
- salary parsing for CNY/RMB, SGD, USD, CAD, EUR, GBP, HKD, AUD, CHF
- monthly/annual period detection
- canonical URL normalization (tracking parameters removed)
- employment type, work arrangement, and seniority inference

Deduplication merges records matching any of:

- canonical application URL
- source + source job identifier
- normalized employer + title + location

The primary record keeps a stable ID and fills missing facts from duplicates.
Direct ATS records and richer/open descriptions are preferred as primary.

### DeepSeek evaluation

`integrations/deepseek/client.py` provides:

- injected transport (tests use a fake; no network in the suite)
- API key only from the configured environment variable
- `enabled: false` gate and a hard rejection of submission authorization
- retry on 429/5xx
- job-fit prompt with a fixed six-dimension rubric
- deterministic weighted score computed in Python
- response validation and JSON-fence handling

Weights:

- technical skills and experience: 30%
- role responsibilities: 20%
- seniority and career progression: 15%
- compensation: 15%
- location and working arrangement: 10%
- industry and company fit: 10%

Candidate context for the model is limited to verified, job-relevant facts.
Contact details, current location, immigration records, EEO data, and
unverified claims are excluded.

`evaluation/service.py` runs Stage A first. A hard failure skips the AI call.
A review result still gets an AI score for the human reviewer but is marked as
not passing Stage A. Scores persist with model, prompt version, timestamp,
subscores, explanation, and job-description snapshot.

### Discovery and OpenApply integration

`src/job_agent/integrations/openapply/mcp_client.py` implements an async MCP
stdio client with initialization, tool discovery, per-call timeouts,
connection-error handling, process termination and explicit reconnection. It
validates tool names before invocation and captures stderr.

`src/job_agent/integrations/openapply/adapter.py` uses only read-only
OpenApply tools: `search_jobs`, `get_job` and `index_stats`. It never calls
profile, pack, fill, submit or dashboard tools. OpenApply is treated as an
external discovery source; Python owns normalization, candidate data,
immigration rules and submission policy.

Discovery adapters:

- Greenhouse public board API
- Lever public postings API with US/EU fallback
- Ashby public job-board API
- Workable public widget API
- SmartRecruiters public postings API
- Workday public CXS discovery (discovery-only; forms still unsupported)
- Company career pages via public JSON-LD `JobPosting` data
- Chinese recruitment platforms via user-provided/authorized exports only
- LinkedIn-assisted discovery via user-provided records only

No adapter scrapes LinkedIn, bypasses authentication/CAPTCHA or uses an
unofficial Chinese-platform API.

`discovery/ingestion.py` persists normalized jobs in Python SQLite. Definite
duplicates are merged only for identical canonical application URLs or
same-source job identifiers. Employer/title/location matches across different
source records are returned as ambiguous review groups and remain separate
source records. Original source metadata is preserved in `Job.raw`.

### Submission policy

An application is eligible only when all configured conditions pass. In
supervised mode even an eligible application requires human approval.
Selective automatic submission is available by configuration but disabled by
default. The AI score is an input; it is never the authorizer.

Conditions include score threshold, hard eligibility, candidate completeness
and verification, document validation, duplicate protection, ATS permission,
verified mandatory answers, monthly limit (300), daily/per-employer limits,
cooldown, spacing, and explicit authorization.

### P0 submission authorization and document validation

`src/job_agent/applications/submission_service.py` builds every policy input
from SQLite and the candidate knowledge base. Callers supply only an
application ID; counters, duplicate flags and verification booleans are not
accepted from callers.

Human approval is persisted in `submission_permissions` and tied to a SHA-256
fingerprint of the application version, candidate version, policy version,
document versions/content hashes/validation reports and answer content.
Changing materials invalidates the approval. AI/system sources are rejected;
only allowlisted human sources can authorize.

`src/job_agent/documents/validation.py` requires structured claims with
evidence IDs and validates them against verified candidate facts. A document
cannot be stored as `PASSED` without a validated report. The production
document generator is still pending; the test-only generator uses this
validator.

`SUBMITTED` is protected: applications cannot be created or transitioned
directly into it. Only a verified `SubmissionOutcome.SUBMITTED` with
confirmation evidence can confirm a submission. Failed/CAPTCHA/login/OTP
outcomes never produce a success record.

### Audit

`audit_logs` is append-only, enforced by SQLite triggers. Records form a hash
chain and include application ID, job ID, candidate-profile version, document
versions, answers, policy decision, timestamp, and confirmation evidence.
`AuditRepository.verify_chain` recomputes the chain and detects tampering.

## Database schema

Migrations live in `src/job_agent/database/migrations/`.

Required entities:

`candidate_profile`, `achievements`, `education`, `employment_history`,
`immigration_profiles`, `career_preferences`, `resumes`, `jobs`, `job_scores`,
`employer_accounts`, `documents`, `applications`, `application_answers`,
`emails`, `workflow_events`, `submission_permissions`, `audit_logs`.

Additional supporting tables: `candidate_skills`, `research_experience`,
`cover_letter_templates`, `verified_application_answers`, `schema_migrations`.

Generated documents are stored under `data/documents/` and referred to by path
and content hash; large blobs are not stored in SQLite.

## Synthetic fixtures

- `data/candidate/synthetic_candidate.json`
- `data/candidate/resumes/synthetic_master.md`
- `data/candidate/cover_letter_templates/synthetic_general.md`
- `data/jobs/synthetic_jobs.json`
- `data/jobs/synthetic_job_scores.json`

Everything is fabricated. Emails end in `.test`, URLs use `.test` domains, and
the candidate is fictional.

## Testing and QA

- Testing guide: [docs/testing.md](docs/testing.md)
- QA audit report: [QA_AUDIT.md](QA_AUDIT.md)
- Full suite: `./scripts/run_tests.sh`
- Coverage: `./scripts/run_tests_with_coverage.sh`

The test suite uses temporary SQLite databases, synthetic fixtures, and mocked
external services. It does not use real API keys, Gmail, employer accounts, or
browser submissions.

## Current limitations

- DeepSeek is implemented but disabled by default and has no live API test.
- OpenApply MCP client and read-only discovery adapters are implemented; a
  live opt-in smoke test exists but is not part of the default suite.
- Company career pages are JSON-LD only; arbitrary career-page scraping is not
  attempted.
- Chinese-platform and LinkedIn-assisted adapters ingest user-provided records
  only; no unauthorized scraping.
- Document generation is deterministic and local; PDF uses a basic Helvetica
  text layout (ASCII-safe). DOCX preserves Unicode. Rich PDF layout and CJK PDF
  fonts are later enhancements.
- No LLM-generated claim text is used in production generation; DeepSeek
  remains available for future non-claim wording with claim-level validation.
- Human approval is development-only: the source/actor fields are
  caller-supplied and not an authentication boundary. See
  `docs/human-approval-boundary.md`.
- No Gmail OAuth.
- No employer account registration.
- No Playwright automation.
- No dashboard.
- The workflow orchestrator is implemented and tested locally; there is no
  persistent scheduler or browser submission executor.
- Immigration rules are placeholders and intentionally force review for
  sponsorship/permit cases.
- Daily, per-employer, cooldown, and spacing limits are conservative
  placeholders pending user confirmation.
- The earlier `openapply_orchestrator/` Phase 0 prototype is retained for
  reference but is not part of the production architecture.

## Next milestone

Milestone 6: Gmail OAuth/read-only integration, employer account management,
and browser automation. No Milestone 6 work has started.
