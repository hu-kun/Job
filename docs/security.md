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

- Gmail OAuth/keychain integration for Gmail tokens.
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
- Store DeepSeek credentials in the OS credential store, never in YAML, SQLite, logs or command-line arguments.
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
- The credential is read through the injected `CredentialStore`; it is never
  written to YAML, SQLite, logs, prompts, temporary files, task payloads or the
  repository.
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


## Phase 6.0 credential and logging foundation

Implemented:

- `CredentialStore` interface with `get_secret`, `set_secret`, `delete_secret`
  and `health`.
- `CredentialReference` containing only service/account identifiers.
- macOS Keychain backend via the pinned `keyring` macOS backend.
- Native Windows Credential Manager backend via the pinned `keyring` Windows
  backend.
- In-memory backend for tests only.
- Platform-aware factory that fails closed and never falls back to environment
  variables, plaintext files, SQLite or a weaker backend.
- WSL2 is explicitly unsupported in Phase 6.0 and fails closed; no Windows
  interop or environment fallback is used.
- `DeepSeekClient` retrieves credentials through an injected credential store.
  Environment-variable credential loading has been removed. `from_env` is
  retained only as an explicit error.
- Interactive `credential-set`/`credential-delete`/`credential-status` CLI
  commands. The secret is read with `getpass`, never an argument.
- Central redacting logging for API keys, bearer tokens, authorization headers,
  passwords, email addresses and phone numbers, with redaction before file
  output and a second pass in the formatter for exception text.
- POSIX `0700/0600` directory/file helpers; Windows ACL command handling with
  explicit failure when it cannot be applied.

Tested in this phase:

- In-memory store behavior and missing-secret errors.
- Fake keyring backend behavior for macOS and Windows wrappers.
- Factory selection and fail-closed behavior for unsupported platforms/WSL2.
- No environment-variable fallback.
- No SQLite/file persistence by the in-memory store.
- Secret absence from logs and exceptions.
- POSIX permission enforcement.
- Windows ACL command construction and failure behavior with a mocked runner.

Not tested in this phase:

- A real macOS Keychain write/read. Automated tests use a fake keyring backend.
- Native Windows Credential Manager execution. Automated tests use a fake
  keyring backend and mocked platform selection.
- WSL2 credential access; unsupported and fail-closed.
- Backup, retention, deletion, dashboard, queue or evidence storage.

### DeepSeek credential migration procedure

1. Do not pass the key on the command line.
2. Run `job-agent credential-set --service job-agent-deepseek --account api_key`.
3. Enter the key twice at the hidden prompt.
4. Verify with `job-agent credential-status`.
5. Remove the old `DEEPSEEK_API_KEY` environment variable manually when ready.
   The application does not delete or modify it automatically.
6. No live DeepSeek request is made by the migration command or tests.

The legacy `api_key_env` configuration field remains only for migration
diagnostics. `DeepSeekClient` never reads it.


## Phase 6.0 security remediation

Addressed from the independent review:

- OpenApply MCP child processes no longer inherit the complete parent
  environment. `security/environment.py` copies only allowlisted variables;
  explicit environments are validated and arbitrary secret-bearing variables
  are rejected. `OPENAPPLY_HOME` is included only when explicitly supplied.
  `PYTHONPATH` and `OPENAPPLY_AUTOSYNC` are not in the allowlist.
- OpenApply child stderr is no longer logged, retained, persisted, re-raised or
  exposed as raw text. Only a bounded byte-count summary is retained.
- `configure_redacting_logging` is invoked by CLI startup and configures both
  the `job_agent` logger and a root redacting handler so third-party loggers
  cannot bypass the configured handler.
- Redaction now covers environment-style keys such as `DEEPSEEK_API_KEY` and
  `GMAIL_CLIENT_SECRET`, uppercase keys, space-delimited tokens, JSON-style
  fields, URL query parameters and common provider prefixes.
- Pattern-based redaction still cannot guarantee detection of arbitrary bare
  secrets. Code must avoid logging raw credential values.
- `CredentialReference` rejects obvious secret-like values and high-entropy
  identifiers; references remain non-secret service/account names.
- Keyring backend errors no longer retain backend exception causes or context.
  Deletion catches the specific keyring `PasswordDeleteError`, not arbitrary
  exception class-name substrings.
- The in-memory credential backend requires both explicit test flags; normal
  factory construction cannot select it. Direct DeepSeek API-key construction
  requires an explicit test-only seam flag.
- POSIX permission helpers reject symlinks and unexpected object types; an
  optional root check rejects path escapes. Windows ACL failure removes newly
  created files/directories. Parent-directory symlink handling outside an
  explicit root remains a caller responsibility.
- Health reports operational=False because construction does not prove that
  Keychain/Credential Manager reads and writes will succeed.

Still not validated natively in this environment:

- macOS Keychain secret read/write uses a fake keyring backend in tests.
- Native Windows Credential Manager and ACL behavior are mocked.
- WSL2 credential access remains unsupported and fail-closed.


## Final Phase 6.0 hardening

- `PYTHONPATH` and `OPENAPPLY_AUTOSYNC` were removed from the inherited
  subprocess allowlist. OpenApply tests now use explicit safe launch
  environments.
- `security/sensitive_storage.py` provides `SensitiveStorage`, a strict API for
  future sensitive storage:
  - approved root is a mandatory constructor argument;
  - relative paths only;
  - absolute paths, `..`, empty and dot paths rejected;
  - symlink components rejected;
  - resolved containment checked;
  - POSIX `0700/0600` protections enforced;
  - Windows reparse-point behavior is not natively validated and must be
    treated as a platform limitation.
- OpenApply protocol errors and stderr diagnostics contain only byte counts,
  not raw child output.


## Phase 6.1 candidate provenance and evidence

- Candidate profile versions are immutable snapshot records keyed by
  candidate/version; a version cannot be silently replaced by different
  content.
- Validation reports are persisted with validator version, candidate version,
  fact states, conflicts, unknown/unverified facts and evidence references.
- Imported candidate JSON is treated as unverified. VERIFIED assertions and
  verified answers/salary expectations are downgraded on import; they cannot
  become verified merely because the JSON or an AI says so.
- Evidence is stored as immutable content-addressed objects under a mandatory
  approved root (`data/private/evidence` by default, gitignored). Stored evidence uses
  SHA-256, exact file type/signature checks, a 10 MiB limit, candidate ownership
  checks and relative paths only.
- External URL and free-text references are stored as unverified references;
  they are never fetched automatically and cannot be treated as verified
  artifacts.
- Evidence reads verify the SHA-256 hash and use POSIX dir-fd + O_NOFOLLOW
  operations. On platforms without the required dir-fd support, evidence storage
  fails closed.
- Evidence links are validated against candidate-owned records. Linking,
  changing or deleting evidence bumps the candidate version, invalidates prior
  validation reports and sets dependent documents to PENDING.
- `candidate_evidence` never stores absolute paths. Export uses relative
  content-addressed paths and hashes.
- Windows reparse-point/junction behavior and native Windows credential/keychain
  behavior remain unvalidated; Windows evidence storage fails closed until a
  native race-resistant implementation is accepted.


## Phase 6.1 remediation

- `CandidateRepository.save` always downgrades VERIFIED claims. The dedicated
  `EvidenceService.verify_record` path validates candidate ownership, linked
  stored evidence and SHA-256 integrity before using the internal verified
  write path.
- Evidence deletion uses durable `evidence_deletions` intent records:
  request -> invalidation -> artifact deletion -> completed. Pending operations
  are reconciled after restart. Each deletion has a stable operation ID stored
  on its candidate profile-version snapshot; repeated reconciliation reuses that
  version and does not create additional profile versions or duplicate logical
  audit events. Shared content-addressed artifacts are retained while another
  active evidence record references the same path.
- Verification vocabulary is canonical:
  - `USER_PROVIDED_UNVERIFIED` is the canonical record state (`UNVERIFIED` and
    `SELF_REPORTED` are legacy aliases).
  - `UNKNOWN` and `CONFLICTED` remain fact-level states in validation reports.
  - Migration `007` normalizes legacy `self_reported` values.
- Candidate profile versions, verification/revocation, evidence ingestion,
  linking and deletion, validation-report invalidation and profile import emit
  audit-chain events. Audit payloads contain IDs, hashes and reasons, not
  evidence contents or unnecessary personal data. Profile-version events carry
  the snapshot hash and validation-report ID; the event type distinguishes
  normal edits, import, verification and revocation. Audit operation IDs make
  repeated recovery events idempotent.
- The audit table was extended with nullable application/job fields and a
  candidate ID; the existing chain implementation remains the only audit chain.


## Phase 6.1 final integrity check

- Candidate profile changes, profile-version creation, validation-report
  invalidation, document invalidation and all corresponding profile/audit
  events commit in one SQLite transaction. Audit writes use the same connection
  and never independently commit inside a profile transaction.
- Deletion reconciliation is idempotent by stable deletion ID:
  - the candidate profile version records the deletion operation ID;
  - repeated reconciliation reuses the existing version;
  - report/document invalidation is not repeated unnecessarily;
  - audit events use unique operation IDs.
- Failure injection covers before invalidation, after invalidation, before
  deletion-state update, after artifact deletion and before completion.
- Audit tests distinguish profile edits, imports, verification, revocation and
  evidence lifecycle events.
- Migrations 005–009 are forward-only. Rollback/recovery uses a pre-migration
  database backup and restore; no automatic down migrations are implemented.


## Phase 6.1 atomic audit correction

- Profile fact changes, profile version, validation report invalidation,
  document invalidation and audit events share one transaction.
- Verification and revocation audit events roll back with the profile update.
- Evidence deletion request and completion events are committed with their
  corresponding database state transitions where possible; filesystem deletion
  remains a separate recoverable step.
- Audit operation IDs are unique and hashed for candidate events, preventing
  duplicate logical events during recovery.


## Phase 6.3 assessment and package controls

- Assessment prompts include only verified, job-relevant candidate facts and
  exclude contact, immigration, and demographic data. Immigration is assessed
  by deterministic Python rules, never by the model.
- DeepSeek is disabled by default and only called for explicitly selected
  jobs. Results are cached by job content hash, candidate version, model,
  prompt and assessment configuration.
- Package documents use the existing verified-fact generator and validation.
- Package status `PREPARED` or `NEEDS_INFORMATION` is not human approval and
  does not create a submission permission.


## Phase 6.4 field-level evidence and generation enforcement

Evidence links now support field-level review through
`candidate_evidence_links.fact_key`, `reviewed_at`, and `reviewed_by`.
Linking an artifact requires candidate ownership, record ownership,
non-deleted stored-artifact status, and a successful SHA-256 integrity check.
It does not automatically verify or review the link. `verify_field()` records
explicit human review for one field.

Document generation treats field links as the source of truth whenever a
candidate has structured evidence. A record-level VERIFIED status is not
interpreted as field-level verification in that mode. Only fields with
reviewed, candidate-owned, integrity-valid links are eligible. Unreviewed,
deleted, corrupted, mixed-invalid, or cross-candidate evidence is excluded.

Document validation checks field-level evidence for every claim. A valid link
for an employer does not authorize title, dates, or summary, and a valid date
link does not authorize a title. SHA-256 establishes artifact identity only;
it does not establish semantic support. Human review remains required.

Generated validation reports record the candidate version, job content hash,
generation policy version, validation result, and artifact evidence IDs.
Documents are reused only when those provenance fields remain compatible and
the referenced artifacts still pass integrity checks. Evidence changes that
affect claims bump the candidate version and invalidate prior documents.
Evidence deletion, unlinking, or corruption removes the affected field from
generation; unrelated valid fields remain eligible.

The field-level migration is additive: existing record-level links remain
legacy record-level data and are not treated as field-level verification.
