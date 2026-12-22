# Architecture — Milestone 1

## 1. Ownership boundaries

| Concern | Owner |
|---|---|
| Candidate facts, verification, resume versions | Python candidate knowledge base |
| Immigration rules and eligibility | Deterministic Python engine + versioned YAML |
| Submission authorization | Deterministic Python policy engine + SQLite audit |
| Job discovery | Python discovery interfaces; OpenApply/ATS adapters later |
| AI scoring and drafting | DeepSeek integration, called by Python |
| ATS form automation | Playwright/OpenApply integration, called by Python |
| Email | Read-only Gmail integration, called by Python |
| Development | VS Code + Claude Code |

Claude Code is not a runtime dependency. DeepSeek does not orchestrate the
workflow and cannot authorize a submission. OpenApply does not own the candidate
profile, immigration rules, or submission policy.

## 2. Component interfaces

Every component communicates through a Python protocol and shared database
records:

- `discovery.JobDiscoverySource.discover() -> list[Job]`
- `evaluation.JobEvaluator.evaluate(job, candidate) -> JobScore`
- `documents.DocumentGenerator`
- `accounts.EmployerAccountManager`
- `integrations.deepseek.AIClient`
- `integrations.openapply.OpenApplyClient`
- `integrations.gmail.GmailReadOnlyClient`
- `integrations.browser.BrowserAutomation`
- Repository protocols in `database/protocols.py`

Milestone 1 implements the candidate, database, eligibility, policy, and
application-state interfaces. The rest are contracts with no runtime adapter.

## 3. Data flow

```
synthetic/real discovery
        |
        v
Job normalization + deduplication        (Milestone 2)
        |
        v
Stage A deterministic eligibility        (Milestone 1)
        |
        v
Stage B AI fit score                     (Milestone 2)
        |
        v
Document generation + validation         (Milestone 4)
        |
        v
Deterministic submission policy          (Milestone 1)
        |
        +--> DENIED
        +--> REVIEW_REQUIRED -> human
        +--> ALLOWED -> supervised human approval
                         or selective auto-submit
        |
        v
Browser/ATS submission + audit            (Milestones 3/5/6)
```

## 4. Candidate knowledge base

The knowledge base is the only source of candidate facts. It separates:

- identity/contact
- education
- employment history
- verified achievements and quantitative results
- verified technical skills
- research experience
- career preferences
- target titles, countries, cities
- salary expectations by market and currency
- work arrangement preferences
- resume versions
- cover-letter templates
- verified application answers

Every important claim has a `verification_status` and optional `evidence`
reference. AI may select, summarize, and rephrase verified achievements. It
cannot create employers, titles, dates, skills, education, responsibilities, or
metrics.

`candidate/validation.py` derives explicit `CandidateFact` records containing
fact ID, category, value, state (`VERIFIED`, `USER_PROVIDED_UNVERIFIED`,
`UNKNOWN`, `CONFLICTED`), evidence IDs/source, timestamps and profile version.
It validates dates, overlap, duplicates/conflicts and provenance without
promoting unverified or unknown facts.

## 5. Immigration

Country profiles exist for CN, SG, US, CA, NL. The fields distinguish:

- citizenship
- current residence status
- work authorization
- work-permit eligibility
- employer sponsorship requirement
- existing work permit and expiry
- employer sponsorship availability

Unknown values are `None`, never `False`. Rules live in `config/markets.yaml`,
not in application logic. Placeholder rules produce `review_required` for
sponsorship/permit uncertainty. The engine never asks an LLM for a legal
conclusion.

## 6. Normalization and deduplication

Raw source records enter `discovery/normalization.py`, which:

- maps source-specific field names to `Job`
- infers the market from explicit country codes or location aliases
- parses CNY/RMB, SGD, USD, CAD, EUR, GBP, HKD, AUD, CHF salaries
- detects monthly/annual periods
- canonicalizes URLs for deduplication
- infers employment type, work arrangement, and seniority
- leaves missing facts as `None`/unknown for downstream review

`discovery/deduplication.py` merges only definite duplicates:

- identical canonical application URL
- identical source + source job identifier

Employer/title/location matches across different source records are
**ambiguous**, not definite. They remain separate records and are returned as
`AmbiguousGroup` review flags. This avoids merging distinct positions at the
same employer and preserves every source record in SQLite (`Job.raw` retains
source metadata). Definite merges keep a stable primary ID and fill missing
fields from duplicates.

`discovery/ingestion.py` persists normalized/unique jobs into Python SQLite.
OpenApply and direct ATS adapters are discovery inputs; Python remains the
owner of jobs, candidate facts, eligibility and submission policy.

Concrete adapters live in `discovery/adapters/`: Greenhouse, Lever, Ashby,
Workable, SmartRecruiters, Workday discovery, company career-page JSON-LD,
Chinese-platform user exports, and LinkedIn-assisted user records. No adapter
scrapes LinkedIn, bypasses authentication/CAPTCHA or uses an unofficial
Chinese-platform API. Workday remains discovery-only.

## 7. Stage A eligibility

The engine returns one check per rule with `pass`, `fail`, or `review`.

Hard failures include closed jobs, excluded employers, duplicate applications,
country outside preferences, employment type/arrangement/seniority mismatch,
salary below target, and known immigration ineligibility.

Reviews include unknown country, unknown salary, unknown immigration,
unmatched qualifications, and missing candidate facts.

## 8. Stage B AI evaluation

`integrations/deepseek/client.py` calls DeepSeek with a fixed six-dimension
rubric. Python validates the response and computes the weighted score, so the
model cannot change the weights. Candidate context is limited to verified,
job-relevant facts; contact details, current location, immigration records, EEO
data, and unverified claims are excluded.

Weights: technical skills 30%, role responsibilities 20%, seniority 15%,
compensation 15%, location/arrangement 10%, industry/company 10%.

The score is an input to policy, not an authorization. Model, prompt version,
timestamp, explanation, subscores, and job-description snapshot persist in
`job_scores`. `evaluation/service.py` runs Stage A first; a hard failure skips
the AI call.

Initial bands:

- below 70: reject
- 70–84: human review
- 85–92: eligible for application preparation
- 93–100: high priority

## 9. Submission policy

Deterministic conditions:

1. score ≥ 85
2. hard eligibility passes
3. candidate profile complete and verified
4. generated documents pass factual validation
5. no duplicate application
6. employer and ATS permitted
7. all mandatory answers verified
8. monthly count < 300
9. daily, per-employer, cooldown, and spacing limits
10. explicit authorization under policy

Supervised mode: all conditions can pass, but `auto_submit_allowed` remains
false and human approval is required.

Selective mode: automatic submission requires `mode: selective_auto`,
`auto_submit_enabled: true`, and explicit authorization. The architecture does
not change; only configuration does.

The AI model never approves its own submission.

### SubmissionService and human authorization

`applications/submission_service.py` is the authoritative submission path.
Callers pass only an application ID. The service loads the application, job,
candidate, latest score, documents, required answers, duplicate state and
submission counters from SQLite, computes Stage A eligibility and candidate
completeness, and evaluates policy.

Human approval is persisted in `submission_permissions` with an application
version, document-version snapshot, policy version and SHA-256 authorization
fingerprint. The fingerprint includes candidate version, document IDs/versions/
hashes/validation reports and answer content. Any material change invalidates
the approval. Only allowlisted human sources can authorize; AI/system labels
are rejected. Each approval appends an audit record.

`documents/validation.py` requires structured claims with evidence IDs. Claims
are checked against verified candidate evidence and unsupported numbers or
evidence IDs fail validation. `DocumentRepository` rejects `PASSED` without a
validated report.

`SUBMITTED` is protected: repository creation/transition guards reject direct
submission, and only a verified `SubmissionOutcome.SUBMITTED` with confirmation
evidence can confirm it through `SubmissionService`.

### Document generation and validation

`documents/generation.py` selects only VERIFIED records with evidence, emits
structured `DocumentClaim`s and renders local DOCX/PDF files. Resume selection
and cover-letter emphasis are job-specific but deterministic; no LLM prose is
used for claim-bearing text in this milestone.

`documents/validation.py` validates every claim against verified evidence,
rejects unsupported numbers/evidence, records candidate version, job ID,
validator version and claim fingerprint, and is the only path that can produce
a PASSED validation report. `DocumentRepository` rejects PASSED without a
validated report.

Document versions are retained. Candidate evidence version changes invalidate
affected documents to PENDING. Document creation/update bumps the application
version, which invalidates previous human submission approval.

## 10. Audit

`audit_logs` is append-only. Triggers reject `UPDATE` and `DELETE`. Each record
contains a hash chain, application/job IDs, candidate-profile version,
document versions, answers, policy decision, timestamp, and confirmation
evidence. `AuditRepository.verify_chain` recomputes the chain and detects
tampering if a trigger is disabled out of band.

## 11. Database conventions

- UUID-like text primary keys.
- ISO-8601 UTC timestamps.
- SQLite foreign keys enabled on every connection.
- Unique constraints on source posting IDs, application URLs, dedupe keys,
  candidate/market immigration profiles, documents, answers, Gmail message
  IDs, and submission-permission versions.
- Generated documents live on disk and are referenced by path + hash.
- Repository protocols hide SQL from workflow components.

## 12. Failure and recovery

Milestone 1 defines the state machine and idempotency keys. Later milestones add
the persistent scheduler, retry policy, and restart recovery. Duplicate
application protection and monthly counters are already represented in the
schema and policy inputs.

## Workflow orchestration (Milestone 5)

`agents/orchestrator.py` provides `WorkflowOrchestrator`, a local
production-shaped service that wires existing components:

1. discovery sources → `DiscoveryIngestionService`
2. normalization/deduplication → persisted SQLite jobs
3. candidate fact validation → `CandidateKnowledgeBase`
4. Stage A eligibility + Stage B scoring → `JobEvaluationService`
5. ranking → `rank_scores`
6. application creation/tracking → `ApplicationRepository`
7. resume/cover-letter generation → `DocumentGenerationService`
8. factual validation → `DocumentValidationService` via generation
9. policy evaluation → `SubmissionService.evaluate`

Dry-run mode generates and validates documents locally without application,
document or permission rows. Normal mode persists applications and versioned
documents. The orchestrator never calls `authorize`, `begin_submission`, or
`record_submission_outcome`; human approval and submission remain separate.

Authorization and successful submission confirmation are atomic transactions.
See `docs/human-approval-boundary.md` for the development-only status of the
current human approval boundary.


## Candidate provenance and evidence (Phase 6.1)

`candidate/provenance.py` adds:

- immutable `candidate_profile_versions`
- persisted `candidate_validation_reports`
- content-addressed evidence metadata and ownership links
- JSON import/export with explicit downgrade of imported verification claims
- evidence-change candidate-version bumps and document/report invalidation
- field-level evidence links (`candidate_evidence_links.fact_key`) with explicit
  human review (`reviewed_at`, `reviewed_by`)
- generation provenance: candidate version, job content hash, policy version,
  validation result and artifact evidence IDs

Evidence payloads live outside SQLite in the strict `SensitiveStorage` root.
SQLite stores hashes, relative paths and provenance only. The canonical
candidate profile remains the existing candidate tables; snapshots are
historical records, not a second source of truth.


## Candidate audit and deletion lifecycle (Phase 6.1 remediation)

The existing append-only audit chain now stores candidate-scoped events with
nullable application/job references and a candidate ID. Candidate profile and
evidence lifecycle events reuse `AuditRepository` and its hash chain.

Evidence deletion is a durable state machine (`evidence_deletions`) with
requested, invalidated, artifact_deleted and completed states. Startup
reconciliation completes interrupted deletions; shared content-addressed
artifacts are retained while another record references them.


## Preparation queue (Phase 6.2)

`queue/preparation.py` adds a small single-process SQLite queue:

- task types: `score_job`, `generate_documents`, `prepare_package`
- durable PENDING/RUNNING/RETRY_WAIT/COMPLETED/FAILED/CANCELLED lifecycle
- deterministic payload-based idempotency keys
- sequential worker with `BEGIN IMMEDIATE` claiming
- RUNNING recovery after restart
- bounded retry backoff and persisted error/result summaries
- 300/month limit enforced from persisted submitted-application counts
- no submission task type

Tasks call existing `JobEvaluationService`, `DocumentGenerationService` and
`WorkflowOrchestrator.prepare_job`; no full candidate/job content is copied into
the queue.


## Assessment and application packages (Phase 6.3)

`evaluation/assessment.py` produces one cached assessment per selected job:

- technical fit from verified evidence and job terms
- career fit from candidate preferences and deterministic eligibility checks
- readiness from supported/missing qualifications and candidate validation
- deterministic immigration feasibility status
- configurable weighted overall score and recommendation
- optional single DeepSeek call for technical/career/readiness; immigration is
  always deterministic

`applications/package.py` combines the assessment with existing production
resume/cover-letter generation and factual validation, persists document
references, and records missing information. Package preparation is for human
review and never authorizes submission.
