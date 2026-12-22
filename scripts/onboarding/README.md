# Real candidate onboarding scripts

These scripts are local operational helpers. They are not the application CLI
and do not apply migrations, generate documents, submit applications, import the
profile automatically, or write to tracked fixture directories.

## Private project-local layout

Real candidate data, evidence, and generated materials stay under the project directory:

```text
data/private/
├── candidate/
│   ├── real_candidate_source.json
│   └── real_candidate.json
├── evidence/
├── resumes/
├── cover_letters/
└── application_packages/
```

`data/private/` is excluded by the exact rule `/data/private/` in the project
`.gitignore`. The profile generator verifies this with `git check-ignore` before
writing and fails closed if the path is not ignored. The profile file is written
with mode `600`; private directories are created or tightened to mode `700` on
macOS/Linux.

The tracked synthetic fixture remains under `data/candidate/`. Do not put real
candidate data there.

## Generate and validate the profile

Generate:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/create_real_candidate.py
```

Generate and print validation details:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/create_real_candidate.py --validate
```

Validate the generated file separately:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/validate_candidate.py \
  --profile data/private/candidate/real_candidate.json
```

Overwrite only when explicitly intended:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/create_real_candidate.py --force --validate
```

The private source file is the reviewed, resume-derived input and must already
exist before generation. The generator reads it, forces every candidate record
to unverified, validates the profile, checks Git ignore status, and only then
writes `real_candidate.json`. The generator refuses to overwrite without
`--force`, refuses output outside `data/private/`, does not import into SQLite,
and does not apply migrations.

## Import after generation

Profile generation is separate from database import. After reviewing the
generated JSON:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/import_candidate.py \
  --profile data/private/candidate/real_candidate.json \
  --actor "Your Name" \
  --reason "Initial real candidate import"
```

Migration 012 must already be present. These scripts never run `init-db`; if
`candidate_evidence_links.reviewed_at` and `reviewed_by` are missing, stop, back
up the database, and apply the migration through the normal project process.

## Evidence workflow

Ingest one artifact without linking it:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/ingest_evidence.py \
  --candidate-id cand_real_001 \
  --file "/path/to/artifact.pdf" \
  --source-label "artifact.pdf"
```

Review one field explicitly after inspecting the artifact:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/review_evidence.py \
  --candidate-id cand_real_001 \
  --record-type employment \
  --record-id emp_stonex \
  --field employer \
  --evidence-id evidence_... \
  --actor "Your Name" \
  --reason "Reviewed offer letter" \
  --confirm-review
```

Inspect onboarding and verification status:

```bash
PYTHONPATH=src .venv/bin/python scripts/onboarding/inspect_candidate.py \
  --candidate-id cand_real_001
```

No script prints candidate contact details. `validate_candidate.py`,
`import_candidate.py`, and `inspect_candidate.py` keep identity values out of
normal output.
