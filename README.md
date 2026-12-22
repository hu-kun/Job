# Job Agent

A local-first tool for finding relevant vacancies, ranking them against a candidate profile, and preparing tailored resumes for **manual submission**.

## What it does

- Imports jobs from public Greenhouse, Lever, Ashby and Workday boards.
- Filters jobs by the candidate's target titles and markets, then ranks them using deterministic technical, career and readiness assessments.
- Shows requirement matches, missing qualifications and work-authorization questions for review.
- Creates job-specific resume PDFs and DOCX files from recorded candidate facts. It prioritizes relevant skills and achievements without inventing qualifications.
- Exports a CSV shortlist with application links, locations, scores, review notes and resume paths.
- Keeps jobs and assessments in local SQLite. It does not submit applications or send email. DeepSeek is disabled by default.

## Install

You need Python 3.12 or newer and Git. The commands below use macOS/Linux shell syntax.

```bash
git clone https://github.com/hu-kun/Job.git job-application-agent
cd job-application-agent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
job-agent check-config
```

If you already have the project, start in its directory and skip the clone. Run commands from the project root. Use `job-agent --help` to see all commands.

Initialize a **new** database once

```bash
job-agent init-db
```

This command applies pending migrations. If you already have a database, back it up before running it and stop other writers first. Do not run `seed-synthetic` against a database containing real data.

## Set up a candidate

The default candidate ID is `cand_real_001`. If that profile is already imported, skip this section. For a new profile, use the synthetic JSON as a **schema example** and replace all fictional data with your own reviewed facts and preferences.

```bash
(umask 077; mkdir -p data/private/candidate
 cp -n data/candidate/synthetic_candidate.json data/private/candidate/real_candidate_source.json)
```

Edit `data/private/candidate/real_candidate_source.json`. Set `id` to `cand_real_001` and `version` to `1`. Replace or remove every synthetic record, including contact details, evidence references and application answers. Set `career_preferences.target_titles` and `preferred_countries` to the roles and markets you want. Leave unknown salary and immigration information unknown.

Generate and validate the profile, then preview the import

```bash
python scripts/onboarding/create_real_candidate.py
python scripts/onboarding/validate_candidate.py --profile data/private/candidate/real_candidate.json
python scripts/onboarding/import_candidate.py \
  --profile data/private/candidate/real_candidate.json \
  --actor "Your Name" --reason "Initial candidate import" --dry-run
```

After reviewing the preview, import once

```bash
python scripts/onboarding/import_candidate.py \
  --profile data/private/candidate/real_candidate.json \
  --actor "Your Name" --reason "Initial candidate import"
```

The import refuses to overwrite an existing candidate. See [onboarding instructions](scripts/onboarding/README.md) for evidence review and profile inspection. Keep real profiles, databases, backups and generated documents local.

## Daily use

Activate the environment in the project directory and prepare a shortlist

```bash
source .venv/bin/activate
job-agent prepare-jobs --number-of-jobs 10
```

This refreshes previously known public boards, filters and ranks matching open jobs, and prepares up to ten resumes. The default markets come from the profile, or SG/HK/US if none are set. The command prints the CSV path under `data/generated/job-batches/`. Open the CSV and review each PDF, the application link and the review notes before submitting manually.

If no boards are known yet, provide a source and board slugs. Replace the example slugs with boards you want to search

```bash
job-agent prepare-jobs --number-of-jobs 10 \
  --source greenhouse --boards stripe,gitlab --markets SG,HK,US
```

For a run without network discovery, use stored open jobs

```bash
job-agent prepare-jobs --number-of-jobs 10 --stored-only
```

Use `--candidate-id` to choose another imported candidate and `--min-score` to change the minimum score. The default minimum is the configured consider threshold. The command may produce fewer rows if there are too few suitable jobs, a board fails, or a resume cannot be generated. It reports warnings and exits nonzero when the requested batch is incomplete.

### Inspect a job or prepare a full package

```bash
job-agent jobs-list
job-agent jobs-rank --candidate-id cand_real_001 --evaluate-missing --limit 20
job-agent job-show --candidate-id cand_real_001 --job-id JOB_ID
job-agent package-prepare --candidate-id cand_real_001 --job-id JOB_ID
job-agent package-show --package-id PACKAGE_ID
```

Replace `JOB_ID` and `PACKAGE_ID` with IDs from the preceding output. A full package includes a resume and cover letter. Preparing a package creates local application records for review and does not submit them.

## Outputs and limitations

- The CSV includes company, title, location, market, application and source URLs, scores, immigration status, missing requirements, review notes, and absolute PDF/DOCX paths.
- Resumes are generated from the stored profile; the original CV file is unchanged. Review facts and wording before submitting. ATS acceptance is not guaranteed.
- The local PDF renderer uses a basic ASCII text layout. Non-ASCII characters are replaced in PDFs and flagged in the CSV; the accompanying DOCX preserves Unicode.
- Board discovery covers the specified or previously recorded boards. It does not search the entire web. Unknown work authorization and salary remain unknown and require review.
- Discovery and assessment update the local database. Generated files and the CSV remain on disk. No application is submitted automatically.

## Run tests

```bash
python -m pip install -e '.[dev]'
python -m unittest discover -s tests
```

Tests use synthetic data and temporary databases. Optional live integration tests require explicit configuration. See [testing](docs/testing.md) and [architecture](docs/architecture.md) for details.
