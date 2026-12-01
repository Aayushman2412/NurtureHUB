"""
Admin endpoints for the Form Builder.

Seven form definitions exist (see app.seed_forms.FORM_SPECS): five 'flat'
field-list forms and the two 'flow' canvas decision-trees (breastfeeding,
complementary feeding). Saving a definition bumps its version and is live for
learners immediately — there is no draft/publish step. Each form can be
downloaded as a template zip (definition JSON + media manifest + bundled
uploads) via GET /forms/{form_key}/export; there is no import yet.

Also hosts the media upload endpoint used by the canvas builder for option
images/GIFs and action videos; files land in backend/uploads/form_assets/ and
are served by the StaticFiles mount at /uploads (see app.main).
"""

import csv
import io
import json
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from datetime import date

from app import storage
from app.database import get_db
from app.dependencies import get_admin_email, get_current_admin
from app.models import (
    FormDefinition,
    FormDistrictAssignment,
    FormResponse,
    FormVersion,
    ProgramDistrict,
)
from app.seed_forms import FORM_SPECS, ensure_form_definitions

# Marker written into exported form templates. Templates exported before the
# rename carry the legacy marker and must stay importable.
FORM_TEMPLATE_FORMAT = "eduposhan-form-template"
LEGACY_FORM_TEMPLATE_FORMATS = frozenset({"nurturehub-form-template"})


def is_form_template_format(marker: object) -> bool:
    """True for the current marker and for markers from before the rename."""
    return marker == FORM_TEMPLATE_FORMAT or marker in LEGACY_FORM_TEMPLATE_FORMATS


router = APIRouter(prefix="/api/admin", tags=["admin-forms"], dependencies=[Depends(get_current_admin)])

UPLOADS_SUBDIR = "form_assets"
TEST_ASSETS_SUBDIR = "test_assets"

# No .svg: an SVG can carry <script> and would execute in the backend origin
# when its /uploads URL is opened directly (stored XSS) — raster formats only.
_ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_ALLOWED_UPLOAD_EXTENSIONS = {
    *_ALLOWED_IMAGE_EXTENSIONS,                 # option media
    ".mp4", ".webm", ".mp3",                    # action media
}
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


# ── Flow-schema validation models (permissive but structural) ────────────────

class FlowActionModel(BaseModel):
    type: Literal["none", "notify", "youtube", "video", "info"] = "none"
    message: str = ""
    url: str = ""
    startSeconds: Optional[float] = None
    endSeconds: Optional[float] = None

    @field_validator("url")
    @classmethod
    def _block_dangerous_schemes(cls, v: str) -> str:
        """Learner pages render these URLs — allow http(s), bare YouTube ids and
        relative /uploads paths, but reject javascript:, data: and friends."""
        scheme = re.match(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):", (v or "").strip())
        if scheme and scheme.group(1).lower() not in ("http", "https"):
            raise ValueError("action URL must be an http(s) link")
        return v


class FlowMediaModel(BaseModel):
    type: Literal["image", "gif"] = "image"
    url: str


class FlowOptionModel(BaseModel):
    id: str
    label: str = ""
    media: List[FlowMediaModel] = Field(default_factory=list)
    # A VerdictDef id (`null` = no verdict). Not a Literal any more: a form may
    # define its own verdicts. FlowSchemaModel checks the id actually exists.
    verdict: Optional[str] = None
    action: FlowActionModel = Field(default_factory=FlowActionModel)
    next: Optional[str] = None
    # "None of the above" on a multi-select: selecting it clears every other
    # option (and any other option clears it). None = not set; the runner then
    # falls back to a label heuristic for pre-existing definitions.
    exclusive: Optional[bool] = None


class QuestionDisplayModel(BaseModel):
    """Per-QUESTION overrides of FlowDisplayModel. Every field is optional —
    None inherits the form-level default, so an absent override is a no-op."""
    helpText: Optional[bool] = None
    questionMedia: Optional[bool] = None
    optionMedia: Optional[bool] = None
    verdictTiming: Optional[Literal["during", "after", "never"]] = None
    actions: Optional[bool] = None


class NumericRangeModel(BaseModel):
    """Numerical-answer constraints. `decimals` is hard (max decimal places);
    flagMin/flagMax are soft — an out-of-range value is stored but flagged."""
    decimals: Optional[int] = None
    flagMin: Optional[float] = None
    flagMax: Optional[float] = None


class MatrixColumnOptionModel(BaseModel):
    label: str = ""
    value: str = ""


class MatrixColumnModel(BaseModel):
    id: str
    label: str = ""
    type: Literal["number", "text", "date", "datetime", "dropdown"] = "dropdown"
    required: bool = False
    options: Optional[List[MatrixColumnOptionModel]] = None
    numeric: Optional[NumericRangeModel] = None
    # Admin switch: column is not shown to (or collected from) the learner.
    learnerHidden: Optional[bool] = None
    # Frequency-style column: 0 auto-fills the row's other inputs with 0.
    zeroesRow: Optional[bool] = None


class VisibleIfModel(BaseModel):
    """Answer-dependent node visibility: shown only when the referenced
    single/multi question's answer includes any of `anyOf` option ids."""
    nodeId: str
    anyOf: List[str] = Field(default_factory=list)


class MatrixRowModel(BaseModel):
    id: str
    label: str = ""
    helpText: Optional[str] = None
    # Standard household measure ("Scoop"); rendered as its own read-only column.
    unit: Optional[str] = None
    # Protein grams per standard serving — feeds the computed intake totals.
    proteinPerServing: Optional[float] = None
    # Row counts toward the high-quality (animal/dairy) protein totals.
    highQuality: Optional[bool] = None
    # Answer-dependent ROW visibility (same shape as a node's), so a grid can
    # show only the items picked in an earlier question.
    visibleIf: Optional["VisibleIfModel"] = None


class FlowSectionChildModel(BaseModel):
    id: str
    kind: Literal["question"] = "question"
    questionType: Literal["single", "multi", "text", "date", "number"] = "single"
    title: str = ""
    helpText: str = ""
    required: bool = True
    media: List[FlowMediaModel] = Field(default_factory=list)  # question-level illustrations
    options: List[FlowOptionModel] = Field(default_factory=list)
    numeric: Optional[NumericRangeModel] = None
    display: Optional[QuestionDisplayModel] = None


class FlowPositionModel(BaseModel):
    x: float = 0
    y: float = 0


class FlowNodeModel(BaseModel):
    id: str
    kind: Literal["question", "section", "info", "matrix"] = "question"
    questionType: Optional[Literal["single", "multi", "text", "date", "number"]] = None
    title: str = ""
    helpText: str = ""
    required: bool = True
    media: List[FlowMediaModel] = Field(default_factory=list)  # question-level illustrations
    position: FlowPositionModel = Field(default_factory=FlowPositionModel)
    options: List[FlowOptionModel] = Field(default_factory=list)
    children: List[FlowSectionChildModel] = Field(default_factory=list)
    numeric: Optional[NumericRangeModel] = None
    # info block
    body: Optional[str] = None
    action: Optional[FlowActionModel] = None
    # matrix
    rows: Optional[List[MatrixRowModel]] = None
    columns: Optional[List[MatrixColumnModel]] = None
    unitLabel: Optional[str] = None
    next: Optional[str] = None
    display: Optional[QuestionDisplayModel] = None
    visibleIf: Optional[VisibleIfModel] = None


class FlowDisplayModel(BaseModel):
    """Admin switches for what the learner sees. Display only — every answer is
    still collected and stored. Absent keys fall back to these defaults."""
    helpText: bool = True
    questionMedia: bool = True
    optionMedia: bool = True
    # Default to feedback-after-submit: revealing a verdict while answering lets
    # the worker change the answer once they see it, corrupting the record.
    verdictTiming: Literal["during", "after", "never"] = "after"
    actions: bool = True


class VerdictDefModel(BaseModel):
    """One entry in a form's verdict vocabulary.

    `scoring` is what keeps the summary a stable {green, red, neutral} shape no
    matter how many verdicts a form defines — see _snapshot_answers.
    """
    id: str
    label: str = ""
    color: str = "#6366f1"
    scoring: Literal["positive", "negative", "neutral"] = "neutral"


DEFAULT_VERDICTS: List[Dict[str, Any]] = [
    {"id": "green", "label": "As per LAP", "color": "#10b981", "scoring": "positive"},
    {"id": "red", "label": "Needs tutorial", "color": "#f43f5e", "scoring": "negative"},
]


class FlowSchemaModel(BaseModel):
    startNodeId: Optional[str] = None
    nodes: Dict[str, FlowNodeModel] = Field(default_factory=dict)
    display: FlowDisplayModel = Field(default_factory=FlowDisplayModel)
    verdicts: List[VerdictDefModel] = Field(
        default_factory=lambda: [VerdictDefModel(**v) for v in DEFAULT_VERDICTS]
    )

    @model_validator(mode="after")
    def _verdict_ids_resolve(self) -> "FlowSchemaModel":
        """Every option's verdict must name a declared verdict.

        Options store a verdict *id*, so a typo or a stale reference would
        silently score as neutral. Rejecting it here keeps the definition and
        its vocabulary consistent.
        """
        known = {v.id for v in self.verdicts}
        dupes = len(known) != len(self.verdicts)
        if dupes:
            raise ValueError("verdict ids must be unique")
        for node_id, node in self.nodes.items():
            questions = node.children if node.kind == "section" else [node]
            for q in questions:
                for opt in q.options:
                    if opt.verdict is not None and opt.verdict not in known:
                        raise ValueError(
                            f"nodes.{node_id}: option '{opt.id}' references "
                            f"unknown verdict '{opt.verdict}'"
                        )
        return self


class FlatFieldConditionModel(BaseModel):
    kind: Literal["field", "ageLtDays", "ageGteDays"] = "field"
    fieldId: Optional[str] = None
    anyOf: Optional[List[str]] = None
    days: Optional[float] = None


class FlatFieldOptionModel(BaseModel):
    label: str
    value: str
    # "None of the above" on a checkbox field — see FlowOptionModel.exclusive.
    exclusive: Optional[bool] = None
    # Offered only when these hold, like a field's showIf — e.g. "Postnatal
    # ward" only for a newborn (Learner Redesign review, 30 Oct 2026: "hide
    # options that can't apply at that age"). An answer saved before still loads.
    showIf: Optional[List[FlatFieldConditionModel]] = None
    # A danger sign: shown apart from the other options, and ticking it tells
    # the learner to refer the mother today (same review, the pregnancy check).
    danger: Optional[bool] = None


class FlatFieldModel(BaseModel):
    id: str
    label: str
    type: Literal["text", "number", "date", "dropdown", "radio", "textarea", "checkbox", "image"] = "text"
    placeholder: str = ""
    required: bool = True
    options: Optional[List[FlatFieldOptionModel]] = None
    helpText: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    decimals: Optional[int] = None
    # soft "expected range" — out-of-range is stored but flagged (not rejected)
    flagMin: Optional[float] = None
    flagMax: Optional[float] = None
    noFuture: Optional[bool] = None
    notBeforeDob: Optional[bool] = None
    # Semi-open choice field: offer an "Other" answer with a free-text box
    # (see OTHER_OPTION_VALUE in routers/forms.py).
    allowOther: Optional[bool] = None
    showIf: Optional[List[FlatFieldConditionModel]] = None
    # Read-only derived field computed by the runner (stored as text).
    computed: Optional[Literal["gestational_age", "weight_gain"]] = None


class FlatSchemaModel(BaseModel):
    fields: List[FlatFieldModel] = Field(default_factory=list)


class FormDefinitionUpdate(BaseModel):
    # Attribute named schema_data because `schema_json` shadows a BaseModel
    # classmethod; the wire format stays "schema_json" via the alias.
    model_config = ConfigDict(populate_by_name=True)

    title: Optional[str] = None
    description: Optional[str] = None
    schema_data: Dict[str, Any] = Field(alias="schema_json")


class FormVersionCreate(BaseModel):
    """One git-style commit of a form: admin-entered date + change summary."""
    model_config = ConfigDict(populate_by_name=True)

    schema_data: Dict[str, Any] = Field(alias="schema_json")
    created_on: date
    description: str
    # Make this version the one unassigned districts see.
    make_default: bool = False
    title: Optional[str] = None
    # The FORM-level description (shown to learners) — distinct from
    # `description`, which is this version's change summary.
    definition_description: Optional[str] = None
    # Auto-detected diff computed by the builder against the version it opened.
    detected_changes: Optional[List[str]] = None
    # The version_number that diff was taken against.
    diffed_from_version: Optional[int] = None

    @field_validator("detected_changes")
    @classmethod
    def _bound_detected_changes(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        """Client-supplied audit text — cap it so a crafted payload can't bloat
        the row (the builder itself never sends more than ~40 short lines)."""
        if not v:
            return v
        return [entry[:300] for entry in v[:60]]

    @field_validator("description")
    @classmethod
    def _description_required(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("a change description is required")
        return v.strip()

    @field_validator("created_on")
    @classmethod
    def _no_future_dates(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("the version date cannot be in the future")
        return v


class FormVersionAmend(BaseModel):
    """An edit recorded INSIDE the current version instead of creating a new one.

    The programme's forms are not frozen before fieldwork starts — small
    corrections (a relabelled question, a fixed typo, an extra option) keep
    arriving mid-project. Cutting a version for each would fragment the history
    for changes nobody analyses separately. This overwrites the version's schema
    and appends a dated, attributed entry to its change_log.
    """
    model_config = ConfigDict(populate_by_name=True)

    schema_data: Dict[str, Any] = Field(alias="schema_json")
    created_on: date
    description: str
    detected_changes: Optional[List[str]] = None

    @field_validator("detected_changes")
    @classmethod
    def _bound_detected_changes(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if not v:
            return v
        return [entry[:300] for entry in v[:60]]

    @field_validator("description")
    @classmethod
    def _description_required(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("a change description is required")
        return v.strip()

    @field_validator("created_on")
    @classmethod
    def _no_future_dates(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("the change date cannot be in the future")
        return v


class VersionDistrictsUpdate(BaseModel):
    """Replace-set of program-district ids pinned to a version."""
    district_ids: List[int] = Field(default_factory=list)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _uploads_root() -> str:
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(backend_dir, "uploads")


def _get_definition(db: Session, form_key: str) -> FormDefinition:
    if form_key not in FORM_SPECS:
        raise HTTPException(status_code=404, detail="Unknown form")
    ensure_form_definitions(db)
    definition = db.query(FormDefinition).filter(FormDefinition.form_key == form_key).first()
    if not definition:  # ensure_form_definitions just created it; re-query defensively
        raise HTTPException(status_code=404, detail="Form not found")
    return definition


def _node_count(definition: FormDefinition) -> int:
    schema = definition.schema_json or {}
    if definition.builder_type == "flat":
        return len(schema.get("fields") or [])
    count = 0
    for node in (schema.get("nodes") or {}).values():
        if isinstance(node, dict) and node.get("kind") == "section":
            count += len(node.get("children") or [])
        else:
            count += 1
    return count


def _serialize(definition: FormDefinition) -> Dict[str, Any]:
    return {
        "id": definition.id,
        "form_key": definition.form_key,
        "title": definition.title,
        "description": definition.description,
        "builder_type": definition.builder_type,
        "version": definition.version,
        # The version_number the builder is actually showing when opened
        # without ?v= — needed so a save can amend that version in place.
        "default_version_number": (
            definition.default_version.version_number if definition.default_version else None
        ),
        "schema_json": definition.schema_json or {},
        "updated_at": definition.updated_at.isoformat() if definition.updated_at else None,
        "updated_by": definition.updated_by,
    }


def _validate_schema(builder_type: str, schema_json: Dict[str, Any]) -> Dict[str, Any]:
    """Structural validation; returns the normalized (model-dumped) schema."""
    try:
        if builder_type == "flow":
            model = FlowSchemaModel.model_validate(schema_json)
            # Referential integrity: next pointers must reference existing nodes.
            node_ids = set(model.nodes.keys())
            if model.startNodeId and model.startNodeId not in node_ids:
                raise HTTPException(status_code=400, detail="startNodeId does not reference an existing question")
            for node in model.nodes.values():
                if node.next and node.next not in node_ids:
                    raise HTTPException(status_code=400, detail=f"Question '{node.title or node.id}' points to a deleted step")
                for option in node.options:
                    if option.next and option.next not in node_ids:
                        raise HTTPException(status_code=400, detail=f"An option of '{node.title or node.id}' points to a deleted step")
            return model.model_dump()
        model = FlatSchemaModel.model_validate(schema_json)
        return model.model_dump()
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", []))
        raise HTTPException(status_code=400, detail=f"Invalid form schema at {location}: {first.get('msg', 'validation error')}")


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/forms")
def list_forms(db: Session = Depends(get_db)):
    ensure_form_definitions(db)
    definitions = {d.form_key: d for d in db.query(FormDefinition).all()}
    version_counts = dict(
        db.query(FormVersion.form_key, func.count(FormVersion.id))
        .group_by(FormVersion.form_key)
        .all()
    )
    assigned_counts = dict(
        db.query(FormDistrictAssignment.form_key, func.count(FormDistrictAssignment.id))
        .group_by(FormDistrictAssignment.form_key)
        .all()
    )
    default_numbers = {
        d.form_key: d.default_version.version_number
        for d in definitions.values()
        if d.default_version is not None
    }
    # Return in the canonical FORM_SPECS order.
    out = []
    for form_key in FORM_SPECS:
        definition = definitions.get(form_key)
        if not definition:
            continue
        out.append({
            "form_key": definition.form_key,
            "title": definition.title,
            "builder_type": definition.builder_type,
            "version": definition.version,
            "updated_at": definition.updated_at.isoformat() if definition.updated_at else None,
            "node_count": _node_count(definition),
            "version_count": version_counts.get(form_key, 0) or 1,
            "default_version_number": default_numbers.get(form_key),
            "assigned_district_count": assigned_counts.get(form_key, 0),
        })
    return out


@router.get("/lap-protocol")
def lap_protocol():
    """The LAP's numbers for the admin "LAP flow" chart — read from the code
    that applies them (app/lap_summary.py), so the chart is the running rule.
    No patient data."""
    from app.lap_summary import lap_summary

    return lap_summary()


@router.get("/form-catalog")
def download_form_catalog(project: Optional[str] = None, db: Session = Depends(get_db)):
    """Every question of every form in one workbook, with its rules.

    ``?project=<slug>`` lists the version that project's learners see (its
    pinned version, else the default) — the sheet a programme lead reviews to
    flag what changes for a new project. Without it, the default versions.
    """
    from app import projects
    from app.form_catalog import build_workbook

    ensure_form_definitions(db)
    pd = None
    pinned_project_id = None
    if project:
        pd = db.query(ProgramDistrict).filter(ProgramDistrict.slug == project).first()
        if not pd:
            raise HTTPException(status_code=404, detail="Project not found")
        pinned_project_id = projects.content_project_id_for(db, pd.id)

    definitions = {d.form_key: d for d in db.query(FormDefinition).all()}
    forms = []
    for form_key in FORM_SPECS:
        definition = definitions.get(form_key)
        if not definition:
            continue
        default = definition.default_version
        version, schema, pinned = (default.version_number if default else definition.version), definition.schema_json, False
        if pinned_project_id is not None:
            assignment = (
                db.query(FormDistrictAssignment)
                .filter(FormDistrictAssignment.form_key == form_key,
                        FormDistrictAssignment.program_district_id == pinned_project_id)
                .first()
            )
            if assignment and assignment.version is not None:
                version, schema, pinned = assignment.version.version_number, assignment.version.schema_json, True
        forms.append({
            "title": definition.title, "form_key": form_key, "version": version,
            "default_version": default.version_number if default else None,
            "pinned": pinned, "schema": schema or {},
        })

    today = date.today()
    wb = build_workbook(forms, pd.name if pd else "All projects (default versions)", today.strftime("%d %b %Y"))
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    filename = f"eduposhan_form_questions_{(pd.slug if pd else 'default')}_{today.strftime('%d%m%y')}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/forms/{form_key}")
def get_form(form_key: str, db: Session = Depends(get_db)):
    return _serialize(_get_definition(db, form_key))


def _ensure_initial_version(db: Session, definition: FormDefinition) -> None:
    """A definition seeded after the versioning migration has no history yet —
    give it its "first creation" version so the version UI always has a root."""
    exists = db.query(FormVersion.id).filter(FormVersion.form_key == definition.form_key).first()
    if exists:
        return
    version = FormVersion(
        form_key=definition.form_key,
        version_number=1,
        created_on=date.today(),
        description="First creation",
        schema_json=definition.schema_json or {},
        created_by=definition.updated_by,
    )
    db.add(version)
    try:
        db.flush()
        definition.default_version_id = version.id
        db.commit()
    except IntegrityError:
        # A concurrent request created v1 between our exists-check and the
        # insert (uq_form_versions_key_number) — theirs is as good as ours.
        db.rollback()


def _next_version_number(db: Session, form_key: str) -> int:
    current = (
        db.query(FormVersion.version_number)
        .filter(FormVersion.form_key == form_key)
        .order_by(FormVersion.version_number.desc())
        .first()
    )
    return (current[0] if current else 0) + 1


def _version_or_404(db: Session, form_key: str, version_number: int) -> FormVersion:
    version = (
        db.query(FormVersion)
        .filter(FormVersion.form_key == form_key, FormVersion.version_number == version_number)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return version


def _response_counts(db: Session, form_key: str) -> Dict[int, int]:
    """version_number → how many assessments were filed against it.

    Responses snapshot their own answers, so this is audit context for the
    delete confirmation, not a referential constraint.
    """
    rows = (
        db.query(FormResponse.definition_version, func.count(FormResponse.id))
        .filter(FormResponse.form_key == form_key)
        .group_by(FormResponse.definition_version)
        .all()
    )
    return {number: count for number, count in rows if number is not None}


def _serialize_version(
    version: FormVersion,
    definition: FormDefinition,
    include_schema: bool = False,
    response_count: Optional[int] = None,
) -> Dict[str, Any]:
    out = {
        "id": version.id,
        "form_key": version.form_key,
        "version_number": version.version_number,
        "created_on": version.created_on.isoformat() if version.created_on else None,
        "description": version.description,
        "detected_changes": version.detected_changes or [],
        "diffed_from_version": version.diffed_from_version,
        "change_log": version.change_log or [],
        "created_by": version.created_by,
        "created_at": version.created_at.isoformat() if version.created_at else None,
        "is_default": definition.default_version_id == version.id,
        "response_count": response_count,
        "districts": [
            {"id": a.program_district.id, "name": a.program_district.name, "slug": a.program_district.slug}
            for a in sorted(version.assignments, key=lambda a: (a.program_district.name or "").lower())
            if a.program_district
        ],
    }
    if include_schema:
        out["schema_json"] = version.schema_json or {}
        out["builder_type"] = definition.builder_type
        out["title"] = definition.title
    return out


def _create_version(
    db: Session,
    definition: FormDefinition,
    schema: Dict[str, Any],
    created_on: date,
    description: str,
    admin_email: str,
    make_default: bool,
    title: Optional[str] = None,
    definition_description: Optional[str] = None,
    detected_changes: Optional[List[str]] = None,
    diffed_from_version: Optional[int] = None,
) -> FormVersion:
    """Append one immutable version; optionally promote it to the default that
    unassigned districts see (which also syncs the legacy live schema_json).

    Title/description changes only reach the live definition on a DEFAULT save —
    a draft version for specific districts must not rename what everyone sees.
    """
    _ensure_initial_version(db, definition)

    def _attempt() -> FormVersion:
        version = FormVersion(
            form_key=definition.form_key,
            version_number=_next_version_number(db, definition.form_key),
            created_on=created_on,
            description=description,
            detected_changes=detected_changes or None,
            diffed_from_version=diffed_from_version,
            schema_json=schema,
            created_by=admin_email,
        )
        db.add(version)
        db.flush()
        return version

    try:
        version = _attempt()
    except IntegrityError:
        # Concurrent save picked the same version_number — retry once on the
        # freshly incremented sequence; a second collision surfaces as 409.
        db.rollback()
        try:
            version = _attempt()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="Another save is in progress — reload and try again")

    if make_default:
        if title is not None and title.strip():
            definition.title = title.strip()
        if definition_description is not None:
            definition.description = definition_description
        definition.default_version_id = version.id
        definition.schema_json = schema          # keep legacy consumers in sync
        definition.version = (definition.version or 0) + 1
        definition.updated_by = admin_email
    db.commit()
    db.refresh(version)
    return version


@router.put("/forms/{form_key}")
def update_form(
    form_key: str,
    data: FormDefinitionUpdate,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Legacy no-questions-asked save: still works, but now records the edit as
    a new default version so nothing escapes the history."""
    definition = _get_definition(db, form_key)
    schema = _validate_schema(definition.builder_type, data.schema_data)
    if data.description is not None:
        definition.description = data.description
    _create_version(
        db, definition, schema,
        created_on=date.today(),
        description="Edited (quick save)",
        admin_email=admin_email,
        make_default=True,
        title=data.title,
    )
    db.refresh(definition)
    return _serialize(definition)


# ── Version endpoints ────────────────────────────────────────────────────────

@router.get("/forms/{form_key}/versions")
def list_versions(form_key: str, db: Session = Depends(get_db)):
    definition = _get_definition(db, form_key)
    _ensure_initial_version(db, definition)
    versions = (
        db.query(FormVersion)
        .filter(FormVersion.form_key == form_key)
        .order_by(FormVersion.version_number.desc())
        .all()
    )
    counts = _response_counts(db, form_key)
    return {
        "form_key": definition.form_key,
        "title": definition.title,
        "builder_type": definition.builder_type,
        "description": definition.description,
        "versions": [
            _serialize_version(v, definition, response_count=counts.get(v.version_number, 0))
            for v in versions
        ],
    }


@router.get("/forms/{form_key}/versions/{version_number}")
def get_version(form_key: str, version_number: int, db: Session = Depends(get_db)):
    definition = _get_definition(db, form_key)
    _ensure_initial_version(db, definition)
    version = _version_or_404(db, form_key, version_number)
    return _serialize_version(version, definition, include_schema=True)


@router.post("/forms/{form_key}/versions")
def create_version(
    form_key: str,
    data: FormVersionCreate,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    definition = _get_definition(db, form_key)
    schema = _validate_schema(definition.builder_type, data.schema_data)
    version = _create_version(
        db, definition, schema,
        created_on=data.created_on,
        description=data.description,
        admin_email=admin_email,
        make_default=data.make_default,
        title=data.title,
        definition_description=data.definition_description,
        detected_changes=data.detected_changes,
        diffed_from_version=data.diffed_from_version,
    )
    return _serialize_version(version, definition, include_schema=True)


@router.put("/forms/{form_key}/versions/{version_number}")
def amend_version(
    form_key: str,
    version_number: int,
    data: FormVersionAmend,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Update this version in place and log the change in its history.

    No new version number is created — the districts pinned here (and, if this
    is the default, everyone else) simply see the corrected form. Assessments
    already submitted are untouched: each response snapshots its own question
    text and option labels at submit time, so past data never silently changes
    meaning when a question is relabelled.
    """
    definition = _get_definition(db, form_key)
    _ensure_initial_version(db, definition)
    version = _version_or_404(db, form_key, version_number)
    schema = _validate_schema(definition.builder_type, data.schema_data)

    entry = {
        "on": data.created_on.isoformat(),
        "note": data.description,
        "detected": data.detected_changes or [],
        "by": admin_email,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    # Reassign rather than append: JSON columns are not mutation-tracked, so an
    # in-place list.append() would not be flushed.
    version.change_log = [*(version.change_log or []), entry]
    version.schema_json = schema

    if definition.default_version_id == version.id:
        definition.schema_json = schema           # keep legacy consumers in sync
        definition.version = (definition.version or 0) + 1
        definition.updated_by = admin_email

    db.commit()
    db.refresh(version)
    return _serialize_version(version, definition, include_schema=True)


@router.put("/forms/{form_key}/versions/{version_number}/districts")
def set_version_districts(
    form_key: str,
    version_number: int,
    data: VersionDistrictsUpdate,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Pin the given districts to this version (replace-set).

    Districts named here move to this version (even off another version);
    districts previously on this version but absent from the list are
    unpinned and fall back to the form's default version.
    """
    definition = _get_definition(db, form_key)
    version = _version_or_404(db, form_key, version_number)

    wanted = set(data.district_ids)
    found = {
        d.id for d in db.query(ProgramDistrict).filter(ProgramDistrict.id.in_(wanted)).all()
    } if wanted else set()
    missing = wanted - found
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown district id(s): {sorted(missing)}")

    existing = db.query(FormDistrictAssignment).filter(FormDistrictAssignment.form_key == form_key).all()
    by_district = {a.program_district_id: a for a in existing}

    for district_id in wanted:
        assignment = by_district.get(district_id)
        if assignment:
            assignment.version_id = version.id
            assignment.assigned_by = admin_email
        else:
            db.add(FormDistrictAssignment(
                form_key=form_key,
                program_district_id=district_id,
                version_id=version.id,
                assigned_by=admin_email,
            ))
    # Unpin districts dropped from this version's list.
    for assignment in existing:
        if assignment.version_id == version.id and assignment.program_district_id not in wanted:
            db.delete(assignment)

    db.commit()
    db.refresh(version)
    return _serialize_version(version, definition)


@router.delete("/forms/{form_key}/versions/{version_number}")
def delete_version(
    form_key: str,
    version_number: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Delete one version from a form's history.

    Refused for the default version and for the last remaining version — a form
    must always resolve to a schema. Projects pinned to the deleted version lose
    their pin (the assignment rows cascade) and fall back to the default, so the
    unpinned names are returned for the UI to report. Already-submitted
    assessments are untouched: they carry their own answer snapshots.
    """
    definition = _get_definition(db, form_key)
    _ensure_initial_version(db, definition)
    version = _version_or_404(db, form_key, version_number)

    if definition.default_version_id == version.id:
        raise HTTPException(
            status_code=400,
            detail="This is the default version. Make another version the default first.",
        )
    remaining = db.query(func.count(FormVersion.id)).filter(FormVersion.form_key == form_key).scalar()
    if remaining <= 1:
        raise HTTPException(status_code=400, detail="A form must keep at least one version.")

    unpinned = [
        a.program_district.name
        for a in version.assignments
        if a.program_district is not None
    ]
    db.delete(version)   # assignments cascade (FK ondelete=CASCADE)
    db.commit()
    return {
        "deleted_version": version_number,
        "unpinned_districts": sorted(unpinned),
    }


@router.post("/forms/{form_key}/versions/{version_number}/make-default")
def make_version_default(
    form_key: str,
    version_number: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    definition = _get_definition(db, form_key)
    version = _version_or_404(db, form_key, version_number)
    definition.default_version_id = version.id
    definition.schema_json = version.schema_json or {}   # keep legacy consumers in sync
    definition.version = (definition.version or 0) + 1
    definition.updated_by = admin_email
    db.commit()
    db.refresh(version)
    return _serialize_version(version, definition)


def _collect_media_refs(builder_type: str, schema: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Every media/action reference in a schema as (where-used, kind, url).

    Flow schemas carry media on questions, options, option actions and info
    blocks; flat schemas and matrix nodes have none. Order follows the node
    map so the manifest reads roughly top-to-bottom of the form.
    """
    refs: List[Tuple[str, str, str]] = []
    if builder_type != "flow":
        return refs

    def add_media(where: str, media: Any) -> None:
        for item in media or []:
            if isinstance(item, dict) and (item.get("url") or "").strip():
                refs.append((where, item.get("type") or "image", item["url"].strip()))

    def add_action(where: str, action: Any) -> None:
        if not isinstance(action, dict):
            return
        url = (action.get("url") or "").strip()
        if action.get("type") in ("youtube", "video") and url:
            refs.append((where, action["type"], url))

    def add_question(where: str, question: Dict[str, Any]) -> None:
        add_media(f"{where} — question media", question.get("media"))
        for option in question.get("options") or []:
            label = option.get("label") or option.get("id") or "?"
            add_media(f"{where} — option '{label}'", option.get("media"))
            add_action(f"{where} — option '{label}' action", option.get("action"))

    for node in (schema.get("nodes") or {}).values():
        if not isinstance(node, dict):
            continue
        title = node.get("title") or node.get("id") or "?"
        kind = node.get("kind")
        if kind == "question":
            add_question(f"Question '{title}'", node)
        elif kind == "section":
            for child in node.get("children") or []:
                child_title = child.get("title") or child.get("id") or "?"
                add_question(f"Section '{title}' > '{child_title}'", child)
        elif kind == "info":
            add_media(f"Info block '{title}' — media", node.get("media"))
            add_action(f"Info block '{title}' — action", node.get("action"))
    return refs


@router.get("/forms/{form_key}/export")
def export_form(form_key: str, version: Optional[int] = None, db: Session = Depends(get_db)):
    """Download a form as a self-contained template zip.

    Contains form.json (the full definition envelope, re-importable),
    media-manifest.csv (every image/GIF/video link and where it is used), and
    assets/ with a copy of each referenced /uploads file so the template
    survives moving to another environment. External URLs (YouTube, pasted
    links) are listed in the manifest but not bundled.

    ``?version=N`` exports that history version's schema instead of the
    live/default one — so exporting while viewing an old version is honest.
    """
    definition = _get_definition(db, form_key)
    exported_version = _version_or_404(db, form_key, version) if version is not None else None
    schema = (exported_version.schema_json if exported_version else definition.schema_json) or {}
    refs = _collect_media_refs(definition.builder_type, schema)
    uploads_root = os.path.realpath(_uploads_root())

    # url -> (arcname, absolute path) for local uploads that exist on disk.
    bundled: Dict[str, Tuple[str, str]] = {}
    manifest_rows: List[List[str]] = []
    for where, kind, url in refs:
        if url.startswith("/uploads/"):
            relative = url[len("/uploads/"):]
            path = os.path.realpath(os.path.join(uploads_root, relative))
            # Refuse anything that escapes the uploads dir (a crafted ../ url).
            if path.startswith(uploads_root + os.sep) and os.path.isfile(path):
                arcname = f"assets/{relative}"
                bundled.setdefault(url, (arcname, path))
                status, bundled_as = "bundled", bundled[url][0]
            else:
                status, bundled_as = "missing-file", ""
        else:
            status, bundled_as = "external-link", ""
        manifest_rows.append([where, kind, url, status, bundled_as])

    envelope = {
        "format": FORM_TEMPLATE_FORMAT,
        "formatVersion": 1,
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "form_key": definition.form_key,
        "title": definition.title,
        "description": definition.description,
        "builder_type": definition.builder_type,
        "sourceVersion": exported_version.version_number if exported_version else definition.version,
        "schema_json": schema,
    }

    manifest = io.StringIO()
    writer = csv.writer(manifest)
    writer.writerow(["used at", "kind", "url", "status", "bundled as"])
    writer.writerows(manifest_rows)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("form.json", json.dumps(envelope, ensure_ascii=False, indent=2))
        archive.writestr("media-manifest.csv", manifest.getvalue())
        for arcname, path in bundled.values():
            archive.write(path, arcname)
    buffer.seek(0)

    export_v = exported_version.version_number if exported_version else definition.version
    filename = f"{definition.form_key}-template-v{export_v}.zip"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def _store_upload(file: UploadFile, allowed: set, subdir: str) -> Dict[str, str]:
    """Validate, size-bound and store one uploaded file; returns {"url": ...}."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext or 'unknown'}'. "
                   f"Allowed: {', '.join(sorted(allowed))}",
        )
    # Stream in bounded chunks so an oversized body is rejected without ever
    # being buffered whole in memory.
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1 << 20)  # 1 MB
        if not chunk:
            break
        total += len(chunk)
        if total > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="File is larger than the 25 MB limit")
        chunks.append(chunk)

    # Cloudflare R2 (CDN) when configured, backend/uploads/ otherwise.
    filename = f"{uuid.uuid4().hex}{ext}"
    url = storage.save_media(subdir, filename, b"".join(chunks), file.content_type)
    return {"url": url}


@router.get("/forms/{form_key}/excel")
def export_form_excel(form_key: str, version: Optional[int] = None, db: Session = Depends(get_db)):
    """A flow form as an editable Excel sheet (review of 30 Nov 2026): one row
    per answer option, with verdicts, clips and branching — the team edits it
    and uploads it back with POST below. ``?version=N`` for a history version."""
    from app import form_excel

    definition = _get_definition(db, form_key)
    if definition.builder_type != "flow":
        raise HTTPException(status_code=400, detail="Only step-by-step (flow) forms can be edited as Excel")
    chosen = _version_or_404(db, form_key, version) if version is not None else None
    schema = (chosen.schema_json if chosen else definition.schema_json) or {}
    buffer = io.BytesIO()
    form_excel.build_workbook(definition.title or form_key, schema).save(buffer)
    buffer.seek(0)
    suffix = f"-v{version}" if version is not None else ""
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{form_key}-questions{suffix}.xlsx"'},
    )


@router.post("/forms/{form_key}/excel")
async def import_form_excel(
    form_key: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Upload the sheet: it becomes a NEW version of the form (not the default —
    an admin reviews it in the builder and makes it the default or pins it).
    Every problem comes back with its Excel row, so the sheet can be fixed in one go."""
    from app import form_excel

    definition = _get_definition(db, form_key)
    if definition.builder_type != "flow":
        raise HTTPException(status_code=400, detail="Only step-by-step (flow) forms can be imported from Excel")
    current = definition.schema_json or {}
    grids = [n.get("title") or n.get("id") for n in (current.get("nodes") or {}).values()
             if n.get("kind") in ("matrix", "info")]
    if grids:
        raise HTTPException(status_code=400, detail=(
            "This form has food grids or info blocks (" + ", ".join(grids[:5]) + "), which a sheet cannot hold — "
            "edit it in the Form Builder instead"))
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="The Excel file is larger than 5 MB")
    try:
        schema = form_excel.schema_from_rows(form_excel.read_workbook(data), current)
    except form_excel.SheetError as exc:
        raise HTTPException(status_code=400, detail={"message": "The sheet has problems", "problems": exc.problems[:50]})
    schema = _validate_schema("flow", schema)
    version = _create_version(
        db, definition, schema, created_on=date.today(),
        description=f"Imported from Excel ({(file.filename or 'sheet')[:80]})",
        admin_email=admin_email, make_default=False,
    )
    return _serialize_version(version, definition, include_schema=False)


@router.post("/forms/assets")
async def upload_form_asset(file: UploadFile = File(...)):
    """Store an option image/GIF or action video; returns its /uploads/... URL."""
    return await _store_upload(file, _ALLOWED_UPLOAD_EXTENSIONS, UPLOADS_SUBDIR)


@router.post("/tests/assets")
async def upload_test_asset(file: UploadFile = File(...)):
    """Store a picture for a test question or one of its options.

    Images only — a test question has nothing to do with video, and keeping the
    allowlist narrow here means an admin cannot accidentally attach a 25 MB clip
    to a paper that must render on a field phone.
    """
    return await _store_upload(file, _ALLOWED_IMAGE_EXTENSIONS, TEST_ASSETS_SUBDIR)
