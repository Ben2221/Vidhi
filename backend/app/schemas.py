from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- auth ---
class RegisterIn(BaseModel):
    organization: str = Field(min_length=2, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)
    code: str | None = Field(default=None, max_length=40)  # authenticator or recovery code


class EmailIn(BaseModel):
    email: EmailStr


class LinkIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class PasswordResetIn(LinkIn):
    new_password: str = Field(min_length=10, max_length=200)


class PasswordConfirmIn(BaseModel):
    password: str = Field(max_length=200)


class MfaDisableIn(PasswordConfirmIn):
    code: str = Field(default="", max_length=40)


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=40)


class SwitchIn(BaseModel):
    tenant_id: str


class InviteIn(BaseModel):
    email: EmailStr
    role: Literal["admin", "advocate", "staff", "reviewer"] = "advocate"


class InviteOut(ORM):
    id: str
    email: str
    role: str
    emailed: bool
    created_at: datetime
    expires_at: datetime
    url: str | None = None  # only in the reply that creates it, and only when it could not be e-mailed


class InviteAcceptIn(LinkIn):
    # For people without an account. Existing users sign in first and send only the token.
    name: str | None = Field(default=None, min_length=1, max_length=200)
    password: str | None = Field(default=None, min_length=10, max_length=200)


class PolicyIn(BaseModel):
    viewers_can_export: bool | None = None
    require_admin_mfa: bool | None = None
    ai_history_days: int | None = Field(default=None, ge=0, le=36500)
    closed_matter_days: int | None = Field(default=None, ge=0, le=36500)

    @field_validator("ai_history_days", "closed_matter_days")
    @classmethod
    def _not_too_short(cls, v: int | None) -> int | None:
        if v and v < 30:
            raise ValueError("Use at least 30 days, or 0 to keep everything")
        return v


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105


class MeOut(BaseModel):
    id: str
    email: str
    name: str
    tenant_id: str
    tenant_name: str
    role: str
    is_platform_admin: bool
    can_approve: bool
    email_verified: bool
    mfa_enabled: bool
    email_available: bool  # whether this server can send e-mail


class MemberIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    role: Literal["admin", "advocate", "staff", "reviewer"] = "advocate"
    password: str | None = Field(default=None, min_length=10, max_length=200)


class MemberOut(BaseModel):
    user_id: str
    email: str
    name: str
    role: str
    status: str


class RolePatch(BaseModel):
    role: Literal["owner", "admin", "advocate", "staff", "reviewer"] | None = None
    status: Literal["active", "suspended"] | None = None


# --- matters ---
class PartyIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    role: str = Field(default="", max_length=120)
    client_id: str | None = None


class PartyOut(ORM):
    id: str
    name: str
    role: str
    client_id: str | None


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


class NoteOut(ORM):
    id: str
    author_id: str
    author_name: str | None
    text: str
    created_at: datetime
    updated_at: datetime


def clean_cnr(value: str | None) -> str | None:
    """The CNR in the form 16 letters and digits. People copy it with spaces and hyphens."""
    cnr = re.sub(r"[\s-]+", "", value or "").upper()
    if cnr and not re.fullmatch(r"[A-Z]{4}[A-Z0-9]{12}", cnr):
        raise ValueError("A CNR has 16 letters and digits and starts with 4 letters, for example DLHC010001232024")
    return cnr or None


Cnr = Annotated[str | None, AfterValidator(clean_cnr)]


class MatterIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    court: str | None = None
    jurisdiction: str | None = None
    case_number: str | None = None
    cnr: Cnr = None
    practice_area: str | None = None
    description: str | None = None
    parties: list[PartyIn] = Field(default=[], max_length=200)
    tags: list[str] = []


class MatterPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    court: str | None = None
    jurisdiction: str | None = None
    case_number: str | None = None
    cnr: Cnr = None
    practice_area: str | None = None
    description: str | None = None
    status: Literal["active", "closed", "archived"] | None = None
    parties: list[PartyIn] | None = Field(default=None, max_length=200)
    lead_id: str | None = None
    tags: list[str] | None = None


class MatterOut(ORM):
    id: str
    title: str
    court: str | None
    jurisdiction: str | None
    case_number: str | None
    cnr: str | None
    practice_area: str | None
    description: str | None
    status: str
    parties: list[PartyOut]
    lead_id: str | None = None
    closed_at: datetime | None = None
    hold_reason: str | None = None
    tags: list[Any]
    created_at: datetime
    updated_at: datetime
    permission: str | None = None
    document_count: int | None = None


class HoldIn(BaseModel):
    reason: str | None = Field(default=None, min_length=3, max_length=1000)  # null releases the hold


class AccessIn(BaseModel):
    email: EmailStr
    permission: Literal["view", "edit", "owner"] = "edit"
    expires_at: datetime | None = None


class AccessOut(BaseModel):
    user_id: str
    email: str
    name: str
    permission: str
    expires_at: datetime | None


# --- documents ---
class DocumentOut(ORM):
    id: str
    matter_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    doc_type: str
    doc_type_confirmed: bool
    status: str
    error: str | None
    attempts: int
    page_count: int
    low_confidence_pages: int
    parser_version: str | None
    extracted_metadata: dict[str, Any]
    version: int
    created_at: datetime
    processed_at: datetime | None
    scan_status: str
    scan_detail: str | None
    next_attempt_at: datetime | None


class DocumentPatch(BaseModel):
    doc_type: str | None = Field(default=None, max_length=60)
    extracted_metadata: dict[str, Any] | None = None


class PageOut(ORM):
    page_number: int
    text: str
    extraction_method: str
    confidence: float
    low_confidence: bool


# --- AI ---
class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    conversation_id: str | None = None  # continue a saved conversation
    document_ids: list[str] | None = None
    include_older_versions: bool = False


class JobOut(ORM):
    id: str
    kind: str
    matter_id: str | None
    status: str
    progress_done: int
    progress_total: int
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class RemindersIn(BaseModel):
    detail: Literal["off", "minimal", "full"]


class FeedbackIn(BaseModel):
    review_status: Literal["accepted", "rejected", "unreviewed"]
    feedback: str | None = Field(default=None, max_length=4000)


# --- chronology ---
class EventIn(BaseModel):
    event_date: str | None = None
    date_text: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=2000)
    actors: list[str] = []
    amounts: list[str] = []
    document_id: str | None = None
    page_number: int | None = None

    @field_validator("event_date")
    @classmethod
    def _iso(cls, v: str | None) -> str | None:
        if v:
            from datetime import date

            date.fromisoformat(v)
        return v or None


class EventPatch(BaseModel):
    event_date: str | None = None
    date_text: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    actors: list[str] | None = None
    amounts: list[str] | None = None
    review_status: Literal["suggested", "approved", "rejected"] | None = None

    @field_validator("event_date")
    @classmethod
    def _iso(cls, v: str | None) -> str | None:
        if v:
            from datetime import date

            date.fromisoformat(v)
        return v


class EventOut(ORM):
    id: str
    event_date: str | None
    date_text: str
    description: str
    actors: list[Any]
    amounts: list[Any]
    document_id: str | None
    document_name: str | None = None
    page_number: int | None
    source_quote: str | None
    origin: str
    review_status: str
    conflict_note: str | None
    created_at: datetime


# --- clients and intake ---
class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    kind: Literal["person", "organisation"] = "person"
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=5000)


class ClientOut(ORM):
    id: str
    name: str
    kind: str
    email: str | None
    phone: str | None
    address: str | None
    notes: str | None
    created_at: datetime


class IntakeForm(BaseModel):
    client_name: str = Field(min_length=1, max_length=300)
    client_kind: Literal["person", "organisation"] = "person"
    client_role: str = Field(default="", max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=1000)
    other_parties: list[PartyIn] = Field(default=[], max_length=50)
    title: str | None = Field(default=None, max_length=300)
    court: str | None = Field(default=None, max_length=200)
    practice_area: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=60_000)  # what the person said, in their words
    documents_mentioned: str = Field(default="", max_length=5000)
    client_wants: str = Field(default="", max_length=5000)


class IntakeIn(BaseModel):
    form: IntakeForm
    client_id: str | None = None
    assigned_to: str | None = None


class IntakeItemPatch(BaseModel):
    text: str | None = Field(default=None, min_length=2, max_length=2000)
    status: Literal["suggested", "approved", "rejected"] | None = None


class IntakeItemIn(BaseModel):
    kind: Literal["person", "event", "fact", "issue", "missing"]
    text: str = Field(min_length=2, max_length=2000)


class IntakeApprove(BaseModel):
    conflict_note: str | None = Field(default=None, max_length=2000)


class IntakeOut(ORM):
    id: str
    status: str
    client_id: str | None
    matter_id: str | None
    assigned_to: str | None
    form: dict[str, Any]
    summary: str | None
    items: list[Any]
    conflict: dict[str, Any]
    created_by: str
    created_at: datetime
    updated_at: datetime


# --- evidence ---
FactKind = Literal["allegation", "admission", "denial", "fact"]
Side = Literal["claimant", "defendant", "other", "unknown"]
Relation = Literal["supports", "contradicts", "mentions"]
Review = Literal["suggested", "approved", "rejected"]


class FactIn(BaseModel):
    text: str = Field(min_length=5, max_length=2000)
    kind: FactKind = "fact"
    side: Side = "unknown"


class FactPatch(BaseModel):
    text: str | None = Field(default=None, min_length=5, max_length=2000)
    kind: FactKind | None = None
    side: Side | None = None
    review_status: Review | None = None


class FactOut(ORM):
    id: str
    text: str
    kind: str
    side: str
    document_id: str | None
    document_name: str | None
    page_number: int | None
    source_quote: str | None
    origin: str
    review_status: str
    checks: list[Any]
    created_at: datetime


class EvidenceLinkIn(BaseModel):
    fact_id: str
    document_id: str
    page_number: int = Field(ge=1)
    quote: str = Field(min_length=8, max_length=1000)
    relation: Relation
    explanation: str | None = Field(default=None, max_length=1000)


class EvidenceLinkPatch(BaseModel):
    relation: Relation | None = None
    explanation: str | None = Field(default=None, max_length=1000)
    review_status: Review | None = None


class EvidenceLinkOut(ORM):
    id: str
    fact_id: str
    document_id: str
    page_number: int
    quote: str
    relation: str
    explanation: str | None
    origin: str
    review_status: str


class CompareStatementsIn(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=8)
    topic: str | None = Field(default=None, max_length=500)


class FindingPatch(BaseModel):
    text: str | None = Field(default=None, min_length=5, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)
    review_status: Review | None = None


class FindingOut(ORM):
    id: str
    kind: str
    text: str
    citations: list[Any]
    checks: list[Any]
    origin: str
    review_status: str
    note: str | None
    created_at: datetime


# --- drafting ---
class ListOfDatesIn(BaseModel):
    include_unreviewed: bool = False


class CaseReviewIn(BaseModel):
    focus: str | None = Field(default=None, max_length=1000)


# --- tasks ---
def _iso_or_none(v: str | None) -> str | None:
    if v:
        from datetime import date

        date.fromisoformat(v)
    return v or None


class TaskIn(BaseModel):
    kind: Literal["task", "hearing", "deadline"] = "task"
    title: str = Field(min_length=1, max_length=300)
    due_date: str | None = None
    owner_id: str | None = None
    notes: str | None = None

    _due = field_validator("due_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    due_date: str | None = None
    status: Literal["open", "done"] | None = None
    owner_id: str | None = None
    notes: str | None = None
    review_status: Literal["approved", "rejected"] | None = None

    _due = field_validator("due_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class TaskOut(ORM):
    id: str
    matter_id: str
    kind: str
    title: str
    due_date: str | None
    status: str
    owner_id: str | None
    owner_name: str | None = None
    notes: str | None
    origin: str
    review_status: str
    document_id: str | None
    document_name: str | None = None
    page_number: int | None
    source_quote: str | None
    basis: str | None
    order_id: str | None = None
    source_name: str | None = None
    source_as_of: datetime | None = None
    outcome: str | None
    completed_at: datetime | None
    created_at: datetime


class CourtOrderIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    order_date: str | None = None
    document_id: str | None = None
    hearing_id: str | None = None
    judge: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=5000)

    _day = field_validator("order_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class CourtOrderPatch(CourtOrderIn):
    title: str = Field(default="", min_length=1, max_length=300)


class CourtOrderOut(ORM):
    id: str
    title: str
    order_date: str | None
    date_confirmed: bool
    document_id: str | None
    document_name: str | None
    hearing_id: str | None
    judge: str | None
    notes: str | None
    origin: str
    source_name: str | None
    source_as_of: datetime | None


class WatchIn(BaseModel):
    enabled: bool


class WatchOut(BaseModel):
    available: bool
    source: str | None
    enabled: bool
    ready: bool  # the matter has what the source needs to find the case
    by_cnr: bool = False  # what it needs is the CNR, otherwise the court and case number
    last_tried_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_error: str | None = None
    found: bool | None = None
    as_of: datetime | None = None
    listing: dict[str, Any] = {}


class NotificationOut(ORM):
    id: str
    matter_id: str
    matter_title: str | None
    kind: str
    text: str
    read_at: datetime | None
    created_at: datetime


class HearingOutcomeIn(BaseModel):
    outcome: str = Field(min_length=1, max_length=4000)
    next_date: str | None = None
    next_purpose: str | None = Field(default=None, max_length=200)

    _next = field_validator("next_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class DeadlineIn(BaseModel):
    rule: str
    trigger_date: str
    excluded_days: int = Field(default=0, ge=0, le=3650)
    title: str | None = Field(default=None, max_length=300)
    create: bool = False

    _trig = field_validator("trigger_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class HolidayIn(BaseModel):
    holiday_date: str
    description: str = Field(min_length=1, max_length=200)
    court: str = Field(default="", max_length=200)

    _d = field_validator("holiday_date")(classmethod(lambda cls, v: _iso_or_none(v)))


class HolidayImportIn(BaseModel):
    csv: str = Field(min_length=1, max_length=200_000)
    court: str = Field(default="", max_length=200)


class HolidayOut(ORM):
    id: str
    court: str
    holiday_date: str
    description: str


class CalendarFeedIn(BaseModel):
    detail: Literal["minimal", "full"] = "minimal"


# --- research / drafts ---
class ResearchIn(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    matter_id: str | None = None
    authority_type: str | None = None
    court: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    as_of: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class CitationCheckIn(BaseModel):
    text: str = Field(min_length=3, max_length=500_000)


class CompareJudgmentsIn(BaseModel):
    authority_ids: list[str] = Field(min_length=2, max_length=4)
    question: str = Field(min_length=3, max_length=4000)
    matter_id: str | None = None


Treatment = Literal["overruled", "reversed", "doubted", "distinguished", "affirmed", "followed"]


class TreatmentIn(BaseModel):
    citation: str = Field(min_length=5, max_length=300)
    treatment: Treatment
    quote: str = Field(min_length=8, max_length=1500)


class TreatmentPatch(BaseModel):
    status: Literal["verified", "rejected", "suggested"]
    treatment: Treatment | None = None


class ProvisionPatch(BaseModel):
    effective_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    amendment_note: str | None = Field(default=None, max_length=2000)
    amendment_source: str | None = Field(default=None, max_length=800)


class ConversationIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ConversationOut(ORM):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class DraftOut(ORM):
    id: str
    matter_id: str | None
    kind: str
    title: str
    content: str
    sources: list[Any]
    status: str
    ai_execution_id: str | None
    version: int
    model_review: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class DraftPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    content: str | None = None
    status: Literal["draft", "approved"] | None = None
    base_version: int | None = None  # the version that was edited or read; a mismatch is refused
    confirm_issues: bool = False  # approve although the checks found something


class TemplateIn(BaseModel):
    kind: str = Field(max_length=30)
    name: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=10, max_length=60_000)


class DocumentIn(BaseModel):
    kind: str = Field(max_length=30)
    template_id: str | None = None
    acting_for: Literal["claimant", "defendant", ""] = ""
    details: dict[str, str] = Field(default={}, max_length=60)
    instructions: str | None = Field(default=None, max_length=8000)
    authority_ids: list[str] = Field(default=[], max_length=12)


# --- plans ---
class PlanIn(BaseModel):
    request: str = Field(min_length=3, max_length=4000)


class _Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    why: str = Field(default="", max_length=300)


class QuestionStep(_Step):
    kind: Literal["ask", "research_note"]
    question: str = Field(min_length=3, max_length=4000)


class ReadingStep(_Step):
    kind: Literal["chronology", "facts", "evidence_map"]


class CaseReviewStep(_Step):
    kind: Literal["case_review"]
    focus: str | None = Field(default=None, max_length=4000)


class DocumentStep(_Step):
    kind: Literal["document"]
    document_kind: str = Field(max_length=30)
    template_id: str | None = Field(default=None, max_length=32)
    acting_for: Literal["claimant", "defendant", ""] = ""


class PlanStepsIn(BaseModel):
    steps: list[Annotated[QuestionStep | ReadingStep | CaseReviewStep | DocumentStep, Field(discriminator="kind")]] = Field(min_length=1, max_length=6)


class PlanContinueIn(BaseModel):
    authority_ids: list[str] = Field(default=[], max_length=12)
    note: str | None = Field(default=None, max_length=2000)
    confirm: bool = False


# --- corpus ---
class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    owner: str | None = None
    canonical_url: str | None = None
    document_types: list[str] = []
    jurisdiction: str | None = None
    access_method: Literal["api", "bulk_download", "manual_upload", "permitted_automated"] = "manual_upload"
    terms_reviewed_by: str | None = None
    terms_review_date: str | None = None
    commercial_use: Literal["allowed", "restricted", "unknown"] = "unknown"
    redistribution: Literal["allowed", "restricted", "unknown"] = "unknown"
    attribution: str | None = None
    rate_limits: str | None = None
    update_frequency: str | None = None
    notes: str | None = None


class SourceOut(ORM):
    id: str
    name: str
    owner: str | None
    canonical_url: str | None
    document_types: list[Any]
    jurisdiction: str | None
    access_method: str
    terms_reviewed_by: str | None
    terms_review_date: str | None
    commercial_use: str
    redistribution: str
    attribution: str | None
    rate_limits: str | None
    update_frequency: str | None
    notes: str | None
    last_checked: datetime | None
    created_at: datetime


class AuthorityOut(ORM):
    id: str
    source_id: str
    authority_type: str
    title: str
    citation: str | None
    court_or_issuer: str | None
    jurisdiction: str | None
    decision_date: str | None
    effective_date: str | None
    publication_date: str | None
    source_url: str | None
    retrieved_at: datetime | None
    sha256: str
    version: int
    supersedes_id: str | None
    is_current: bool
    status: str
    error: str | None
    created_at: datetime


class AuditOut(ORM):
    id: str
    actor_id: str | None
    action: str
    resource_type: str
    resource_id: str | None
    outcome: str
    correlation_id: str | None
    detail: dict[str, Any]
    created_at: datetime
