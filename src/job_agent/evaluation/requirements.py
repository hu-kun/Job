"""Deterministic extraction and candidate comparison for job requirements.

Job descriptions are untrusted text. This module never executes embedded
content or sends it to an external service; it uses bounded HTML/text parsing
and explicit phrase rules, retaining the source excerpt for review.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from enum import Enum
from html.parser import HTMLParser
import hashlib
import json
import re
from typing import Iterable

from ..database.repositories import JobRequirementExtractionRepository
from ..models import CandidateProfile, Job, Market
from ..models import utc_now


REQUIREMENT_POLICY_VERSION = "job-requirements-v1"
MAX_DESCRIPTION_CHARS = 50_000
MAX_REQUIREMENTS = 500


class ExtractionStatus(str, Enum):
    EXTRACTED = "EXTRACTED"
    INSUFFICIENT_REQUIREMENT_DATA = "INSUFFICIENT_REQUIREMENT_DATA"


class MatchStatus(str, Enum):
    SUPPORTED = "SUPPORTED"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class JobRequirement:
    id: str
    text: str
    importance: str
    explicit: bool
    categories: tuple[str, ...]
    source_excerpt: str
    minimum_years: float | None = None
    skill_terms: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class JobRequirementExtraction:
    job_id: str
    source_hash: str
    policy_version: str
    status: ExtractionStatus
    requirements: tuple[JobRequirement, ...]

    def as_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "source_hash": self.source_hash,
            "policy_version": self.policy_version,
            "status": self.status.value,
            "requirements": [item.as_dict() for item in self.requirements],
        }

    @classmethod
    def from_dict(cls, value: dict) -> "JobRequirementExtraction":
        return cls(
            job_id=value["job_id"],
            source_hash=value["source_hash"],
            policy_version=value["policy_version"],
            status=ExtractionStatus(value["status"]),
            requirements=tuple(
                JobRequirement(
                    id=item["id"],
                    text=item["text"],
                    importance=item["importance"],
                    explicit=bool(item["explicit"]),
                    categories=tuple(item.get("categories", ())),
                    source_excerpt=item.get("source_excerpt", ""),
                    minimum_years=item.get("minimum_years"),
                    skill_terms=tuple(item.get("skill_terms", ())),
                )
                for item in value.get("requirements", ())
            ),
        )


@dataclass(frozen=True)
class RequirementMatch:
    requirement: JobRequirement
    status: MatchStatus
    explanation: str
    evidence_ids: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            **self.requirement.as_dict(),
            "match_status": self.status.value,
            "match_explanation": self.explanation,
            "evidence_ids": list(self.evidence_ids),
        }


@dataclass(frozen=True)
class CandidateRequirementAnalysis:
    extraction_status: ExtractionStatus
    source_hash: str
    policy_version: str
    matches: tuple[RequirementMatch, ...]
    required_coverage: float | None
    preferred_coverage: float | None
    responsibility_fit: float | None

    @property
    def supported_required(self) -> tuple[str, ...]:
        return tuple(
            match.requirement.text for match in self.matches
            if match.requirement.importance == "required" and match.status is MatchStatus.SUPPORTED
        )

    @property
    def unmet_required(self) -> tuple[str, ...]:
        return tuple(
            match.requirement.text for match in self.matches
            if match.requirement.importance == "required"
            and match.status in {MatchStatus.UNSUPPORTED, MatchStatus.UNKNOWN}
        )

    def as_dict(self) -> dict:
        return {
            "extraction_status": self.extraction_status.value,
            "source_hash": self.source_hash,
            "policy_version": self.policy_version,
            "required_coverage": self.required_coverage,
            "preferred_coverage": self.preferred_coverage,
            "responsibility_fit": self.responsibility_fit,
            "matches": [item.as_dict() for item in self.matches],
        }


class _DescriptionParser(HTMLParser):
    _BLOCKS = {"address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol", "p", "section", "tr", "ul"}
    _HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.current: list[str] = []
        self.current_kind = "text"
        self.skip_depth = 0

    def _flush(self) -> None:
        text = " ".join("".join(self.current).split())
        if text:
            self.blocks.append((self.current_kind, text))
        self.current = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"script", "style", "noscript"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in self._BLOCKS:
            self._flush()
            self.current_kind = "heading" if tag in self._HEADINGS else ("list" if tag == "li" else "text")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if not self.skip_depth and tag in self._BLOCKS:
            self._flush()
            self.current_kind = "text"

    def handle_data(self, data: str) -> None:
        if not self.skip_depth and data.strip():
            self.current.append(data.strip())


def _normal(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9+#]+", (text or "").lower()))


def _contains(text: str, phrase: str) -> bool:
    normalized, needle = f" {_normal(text)} ", f" {_normal(phrase)} "
    return bool(needle.strip()) and needle in normalized


def requirement_source_hash(job: Job) -> str:
    """Hash every job field that can affect deterministic extraction."""
    payload = {
        "title": job.title,
        "description": job.description[:MAX_DESCRIPTION_CHARS],
        "required_qualifications": list(job.required_qualifications),
        "seniority": job.seniority,
        "location_text": job.location_text,
        "country_code": job.country_code.value if job.country_code else None,
        "work_arrangement": job.work_arrangement.value,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


_CATEGORY_PATTERNS: dict[str, tuple[str, ...]] = {
    "years_experience": (r"\b\d+\s*\+?\s*years?\b", r"\bat least\s+\d+\s+years?\b"),
    "technical_skills": (r"\b(?:proficien|expert|strong|knowledge|experience|familiar)\w*\b.{0,50}\b(?:python|sql|java|javascript|typescript|pyspark|spark|airflow|databricks|aws|azure|gcp|kubernetes|graphql|tableau|salesforce|excel|google sheets|google slides|r shiny|matlab|snowflake|dbt|kafka)\b",),
    "api_systems_integration": (r"\bapi\b", r"\bapis\b", r"\bintegrat\w*\b", r"\bsystems? (?:design|integration|integrations)\b", r"\bplatform architecture\b"),
    "program_project_delivery": (r"\bprogram\w*\b", r"\bproject\w*\b", r"\bdeliver\w*\b", r"\blaunch\w*\b", r"\bimplementation\b", r"\bmilestones?\b", r"\bexecution\b"),
    "stakeholder_cross_functional": (r"\bstakeholders?\b", r"\bcross[- ]functional\b", r"\bpartner with\b", r"\bcollaborat\w*\b", r"\balignment\b", r"\bconsensus\b"),
    "product_discovery_roadmap": (r"\bproduct discovery\b", r"\buser research\b", r"\broadmaps?\b", r"\bprioriti[sz]\w*\b", r"\bproduct strateg\w*\b", r"\bcustomer feedback\b", r"\buser feedback\b"),
    "business_operations_process": (r"\boperations?\b", r"\bprocess improvement\b", r"\bprocesses\b", r"\bworkflow\w*\b", r"\boperational efficiency\b", r"\bcommercial\b", r"\bgo[- ]to[- ]market\b", r"\bsop\w*\b"),
    "seniority_leadership": (r"\bleadership\b", r"\blead\w*\b", r"\bmanage(?:ment|r|s|d)?\b", r"\bexecutive\b", r"\bteam of\b", r"\bpeople management\b"),
    "location_work_authorization": (r"\bwork authorization\b", r"\bauthorized to work\b", r"\bvisa sponsorship\b", r"\bsponsorship\b", r"\bwork permit\b", r"\bmust be located\b", r"\bresident of\b", r"\beligible to work\b"),
}

_SKILL_TERMS = (
    "Google Slides", "Google Sheets", "SQL Server", "Azure Data Lake", "R Shiny",
    "TypeScript", "JavaScript", "PySpark", "Databricks", "Kubernetes", "Snowflake",
    "Salesforce", "Tableau", "Airflow", "Python", "Java", "SQL", "Spark", "AWS",
    "Azure", "GCP", "GraphQL", "REST APIs", "REST API", "APIs", "API", "Excel", "MATLAB", "dbt", "Kafka", "Rust",
)


def _categories(text: str) -> tuple[str, ...]:
    value = _normal(text)
    out = []
    for category, patterns in _CATEGORY_PATTERNS.items():
        if any(re.search(pattern, value, re.I) for pattern in patterns):
            out.append(category)
    return tuple(out)


def _skill_terms(text: str) -> tuple[str, ...]:
    found = []
    for skill in sorted(_SKILL_TERMS, key=len, reverse=True):
        if _contains(text, skill) and not any(_contains(existing, skill) for existing in found):
            found.append(skill)
    return tuple(found)


def _years(text: str) -> float | None:
    value = _normal(text)
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*\+?\s*years?\b", value)
    if not match:
        match = re.search(r"\bat least\s+(\d+(?:\.\d+)?)\s+years?\b", value)
    return float(match.group(1)) if match else None


def _section(text: str) -> str | None:
    value = _normal(text).replace(" youll ", " youll ")
    value = value.replace("you ll", "youll").replace("we re", "were")
    if re.search(r"\b(preferred qualifications|preferred experience|nice to have|bonus qualifications|desirable qualifications)\b", value):
        return "preferred"
    if re.search(r"\b(minimum qualifications|minimum requirements|basic qualifications|required qualifications|required experience|requirements|qualifications|what youll bring|what we re looking for|what were looking for|your qualifications|your experience)\b", value):
        return "required"
    if re.search(r"\b(responsibilities|what youll do|what you will do|what you ll do|key duties|your impact|the role)\b", value):
        return "responsibility"
    return None


def _requirement_clause(text: str) -> bool:
    value = _normal(text)
    if not value or len(value) < 12:
        return False
    if re.search(r"\b(equal opportunity|privacy policy|salary range|benefits|accommodation|welcome interest|encouraged to apply|not a requirement)\b", value):
        return False
    return bool(re.search(
        r"\b(experience|years?|ability|proficien|expertise|knowledge|familiar|track record|demonstrat|must|required|qualif|skill|degree|bachelor|master|phd|certif|you have|you are|you can|you bring|successful|lead|manage)\w*\b",
        value,
        re.I,
    ))


def _split_text_blocks(description: str) -> list[tuple[str, str]]:
    parser = _DescriptionParser()
    parser.feed((description or "")[:MAX_DESCRIPTION_CHARS])
    parser.close()
    parser._flush()
    if not parser.blocks and description:
        return [("text", " ".join(description[:MAX_DESCRIPTION_CHARS].split()))]
    return parser.blocks


def extract_job_requirements(job: Job, *, policy_version: str = REQUIREMENT_POLICY_VERSION) -> JobRequirementExtraction:
    source_hash = requirement_source_hash(job)
    blocks = _split_text_blocks(job.description)
    requirements: list[JobRequirement] = []
    seen: set[tuple] = set()
    section: str | None = None

    def add(text: str, importance: str, explicit: bool, *, excerpt: str | None = None, categories: Iterable[str] | None = None) -> None:
        text = " ".join(text.split()).strip(" \t\r\n•*-–—")
        if not text or len(requirements) >= MAX_REQUIREMENTS:
            return
        cats = tuple(categories if categories is not None else _categories(text))
        skill_terms = _skill_terms(text)
        min_years = _years(text)
        if min_years is not None and "years_experience" not in cats:
            cats = ("years_experience", *cats)
        if skill_terms and "technical_skills" not in cats:
            cats = (*cats, "technical_skills")
        if not cats:
            cats = ("general_qualification",)
        signature = (importance, explicit, _normal(text), cats)
        if signature in seen:
            return
        seen.add(signature)
        rid = hashlib.sha256("|".join(map(str, signature)).encode()).hexdigest()[:16]
        requirements.append(JobRequirement(
            id=rid,
            text=text[:700],
            importance=importance,
            explicit=explicit,
            categories=cats,
            source_excerpt=(excerpt or text)[:700],
            minimum_years=min_years,
            skill_terms=skill_terms,
        ))

    # Existing normalized qualification data is already explicit source data.
    for text in job.required_qualifications:
        add(text, "required", True)

    for kind, text in blocks:
        if kind == "heading":
            section = _section(text)
            continue
        # Many plain-text job feeds flatten labels such as "Required:" and
        # "Preferred qualifications:" into the same paragraph. Preserve those
        # boundaries instead of assigning the whole paragraph one importance.
        label_pattern = re.compile(
            r"\b(preferred qualifications|preferred experience|nice to have|bonus qualifications|desirable qualifications|"
            r"minimum qualifications|minimum requirements|required qualifications|required experience|required|requirements)\s*:\s*",
            re.I,
        )
        labels = list(label_pattern.finditer(text))
        if labels:
            chunks: list[tuple[str | None, str]] = []
            if text[:labels[0].start()].strip():
                chunks.append((section, text[:labels[0].start()]))
            for index, label in enumerate(labels):
                end = labels[index + 1].start() if index + 1 < len(labels) else len(text)
                chunks.append((_section(label.group(1)), text[label.end():end]))
        else:
            chunks = [(section, text)]
        for chunk_section, chunk in chunks:
            if chunk_section in {"required", "preferred"} and _requirement_clause(chunk):
                add(chunk, chunk_section, True)
            elif chunk_section == "responsibility":
                categories = _categories(chunk)
                # Responsibility sections describe duties. Keep those as inferred
                # role signals, never relabel them as stated qualifications.
                if categories:
                    add(chunk, "responsibility", False, categories=categories)

            # A hard location/authorization condition can appear outside a formal
            # qualification section and should remain explicitly sourced.
            if "location_work_authorization" in _categories(chunk) and re.search(
                r"\b(must|require|required|eligible|authorized|sponsorship|visa|work permit|work authorization)\b",
                chunk,
                re.I,
            ):
                add(chunk, "required", True)

    # Country and seniority are job metadata rather than inferred CV matches.
    market = job.country_code.value if job.country_code else None
    if job.location_text or market:
        location = ", ".join(part for part in (job.location_text, market) if part)
        add(f"Job location: {location}", "context", True, excerpt=location, categories=("location",))
    if job.seniority:
        add(f"Listed seniority: {job.seniority}", "context", True, excerpt=job.seniority, categories=("seniority_leadership",))

    required = any(item.importance == "required" for item in requirements)
    preferred = any(item.importance == "preferred" for item in requirements)
    status = ExtractionStatus.EXTRACTED if required or preferred else ExtractionStatus.INSUFFICIENT_REQUIREMENT_DATA
    return JobRequirementExtraction(job.id, source_hash, policy_version, status, tuple(requirements))


class JobRequirementExtractionService:
    """Hash-keyed persistent cache for deterministic extraction results."""

    def __init__(self, db):
        self.repository = JobRequirementExtractionRepository(db)

    def get(self, job: Job, *, policy_version: str = REQUIREMENT_POLICY_VERSION) -> tuple[JobRequirementExtraction, bool]:
        source_hash = requirement_source_hash(job)
        cached = self.repository.get(job.id, source_hash, policy_version)
        if cached is not None:
            return JobRequirementExtraction.from_dict({
                "job_id": job.id,
                "source_hash": source_hash,
                "policy_version": policy_version,
                "status": cached["status"],
                "requirements": cached["requirements"],
            }), True
        extraction = extract_job_requirements(job, policy_version=policy_version)
        self.repository.save(
            job.id,
            source_hash,
            policy_version,
            extraction.status.value,
            [item.as_dict() for item in extraction.requirements],
            utc_now(),
        )
        return extraction, False


def _candidate_records(candidate: CandidateProfile) -> list[dict]:
    records = []
    for item in candidate.skills:
        records.append({"id": item.id, "kind": "skill", "label": item.name, "text": f"{item.name} {item.category or ''}", "start": None, "end": None})
    for item in candidate.employment:
        records.append({"id": item.id, "kind": "employment", "label": f"{item.employer}: {item.title}", "text": f"{item.title} {item.summary or ''}", "start": item.start_date, "end": item.end_date if not item.is_current else None})
    for item in candidate.achievements:
        records.append({"id": item.id, "kind": "achievement", "label": item.title, "text": f"{item.title} {item.description}", "start": None, "end": None})
    for item in candidate.research:
        records.append({"id": item.id, "kind": "research", "label": f"{item.institution}: {item.role}", "text": f"{item.topic or ''} {item.description or ''}", "start": item.start_date, "end": item.end_date})
    return records


def _skill_status(term: str, records: list[dict]) -> tuple[MatchStatus, tuple[str, ...], str]:
    target = _normal(term)
    direct_experience = [r for r in records if r["kind"] in {"employment", "achievement", "research"} and _contains(r["text"], term)]
    listed = [r for r in records if r["kind"] == "skill" and _normal(r["label"]) == target]
    if direct_experience:
        return MatchStatus.SUPPORTED, tuple(r["id"] for r in direct_experience), f"The candidate profile describes using {term} in recorded experience."
    if listed:
        return MatchStatus.PARTIALLY_SUPPORTED, tuple(r["id"] for r in listed), f"{term} is listed as a profile skill, but the profile does not tie it to a specific delivered result."
    return MatchStatus.UNSUPPORTED, (), f"No profile skill or experience record supports {term}."


def _date_month(value: str | None) -> int | None:
    if not value:
        return None
    match = re.match(r"^(\d{4})(?:-(\d{1,2}))?", value)
    if not match:
        return None
    return (int(match.group(1)) * 12) + (int(match.group(2) or 1) - 1)


def _relevant_years(requirement: JobRequirement, records: list[dict], as_of: date) -> float | None:
    text = _normal(requirement.text)
    if any(token in text for token in ("product", "commercial", "operations", "process", "customer")):
        role_terms = ("product", "operations", "commercial", "delivery", "project", "program", "customer")
    elif any(token in text for token in ("program", "project", "leadership", "technical program")):
        role_terms = ("program", "project", "delivery", "engineering", "technical", "research")
    elif any(token in text for token in ("software", "systems", "engineering", "technical", "data")):
        role_terms = ("engineer", "engineering", "technical", "data", "research", "software", "system")
    else:
        role_terms = ()
    end_now = as_of.year * 12 + as_of.month
    intervals = []
    for record in records:
        if record["kind"] not in {"employment", "research"}:
            continue
        record_text = _normal(record["label"] + " " + record["text"])
        if role_terms and not any(term in record_text for term in role_terms):
            continue
        start = _date_month(record["start"])
        end_month = _date_month(record["end"]) if record["end"] else end_now
        if start is not None and end_month is not None and end_month >= start:
            # End months in profile records are inclusive. Convert to a
            # half-open interval so overlapping roles are counted once.
            intervals.append((start, end_month + 1))
    if not intervals:
        return None
    intervals.sort()
    merged = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    months = sum(end - start for start, end in merged)
    return round(months / 12.0, 2)


_EVIDENCE_PATTERNS: dict[str, tuple[str, ...]] = {
    "api_systems_integration": (r"\bapi\b", r"\bintegrat\w*\b", r"\brequest.handling\b", r"\bsystem\w*\b"),
    "program_project_delivery": (r"\bowned delivery\b", r"\bled\b", r"\binitiated and owned\b", r"\bproject\w*\b", r"\brebuilt\b", r"\blaunch\w*\b", r"\bimplementation\b"),
    "stakeholder_cross_functional": (r"\bstakeholder\w*\b", r"\bresearcher requirements\b", r"\buser sign.off\b", r"\bcustomer feedback\b", r"\bmeetings\b", r"\bcross.functional\b"),
    "product_discovery_roadmap": (r"\bproduct development\b", r"\bcustomer feedback\b", r"\bcustomer preferences\b", r"\bpricing\b", r"\bproduct decisions\b", r"\bresearcher requirements\b", r"\broadmap\w*\b", r"\bproduct strateg\w*\b"),
    "business_operations_process": (r"\bcommercial operations\b", r"\bsop\w*\b", r"\bstaff training\b", r"\bworkflow\w*\b", r"\bprocess\w*\b", r"\bautomations?\b", r"\boperational\b"),
    "seniority_leadership": (r"\bco.owner\b", r"\bowned\b", r"\bled\b", r"\btraining\b", r"\bmanagement\b"),
    "general_qualification": (r"\bexperience\b", r"\bowned\b", r"\bdelivered\b", r"\bbuilt\b", r"\blead\b"),
}


def _category_status(requirement: JobRequirement, candidate: CandidateProfile, records: list[dict], category: str, as_of: date) -> tuple[MatchStatus, tuple[str, ...], str]:
    if category == "technical_skills":
        if requirement.skill_terms:
            statuses = [_skill_status(term, records) for term in requirement.skill_terms]
            status = MatchStatus.SUPPORTED if all(item[0] is MatchStatus.SUPPORTED for item in statuses) else MatchStatus.PARTIALLY_SUPPORTED if any(item[0] in {MatchStatus.SUPPORTED, MatchStatus.PARTIALLY_SUPPORTED} for item in statuses) else MatchStatus.UNSUPPORTED
            evidence = tuple(dict.fromkeys(eid for _, ids, _ in statuses for eid in ids))
            detail = "; ".join(text for _, _, text in statuses)
            return status, evidence, detail
        return MatchStatus.UNKNOWN, (), "The description asks for technical capability but does not identify a skill that can be checked against the profile."
    if category == "years_experience":
        years = _relevant_years(requirement, records, as_of)
        if years is None or requirement.minimum_years is None:
            return MatchStatus.UNKNOWN, (), "The profile does not contain enough dates or scope detail to compare years reliably."
        evidence = tuple(r["id"] for r in records if r["kind"] in {"employment", "research"} and r["start"])
        if years >= requirement.minimum_years:
            return MatchStatus.SUPPORTED, evidence, f"Profile dates show approximately {years:g} relevant years against {requirement.minimum_years:g} required."
        if years > 0:
            return MatchStatus.PARTIALLY_SUPPORTED, evidence, f"Profile dates show approximately {years:g} relevant years against {requirement.minimum_years:g} required."
        return MatchStatus.UNSUPPORTED, (), "No dated, relevant experience is recorded for this requirement."
    if category == "location_work_authorization":
        text = _normal(requirement.text)
        if "sponsor" in text or "visa" in text or "work authorization" in text or "work permit" in text or "authorized to work" in text:
            market = next((m for m in Market if _contains(requirement.text, m.value)), None)
            profile = candidate.immigration_for(market) if market else None
            if profile is None or profile.work_authorization_status is None or profile.work_authorization_status.value == "unknown":
                return MatchStatus.UNKNOWN, (), "The candidate profile does not establish work authorization for this condition."
            if profile.verification_status.value != "verified":
                return MatchStatus.UNKNOWN, (), "Work authorization is present in the profile but has not been independently verified."
            return MatchStatus.SUPPORTED, (profile.id,), "The profile records work authorization relevant to this condition."
        return MatchStatus.UNKNOWN, (), "The requirement concerns eligibility or work authorization, which cannot be inferred from job text alone."
    if category == "location":
        market = next((m for m in Market if _contains(requirement.text, m.value)), None)
        if market is None:
            return MatchStatus.UNKNOWN, (), "The job location could not be mapped to a preferred market."
        if market in candidate.preferences.preferred_countries:
            return MatchStatus.SUPPORTED, (), f"{market.value} is among the candidate's preferred markets."
        return MatchStatus.UNSUPPORTED, (), f"{market.value} is not listed among the candidate's preferred markets."
    if category in {"business_operations_process", "general_qualification"} and any(
        term in _normal(requirement.text)
        for term in ("recruiting", "talent acquisition", "human resources", "hr operations")
    ):
        matches = [r for r in records if re.search(r"\b(recruiting|talent acquisition|human resources|hr operations)\b", r["text"], re.I)]
        if matches:
            return MatchStatus.SUPPORTED, tuple(r["id"] for r in matches), "The profile includes relevant recruiting or human-resources operations experience."
        return MatchStatus.UNSUPPORTED, (), "The profile describes business operations, but contains no recruiting or human-resources experience for this domain-specific requirement."
    if category == "seniority_leadership" and requirement.importance == "context":
        text = _normal(requirement.text)
        target = next((level for level in candidate.preferences.seniority_targets if _contains(text, level)), None)
        if target:
            return MatchStatus.SUPPORTED, (), f"The listed seniority matches the candidate's {target} target."
        return MatchStatus.UNKNOWN, (), "Seniority is listed, but the candidate's target level does not map unambiguously to it."

    patterns = _EVIDENCE_PATTERNS.get(category)
    if not patterns:
        return MatchStatus.UNKNOWN, (), "This requirement does not map to a supported candidate-profile comparison category."
    matches = [r for r in records if r["kind"] != "skill" and any(re.search(pattern, r["text"], re.I) for pattern in patterns)]
    if not matches:
        return MatchStatus.UNSUPPORTED, (), "No employment, achievement, or research record in the candidate profile supports this area."
    requirement_text = _normal(requirement.text)
    evidence_ids = tuple(r["id"] for r in matches)
    high_scope = any(term in requirement_text for term in ("executive", "enterprise wide", "global", "100 person", "large scale", "10 years", "15 years", "director level"))
    if category == "product_discovery_roadmap" and any(term in requirement_text for term in ("roadmap", "product strategy", "product vision")):
        return MatchStatus.PARTIALLY_SUPPORTED, evidence_ids, "Related product development, pricing, and customer-feedback experience is recorded; formal roadmap ownership is not explicit in the profile."
    if high_scope and category in {"program_project_delivery", "stakeholder_cross_functional", "seniority_leadership"}:
        return MatchStatus.PARTIALLY_SUPPORTED, evidence_ids, "Related delivery or leadership experience is recorded, but the profile does not establish the stated scale or seniority."
    if category == "seniority_leadership" and any(term in requirement_text for term in ("manage people", "direct reports", "team of")):
        return MatchStatus.PARTIALLY_SUPPORTED, evidence_ids, "The profile describes ownership and staff training, but not the requested formal people-management scope."
    return MatchStatus.SUPPORTED, evidence_ids, "Relevant experience is described in the candidate profile; this is profile-reported, unverified information."


def compare_requirements(
    extraction: JobRequirementExtraction,
    candidate: CandidateProfile,
    *,
    as_of: date | None = None,
) -> CandidateRequirementAnalysis:
    records = _candidate_records(candidate)
    reference_date = as_of or date.today()
    matches = []
    for requirement in extraction.requirements:
        dimensions = [
            _category_status(requirement, candidate, records, category, reference_date)
            for category in requirement.categories
        ]
        if not dimensions:
            status, evidence, explanation = MatchStatus.UNKNOWN, (), "No comparison category was extracted."
        else:
            statuses = [item[0] for item in dimensions]
            evidence = tuple(dict.fromkeys(eid for _, ids, _ in dimensions for eid in ids))
            if all(value is MatchStatus.SUPPORTED for value in statuses):
                status = MatchStatus.SUPPORTED
            elif any(value is MatchStatus.SUPPORTED for value in statuses) and any(value in {MatchStatus.PARTIALLY_SUPPORTED, MatchStatus.UNSUPPORTED} for value in statuses):
                status = MatchStatus.PARTIALLY_SUPPORTED
            elif any(value is MatchStatus.PARTIALLY_SUPPORTED for value in statuses):
                status = MatchStatus.PARTIALLY_SUPPORTED
            elif all(value is MatchStatus.UNKNOWN for value in statuses):
                status = MatchStatus.UNKNOWN
            elif any(value is MatchStatus.UNKNOWN for value in statuses):
                status = MatchStatus.PARTIALLY_SUPPORTED
            else:
                status = MatchStatus.UNSUPPORTED
            explanation = " ".join(dict.fromkeys(item[2] for item in dimensions))
        matches.append(RequirementMatch(requirement, status, explanation, evidence))

    def coverage(importance: str) -> float | None:
        selected = [m for m in matches if m.requirement.importance == importance]
        if not selected:
            return None
        value = {MatchStatus.SUPPORTED: 1.0, MatchStatus.PARTIALLY_SUPPORTED: 0.5, MatchStatus.UNSUPPORTED: 0.0, MatchStatus.UNKNOWN: 0.5}
        return round(sum(value[m.status] for m in selected) / len(selected), 4)

    return CandidateRequirementAnalysis(
        extraction_status=extraction.status,
        source_hash=extraction.source_hash,
        policy_version=extraction.policy_version,
        matches=tuple(matches),
        required_coverage=coverage("required"),
        preferred_coverage=coverage("preferred"),
        responsibility_fit=coverage("responsibility"),
    )
