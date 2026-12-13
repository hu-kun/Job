# Job Agent — Milestone 1

A local-first, Python-owned job application automation system for **China,
Singapore, the United States, Canada, and the Netherlands**.

Milestone 1 implements the foundation only:

- project configuration and documentation
- SQLite schema, migrations, and repositories
- core candidate, job, evaluation, eligibility, and application models
- country-specific immigration schema and deterministic assessment
- Stage A hard-eligibility engine
- deterministic submission-policy engine
- synthetic candidate, job, and score fixtures
- unit tests

It does **not** call DeepSeek, connect to OpenApply, use Playwright, access
Gmail, create employer accounts, or submit real applications.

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

## Implemented in Milestone 1

### Candidate knowledge base

Separate records for identity, education, employment, achievements, skills,
research, career preferences, salary expectations by market, immigration
profiles, resumes, cover-letter templates, and verified application answers.

Every important career claim carries a verification status and source
evidence. AI may select, summarize, and rephrase verified achievements, but
cannot add facts.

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

### Submission policy

An application is eligible only when all configured conditions pass. In
supervised mode even an eligible application requires human approval.
Selective automatic submission is available by configuration but disabled by
default. The AI score is an input; it is never the authorizer.

Conditions include score threshold, hard eligibility, candidate completeness
and verification, document validation, duplicate protection, ATS permission,
verified mandatory answers, monthly limit (300), daily/per-employer limits,
cooldown, spacing, and explicit authorization.

### Audit

`audit_logs` is append-only, enforced by SQLite triggers. Records form a hash
chain and include application ID, job ID, candidate-profile version, document
versions, answers, policy decision, timestamp, and confirmation evidence.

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

## Milestone 1 limitations

- No DeepSeek client implementation.
- No OpenApply MCP client implementation.
- No discovery/normalization implementation; job fixtures are loaded directly.
- No document generation; fixtures only.
- No Gmail OAuth.
- No employer account registration.
- No Playwright automation.
- No dashboard.
- No actual workflow scheduler; only the state-transition map.
- Immigration rules are placeholders and intentionally force review for
  sponsorship/permit cases.
- Daily, per-employer, cooldown, and spacing limits are conservative
  placeholders pending user confirmation.
- The earlier `openapply_orchestrator/` Phase 0 prototype is retained for
  reference but is not part of the Milestone 1 production architecture.

## Next milestone

Milestone 2: DeepSeek API client, job normalization/deduplication, evaluation,
scoring explanations, and tests.
