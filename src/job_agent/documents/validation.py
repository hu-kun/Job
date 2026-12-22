"""Production document-claim validation contract.

A generated document must emit structured claims with evidence IDs. Each claim
is checked against candidate records. Documents are not marked
PASSED unless this validator ran and every claim passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any

from ..candidate.facts import is_usable_cv_record
from ..candidate.validation import CandidateKnowledgeBaseValidator
from ..models import CandidateProfile, VerificationStatus, utc_now


VALIDATOR_VERSION = "document-claim-v1"
_SUPPORTED_TYPES = {
    "employer",
    "title",
    "date_range",
    "achievement",
    "skill",
    "education",
    "research",
    "employment_summary",
    "degree",
    "research_role",
}


class DocumentValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DocumentClaim:
    claim_id: str
    claim_type: str
    text: str
    evidence_id: str
    field_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClaimFinding:
    claim_id: str
    claim_type: str
    passed: bool
    reason: str


@dataclass(frozen=True)
class DocumentValidationReport:
    passed: bool
    claims_checked: int
    evidence_ids: tuple[str, ...]
    findings: tuple[ClaimFinding, ...] = ()
    validator_version: str = VALIDATOR_VERSION
    candidate_version: int | None = None
    job_id: str | None = None
    generated_at: str | None = None
    claim_fingerprint: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "validated": True,
            "passed": self.passed,
            "claims_checked": self.claims_checked,
            "validator_version": self.validator_version,
            "evidence_ids": list(self.evidence_ids),
            "candidate_version": self.candidate_version,
            "job_id": self.job_id,
            "generated_at": self.generated_at,
            "claim_fingerprint": self.claim_fingerprint,
            "findings": [
                {
                    "claim_id": finding.claim_id,
                    "claim_type": finding.claim_type,
                    "passed": finding.passed,
                    "reason": finding.reason,
                }
                for finding in self.findings
            ],
        }


@dataclass(frozen=True)
class _Evidence:
    evidence_id: str
    kind: str
    text: str
    fields: dict[str, str] = field(default_factory=dict)


def _norm(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _tokens(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", value.lower())
        if len(token) > 2
    }


def _numbers(value: str) -> set[str]:
    return {
        number.replace(",", "").rstrip(".")
        for number in re.findall(r"\d[\d,]*(?:\.\d+)?", value)
    }


def _evidence_bank(
    candidate: CandidateProfile,
    evidence_service: EvidenceService | None = None,
) -> dict[str, _Evidence]:
    from ..candidate.validation import CandidateKnowledgeBaseValidator
    report = CandidateKnowledgeBaseValidator().validate(candidate)
    bank: dict[str, _Evidence] = {}
    for item in candidate.employment:
        if is_usable_cv_record(candidate, "employment", item, validation_report=report):
            bank[item.id] = _Evidence(
                evidence_id=item.id,
                kind="employment",
                text=" ".join(filter(None, [item.employer, item.title, item.start_date, item.end_date, item.summary])),
                fields={
                    "employer": item.employer,
                    "title": item.title,
                    "start": item.start_date,
                    "end": item.end_date or "Present",
                    "summary": item.summary,
                },
            )
    for item in candidate.achievements:
        if is_usable_cv_record(candidate, "achievement", item, validation_report=report):
            bank[item.id] = _Evidence(
                evidence_id=item.id,
                kind="achievement",
                text=" ".join(filter(None, [item.title, item.description, item.metric_unit])),
                fields={"description": item.description, "title": item.title},
            )
    for item in candidate.skills:
        if is_usable_cv_record(candidate, "skill", item, validation_report=report):
            bank[item.id] = _Evidence(
                evidence_id=item.id,
                kind="skill",
                text=item.name,
                fields={"name": item.name},
            )
    for item in candidate.education:
        if is_usable_cv_record(candidate, "education", item, validation_report=report):
            bank[item.id] = _Evidence(
                evidence_id=item.id,
                kind="education",
                text=" ".join(filter(None, [item.institution, item.degree, item.discipline])),
                fields={
                    "school": item.institution,
                    "degree": item.degree,
                    "discipline": item.discipline,
                },
            )
    for item in candidate.research:
        if is_usable_cv_record(candidate, "research", item, validation_report=report):
            bank[item.id] = _Evidence(
                evidence_id=item.id,
                kind="research",
                text=" ".join(filter(None, [item.institution, item.role, item.topic, item.description])),
                fields={"institution": item.institution, "topic": item.topic, "role": item.role},
            )
    return bank


class DocumentValidationService:
    """Stateless claim validator; persistence is done by DocumentRepository."""

    def __init__(self, evidence_service: EvidenceService | None = None):
        self.evidence_service = evidence_service

    def validate(
        self,
        document_text: str,
        claims: list[DocumentClaim],
        candidate: CandidateProfile,
        *,
        candidate_version: int | None = None,
        job_id: str | None = None,
    ) -> DocumentValidationReport:
        evidence = _evidence_bank(candidate, self.evidence_service)
        findings: list[ClaimFinding] = []
        evidence_ids: list[str] = []
        claim_fingerprint = hashlib.sha256(
            json.dumps(
                [(claim.claim_id, claim.claim_type, claim.text, claim.evidence_id) for claim in claims],
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        def report(passed: bool, checked: int) -> DocumentValidationReport:
            return DocumentValidationReport(
                passed=passed,
                claims_checked=checked,
                evidence_ids=tuple(dict.fromkeys(evidence_ids)),
                findings=tuple(findings),
                candidate_version=candidate_version if candidate_version is not None else candidate.version,
                job_id=job_id,
                generated_at=utc_now(),
                claim_fingerprint=claim_fingerprint,
            )

        if not document_text.strip():
            findings.append(ClaimFinding("document", "document", False, "Document text is empty or unreadable."))
            return report(False, 0)
        candidate_report = CandidateKnowledgeBaseValidator().validate(candidate)
        if not candidate_report.passed:
            for issue in candidate_report.issues:
                if issue.severity == "error":
                    findings.append(
                        ClaimFinding("candidate-validation", "candidate", False, issue.message)
                    )
            return report(False, len(claims))

        if not claims:
            findings.append(
                ClaimFinding(
                    claim_id="document",
                    claim_type="document",
                    passed=False,
                    reason="No structured claims were supplied; document cannot be validated.",
                )
            )
            return report(False, 0)

        document_norm = _norm(document_text)
        for claim in claims:
            evidence_ids.append(claim.evidence_id)
            finding = self._validate_claim(
                claim, evidence, document_norm, candidate, self.evidence_service
            )
            findings.append(finding)

        return report(all(finding.passed for finding in findings), len(claims))

    def _validate_claim(
        self,
        claim: DocumentClaim,
        evidence: dict[str, _Evidence],
        document_norm: str,
        candidate: CandidateProfile,
        evidence_service: EvidenceService | None = None,
    ) -> ClaimFinding:
        def result(passed: bool, reason: str) -> ClaimFinding:
            return ClaimFinding(
                claim_id=claim.claim_id,
                claim_type=claim.claim_type,
                passed=passed,
                reason=reason,
            )

        if claim.claim_type not in _SUPPORTED_TYPES:
            return result(False, f"Unsupported claim type: {claim.claim_type}")
        if not claim.text.strip():
            return result(False, "Claim text is empty.")
        if not claim.evidence_id:
            return result(False, "Claim has no evidence ID.")
        item = evidence.get(claim.evidence_id)
        if item is None:
            return result(False, "Evidence ID does not map to a usable candidate record.")
        claim_norm = _norm(claim.text)
        if claim_norm not in document_norm:
            return result(False, "Claim text does not appear in the document.")
        missing_numbers = _numbers(claim.text) - _numbers(item.text)
        if missing_numbers:
            return result(
                False,
                "Claim contains numbers not present in candidate record: "
                + ", ".join(sorted(missing_numbers)),
            )

        fields = {key: _norm(value) for key, value in item.fields.items()}
        if claim.claim_type == "employer":
            if item.kind != "employment" or fields.get("employer") not in claim_norm:
                return result(False, "Employer claim is not supported by the employment evidence.")
        elif claim.claim_type == "title":
            if item.kind != "employment" or fields.get("title") not in claim_norm:
                return result(False, "Title claim is not supported by the employment evidence.")
        elif claim.claim_type == "date_range":
            if item.kind != "employment":
                return result(False, "Date-range claim must cite an employment record.")
            start = fields.get("start", "")
            end = fields.get("end", "present")
            if (start and start not in claim_norm) or (end and end not in claim_norm):
                return result(False, "Date range does not match the employment evidence.")
        elif claim.claim_type == "achievement":
            if item.kind != "achievement":
                return result(False, "Achievement claim must cite an achievement record.")
            claim_tokens = _tokens(claim.text)
            evidence_tokens = _tokens(item.text)
            if claim_tokens and len(claim_tokens & evidence_tokens) / len(claim_tokens) < 0.6:
                return result(False, "Achievement claim is not sufficiently supported by the evidence text.")
        elif claim.claim_type == "skill":
            if item.kind != "skill" or fields.get("name", "") not in claim_norm:
                return result(False, "Skill claim does not match a verified skill.")
        elif claim.claim_type == "education":
            if item.kind != "education":
                return result(False, "Education claim must cite an education record.")
            if not any(value and value in claim_norm for value in fields.values()):
                return result(False, "Education claim does not match the verified education record.")
        elif claim.claim_type == "research":
            if item.kind != "research":
                return result(False, "Research claim must cite a research record.")
            if not any(value and value in claim_norm for value in fields.values()):
                return result(False, "Research claim does not match the verified research record.")
        elif claim.claim_type == "employment_summary":
            if item.kind != "employment":
                return result(False, "Employment summary must cite an employment record.")
            summary = fields.get("summary", "")
            if not summary or summary not in claim_norm:
                return result(False, "Employment summary does not match the verified employment record.")
        elif claim.claim_type == "degree":
            if item.kind != "education":
                return result(False, "Degree claim must cite an education record.")
            degree = fields.get("degree", "")
            if not degree or degree not in claim_norm:
                return result(False, "Degree claim does not match the verified education record.")
        elif claim.claim_type == "research_role":
            if item.kind != "research":
                return result(False, "Research role claim must cite a research record.")
            role = fields.get("role", "")
            if not role or role not in claim_norm:
                return result(False, "Research role does not match the verified research record.")
        return result(True, "Claim is supported by a candidate record.")
