# Decisions and trade-offs

## ADR-001: Python owns the workflow

**Decision:** All orchestration, persistence, eligibility, and submission
authorization are Python code.

**Why:** Claude Code is a development tool and may not be present at runtime.
DeepSeek is an inference service. OpenApply is an integration.

**Trade-off:** More Python code to maintain, but predictable behavior and
testability.

## ADR-002: DeepSeek never authorizes submissions

**Decision:** DeepSeek may score jobs and draft text. The deterministic policy
engine reads persisted facts and decides.

**Why:** Legal, eligibility, and submission decisions must be reproducible and
auditable. An LLM cannot be the authority for immigration or final approval.

**Trade-off:** The AI cannot resolve ambiguous cases automatically; those go to
human review.

## ADR-003: Unknown immigration values are `None`, not `False`

**Decision:** Nullable booleans and nullable enums for citizenship, residence,
authorization, permit eligibility, and sponsorship.

**Why:** A missing value is not a negative legal conclusion. Defaulting to
`False` would silently reject or misrepresent candidates.

**Trade-off:** More `review_required` outcomes until data is verified.

## ADR-004: Placeholder immigration rules force review

**Decision:** All five market rule sets initially use `unknown`/`null` and
`human_review_required: true`.

**Why:** The requirements prohibit unsupported immigration assumptions. Rules
will be updated independently of code after legal review.

**Trade-off:** Fewer automatically eligible applications in Milestone 1. This
is intentional.

## ADR-005: Supervised mode first

**Decision:** `mode: supervised`, `auto_submit_enabled: false`.

**Why:** Selective autonomy must be proven before enabling. Human review is the
default for exceptions and high-impact decisions.

**Trade-off:** Throughput is lower until the user explicitly enables selective
mode.

## ADR-006: SQLite with repository protocols

**Decision:** SQLite for local-first persistence, migrations in SQL files, and
thin repositories behind protocols.

**Why:** No server dependency, simple backup, easy local inspection, and
replaceable storage later.

**Trade-off:** Single-machine concurrency; no multi-user/server mode.

## ADR-007: Documents on disk, metadata in SQLite

**Decision:** Generated DOCX/PDF files live under `data/documents/`, with path
and content hash in SQLite.

**Why:** Keep the database small and documents inspectable.

**Trade-off:** Backups must include both the database and document directory.

## ADR-008: Gmail read-only and Keychain references

**Decision:** Read-only Gmail scopes initially. Credential references point to
macOS Keychain; no passwords in SQLite or JSON.

**Why:** Reduces blast radius and prevents plaintext credential storage.

**Trade-off:** Sending recruiter email is a later, explicitly authorized
feature.

## ADR-009: Workday and LinkedIn are not fully supported application adapters

**Decision:** Greenhouse, Lever, and Ashby are the initial fully supported
application adapters. Workday and LinkedIn are discovery/manual platforms.

**Why:** Workday uses per-employer accounts and multi-page wizards; LinkedIn
Easy Apply is not a reliable public application API. Representing them as fully
supported would be false.

**Trade-off:** More manual handoffs for those employers.

## ADR-010: Conservative rate-limit placeholders

**Decision:** Monthly limit is fixed at 300. Daily, per-employer, cooldown, and
spacing limits are conservative placeholders.

**Why:** The requirements specify the monthly ceiling but not the final daily
policy. Starting low avoids accidental bursts.

**Trade-off:** The user must confirm final limits before enabling selective
autonomy.

## ADR-011: Synthetic fixtures only in Milestone 1

**Decision:** No real candidate data is loaded. All names, employers, URLs,
metrics, and dates are fabricated.

**Why:** Development must not expose production OpenApply data or real PII.

**Trade-off:** Real-world parser and data-quality issues are not exercised yet.

## ADR-012: Normalize at the discovery boundary

**Decision:** Source-specific records are converted to `Job` by
`discovery/normalization.py`; missing values remain `None`/unknown.

**Why:** Every downstream component should see one schema. Silent defaults
would create false facts, especially for country and salary.

**Trade-off:** Some jobs require human review until country/salary is known.

## ADR-013: Python computes the weighted AI score

**Decision:** DeepSeek returns six subscores and an explanation. Python applies
the fixed weights and computes the final score.

**Why:** Prompt drift or model changes cannot alter the configured weighting.

**Trade-off:** The model's own overall score, if any, is ignored.

## ADR-014: DeepSeek is disabled by default and tested with a fake transport

**Decision:** The client requires `deepseek.enabled: true` and an API key. Unit
tests use an injected fake transport, so the suite makes no network calls.

**Why:** Prevent accidental spend/data transfer and make tests deterministic.

**Trade-off:** There is no live API smoke test in Milestone 2; that requires a
separate opt-in test with a real key.

## ADR-015: Scoring prompts minimize PII

**Decision:** Candidate context for AI scoring includes only verified,
job-relevant facts. Contact details, current location, immigration records, EEO
data, and unverified claims are excluded.

**Why:** The evaluator does not need sensitive data, and minimizing it reduces
cross-border/privacy risk.

**Trade-off:** Some questions that need personal context must be answered by a
human or by a later, separately governed prompt path.

## ADR-016: SubmissionService owns policy inputs

**Decision:** `SubmissionService` loads application, job, candidate, score,
documents, required answers, duplicate state and counters from SQLite and the
knowledge base. Callers pass only an application ID.

**Why:** The policy engine must not trust caller-supplied verification,
duplicate or limit booleans. This closes the P0 bypass.

**Trade-off:** The service is a new integration point and must keep its
queries aligned with the repository schema.

## ADR-017: Human authorization is fingerprinted and persisted

**Decision:** Human approval is stored in `submission_permissions` with an
application version, document-version snapshot, policy version and SHA-256
fingerprint. Any material change invalidates it. AI/system sources are
rejected.

**Why:** Approval must bind to the exact application materials a human saw and
must be auditable.

**Trade-off:** Every material edit requires a new human approval. A human-facing
UI/CLI approval boundary is still pending.

## ADR-018: Document claims require verified evidence

**Decision:** Generated documents emit structured claims with evidence IDs.
`documents/validation.py` validates them against verified candidate records.
`DocumentRepository` refuses `PASSED` without a validated report.

**Why:** The policy must not trust a bare validation status set by an
unverified generator.

**Trade-off:** The production document generator must emit claims; it is not yet
implemented. The test-only generator now exercises the validator.

## ADR-019: SUBMITTED is a protected state

**Decision:** Applications cannot be created or transitioned directly into
`SUBMITTED`. Only `SubmissionService.record_submission_outcome` with a verified
`SubmissionOutcome.SUBMITTED`, valid human authorization and confirmation
evidence can confirm a submission.

**Why:** Failed browser interactions and retries must never create false
success records.

**Trade-off:** Test fixtures that model historical submissions use an explicit
test-only SQL seed helper; production paths cannot bypass the guard.

## ADR-020: OpenApply is a read-only discovery integration

**Decision:** The OpenApply MCP client uses only `search_jobs`, `get_job` and
`index_stats` for Milestone 3. It never calls profile, pack, fill, submit or
dashboard tools.

**Why:** OpenApply must not own candidate data, immigration rules or submission
authorization. Python's SQLite database is authoritative.

**Trade-off:** Application form automation remains a later integration step.

## ADR-021: Ambiguous job matches are flagged, not merged

**Decision:** Only canonical application URL or same-source job identifier
matches merge automatically. Employer/title/location matches across different
source records become `AmbiguousGroup` review items and remain separate rows.

**Why:** Distinct positions at the same employer must not be silently merged,
and original source records must remain traceable.

**Trade-off:** More records require human dedup review, but fewer false merges.

## ADR-022: No unauthorized portal scraping

**Decision:** Chinese-platform and LinkedIn-assisted adapters ingest
user-provided or authorized-export records only. Career-page discovery reads
public JSON-LD from user-supplied URLs and does not crawl links.

**Why:** Respect platform terms, authentication boundaries and anti-scraping
protections.

**Trade-off:** Long-tail coverage is manual until an authorized official API is
integrated.

## ADR-023: Candidate facts have explicit states and evidence provenance

**Decision:** Candidate facts are derived as `CandidateFact` records with
`VERIFIED`, `USER_PROVIDED_UNVERIFIED`, `UNKNOWN`, or `CONFLICTED` state,
evidence identifiers/source, timestamps and profile version.

**Why:** Document generation must never treat an unknown or unverified fact as
verified. Conflicts must remain visible instead of being silently overwritten.

**Trade-off:** Profiles with missing evidence produce more human-review items.

## ADR-024: Documents are generated from verified facts only

**Decision:** The production generator selects only explicitly VERIFIED records
with evidence, emits structured claims, validates them, and rejects unsupported
claims. It does not use LLM prose for claim-bearing text in this milestone.

**Why:** A generated claim must be traceable to candidate evidence. LLM
wording can be added later only with the same claim-level validation.

**Trade-off:** Templates are more deterministic and less stylistically varied.

## ADR-025: DOCX/PDF rendering is local and dependency-free

**Decision:** DOCX is a minimal OOXML zip; PDF is a deterministic Helvetica
text PDF. No browser or external renderer is used.

**Why:** Reproducible local generation without browser/PDF service dependencies.

**Trade-off:** PDF layout is basic and ASCII-safe; richer layout/CJK fonts are a
later enhancement. DOCX preserves Unicode.

## ADR-026: Authorization and submission confirmation are atomic

**Decision:** Human authorization writes the permission row and audit event in
one `BEGIN IMMEDIATE` SQLite transaction. Successful submission confirmation
writes the status/event and audit record in one transaction. Repository methods
accept an existing connection so they do not commit independently.

**Why:** A crash or exception between the two writes must not leave an approval
or submission status without its audit trail, or vice versa.

**Concurrency:** `BEGIN IMMEDIATE` serializes writers. Repeated authorization
with the same fingerprint is idempotent; a different human actor cannot
overwrite an existing approval. Concurrent confirmation attempts can produce
only one SUBMITTED transition.

**Version mutation:** authorization and confirmation themselves do not bump the
application version; document/answer writes do. Any future version mutation
added to these operations must participate in the same transaction.

## ADR-027: Workflow orchestrator is dry-run first

**Decision:** `WorkflowOrchestrator` discovers/ingests, validates candidate
facts, evaluates eligibility and scores, generates and validates documents, and
evaluates submission policy. Dry-run generates documents without application,
document or permission rows. Normal mode persists applications, document
versions, scores and policy evaluations, but never authorizes or submits.

**Why:** The workflow must be inspectable before it is allowed to create
application state. Human approval remains a separate explicit operation.

## ADR-028: Credentials live only in the OS credential store

**Decision:** `CredentialStore` is injected into services. macOS uses Keychain,
native Windows uses Credential Manager, WSL2 fails closed until an approved
broker exists, and tests use an in-memory store.

**Why:** Environment variables, YAML, SQLite and files are easy to leak through
logs, backups, process listings and accidental commits.

**Trade-off:** WSL2 requires a future broker prototype and explicit acceptance
testing. The macOS and Windows implementations are platform-specific and must
be tested on their native hosts before production claims.
