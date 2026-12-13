# Security and privacy — Milestone 1

## Implemented safeguards

- No real candidate data; synthetic fixtures only.
- No production OpenApply profile access.
- No Gmail connection or OAuth flow.
- No employer account registration.
- No real applications or submissions.
- Gmail configuration permits read-only scopes only; send/delete are rejected
  by configuration validation.
- CAPTCHA bypass is rejected by configuration validation.
- DeepSeek submission authorization is rejected by configuration validation.
- Dashboard host must be loopback; public dashboard is rejected.
- `audit_logs` is append-only, enforced by SQLite triggers.
- The audit hash chain detects record mutation outside the app.
- Employer accounts store a Keychain reference, never a password column.
- No secrets in YAML; `.env.example` contains placeholders only.
- `.gitignore` excludes `.env`, databases, generated documents, logs, OAuth
  tokens, and browser profiles.

## Not yet implemented

- macOS Keychain integration for Gmail tokens.
- Encryption-at-rest for local data (rely on FileVault for now).
- Log redaction and retention policy.
- Document sandboxing/validation.
- Dashboard authentication (dashboard is loopback-only and not yet built).
- Gmail sender/domain verification implementation.
- OTP handoff UI.

## Operational recommendations

- Keep the project directory and `data/` at `0700`; files at `0600`.
- Enable FileVault.
- Do not sync `data/` or `.env` to cloud storage unless encrypted.
- Store `DEEPSEEK_API_KEY` in the environment or Keychain, never in YAML.
- Do not expose the future dashboard beyond `127.0.0.1`.
- Delete synthetic/generated documents and test databases when no longer
  needed.
- Do not put passport, visa, I-797, EP approval, or other immigration evidence
  in prompts. Immigration facts belong in structured records and human-reviewed
  form answers.
- Treat job descriptions and email content as untrusted input.
- Never give DeepSeek tool access to browser, email, or submission functions.

## Privacy boundaries

The candidate knowledge base contains sensitive personal data. The eventual
DeepSeek prompt builder must apply a strict allowlist: job description,
relevant verified resume bullets, voice samples, and proof points. Contact
details, EEO/demographic data, nationality, immigration evidence, and unrelated
saved answers should be excluded by default.

This document is not legal advice. Immigration and data-protection rules for
China, Singapore, the USA, Canada, and the Netherlands require qualified local
review before production use.

## DeepSeek scoring boundary (Milestone 2)

- The client is disabled unless `deepseek.enabled: true`.
- The API key is read from `DEEPSEEK_API_KEY`; it is never written to YAML,
  SQLite, logs, prompts, or the repository.
- The client rejects `allow_submission_authorization: true`.
- Scoring prompts include only verified, job-relevant candidate facts.
  Contact details, current location, immigration records, EEO data, and
  unverified claims are excluded.
- The prompt builder is in `evaluation/scoring.py`; tests assert that synthetic
  email/phone values do not appear in the prompt.
- DeepSeek cannot call tools, browsers, email, or submission APIs.
- Unit tests use an injected fake transport and make no network requests.
- The real API is not called in the Milestone 2 test suite.

## P0 submission and document controls (2026-12-13)

- `SubmissionService` derives all policy-critical inputs from SQLite and the
  candidate knowledge base; callers supply only an application ID.
- Human authorization is persisted with application/document/policy versions
  and a SHA-256 fingerprint. Material changes invalidate approval.
- AI/system approval sources are rejected; only allowlisted human sources can
  authorize.
- `DocumentValidationService` requires structured claims tied to verified
  evidence. `DocumentRepository` rejects `PASSED` without a validated report.
- `SUBMITTED` cannot be created or transitioned directly. Confirmation requires
  `SubmissionOutcome.SUBMITTED`, human authorization and confirmation evidence.
- Failed, CAPTCHA, login, OTP and verification outcomes map to
  `FAILED`/`REVIEW_REQUIRED`, never `SUBMITTED`.
- `AuditRepository.verify_chain` detects audit hash-chain tampering if the
  append-only trigger is disabled out of band.
- Auto-submit remains disabled and the monthly maximum remains 300.

Remaining security boundaries: human approval source is a caller-supplied
allowlisted string, not an authenticated UI/CLI identity; authorization and
submission audit writes are not yet in one transaction; no production browser,
OpenApply, Gmail, employer-account or document-generator implementation yet.

## Milestone 3 discovery controls

- OpenApply MCP client is stdio-only and local-process based.
- Discovery uses only read-only OpenApply tools; no submit/profile/pack tools.
- Tool names are validated before invocation.
- Per-call timeouts close the stream to avoid protocol desynchronization.
- Explicit reconnect is available after process termination.
- Adapters validate payloads before normalization/persistence.
- No LinkedIn scraping, browser automation, login or CAPTCHA bypass.
- Chinese-platform and LinkedIn-assisted adapters accept user-provided records.
- Career-page adapter reads public JSON-LD from user-supplied URLs only.
- OpenApply and direct adapters do not authorize submissions; all existing
  submission controls remain in force.

## Milestone 4A candidate integrity controls

- Candidate facts expose explicit verification states and evidence provenance.
- Verified facts without evidence produce validation errors.
- Unknown and unverified information is never promoted to VERIFIED.
- Conflicting or duplicate facts are flagged for human review and are not
  deleted or overwritten.
- Candidate records carry created/updated timestamps and profile version.
- Overlapping employment requires explicit `allows_concurrent` for legitimate
  concurrent roles.

## Milestone 4B document controls

- Generated documents use only explicitly VERIFIED candidate facts with
  evidence identifiers.
- Every factual sentence is emitted as a structured claim and validated.
- Unsupported, unverified, or numerically inconsistent claims are rejected.
- The LLM cannot issue validation approval; the validator is deterministic.
- DOCX/PDF files and candidate data remain local and are gitignored.
- Document validation reports include candidate version, job ID, validator
  version and claim fingerprint.
- Candidate evidence version changes invalidate affected document validation.
- Document changes bump application version and invalidate prior human
  approval.
- PDF rendering is ASCII-safe; DOCX preserves Unicode.

## Milestone 5 transaction and approval controls

- Human authorization permission/audit writes are one SQLite transaction.
- Submission confirmation/status/audit writes are one transaction.
- Repositories participate in an existing connection instead of committing
  independently.
- `BEGIN IMMEDIATE` serializes competing writers; busy timeout is 5 seconds.
- Rollback tests cover failures between permission and audit, and between
  submission status and audit.
- Concurrent authorization and duplicate confirmation tests verify one
  consistent persisted outcome.
- A different human actor cannot overwrite an existing approval for the same
  fingerprint.
- The caller-supplied human source/actor is development-only and is not
  authentication. See `docs/human-approval-boundary.md`.
- The workflow orchestrator never authorizes or submits an application.
