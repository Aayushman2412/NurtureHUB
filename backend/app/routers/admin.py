"""
Admin API routes for EduPoshan.
Provides admin login, district management, form config, tutorial/stage management,
test management, and results export.
All content endpoints are scoped per program district.
"""

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import func
from pydantic import BaseModel, EmailStr, Field, ValidationError
from typing import Optional, List, Dict, Any
from datetime import date, datetime
import json
import io
import random
import re
import secrets

from app import projects
from app.config import settings
from app.database import get_db
from app.models import (
    User, ProgramDistrict, Stage, Tutorial, Test, Question, QuestionOption,
    TestAttempt, TestAnswer, TutorialQuestion, TutorialQuestionOption,
    TutorialQuizResponse, UserTutorialProgress, Notification, FaceToFaceSelection,
    Mother, FormDefinition, FormDistrictAssignment, FormVersion, District,
)
from app.seed_forms import FORM_SPECS, ensure_form_definitions
from app.auth import verify_password, match_password, create_access_token, get_password_hash
from app.dependencies import (
    admin_role_of, get_current_admin, get_admin_email, invalidate_user_cache, oauth2_scheme,
)
from app.security import audit, lockout, mfa, passwords, sessions
from app.notify import create_notification
from app.rate_limit import limiter, principal_key
from app.timeutils import iso_utc, utcnow

# Public admin endpoints (login only) — no token required.
auth_router = APIRouter(prefix="/api/admin", tags=["admin-auth"])

# All other admin endpoints require a valid admin token (enforced at router level).
router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])

# ──────────────────────────────────────────────
# Administrator credentials
# ──────────────────────────────────────────────
# These used to be literals here — admin@eduposhan.org / admin123 — which meant
# every deployment of this code shipped with a publicly-known password to the
# full patient database. They now come from configuration:
#
#   ALLOW_DEV_ADMIN            local convenience; the production validator
#                              refuses to boot with it enabled
#   ADMIN_BOOTSTRAP_PASSWORD   creates the first administrator on an empty
#                              database, then must be unset
#
# See app/config.py:Settings.validate_production.
# The PNC split a project may be set to (days of age at adoption).
MIN_SPLIT_DAYS, MAX_SPLIT_DAYS = 90, 365

DEV_ADMIN_EMAIL = "admin@eduposhan.org"


def _dev_admin_active() -> bool:
    """The local-development administrator, never available in production."""
    return bool(settings.ALLOW_DEV_ADMIN and not settings.is_production)

# ──────────────────────────────────────────────
# Schemas
# ──────────────────────────────────────────────
class AdminLoginRequest(BaseModel):
    email: str
    password: str
    # Present on the second leg of a two-step sign-in: the first call answers
    # 401 "mfa_required", the console then re-submits with the code.
    mfa_code: Optional[str] = None

class AdminLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    is_admin: bool = True
    admin_name: str = "Administrator"
    # 'super_admin' or 'monitor' (view only, review of 29 Nov 2026) — the menu hides what a monitor cannot use.
    admin_role: str = "super_admin"

class FormFieldOption(BaseModel):
    label: str
    value: str

class FormField(BaseModel):
    id: str
    label: str
    type: str  # dropdown, text, number, date, radio, textarea
    placeholder: Optional[str] = ""
    required: bool = True
    options: Optional[List[FormFieldOption]] = None

class FormConfigResponse(BaseModel):
    fields: List[FormField]

class TutorialData(BaseModel):
    id: int
    title: str
    description: str
    module_number: str
    duration_minutes: int
    youtube_url: str
    start_seconds: int = 0
    end_seconds: int = 0
    order_index: int

class StageData(BaseModel):
    id: int
    title: str
    description: str
    order_index: int
    tutorials: List[TutorialData]

class TestQuestionData(BaseModel):
    id: int
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_answer: str  # A, B, C, D
    marks: int = 2

class TestData(BaseModel):
    id: int
    title: str
    description: str
    stage_id: int
    duration_minutes: int
    passing_score_pct: int
    max_attempts: int
    status: str = "draft"  # draft, active, ended
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    questions: List[TestQuestionData]

class DashboardStats(BaseModel):
    total_users: int
    total_stages: int
    total_tutorials: int
    total_tests: int
    total_form_fields: int
    active_tests: int
    district_name: str = ""

class ProgramDistrictSchema(BaseModel):
    id: int
    name: str
    slug: str
    is_active: bool
    user_count: int = 0
    # Project level info so pickers (e.g. form-version assignment) can show a
    # state and its districts as a hierarchy rather than a flat list.
    level: str = ProgramDistrict.LEVEL_DISTRICT
    parent_id: Optional[int] = None
    inherits_content: bool = False

class ProgramDistrictCreate(BaseModel):
    name: str

class ProjectCreate(BaseModel):
    """A project is a district (analysis by block) or a state (analysis by
    district, containing child district projects)."""
    name: str
    level: str = ProgramDistrict.LEVEL_DISTRICT
    parent_id: Optional[int] = None          # set to nest a district in a state
    inherits_content: bool = False           # child districts: serve state content
    code: Optional[str] = None               # analytics project code (UJ/JL/ML…)
    state_prefix: Optional[str] = None       # raw-file prefix (MP/MH/ML)
    # Visit protocol (November 2026). Omitted: a new project runs the new
    # protocol (lap_2026_11, 180 days); a district inside a state takes the state's.
    visit_protocol: Optional[str] = None
    pnc_split_days: Optional[int] = Field(default=None, ge=MIN_SPLIT_DAYS, le=MAX_SPLIT_DAYS)

class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    is_active: Optional[bool] = None
    inherits_content: Optional[bool] = None
    code: Optional[str] = None
    state_prefix: Optional[str] = None
    visit_protocol: Optional[str] = None
    pnc_split_days: Optional[int] = Field(default=None, ge=MIN_SPLIT_DAYS, le=MAX_SPLIT_DAYS)


def _check_protocol(value: Optional[str]) -> Optional[str]:
    from app.visit_protocol import PROTOCOLS
    if value is not None and value not in PROTOCOLS:
        raise HTTPException(status_code=400, detail=f"visit_protocol must be one of {', '.join(PROTOCOLS)}")
    return value


def _new_project_visit_settings(parent: Optional[ProgramDistrict], protocol: Optional[str],
                                split: Optional[int]) -> Dict[str, Any]:
    """A new project runs the new protocol unless told otherwise; one inside a
    state starts from the state's settings."""
    from app.visit_protocol import LAP_2026_11, NEW_SPLIT_DAYS
    return {
        "visit_protocol": _check_protocol(protocol) or (parent.visit_protocol if parent else LAP_2026_11),
        "pnc_split_days": split or (parent.pnc_split_days if parent else NEW_SPLIT_DAYS),
    }

class UserDistrictAssign(BaseModel):
    program_district_id: Optional[int] = None


# ──────────────────────────────────────────────
# Helper: slugify
# ──────────────────────────────────────────────
def _slugify(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


# ──────────────────────────────────────────────
# Admin Login
# ──────────────────────────────────────────────
def _guard_admin_lockout(db: Session, principal: str) -> None:
    active = lockout.active_lockout(db, principal)
    if not active:
        return
    seconds = lockout.seconds_remaining(active)
    minutes = max(1, (seconds + 59) // 60)
    plural = "s" if minutes != 1 else ""
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many failed sign-in attempts. Try again in {minutes} minute{plural}.",
        headers={"Retry-After": str(seconds)},
    )


@auth_router.post("/login", response_model=AdminLoginResponse)
@limiter.limit("10/minute")
def admin_login(request: Request, credentials: AdminLoginRequest, db: Session = Depends(get_db)):
    """Authenticate an administrator.

    An administrator token reads every mother and child in the programme, so
    this path carries more than a password check:

      * the account locks out after repeated failures, for a period that
        lengthens with each repeat;
      * a second factor is demanded whenever the account has one enrolled, and
        required outright when MFA_REQUIRED_FOR_ADMINS is on;
      * the token names a revocable session row, so signing out and the
        incident workflow's "end all sessions" both actually work;
      * success and failure are written to the audit trail before the response
        is returned.
    """
    norm_email = credentials.email.strip().lower()
    _guard_admin_lockout(db, norm_email)

    def _fail(reason: str):
        lockout.record_attempt(
            db, principal=norm_email, successful=False, surface="admin",
            reason=reason, request=request,
        )
        audit.record_sync(
            audit.Action.LOGIN_FAILURE,
            db=db,
            resource_type="account",
            resource_id=norm_email,
            outcome="denied",
            is_phi=False,
            record_count=0,
            actor_override={"actor_type": "admin", "actor_label": norm_email},
            detail={"principal": norm_email, "surface": "admin", "reason": reason},
        )
        db.commit()
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin credentials",
        )

    user = db.query(User).filter(func.lower(User.email) == norm_email).first()
    authenticated = False
    admin_name = "Admin"
    user_id = None

    if (
        user
        and user.is_admin
        and user.password_hash
        and match_password(credentials.password, user.password_hash)
    ):
        authenticated = True
        admin_name = user.full_name or "Admin"
        user_id = user.id
    elif (
        _dev_admin_active()
        and norm_email == DEV_ADMIN_EMAIL
        and secrets.compare_digest(credentials.password, settings.DEV_ADMIN_PASSWORD)
    ):
        # Development only. Checked *after* the stored password so a real
        # administrator credential always wins, and never reachable in
        # production — Settings.validate_production refuses to boot with
        # ALLOW_DEV_ADMIN enabled.
        authenticated = True
        admin_name = (user.full_name if user else None) or "EduPoshan Admin (development)"
        user_id = user.id if user else None

    if not authenticated:
        raise _fail("bad_credentials")

    # Second factor. Demanded whenever this administrator has one enrolled:
    # enrolling and then not being challenged would be worse than not enrolling.
    enrolled = mfa.is_enrolled(db, norm_email)
    if enrolled or settings.MFA_REQUIRED_FOR_ADMINS:
        if not enrolled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "This deployment requires a second factor for administrators, and this "
                    "account has not enrolled one. Ask another administrator to enrol you."
                ),
            )
        if not credentials.mfa_code:
            audit.record_sync(
                audit.Action.MFA_CHALLENGE_FAILED,
                db=db,
                resource_type="mfa",
                resource_id=norm_email,
                outcome="denied",
                is_phi=False,
                detail={"principal": norm_email, "stage": "challenge_required"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="mfa_required",
                headers={"X-MFA-Required": "totp"},
            )
        if not mfa.verify(db, norm_email, credentials.mfa_code, commit=False):
            raise _fail("bad_mfa_code")

    lockout.record_attempt(
        db, principal=norm_email, successful=True, surface="admin",
        request=request, commit=False,
    )
    access_token, _session = sessions.issue(
        db,
        principal=user.email if user else DEV_ADMIN_EMAIL,
        is_admin=True,
        user_id=user_id,
        request=request,
        mfa_satisfied=bool(enrolled),
        commit=False,
    )
    audit.record_sync(
        audit.Action.LOGIN_SUCCESS,
        db=db,
        resource_type="account",
        resource_id=norm_email,
        is_phi=False,
        actor_override={"actor_type": "admin", "actor_label": norm_email, "actor_id": user_id},
        detail={
            "principal": norm_email,
            "surface": "admin",
            "mfa": "totp" if enrolled else "none",
            "dev_credential": bool(user is None),
        },
    )
    db.commit()
    return AdminLoginResponse(access_token=access_token, admin_name=admin_name,
                              admin_role=admin_role_of(db, user.email if user else None))


@auth_router.post("/logout")
def admin_logout(request: Request, token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    """End this administrator session on the server, not just in the browser."""
    from app.auth import decode_access_token

    payload = decode_access_token(token) if token else None
    if payload and payload.get("jti"):
        sessions.revoke(db, payload["jti"], reason="logout", by=payload.get("sub"))
        audit.record_sync(
            audit.Action.LOGOUT,
            resource_type="account",
            resource_id=payload.get("sub"),
            is_phi=False,
            actor_override={
                "actor_type": "admin",
                "actor_label": payload.get("sub"),
                "session_jti": payload.get("jti"),
            },
            detail={"principal": payload.get("sub"), "surface": "admin"},
        )
    return {"message": "Signed out."}


# ──────────────────────────────────────────────
# Project CRUD (districts + states)
# ──────────────────────────────────────────────
# A project is the unit that owns content and that learners belong to. States
# contain district projects; each child district is a full project in its own
# right (own phases/tests/form pinning) unless it inherits its state's content.
# The older /districts endpoints below remain for compatibility.

def _user_counts(db: Session) -> Dict[int, int]:
    from sqlalchemy import func as _func
    rows = (
        db.query(User.program_district_id, _func.count(User.id))
        .filter(User.program_district_id.isnot(None))
        .group_by(User.program_district_id)
        .all()
    )
    return {pid: count for pid, count in rows}


@router.get("/projects")
def list_projects(db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """All projects as a tree: state projects carry their child districts,
    standalone districts come through flat. Ordered states-first by name."""
    counts = _user_counts(db)
    all_rows = projects.all_projects(db)
    children_by_parent: Dict[int, List[ProgramDistrict]] = {}
    for row in all_rows:
        if row.parent_id:
            children_by_parent.setdefault(row.parent_id, []).append(row)

    out = []
    for row in all_rows:
        if row.parent_id:
            continue  # emitted inside its parent
        kids = sorted(children_by_parent.get(row.id, []), key=lambda c: (c.name or "").lower())
        child_sum = sum(counts.get(child.id, 0) for child in kids)
        total_user_count = counts.get(row.id, 0) + child_sum if row.is_state else counts.get(row.id, 0)
        data = projects.serialize(
            db, row,
            user_count=total_user_count,
            children=kids,
        )
        for child in data.get("children", []):
            child["user_count"] = counts.get(child["id"], 0)
        out.append(data)
    out.sort(key=lambda p: (p["level"] != ProgramDistrict.LEVEL_STATE, (p["name"] or "").lower()))
    return out


@router.post("/projects")
def create_project(data: ProjectCreate, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Create a state project, a standalone district, or a district inside a state."""
    level = (data.level or ProgramDistrict.LEVEL_DISTRICT).lower()
    if level not in (ProgramDistrict.LEVEL_DISTRICT, ProgramDistrict.LEVEL_STATE):
        raise HTTPException(status_code=400, detail="level must be 'district' or 'state'")

    parent = None
    if data.parent_id:
        parent = db.query(ProgramDistrict).filter(ProgramDistrict.id == data.parent_id).first()
        if not parent:
            raise HTTPException(status_code=404, detail="Parent project not found")
        if not parent.is_state:
            raise HTTPException(status_code=400, detail="Only a state project can contain districts")
        if level != ProgramDistrict.LEVEL_DISTRICT:
            raise HTTPException(status_code=400, detail="A project inside a state must be a district")

    name = (data.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    slug = _slugify(name)
    if db.query(ProgramDistrict).filter(
        (ProgramDistrict.name == name) | (ProgramDistrict.slug == slug)
    ).first():
        raise HTTPException(status_code=400, detail="A project with this name already exists")

    code = (data.code or "").strip().upper() or None
    if code and db.query(ProgramDistrict).filter(ProgramDistrict.code == code).first():
        raise HTTPException(status_code=400, detail=f"Project code '{code}' is already in use")

    project = ProgramDistrict(
        name=name,
        slug=slug,
        is_active=True,
        level=level,
        parent_id=parent.id if parent else None,
        inherits_content=bool(data.inherits_content) if parent else False,
        code=code,
        # A district inside a state inherits the state's file-name prefix.
        state_prefix=((data.state_prefix or "").strip().upper() or
                      (parent.state_prefix if parent else None)),
        **_new_project_visit_settings(parent, data.visit_protocol, data.pnc_split_days),
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    MOCK_FORM_CONFIG[slug] = _default_form_config()
    return projects.serialize(db, project, user_count=0)


@router.put("/projects/{project_id}")
def update_project(project_id: int, data: ProjectUpdate, db: Session = Depends(get_db),
                   admin_email: str = Depends(get_admin_email)):
    project = db.query(ProgramDistrict).filter(ProgramDistrict.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if data.name is not None:
        name = data.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name is required")
        new_slug = _slugify(name)
        clash = db.query(ProgramDistrict).filter(
            ProgramDistrict.id != project.id,
            (ProgramDistrict.name == name) | (ProgramDistrict.slug == new_slug),
        ).first()
        if clash:
            raise HTTPException(status_code=400, detail="A project with this name already exists")
        old_slug = project.slug
        project.name, project.slug = name, new_slug
        if old_slug != new_slug and old_slug in MOCK_FORM_CONFIG:
            MOCK_FORM_CONFIG[new_slug] = MOCK_FORM_CONFIG.pop(old_slug)

    if data.is_active is not None:
        project.is_active = bool(data.is_active)
    if data.inherits_content is not None:
        if data.inherits_content and not project.parent_id:
            raise HTTPException(status_code=400,
                                detail="Only a district inside a state can inherit content")
        project.inherits_content = bool(data.inherits_content)
    if data.code is not None:
        code = data.code.strip().upper() or None
        if code and db.query(ProgramDistrict).filter(
            ProgramDistrict.code == code, ProgramDistrict.id != project.id
        ).first():
            raise HTTPException(status_code=400, detail=f"Project code '{code}' is already in use")
        project.code = code
    if data.state_prefix is not None:
        project.state_prefix = data.state_prefix.strip().upper() or None
    if data.visit_protocol is not None or data.pnc_split_days is not None:
        before = {"protocol": project.visit_protocol, "pnc_split_days": project.pnc_split_days}
        if data.visit_protocol is not None:
            project.visit_protocol = _check_protocol(data.visit_protocol)
        if data.pnc_split_days is not None:
            project.pnc_split_days = data.pnc_split_days
        audit.record_sync(
            audit.Action.ADMIN_CONFIG_CHANGE, db=db, resource_type="project_visit_protocol",
            resource_id=project.slug, is_phi=False,
            detail={"project": project.slug, "before": before, "by": admin_email,
                    "after": {"protocol": project.visit_protocol, "pnc_split_days": project.pnc_split_days}},
        )

    db.commit()
    db.refresh(project)
    counts = _user_counts(db)
    return projects.serialize(db, project, user_count=counts.get(project.id, 0))


class ProjectRegistrationIn(BaseModel):
    open: bool
    state_id: Optional[int] = None
    district_id: Optional[int] = None


@router.put("/projects/{project_id}/registration")
def update_project_registration(project_id: int, data: ProjectRegistrationIn, db: Session = Depends(get_db),
                                admin_email: str = Depends(get_admin_email)):
    """Set where a project's learners register and open or close its
    registration (review of 17 Oct 2026). While any project is open, the
    learner registration form offers only the open projects' places, and
    each project's own link (/join/<slug>) locks the state and district."""
    project = db.query(ProgramDistrict).filter(ProgramDistrict.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    district = db.get(District, data.district_id) if data.district_id else None
    if data.district_id and district is None:
        raise HTTPException(status_code=404, detail="District not found")
    state_id = data.state_id or (district.state_id if district else None)
    if district is not None and state_id != district.state_id:
        raise HTTPException(status_code=400, detail="That district is not in that state")
    if data.open and district is None:
        raise HTTPException(status_code=400,
                            detail="Choose the state and district this project registers in before opening it")
    before = {"open": bool(project.registration_open), "state_id": project.reg_state_id,
              "district_id": project.reg_district_id}
    project.reg_state_id = state_id
    project.reg_district_id = district.id if district else None
    project.registration_open = bool(data.open)
    after = {"open": bool(project.registration_open), "state_id": project.reg_state_id,
             "district_id": project.reg_district_id}
    audit.record_sync(
        audit.Action.ADMIN_CONFIG_CHANGE,
        db=db,
        resource_type="project_registration",
        resource_id=project.slug,
        is_phi=False,
        detail={"project": project.slug, "before": before, "after": after, "by": admin_email},
    )
    db.commit()
    db.refresh(project)
    counts = _user_counts(db)
    return projects.serialize(db, project, user_count=counts.get(project.id, 0))


@router.get("/projects/{project_id}/setup-options")
def project_setup_options(project_id: int, db: Session = Depends(get_db),
                          admin_email: str = Depends(get_admin_email)):
    """Everything the "set up this project" wizard needs in one call: which
    projects can be copied from (and how much content each has), and every form
    with its versions so a version can be pinned per form up front."""
    project = db.query(ProgramDistrict).filter(ProgramDistrict.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    sources = []
    for row in projects.all_projects(db):
        if row.id == project.id:
            continue
        stage_ids = [
            s.id for s in db.query(Stage.id).filter(Stage.program_district_id == row.id).all()
        ]
        if not stage_ids:
            continue
        sources.append({
            "id": row.id,
            "name": row.name,
            "level": row.level or ProgramDistrict.LEVEL_DISTRICT,
            "phase_count": len(stage_ids),
            "tutorial_count": db.query(Tutorial).filter(Tutorial.stage_id.in_(stage_ids)).count(),
            "test_count": db.query(Test).filter(Test.stage_id.in_(stage_ids)).count(),
        })

    ensure_form_definitions(db)
    definitions = {d.form_key: d for d in db.query(FormDefinition).all()}
    assignments = {
        a.form_key: a for a in db.query(FormDistrictAssignment).filter(
            FormDistrictAssignment.program_district_id == project.id
        ).all()
    }
    versions_by_form: Dict[str, List[FormVersion]] = {}
    for version in db.query(FormVersion).order_by(FormVersion.version_number.desc()).all():
        versions_by_form.setdefault(version.form_key, []).append(version)

    forms = []
    for form_key in FORM_SPECS:
        definition = definitions.get(form_key)
        if not definition:
            continue
        assignment = assignments.get(form_key)
        current = None
        if assignment:
            current = next(
                (v.version_number for v in versions_by_form.get(form_key, []) if v.id == assignment.version_id),
                None,
            )
        forms.append({
            "form_key": form_key,
            "title": definition.title,
            "default_version_number": (
                definition.default_version.version_number if definition.default_version else None
            ),
            "current_version_number": current,   # None = follows the default
            "versions": [
                {
                    "version_number": v.version_number,
                    "created_on": v.created_on.isoformat() if v.created_on else None,
                    "description": v.description,
                }
                for v in versions_by_form.get(form_key, [])
            ],
        })

    return {
        "project": projects.serialize(db, project),
        "can_have_districts": project.is_state,
        "sources": sorted(sources, key=lambda s: (s["name"] or "").lower()),
        "forms": forms,
    }


@router.post("/projects/{project_id}/setup")
def setup_project(project_id: int, data: Dict[str, Any], db: Session = Depends(get_db),
                  admin_email: str = Depends(get_admin_email)):
    """One-shot onboarding for a newly created project.

    Payload (every part optional):
      copy_content_from: int    — clone that project's phases/tutorials into this one
      copy_tests:        bool   — also clone its test papers (as drafts, unscheduled)
      form_versions:     {form_key: version_number | null}  — pin each form
      child_districts:   [str]  — district projects to create inside a STATE project
      children_inherit:  bool   — those districts serve this state's content

    Content is only copied into an EMPTY project: re-running the wizard must
    never silently duplicate a syllabus.
    """
    project = db.query(ProgramDistrict).filter(ProgramDistrict.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result: Dict[str, Any] = {"phases_copied": 0, "forms_pinned": 0, "districts_created": []}

    # ── 1. Content ────────────────────────────────────────────────────────────
    source_id = data.get("copy_content_from")
    if source_id:
        source = db.query(ProgramDistrict).filter(ProgramDistrict.id == int(source_id)).first()
        if not source:
            raise HTTPException(status_code=404, detail="Source project not found")
        if source.id == project.id:
            raise HTTPException(status_code=400, detail="A project cannot copy content from itself")
        existing = db.query(Stage).filter(Stage.program_district_id == project.id).count()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"'{project.name}' already has {existing} phase(s). Delete them first, or copy "
                        "individual phases from the Tutorials screen."),
            )
        source_stages = (
            db.query(Stage)
            .filter(Stage.program_district_id == projects.content_project_id(source))
            .order_by(Stage.order_index)
            .all()
        )
        for i, stage in enumerate(source_stages):
            _clone_stage(db, stage, project.id, i, include_tests=bool(data.get("copy_tests")))
        result["phases_copied"] = len(source_stages)

    # ── 2. Form versions ──────────────────────────────────────────────────────
    wanted_versions: Dict[str, Any] = data.get("form_versions") or {}
    if wanted_versions:
        ensure_form_definitions(db)
        existing_assignments = {
            a.form_key: a for a in db.query(FormDistrictAssignment).filter(
                FormDistrictAssignment.program_district_id == project.id
            ).all()
        }
        for form_key, version_number in wanted_versions.items():
            if form_key not in FORM_SPECS:
                raise HTTPException(status_code=400, detail=f"Unknown form '{form_key}'")
            assignment = existing_assignments.get(form_key)
            if version_number is None:
                # "Follow the default" — drop any pin.
                if assignment:
                    db.delete(assignment)
                continue
            version = db.query(FormVersion).filter(
                FormVersion.form_key == form_key,
                FormVersion.version_number == int(version_number),
            ).first()
            if not version:
                raise HTTPException(status_code=404,
                                    detail=f"{form_key} has no version {version_number}")
            if assignment:
                assignment.version_id = version.id
                assignment.assigned_by = admin_email
            else:
                db.add(FormDistrictAssignment(
                    form_key=form_key,
                    program_district_id=project.id,
                    version_id=version.id,
                    assigned_by=admin_email,
                ))
            result["forms_pinned"] += 1

    # ── 3. Child districts (state projects only) ──────────────────────────────
    names = [str(n).strip() for n in (data.get("child_districts") or []) if str(n).strip()]
    if names:
        if not project.is_state:
            raise HTTPException(status_code=400,
                                detail="Only a state project can contain district projects")
        inherit = bool(data.get("children_inherit"))
        for name in names:
            slug = _slugify(name)
            clash = db.query(ProgramDistrict).filter(
                (ProgramDistrict.name == name) | (ProgramDistrict.slug == slug)
            ).first()
            if clash:
                raise HTTPException(status_code=400,
                                    detail=f"A project named '{name}' already exists")
            child = ProgramDistrict(
                name=name,
                slug=slug,
                is_active=True,
                level=ProgramDistrict.LEVEL_DISTRICT,
                parent_id=project.id,
                inherits_content=inherit,
                state_prefix=project.state_prefix,
                **_new_project_visit_settings(project, None, None),
            )
            db.add(child)
            db.flush()
            MOCK_FORM_CONFIG[slug] = _default_form_config()
            result["districts_created"].append({"id": child.id, "name": child.name, "slug": child.slug})

    db.commit()
    return result


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Delete a project. A state with districts must be emptied first — the FK
    cascade would otherwise silently take every child project's content with it."""
    project = db.query(ProgramDistrict).filter(ProgramDistrict.id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    kids = projects.child_districts(db, project)
    if kids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(f"This state still contains {len(kids)} district project(s). "
                    "Delete or move them first."),
        )
    db.query(User).filter(User.program_district_id == project.id).update(
        {User.program_district_id: None})
    db.delete(project)
    db.commit()
    return {"message": "Project deleted"}


@router.get("/districts", response_model=List[ProgramDistrictSchema])
def list_districts(db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Every project (states and districts alike), flat, with user counts.

    Kept flat for callers that assign things per project — notably form-version
    pinning, where a state and each of its districts are independent targets.
    """
    districts = db.query(ProgramDistrict).order_by(ProgramDistrict.id).all()
    counts = _user_counts(db)
    return [
        ProgramDistrictSchema(
            id=d.id, name=d.name, slug=d.slug, is_active=d.is_active,
            user_count=counts.get(d.id, 0),
            level=d.level or ProgramDistrict.LEVEL_DISTRICT,
            parent_id=d.parent_id,
            inherits_content=bool(d.inherits_content),
        )
        for d in districts
    ]


@router.post("/districts", response_model=ProgramDistrictSchema)
def create_district(data: ProgramDistrictCreate, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Create a new program district."""
    slug = _slugify(data.name)
    existing = db.query(ProgramDistrict).filter(
        (ProgramDistrict.name == data.name) | (ProgramDistrict.slug == slug)
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="A district with this name already exists")

    district = ProgramDistrict(name=data.name, slug=slug, is_active=True,
                               **_new_project_visit_settings(None, None, None))
    db.add(district)
    db.commit()
    db.refresh(district)

    # Initialize a default registration form config for this district
    MOCK_FORM_CONFIG[slug] = _default_form_config()

    return ProgramDistrictSchema(id=district.id, name=district.name, slug=district.slug, is_active=district.is_active, user_count=0)


@router.put("/districts/{district_id}")
def update_district(district_id: int, data: ProgramDistrictCreate, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Update a program district."""
    district = db.query(ProgramDistrict).filter(ProgramDistrict.id == district_id).first()
    if not district:
        raise HTTPException(status_code=404, detail="District not found")

    old_slug = district.slug
    new_slug = _slugify(data.name)
    district.name = data.name
    district.slug = new_slug
    db.commit()

    # Migrate form-config key
    if old_slug != new_slug and old_slug in MOCK_FORM_CONFIG:
        MOCK_FORM_CONFIG[new_slug] = MOCK_FORM_CONFIG.pop(old_slug)

    return {"id": district.id, "name": district.name, "slug": district.slug, "is_active": district.is_active}


@router.delete("/districts/{district_id}")
def delete_district(district_id: int, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Delete a program district."""
    district = db.query(ProgramDistrict).filter(ProgramDistrict.id == district_id).first()
    if not district:
        raise HTTPException(status_code=404, detail="District not found")

    slug = district.slug
    # Unassign users
    db.query(User).filter(User.program_district_id == district_id).update({User.program_district_id: None})
    db.delete(district)
    db.commit()

    MOCK_FORM_CONFIG.pop(slug, None)

    return {"message": "District deleted"}


# ──────────────────────────────────────────────
# User-District Assignment
# ──────────────────────────────────────────────
def _serialize_learner(db: Session, u: User) -> Dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "phone": u.phone,
        "role": u.role,
        "learner_category": u.learner_category,
        "work_center_name": u.work_center_name,
        "is_verified": bool(u.is_verified),
        "is_admin": bool(u.is_admin),
        "created_at": iso_utc(u.created_at),
        "program_district_id": u.program_district_id,
        "program_district_name": u.program_district.name if u.program_district else None,
        # Where they work and what they are (review of 19 Oct 2026: "district,
        # block, cadre, department, mobile ... learner category MT/FL").
        "district_name": u.district_rel.name if u.district_rel else None,
        "block_name": u.block.name if u.block else None,
        "cadre": (u.designation_rel.name if u.designation_rel else None) or u.role,
        "department_name": (u.department_other or u.department_ref.name) if (
            u.department_ref and u.department_ref.code == "OTHER") else (
            u.department_ref.code if u.department_ref else (u.department_other or u.department)),
    }


@router.get("/learners/{user_id}/contact")
def learner_contact(user_id: int, db: Session = Depends(get_db), admin: dict = Depends(get_current_admin)):
    """One learner's name and mobile, for the WhatsApp and Call buttons on the
    Follow-up flags and Data errors pages (review of 29 Nov 2026: "if they're
    opening in the phone they can quickly press on a button and it directly
    takes to the WhatsApp conversation … or a call button").

    Fetched on the tap rather than carried in the MASD report, so phone
    numbers stay out of the report, its cache and its downloads. `sender` is
    the signed-in administrator's own name, for the message's "I am …".
    """
    learner = db.query(User).filter(User.id == user_id, User.is_admin == False).first()  # noqa: E712
    if learner is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    me = db.query(User).filter(func.lower(User.email) == (admin.get("email") or "").lower()).first()
    return {"id": learner.id, "name": learner.full_name, "phone": learner.phone,
            "sender": (me.full_name if me else None) or None}


def _learner_activity(db: Session, user_ids: List[int]) -> Dict[int, Dict[str, int]]:
    """Per-learner counts used by the delete confirmation, in two grouped queries."""
    if not user_ids:
        return {}
    activity: Dict[int, Dict[str, int]] = {uid: {"attempts": 0, "mothers": 0} for uid in user_ids}
    for uid, count in (
        db.query(TestAttempt.user_id, func.count(TestAttempt.id))
        .filter(TestAttempt.user_id.in_(user_ids), TestAttempt.submitted_at.isnot(None))
        .group_by(TestAttempt.user_id).all()
    ):
        activity[uid]["attempts"] = count
    for uid, count in (
        db.query(Mother.registered_by_user_id, func.count(Mother.id))
        .filter(Mother.registered_by_user_id.in_(user_ids))
        .group_by(Mother.registered_by_user_id).all()
    ):
        if uid in activity:
            activity[uid]["mothers"] = count
    return activity


@router.get("/users")
def list_users_for_admin(
    q: str = Query("", description="Search by user ID, mobile (8+ digits), name or email"),
    project_id: Optional[int] = Query(None, description="Filter by project id; -1 = unassigned"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """List learners with their project assignment, searchable and filterable.

    Returns `total` alongside the page so the UI can say "showing 200 of 4,318"
    rather than silently truncating.
    """
    query = db.query(User)
    term = (q or "").strip()
    # "#123" / "id 123" / a bare number: the user ID first (the one thing unique
    # in a project — review of 5 Oct 2026); 8+ digits also match a mobile.
    id_term = re.sub(r"^(#|user\s*id\s*:?\s*|id\s*:?\s*)", "", term, flags=re.I).strip()
    if id_term.isdigit():
        matches = User.id == int(id_term)
        if len(id_term) >= 8:
            # Phones are encrypted (no SQL predicate possible) and users carry no
            # blind index yet, so match them in Python — a few thousand rows.
            digits = id_term
            by_phone = [uid for uid, phone in db.query(User.id, User.phone).all()
                        if phone and digits in re.sub(r"\D", "", phone)]
            if by_phone:
                matches = matches | User.id.in_(by_phone)
        query = query.filter(matches)
    elif term:
        like = f"%{term.lower()}%"
        query = query.filter(
            func.lower(User.email).like(like) | func.lower(func.coalesce(User.full_name, "")).like(like)
        )
    if project_id is not None:
        if project_id < 0:
            query = query.filter(User.program_district_id.is_(None))
        else:
            query = query.filter(User.program_district_id == project_id)

    total = query.count()
    users = (query.options(selectinload(User.program_district), selectinload(User.district_rel),
                           selectinload(User.block), selectinload(User.designation_rel),
                           selectinload(User.department_ref))
             .order_by(User.id).offset(offset).limit(limit).all())
    activity = _learner_activity(db, [u.id for u in users])
    # MT / FL — the role given at the face-to-face selection (master trainer
    # or facilitator), the "learner category" of the 19 Oct 2026 review.
    roles = dict(db.query(FaceToFaceSelection.user_id, FaceToFaceSelection.trainer_role)
                 .filter(FaceToFaceSelection.user_id.in_([u.id for u in users]))) if users else {}
    short = {"master_trainer": "MT", "facilitator": "FL"}
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "users": [{**_serialize_learner(db, u), **activity.get(u.id, {}),
                   "trainer_role": short.get(roles.get(u.id) or "", None)} for u in users],
    }


LEARNER_EDITABLE_FIELDS = ["full_name", "phone", "role", "learner_category", "work_center_name"]

# Default designation for an admin-created account, so the profile reads as
# complete and the learner lands on the dashboard rather than the profile
# wizard (see the note about `role` in CLAUDE.md).
DEFAULT_LEARNER_ROLE = "Anganwadi Worker (AWW)"


class _EmailOnly(BaseModel):
    """Borrows EmailStr so admin-created addresses clear the same bar as login."""
    email: EmailStr


@router.post("/users")
def create_learner(
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Create a learner account from the admin panel.

    The team kept running out of addresses to test with — real sign-ups burn a
    mailbox each, and once an address is registered it cannot be reused. This
    mints ready-to-use accounts (already verified, no email round-trip) so a
    trial run does not cost a personal inbox.

    The password is returned ONCE, in this response, because it is stored only
    as a hash. Callers show it to the admin and forget it.
    """
    # Validate with the SAME rule the login endpoint uses (schemas.UserLogin is
    # an EmailStr). Anything looser lets an admin mint an account that cannot
    # sign in — reserved TLDs like `.test` and `.invalid` are rejected there,
    # so an address that only passes an "@ is present" check is a trap.
    try:
        email = _EmailOnly(email=(payload.get("email") or "").strip()).email.lower()
    except ValidationError:
        raise HTTPException(status_code=400, detail="Enter a valid email address")

    # The same policy the sign-up form enforces. An admin-minted account reads
    # real mothers' and children's records once it is used, so "it's only a test
    # account" is not a reason to hold it to a weaker rule — test accounts are
    # exactly the ones that get a memorable password and are never cleaned up.
    password = (payload.get("password") or "").strip()
    try:
        passwords.validate(password, email=email, full_name=payload.get("full_name"))
    except passwords.PasswordPolicyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    clash = db.query(User.id).filter(func.lower(User.email) == email).first()
    if clash:
        raise HTTPException(status_code=400, detail="An account already uses that email")

    project_id = payload.get("program_district_id")
    if project_id is not None:
        project_id = int(project_id)
        if not db.query(ProgramDistrict.id).filter(ProgramDistrict.id == project_id).first():
            raise HTTPException(status_code=404, detail="Project not found")

    full_name = (payload.get("full_name") or "").strip() or email.split("@")[0]
    initials = "".join(part[0] for part in full_name.split()[:2]).upper() or full_name[:2].upper()

    user = User(
        email=email,
        full_name=full_name,
        password_hash=get_password_hash(password),
        is_verified=True,
        avatar_initials=initials,
        role=(payload.get("role") or "").strip() or DEFAULT_LEARNER_ROLE,
        learner_category=(payload.get("learner_category") or "").strip() or None,
        program_district_id=project_id,
    )
    db.add(user)
    db.flush()
    passwords.record_history(db, email, user.password_hash)
    audit.record_sync(
        audit.Action.ADMIN_USER_CHANGE,
        db=db,
        resource_type="user",
        resource_id=user.id,
        is_phi=False,
        detail={"action": "created", "principal": email, "by": admin_email,
                "project_id": project_id, "role": user.role},
    )
    db.commit()
    db.refresh(user)
    return {**_serialize_learner(db, user), "password": password}


@router.put("/users/{user_id}")
def update_learner(
    user_id: int,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Edit a learner's profile fields, verification flag and project."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    for key in LEARNER_EDITABLE_FIELDS:
        if key in payload:
            value = payload[key]
            setattr(user, key, (value or None) if isinstance(value, str) else value)
    if "phone" in payload:
        user.sync_lookups()   # sign-in by mobile number finds the account by it

    if "email" in payload:
        # Emails are the login identity and are stored lowercase everywhere.
        email = (payload.get("email") or "").strip().lower()
        if not email:
            raise HTTPException(status_code=400, detail="Email is required")
        clash = db.query(User.id).filter(func.lower(User.email) == email, User.id != user.id).first()
        if clash:
            raise HTTPException(status_code=400, detail="Another account already uses that email")
        old_email = user.email
        user.email = email
        invalidate_user_cache(old_email)

    if "is_verified" in payload:
        user.is_verified = bool(payload["is_verified"])
    if "program_district_id" in payload:
        project_id = payload["program_district_id"]
        if project_id is not None:
            exists = db.query(ProgramDistrict.id).filter(ProgramDistrict.id == project_id).first()
            if not exists:
                raise HTTPException(status_code=404, detail="Project not found")
        user.program_district_id = project_id

    db.commit()
    db.refresh(user)
    # The cached snapshot gates content and verification — drop it so the edit
    # takes effect on the learner's next request, not after the cache TTL.
    invalidate_user_cache(user.email)
    return _serialize_learner(db, user)


@router.delete("/users/{user_id}")
def delete_learner(
    user_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Permanently delete a learner account.

    Everything owned by the account goes with it (progress, attempts, answers,
    notifications, achievements, push subscriptions) via ON DELETE CASCADE.
    Mothers and children they registered are field data belonging to the
    programme, not to the account — those rows survive with a null registrar
    (Mother.registered_by_user_id is ON DELETE SET NULL).
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if (user.email or "").lower() == (admin_email or "").lower():
        raise HTTPException(status_code=400, detail="You cannot delete the account you are signed in as")

    email = user.email
    db.delete(user)
    db.commit()
    invalidate_user_cache(email)
    return {"message": "Account deleted", "email": email}


@router.post("/users/bulk-assign")
def bulk_assign_users(
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Move several learners to one project at once ({"user_ids": [...],
    "program_district_id": n | null})."""
    user_ids = [int(uid) for uid in (payload.get("user_ids") or [])]
    if not user_ids:
        raise HTTPException(status_code=400, detail="Select at least one learner")
    project_id = payload.get("program_district_id")
    if project_id is not None:
        exists = db.query(ProgramDistrict.id).filter(ProgramDistrict.id == project_id).first()
        if not exists:
            raise HTTPException(status_code=404, detail="Project not found")

    users = db.query(User).filter(User.id.in_(user_ids)).all()
    for user in users:
        user.program_district_id = project_id
    db.commit()
    for user in users:
        invalidate_user_cache(user.email)
    return {"moved": len(users), "program_district_id": project_id}


@router.put("/users/{user_id}/district")
def assign_user_district(user_id: int, data: UserDistrictAssign, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Assign a user to a program district."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if data.program_district_id is not None:
        district = db.query(ProgramDistrict).filter(ProgramDistrict.id == data.program_district_id).first()
        if not district:
            raise HTTPException(status_code=404, detail="District not found")

    user.program_district_id = data.program_district_id
    db.commit()
    # District gates which content the learner sees; drop any cached snapshot so
    # the reassignment takes effect immediately, not after the cache TTL.
    invalidate_user_cache(user.email)
    return {"message": "User district updated", "user_id": user.id, "program_district_id": data.program_district_id}


# ──────────────────────────────────────────────
# Dashboard Stats (district-scoped)
# ──────────────────────────────────────────────
@router.get("/dashboard-stats", response_model=DashboardStats)
def get_dashboard_stats(district: str = Query("", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Return admin dashboard statistics scoped to a district."""
    district_name = ""
    total_users = 0

    if district:
        pd = db.query(ProgramDistrict).filter(ProgramDistrict.slug == district).first()
        if pd:
            district_name = pd.name
            total_users = db.query(User).filter(User.program_district_id == pd.id).count()

    stages = _district_stages(db, district) if district else []
    stage_ids = [s.id for s in stages]
    form_fields = MOCK_FORM_CONFIG.get(district, [])
    total_tutorials = db.query(Tutorial).filter(Tutorial.stage_id.in_(stage_ids)).count() if stage_ids else 0

    district_tests = db.query(Test).filter(Test.stage_id.in_(stage_ids)).all() if stage_ids else []

    return DashboardStats(
        total_users=total_users,
        total_stages=len(stages),
        total_tutorials=total_tutorials,
        total_tests=len(district_tests),
        total_form_fields=len(form_fields),
        active_tests=sum(1 for t in district_tests if t.status == "active"),
        district_name=district_name,
    )


# ──────────────────────────────────────────────
# Form Builder Config (per-district)
# ──────────────────────────────────────────────

def _default_form_config() -> List[Dict[str, Any]]:
    """Return a default registration form config for a new district."""
    return [
        {"id": "dob", "label": "Date of Birth", "type": "date", "placeholder": "", "required": True, "options": None},
        {"id": "age", "label": "Age (Years)", "type": "number", "placeholder": "e.g. 28", "required": False, "options": None},
        {"id": "gender", "label": "Gender", "type": "radio", "placeholder": "", "required": True,
         "options": [{"label": "Female", "value": "Female"}, {"label": "Male", "value": "Male"}, {"label": "Other", "value": "Other"}]},
        {"id": "phone", "label": "Contact Number", "type": "text", "placeholder": "+91 98765 43210", "required": True, "options": None},
        {"id": "alternate_phone", "label": "Alternate Contact (Optional)", "type": "text", "placeholder": "+91 98765 43210", "required": False, "options": None},
        {"id": "state", "label": "State", "type": "dropdown", "placeholder": "Select State", "required": True,
         "options": [{"label": "Uttar Pradesh", "value": "up"}, {"label": "Bihar", "value": "bihar"}, {"label": "Madhya Pradesh", "value": "mp"}]},
        {"id": "district", "label": "District", "type": "dropdown", "placeholder": "Select District", "required": True,
         "options": [{"label": "Gorakhpur", "value": "gkp"}, {"label": "Lucknow", "value": "lko"}, {"label": "Patna", "value": "pat"}]},
        {"id": "department", "label": "Department", "type": "dropdown", "placeholder": "", "required": True,
         "options": [
             {"label": "Women & Child Development (WCD)", "value": "wcd"},
             {"label": "Department of Health and Family Welfare", "value": "health"},
             {"label": "National Health Mission (NHM)", "value": "nhm"}
         ]},
        {"id": "block", "label": "Administrative Block", "type": "dropdown", "placeholder": "Select Block", "required": True,
         "options": [{"label": "Bhathat", "value": "bhathat"}, {"label": "Pipraich", "value": "pipraich"}, {"label": "Malihabad", "value": "malihabad"}]},
        {"id": "workplace_type", "label": "Type of Workplace", "type": "dropdown", "placeholder": "", "required": True,
         "options": [
             {"label": "Anganwadi Center (AWC)", "value": "awc"},
             {"label": "Mini Anganwadi Center", "value": "mini_awc"},
             {"label": "Primary Health Center (PHC)", "value": "phc"}
         ]},
        {"id": "facility", "label": "Facility Name", "type": "dropdown", "placeholder": "Select Facility", "required": True,
         "options": [{"label": "Kalyanpur AWC", "value": "k_awc"}, {"label": "Bhathat PHC", "value": "b_phc"}]},
        {"id": "village", "label": "Workplace Village / City", "type": "dropdown", "placeholder": "Select Village / City", "required": True,
         "options": [{"label": "Kalyanpur", "value": "kalyanpur"}, {"label": "Bhathat Khas", "value": "bhathat_khas"}]},
        {"id": "role", "label": "Designation / Role", "type": "dropdown", "placeholder": "", "required": True,
         "options": [
             {"label": "Anganwadi Worker (AWW)", "value": "aww"},
             {"label": "Anganwadi Helper (AWH)", "value": "awh"},
             {"label": "Anganwadi Supervisor", "value": "supervisor"},
             {"label": "CDPO", "value": "cdpo"},
             {"label": "ANM / Health Worker", "value": "anm"}
         ]},
        {"id": "qualification", "label": "Highest Educational Qualification", "type": "dropdown", "placeholder": "Select Qualification", "required": True,
         "options": [
             {"label": "High School (10th)", "value": "hs"},
             {"label": "Higher Secondary (12th)", "value": "hsc"},
             {"label": "Graduate", "value": "grad"},
             {"label": "Post Graduate", "value": "pg"},
             {"label": "Other (Please specify)", "value": "other"}
         ]},
        {"id": "experience", "label": "Experience in Current Designation", "type": "dropdown", "placeholder": "Select Experience Range", "required": True,
         "options": [
             {"label": "Under 1 year", "value": "lt1"},
             {"label": "1 - 3 years", "value": "1_3"},
             {"label": "3 - 5 years", "value": "3_5"},
             {"label": "5 - 10 years", "value": "5_10"},
             {"label": "10+ years", "value": "10plus"}
         ]}
    ]


# District-keyed mock data stores
MOCK_FORM_CONFIG: Dict[str, List[Dict[str, Any]]] = {
    "jalna": _default_form_config(),
    "ujjain": _default_form_config(),
    "meghalaya": _default_form_config(),
}

# Mock users for result generation
MOCK_USERS = [
    "Sunita Devi", "Rekha Sharma", "Priya Singh", "Meena Kumari",
    "Kavita Yadav", "Anita Gupta", "Suman Tiwari", "Pooja Verma"
]


@router.get("/form-config")
def get_form_config(district: str = Query("jalna", description="District slug"), admin_email: str = Depends(get_admin_email)):
    """Return the current registration form configuration for a district."""
    fields = MOCK_FORM_CONFIG.get(district, _default_form_config())
    return {"fields": fields}


@router.put("/form-config")
def update_form_config(config: Dict[str, Any], district: str = Query("jalna", description="District slug"), admin_email: str = Depends(get_admin_email)):
    """Update the registration form configuration for a district."""
    if "fields" in config:
        MOCK_FORM_CONFIG[district] = config["fields"]
    return {"message": "Form configuration updated", "fields": MOCK_FORM_CONFIG.get(district, [])}


# ──────────────────────────────────────────────
# Tutorial & Stage Manager (per-district, DB-backed)
# ──────────────────────────────────────────────
# These operate on the SAME `stages`/`tutorials` tables students read, so admin
# edits are live for candidates (previously this was an in-memory mock store).

def _serialize_admin_tutorial(db: Session, t: Tutorial) -> Dict[str, Any]:
    question_count = db.query(TutorialQuestion).filter(
        TutorialQuestion.tutorial_id == t.id
    ).count()
    return {
        "id": t.id,
        "title": t.title,
        "description": t.description or "",
        "module_number": t.module_number or "",
        "duration_minutes": t.duration_minutes or 0,
        "video_url": t.video_url or "",
        "youtube_url": t.youtube_url or "",
        "start_seconds": t.start_seconds or 0,
        "end_seconds": t.end_seconds or 0,
        "order_index": t.order_index or 0,
        "quiz_enabled": bool(t.quiz_enabled),
        "quiz_question_count": question_count,
    }


def _serialize_admin_stage(db: Session, stage: Stage) -> Dict[str, Any]:
    tutorials = db.query(Tutorial).filter(
        Tutorial.stage_id == stage.id
    ).order_by(Tutorial.order_index).all()
    return {
        "id": stage.id,
        "title": stage.title,
        "description": stage.description or "",
        "order_index": stage.order_index,
        "stage_type": stage.stage_type or "tutorials",
        "quiz_enabled": bool(stage.quiz_enabled),
        "starts_on": stage.starts_on.isoformat() if stage.starts_on else None,
        "finish_by": stage.finish_by.isoformat() if stage.finish_by else None,
        "test_count": db.query(Test).filter(Test.stage_id == stage.id).count(),
        "tutorials": [_serialize_admin_tutorial(db, t) for t in tutorials],
    }


def _get_district_or_404(db: Session, slug: str) -> ProgramDistrict:
    district = projects.by_slug(db, slug)
    if not district:
        raise HTTPException(status_code=404, detail="Project not found")
    return district


def _content_project_or_404(db: Session, slug: str) -> ProgramDistrict:
    """The project new content must be written to: an inheriting child district
    shows its state's content, so authoring there edits the STATE."""
    project = _get_district_or_404(db, slug)
    if project.parent_id and project.inherits_content and project.parent:
        return project.parent
    return project


TUTORIAL_EDITABLE_FIELDS = [
    "title", "description", "module_number", "duration_minutes",
    "video_url", "youtube_url", "start_seconds", "end_seconds", "order_index",
]


@router.get("/stages")
def get_admin_stages(district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """
    Return every phase of the project in running order — video phases with their
    tutorials, and test phases so the sequence the learner walks through is
    legible (and reorderable) in one place.

    Test phases stay read-only here: their tests, schedules and results are
    managed in Test Management, and delete_stage refuses them.
    """
    return [_serialize_admin_stage(db, s) for s in _district_stages(db, district)]


@router.post("/stages")
def create_stage(stage: Dict[str, Any], district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Create a new stage/phase in a project."""
    pd = _content_project_or_404(db, district)
    count = db.query(Stage).filter(Stage.program_district_id == pd.id).count()
    new_stage = Stage(
        program_district_id=pd.id,
        title=stage.get("title", "New Phase"),
        description=stage.get("description", ""),
        order_index=count,
        stage_type=stage.get("stage_type", "tutorials"),
        quiz_enabled=bool(stage.get("quiz_enabled", True)),
    )
    db.add(new_stage)
    db.commit()
    db.refresh(new_stage)
    return _serialize_admin_stage(db, new_stage)


@router.put("/stages/{stage_id}")
def update_stage(stage_id: int, stage: Dict[str, Any], district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Update an existing stage/phase."""
    db_stage = db.query(Stage).filter(Stage.id == stage_id).first()
    if not db_stage:
        raise HTTPException(status_code=404, detail="Stage not found")
    for key in ["title", "description", "stage_type", "order_index"]:
        if key in stage:
            setattr(db_stage, key, stage[key])
    if "quiz_enabled" in stage:
        db_stage.quiz_enabled = bool(stage["quiz_enabled"])
    # The phase's window on the learner's timeline (review of 19 Oct 2026).
    for key in ("starts_on", "finish_by"):
        if key in stage:
            setattr(db_stage, key, _parse_client_date(stage[key], key))
    if db_stage.starts_on and db_stage.finish_by and db_stage.finish_by < db_stage.starts_on:
        raise HTTPException(status_code=400, detail="The finish-by date is before the start date.")
    db.commit()
    db.refresh(db_stage)
    return _serialize_admin_stage(db, db_stage)


def _parse_client_date(value: Any, field: str) -> Optional[date]:
    """A YYYY-MM-DD date from the admin UI ('' or null -> None)."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid date for {field}: {value!r}")


@router.delete("/stages/{stage_id}")
def delete_stage(stage_id: int, district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Delete a video phase (its tutorials cascade). Test phases are protected."""
    db_stage = db.query(Stage).filter(Stage.id == stage_id).first()
    if not db_stage:
        raise HTTPException(status_code=404, detail="Stage not found")
    # A test phase anchors a Test (with schedule/attempts/questions). Deleting it here
    # would cascade-delete that test — manage test phases in Test Management instead.
    if (db_stage.stage_type or "tutorials") == "test":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is a test phase. Manage or remove its test from Test Management, not here.",
        )
    district_id = db_stage.program_district_id
    db.delete(db_stage)
    db.flush()
    # Reindex remaining stages so order stays contiguous
    remaining = db.query(Stage).filter(
        Stage.program_district_id == district_id
    ).order_by(Stage.order_index).all()
    for i, s in enumerate(remaining):
        s.order_index = i
    db.commit()
    return {"message": "Stage deleted"}


def _clone_stage(
    db: Session,
    source: Stage,
    target_project_id: int,
    order_index: int,
    include_tests: bool,
) -> Stage:
    """Deep-copy one phase into another project.

    Copies the phase, its tutorials and each tutorial's post-video quiz. Test
    papers are copied only when `include_tests` — and always as fresh DRAFTS
    with no schedule, so a copy can never go live behind the admin's back. No
    learner data (progress, attempts, answers) is ever copied.
    """
    new_stage = Stage(
        program_district_id=target_project_id,
        title=source.title,
        description=source.description,
        order_index=order_index,
        stage_type=source.stage_type or "tutorials",
        quiz_enabled=bool(source.quiz_enabled),
    )
    db.add(new_stage)
    db.flush()

    tutorials = (
        db.query(Tutorial).filter(Tutorial.stage_id == source.id).order_by(Tutorial.order_index).all()
    )
    for tut in tutorials:
        new_tut = Tutorial(
            stage_id=new_stage.id,
            title=tut.title,
            description=tut.description,
            module_number=tut.module_number,
            duration_minutes=tut.duration_minutes,
            video_url=tut.video_url,
            youtube_url=tut.youtube_url,
            start_seconds=tut.start_seconds,
            end_seconds=tut.end_seconds,
            gradient_colors=tut.gradient_colors,
            order_index=tut.order_index,
            quiz_enabled=bool(tut.quiz_enabled),
        )
        db.add(new_tut)
        db.flush()
        for question in tut.quiz_questions:
            new_q = TutorialQuestion(
                tutorial_id=new_tut.id,
                text=question.text,
                order_index=question.order_index,
            )
            db.add(new_q)
            db.flush()
            for option in question.options:
                db.add(TutorialQuestionOption(
                    question_id=new_q.id,
                    label=option.label,
                    text=option.text,
                    is_correct=option.is_correct,
                ))

    if include_tests:
        for test in db.query(Test).filter(Test.stage_id == source.id).order_by(Test.id).all():
            new_test = Test(
                stage_id=new_stage.id,
                title=test.title,
                description=test.description,
                total_questions=test.total_questions,
                duration_minutes=test.duration_minutes,
                passing_score_pct=test.passing_score_pct,
                max_attempts=test.max_attempts,
                default_marks=test.default_marks or 1,
                test_type=test.test_type,
                status="draft",
                scheduled_at=None,
            )
            db.add(new_test)
            db.flush()
            for question in sorted(test.questions, key=lambda q: (q.order_index or 0, q.id)):
                new_q = Question(
                    test_id=new_test.id,
                    text=question.text,
                    marks=question.marks,
                    order_index=question.order_index,
                    image_url=question.image_url,
                )
                db.add(new_q)
                db.flush()
                for option in question.options:
                    db.add(QuestionOption(
                        question_id=new_q.id,
                        label=option.label,
                        text=option.text,
                        image_url=option.image_url,
                        is_correct=option.is_correct,
                    ))

    return new_stage


@router.post("/stages/reorder")
def reorder_stages(
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Set the running order of a project's phases from {"stage_ids": [...]}.

    Order matters beyond presentation: a test is gated on every tutorial in its
    own phase and all EARLIER ones (see app/flow.py), so moving a video phase
    above or below a test phase changes what learners must finish first.
    """
    pd = _content_project_or_404(db, district)
    wanted = [int(sid) for sid in (payload.get("stage_ids") or [])]
    stages = db.query(Stage).filter(Stage.program_district_id == pd.id).all()
    by_id = {s.id: s for s in stages}
    unknown = [sid for sid in wanted if sid not in by_id]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown phase id(s) for this project: {unknown}")

    # Listed phases take the given order; anything omitted keeps its relative
    # position at the end, so a stale client list can never drop a phase.
    ordered = [by_id[sid] for sid in wanted]
    ordered += [s for s in sorted(stages, key=lambda s: s.order_index or 0) if s.id not in set(wanted)]
    for i, stage in enumerate(ordered):
        stage.order_index = i
    db.commit()
    return [_serialize_admin_stage(db, s) for s in ordered]


@router.post("/stages/{stage_id}/copy")
def copy_stage_to_projects(
    stage_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Copy a phase — its tutorials and their post-video quiz questions — into
    other projects ({"project_ids": [...]}).

    This is a COPY, not a live link: each target project gets its own phase it
    can then edit independently. (For a permanently shared syllabus, make the
    district inherit its state's content on the Projects screen instead.)
    Tests are not copied — they carry schedules, attempts and results.
    """
    source = db.query(Stage).filter(Stage.id == stage_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Phase not found")

    target_ids = {int(pid) for pid in (payload.get("project_ids") or [])}
    target_ids.discard(source.program_district_id)
    if not target_ids:
        raise HTTPException(status_code=400, detail="Pick at least one other project to copy into")

    targets = db.query(ProgramDistrict).filter(ProgramDistrict.id.in_(target_ids)).all()
    missing = target_ids - {p.id for p in targets}
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown project id(s): {sorted(missing)}")

    source_tutorials = (
        db.query(Tutorial).filter(Tutorial.stage_id == source.id).order_by(Tutorial.order_index).all()
    )
    copied = []
    for target in targets:
        count = db.query(Stage).filter(Stage.program_district_id == target.id).count()
        new_stage = _clone_stage(db, source, target.id, count, include_tests=False)
        copied.append({"project_id": target.id, "project_name": target.name, "stage_id": new_stage.id})

    db.commit()
    return {"copied": copied, "tutorials_per_copy": len(source_tutorials)}


@router.post("/stages/{stage_id}/tutorials")
def add_tutorial(stage_id: int, tutorial: Dict[str, Any], district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Add a tutorial to a stage."""
    db_stage = db.query(Stage).filter(Stage.id == stage_id).first()
    if not db_stage:
        raise HTTPException(status_code=404, detail="Stage not found")
    count = db.query(Tutorial).filter(Tutorial.stage_id == stage_id).count()
    new_tut = Tutorial(
        stage_id=stage_id,
        title=tutorial.get("title", "New Tutorial"),
        description=tutorial.get("description", ""),
        module_number=tutorial.get("module_number", f"Module {db_stage.order_index + 1}.{count + 1}"),
        duration_minutes=tutorial.get("duration_minutes", 5),
        video_url=tutorial.get("video_url") or None,
        youtube_url=tutorial.get("youtube_url") or None,
        start_seconds=tutorial.get("start_seconds", 0),
        end_seconds=tutorial.get("end_seconds", 0),
        order_index=count,
        quiz_enabled=bool(tutorial.get("quiz_enabled", True)),
    )
    db.add(new_tut)
    db.commit()
    db.refresh(new_tut)
    return _serialize_admin_tutorial(db, new_tut)


@router.put("/tutorials/{tutorial_id}")
def update_tutorial(tutorial_id: int, tutorial: Dict[str, Any], district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Update a tutorial."""
    db_tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
    if not db_tut:
        raise HTTPException(status_code=404, detail="Tutorial not found")
    for key in TUTORIAL_EDITABLE_FIELDS:
        if key in tutorial:
            setattr(db_tut, key, tutorial[key])
    if "quiz_enabled" in tutorial:
        db_tut.quiz_enabled = bool(tutorial["quiz_enabled"])
    db.commit()
    db.refresh(db_tut)
    return _serialize_admin_tutorial(db, db_tut)


@router.delete("/tutorials/{tutorial_id}")
def delete_tutorial(tutorial_id: int, district: str = Query("jalna", description="District slug"), db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Delete a tutorial (progress, quiz questions and responses cascade)."""
    db_tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
    if not db_tut:
        raise HTTPException(status_code=404, detail="Tutorial not found")
    db.delete(db_tut)
    db.commit()
    return {"message": "Tutorial deleted"}


# ──────────────────────────────────────────────
# Bulk tutorial upload (Excel sheet, parsed client-side like test questions)
# ──────────────────────────────────────────────
# Fixed sheet columns (header row 1): Phase | Title | Description | Module |
# Video Link | Start Time | End Time | Duration (min) | Quiz
# The frontend parses the sheet with SheetJS and POSTs normalized rows here.

_YOUTUBE_LINK_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([a-zA-Z0-9_-]{11})"
)


def _parse_sheet_time(raw: str) -> int:
    """'90' -> 90, '1:30' -> 90, '0:01:30' / '1:01:05' -> seconds. '' -> 0."""
    text = (raw or "").strip()
    if not text:
        return 0
    if re.fullmatch(r"\d+", text):
        return int(text)
    parts = text.split(":")
    if not (2 <= len(parts) <= 3) or not all(re.fullmatch(r"\d+", p) for p in parts):
        raise ValueError(f"'{raw}' is not a valid time (use seconds, m:ss or h:mm:ss)")
    parts = [int(p) for p in parts]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


class TutorialSheetRow(BaseModel):
    """One data row of the tutorial upload sheet (all cells as raw strings)."""
    row: int                      # Excel row number, for error messages
    phase: str = ""               # phase number as shown in the manager (1-based)
    title: str = ""
    description: str = ""
    module: str = ""
    link: str = ""                # YouTube URL or direct video file URL
    start: str = ""               # clip start (YouTube only)
    end: str = ""                 # clip end (YouTube only)
    duration: str = ""            # minutes badge
    quiz: str = ""                # yes/no (default yes)


class TutorialBulkUpload(BaseModel):
    rows: List[TutorialSheetRow]


@router.post("/tutorials/bulk-upload")
def bulk_upload_tutorials(
    payload: TutorialBulkUpload,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Create/update tutorials from an uploaded sheet.

    Upsert semantics: a row matches an existing tutorial by (phase, title,
    case-insensitive) and updates it; otherwise a new tutorial is appended to
    that phase in sheet order. Nothing is ever deleted here. Valid rows are
    applied even when other rows fail — failures come back per-row.
    """
    pd = _content_project_or_404(db, district)
    stages = (
        db.query(Stage)
        .filter(Stage.program_district_id == pd.id)
        .order_by(Stage.order_index)
        .all()
    )
    # "Phase N" in the manager is order_index + 1 (test phases keep their slot).
    video_stage_by_phase = {
        s.order_index + 1: s for s in stages if (s.stage_type or "tutorials") != "test"
    }
    test_phase_numbers = {
        s.order_index + 1 for s in stages if (s.stage_type or "tutorials") == "test"
    }

    created = 0
    updated = 0
    errors: List[Dict[str, Any]] = []
    # Next order_index per stage, advanced as new tutorials are appended.
    next_order: Dict[int, int] = {}

    for row in payload.rows:
        try:
            title = row.title.strip()
            if not title:
                raise ValueError("Title is required")

            phase_text = row.phase.strip()
            if not re.fullmatch(r"\d+", phase_text):
                raise ValueError("Phase must be a number (as shown in the Tutorial Manager)")
            phase_no = int(phase_text)
            stage = video_stage_by_phase.get(phase_no)
            if stage is None:
                if phase_no in test_phase_numbers:
                    raise ValueError(f"Phase {phase_no} is a test phase — tutorials go in video phases")
                raise ValueError(
                    f"Phase {phase_no} does not exist. Video phases: "
                    f"{', '.join(str(n) for n in sorted(video_stage_by_phase)) or 'none'}"
                )

            link = row.link.strip()
            if not link:
                raise ValueError("Video Link is required")
            yt_match = _YOUTUBE_LINK_RE.search(link)
            if yt_match:
                youtube_url, video_url = link, None
            elif link.lower().startswith(("http://", "https://")):
                youtube_url, video_url = None, link
            else:
                raise ValueError("Video Link must be a YouTube link or an http(s) video URL")

            start_seconds = _parse_sheet_time(row.start)
            end_seconds = _parse_sheet_time(row.end)
            if end_seconds and end_seconds <= start_seconds:
                raise ValueError("End Time must be after Start Time")
            if (row.start.strip() or row.end.strip()) and not yt_match:
                raise ValueError("Start/End Time clipping only works with YouTube links")

            duration_text = row.duration.strip()
            if duration_text and not re.fullmatch(r"\d+", duration_text):
                raise ValueError("Duration (min) must be a whole number of minutes")
            duration_minutes = int(duration_text) if duration_text else 5

            quiz_text = row.quiz.strip().lower()
            if quiz_text and quiz_text not in ("yes", "no", "y", "n", "true", "false", "1", "0"):
                raise ValueError("Quiz must be yes or no")
            quiz_enabled = quiz_text not in ("no", "n", "false", "0")

            existing = next(
                (
                    t for t in db.query(Tutorial).filter(Tutorial.stage_id == stage.id).all()
                    if (t.title or "").strip().lower() == title.lower()
                ),
                None,
            )
            if existing:
                existing.description = row.description.strip() or existing.description
                if row.module.strip():
                    existing.module_number = row.module.strip()
                existing.duration_minutes = duration_minutes
                existing.youtube_url = youtube_url
                existing.video_url = video_url
                existing.start_seconds = start_seconds
                existing.end_seconds = end_seconds
                existing.quiz_enabled = quiz_enabled
                updated += 1
            else:
                if stage.id not in next_order:
                    next_order[stage.id] = db.query(Tutorial).filter(
                        Tutorial.stage_id == stage.id
                    ).count()
                order_index = next_order[stage.id]
                next_order[stage.id] += 1
                db.add(Tutorial(
                    stage_id=stage.id,
                    title=title,
                    description=row.description.strip(),
                    module_number=row.module.strip() or f"Module {phase_no}.{order_index + 1}",
                    duration_minutes=duration_minutes,
                    video_url=video_url,
                    youtube_url=youtube_url,
                    start_seconds=start_seconds,
                    end_seconds=end_seconds,
                    order_index=order_index,
                    quiz_enabled=quiz_enabled,
                ))
                created += 1
        except ValueError as exc:
            errors.append({"row": row.row, "message": str(exc)})

    db.commit()
    return {
        "created": created,
        "updated": updated,
        "errors": errors,
        "stages": [
            _serialize_admin_stage(db, s)
            for s in _district_stages(db, district)
            if (s.stage_type or "tutorials") != "test"
        ],
    }


# ──────────────────────────────────────────────
# Post-Tutorial Quiz Management
# ──────────────────────────────────────────────

@router.get("/tutorials/{tutorial_id}/quiz-questions")
def get_tutorial_quiz_questions(tutorial_id: int, db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Quiz questions for a tutorial in the flat admin shape (with correct answers)."""
    db_tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
    if not db_tut:
        raise HTTPException(status_code=404, detail="Tutorial not found")
    questions = db.query(TutorialQuestion).filter(
        TutorialQuestion.tutorial_id == tutorial_id
    ).order_by(TutorialQuestion.order_index).all()
    out = []
    for q in questions:
        opts = sorted(q.options, key=lambda o: (o.label or ""))
        opt_map = {(o.label or "").upper(): o.text for o in opts}
        correct = next(((o.label or "").upper() for o in opts if o.is_correct), "A")
        out.append({
            "id": q.id,
            "text": q.text,
            "option_a": opt_map.get("A", ""),
            "option_b": opt_map.get("B", ""),
            "option_c": opt_map.get("C", ""),
            "option_d": opt_map.get("D", ""),
            "correct_answer": correct,
        })
    return {"tutorial_id": tutorial_id, "quiz_enabled": bool(db_tut.quiz_enabled), "questions": out}


@router.put("/tutorials/{tutorial_id}/quiz-questions")
def replace_tutorial_quiz_questions(tutorial_id: int, payload: Dict[str, Any], db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Replace a tutorial's quiz questions from the flat admin shape (A–D + correct_answer)."""
    db_tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
    if not db_tut:
        raise HTTPException(status_code=404, detail="Tutorial not found")

    questions = payload.get("questions", [])
    _write_quiz_questions(db, tutorial_id, questions)
    db.commit()
    return get_tutorial_quiz_questions(tutorial_id, db=db, admin_email=admin_email)


def _write_quiz_questions(db: Session, tutorial_id: int, questions: List[Dict[str, Any]]):
    """Replace one tutorial's quiz questions. Shared by the per-video editor
    and the phase-wide sheet upload."""
    # Old responses reference deleted question rows; drop them with the questions.
    old_ids = [q.id for q in db.query(TutorialQuestion).filter(
        TutorialQuestion.tutorial_id == tutorial_id
    ).all()]
    if old_ids:
        db.query(TutorialQuizResponse).filter(
            TutorialQuizResponse.question_id.in_(old_ids)
        ).delete(synchronize_session=False)
        db.query(TutorialQuestion).filter(
            TutorialQuestion.id.in_(old_ids)
        ).delete(synchronize_session=False)
    db.flush()

    for idx, q in enumerate(questions):
        question = TutorialQuestion(
            tutorial_id=tutorial_id,
            text=q.get("text", ""),
            order_index=idx,
        )
        db.add(question)
        db.flush()
        requested = str(q.get("correct_answer", "A")).upper()
        # A/B are always kept; C/D only when they have text (2-3 option questions).
        opts = []
        for label in ["A", "B", "C", "D"]:
            text = q.get(f"option_{label.lower()}", "") or ""
            if not text and label in ("C", "D"):
                continue
            opts.append((label, text))
        # Guarantee exactly one gradable correct option: prefer the requested label
        # if it exists with text, else the first non-empty option, else the first.
        with_text = [l for l, t in opts if t.strip()]
        if requested in with_text:
            correct_label = requested
        elif with_text:
            correct_label = with_text[0]
        elif opts:
            correct_label = opts[0][0]
        else:
            correct_label = "A"
        for label, text in opts:
            db.add(TutorialQuestionOption(
                question_id=question.id,
                label=label,
                text=text,
                is_correct=(label == correct_label),
            ))

    # Users who already answered/skipped the OLD quiz should be re-prompted and
    # must not keep a stale score for questions that no longer exist.
    db.query(UserTutorialProgress).filter(
        UserTutorialProgress.tutorial_id == tutorial_id,
        UserTutorialProgress.quiz_status.in_(["completed", "skipped"]),
    ).update(
        {
            UserTutorialProgress.quiz_status: "pending",
            UserTutorialProgress.quiz_score: None,
            UserTutorialProgress.quiz_total: None,
        },
        synchronize_session=False,
    )

    # No commit here: the sheet upload writes many videos and commits once, so a
    # failure part-way leaves the phase untouched rather than half-updated.
    db.flush()


# ------------------------------------------------------- quiz sheet upload
# The per-video editor is fine for a correction, but authoring quizzes for a
# whole phase means opening each video in turn. These take one sheet holding
# every video's questions, matched the same way the tutorial sheet matches:
# by phase number + video title, case-insensitively.

QUIZ_SHEET_COLUMNS = [
    "Phase", "Video Title", "Question Text",
    "Option A", "Option B", "Option C", "Option D", "Correct Answer",
]


class QuizBulkRow(BaseModel):
    phase: Optional[int] = None
    video_title: str = ""
    text: str = ""
    option_a: str = ""
    option_b: str = ""
    option_c: str = ""
    option_d: str = ""
    correct_answer: str = "A"


class QuizBulkUpload(BaseModel):
    rows: List[QuizBulkRow] = []


@router.post("/quiz/bulk-upload")
def bulk_upload_quizzes(
    payload: QuizBulkUpload,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Load post-video quiz questions for many videos from one sheet.

    Rows are grouped by (phase, video title); each video's quiz is REPLACED by
    the rows naming it. Replacing rather than appending is deliberate: a video
    quiz is a handful of questions shown in a popup, so "here is this video's
    quiz" is what an admin means by a sheet — and appending would silently grow
    past what the popup can sensibly show.

    A video that the sheet does not mention is left completely alone, so one
    phase's sheet cannot wipe another's. Rows that cannot be matched come back
    as errors while every good row is still applied.
    """
    pd = _content_project_or_404(db, district)
    stages = (
        db.query(Stage)
        .filter(Stage.program_district_id == pd.id)
        .order_by(Stage.order_index)
        .all()
    )
    # "Phase N" in the manager is order_index + 1; test phases keep their slot.
    stage_by_phase = {s.order_index + 1: s for s in stages}

    # (phase, lowercase title) -> tutorial
    tutorials_by_key: Dict[tuple, Tutorial] = {}
    for stage in stages:
        phase_no = (stage.order_index or 0) + 1
        for tut in db.query(Tutorial).filter(Tutorial.stage_id == stage.id).all():
            tutorials_by_key[(phase_no, (tut.title or "").strip().lower())] = tut

    grouped: Dict[int, List[QuizBulkRow]] = {}
    errors: List[Dict[str, Any]] = []

    for i, row in enumerate(payload.rows, start=2):   # row 1 is the header
        title = (row.video_title or "").strip()
        if not title and not (row.text or "").strip():
            continue                                   # blank spacer row
        if row.phase is None or not title:
            errors.append({"row": i, "error": "Phase and Video Title are both required"})
            continue
        if row.phase not in stage_by_phase:
            errors.append({"row": i, "error": f"No phase {row.phase} in this project"})
            continue
        tut = tutorials_by_key.get((row.phase, title.lower()))
        if not tut:
            errors.append({
                "row": i,
                "error": f"No video titled '{title}' in phase {row.phase}",
            })
            continue
        if not (row.text or "").strip():
            errors.append({"row": i, "error": "Question Text is empty"})
            continue
        if not (row.option_a or "").strip() or not (row.option_b or "").strip():
            errors.append({"row": i, "error": "Options A and B are both required"})
            continue
        grouped.setdefault(tut.id, []).append(row)

    applied = []
    for tutorial_id, rows in grouped.items():
        questions = [{
            "text": r.text.strip(),
            "option_a": r.option_a.strip(),
            "option_b": r.option_b.strip(),
            "option_c": (r.option_c or "").strip(),
            "option_d": (r.option_d or "").strip(),
            "correct_answer": (r.correct_answer or "A").strip().upper() or "A",
        } for r in rows]
        _write_quiz_questions(db, tutorial_id, questions)
        tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
        applied.append({
            "tutorial_id": tutorial_id,
            "video_title": tut.title if tut else "",
            "questions": len(questions),
        })

    db.commit()
    return {
        "videos_updated": len(applied),
        "questions_written": sum(a["questions"] for a in applied),
        "applied": applied,
        "errors": errors,
    }


@router.get("/quiz/export")
def export_quizzes(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Every video quiz in the project, in the upload sheet's own column order.

    So the round trip works: export, edit in Excel, upload back. Videos with no
    quiz yet are included as an empty row, which turns the export into a
    ready-made worksheet for authoring the missing ones.
    """
    pd = _content_project_or_404(db, district)
    stages = (
        db.query(Stage)
        .filter(Stage.program_district_id == pd.id)
        .order_by(Stage.order_index)
        .all()
    )
    rows: List[Dict[str, Any]] = []
    for stage in stages:
        phase_no = (stage.order_index or 0) + 1
        tutorials = (
            db.query(Tutorial)
            .filter(Tutorial.stage_id == stage.id)
            .order_by(Tutorial.order_index, Tutorial.id)
            .all()
        )
        for tut in tutorials:
            questions = (
                db.query(TutorialQuestion)
                .filter(TutorialQuestion.tutorial_id == tut.id)
                .order_by(TutorialQuestion.order_index)
                .all()
            )
            if not questions:
                rows.append({
                    "Phase": phase_no, "Video Title": tut.title,
                    "Question Text": "", "Option A": "", "Option B": "",
                    "Option C": "", "Option D": "", "Correct Answer": "",
                })
                continue
            for q in questions:
                by_label = {(o.label or "").upper(): o.text for o in q.options}
                correct = next(((o.label or "").upper() for o in q.options if o.is_correct), "A")
                rows.append({
                    "Phase": phase_no,
                    "Video Title": tut.title,
                    "Question Text": q.text,
                    "Option A": by_label.get("A", ""),
                    "Option B": by_label.get("B", ""),
                    "Option C": by_label.get("C", ""),
                    "Option D": by_label.get("D", ""),
                    "Correct Answer": correct,
                })
    return {"columns": QUIZ_SHEET_COLUMNS, "rows": rows}


@router.put("/tutorials/{tutorial_id}/quiz-enabled")
def set_tutorial_quiz_enabled(tutorial_id: int, payload: Dict[str, Any], db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """Enable/disable the post-tutorial quiz popup for one tutorial."""
    db_tut = db.query(Tutorial).filter(Tutorial.id == tutorial_id).first()
    if not db_tut:
        raise HTTPException(status_code=404, detail="Tutorial not found")
    db_tut.quiz_enabled = bool(payload.get("enabled", True))
    db.commit()
    return {"tutorial_id": tutorial_id, "quiz_enabled": db_tut.quiz_enabled}


@router.put("/stages/{stage_id}/quiz-enabled")
def set_stage_quiz_enabled(stage_id: int, payload: Dict[str, Any], db: Session = Depends(get_db), admin_email: str = Depends(get_admin_email)):
    """
    Enable/disable quiz popups for a whole phase. The stage flag is a master
    switch; optionally cascade the same value onto every tutorial in the stage.
    """
    db_stage = db.query(Stage).filter(Stage.id == stage_id).first()
    if not db_stage:
        raise HTTPException(status_code=404, detail="Stage not found")
    enabled = bool(payload.get("enabled", True))
    db_stage.quiz_enabled = enabled
    if payload.get("apply_to_tutorials"):
        db.query(Tutorial).filter(Tutorial.stage_id == stage_id).update(
            {Tutorial.quiz_enabled: enabled}, synchronize_session=False
        )
    db.commit()
    return {"stage_id": stage_id, "quiz_enabled": enabled}


# ──────────────────────────────────────────────
# Test Manager (per-district, DB-backed)
# ──────────────────────────────────────────────
# The admin Test Manager operates on the SAME real DB `tests` table that
# candidates take, so `test.id` here == `tests.id` == `LiveSession.test_id` ==
# the admin live-monitoring WebSocket channel.
#
# The lifecycle (draft -> scheduled -> active -> ended) is persisted on the Test
# row and HARD-GATES students: they can only start attempts while status is
# 'active' (enforced in routers/tests.py via app.flow.test_lock_state).


def _parse_client_datetime(value: Any) -> Optional[datetime]:
    """Parse an ISO datetime string coming from the admin UI ('' -> None)."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid datetime: {value!r}")


def _district_stages(db: Session, slug: str) -> List[Stage]:
    """A project's stages, ordered (empty if the project is unknown).

    Content resolution: a child district that inherits serves its parent
    state's stages, so this reads the CONTENT project, not the literal one.
    """
    project = projects.by_slug(db, slug)
    if not project:
        return []
    return (
        db.query(Stage)
        .filter(Stage.program_district_id == projects.content_project_id(project))
        .order_by(Stage.order_index)
        .all()
    )


def _district_test_ids(db: Session, slug: str) -> List[int]:
    """All DB test ids belonging to a district (across its stages)."""
    stages = _district_stages(db, slug)
    if not stages:
        return []
    stage_ids = [s.id for s in stages]
    return [t.id for t in db.query(Test).filter(Test.stage_id.in_(stage_ids)).all()]


def _stage_position(stages: List[Stage], stage_id: int) -> int:
    """1-based position of a stage within its district (for the 'Stage N' badge)."""
    for i, s in enumerate(stages):
        if s.id == stage_id:
            return i + 1
    return 1


# Option slots a test question can use. Four was the historical fixed shape;
# E/F let a question offer more choices without a schema change. Blank slots
# are simply not stored, so a true/false question keeps only A and B.
OPTION_LABELS = ["A", "B", "C", "D", "E", "F"]


def _serialize_admin_question(q: Question) -> Dict[str, Any]:
    """One question in the flat A–F shape the admin UI edits."""
    opts = sorted(q.options, key=lambda o: (o.label or ""))
    by_label = {(o.label or "").upper(): o for o in opts}
    correct = next(((o.label or "").upper() for o in opts if o.is_correct), "A")
    out: Dict[str, Any] = {
        "id": q.id,
        "text": q.text,
        "correct_answer": correct,
        "marks": q.marks,
        "order_index": q.order_index or 0,
        "image_url": q.image_url or "",
        "topic": q.topic or "",
        "subtopic": q.subtopic or "",
    }
    for label in OPTION_LABELS:
        option = by_label.get(label)
        out[f"option_{label.lower()}"] = option.text if option else ""
        out[f"option_{label.lower()}_image"] = (option.image_url or "") if option else ""
    return out


def _serialize_admin_test(db: Session, test: Test, stage_position: int) -> Dict[str, Any]:
    """Serialize a DB Test into the flat shape the admin UI (AdminTestsPage) expects."""
    questions = (
        db.query(Question)
        .filter(Question.test_id == test.id)
        .order_by(Question.order_index, Question.id)
        .all()
    )
    return {
        "id": test.id,
        "title": test.title,
        "description": test.description or "",
        "stage_id": stage_position,  # 1-based display position within the district
        "duration_minutes": test.duration_minutes,
        "passing_score_pct": test.passing_score_pct,
        "max_attempts": test.max_attempts,
        "default_marks": test.default_marks or 1,
        "status": test.status or "draft",
        "test_type": test.test_type,
        "shuffle_questions": bool(test.shuffle_questions),
        "shuffle_options": bool(test.shuffle_options),
        "answers_released": bool(test.answers_released),
        "scheduled_at": iso_utc(test.scheduled_at),
        "started_at": iso_utc(test.started_at),
        "ended_at": iso_utc(test.ended_at),
        "has_submitted_attempts": _has_submitted_attempts(db, test),
        "questions": [_serialize_admin_question(q) for q in questions],
    }


def _has_submitted_attempts(db: Session, test: Test) -> bool:
    return db.query(TestAttempt.id).filter(
        TestAttempt.test_id == test.id,
        TestAttempt.submitted_at.isnot(None),
    ).first() is not None


def _guard_questions_replaceable(db: Session, test: Test):
    """
    Refuse to replace a test's questions once real attempts have been submitted.
    Question rows cascade-delete their TestAnswers, which would silently wipe the
    per-question result history of everyone who already took the test.

    In-place wording/marks/image edits go through _apply_question_fields instead
    and stay allowed — they keep the same question and option rows, so nobody's
    answers are lost.
    """
    if _has_submitted_attempts(db, test):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This test already has submitted attempts, so its questions can't be "
                "changed without destroying result history. Duplicate the test instead."
            ),
        )


def _apply_question_fields(
    db: Session,
    question: Question,
    payload: Dict[str, Any],
    default_marks: int,
) -> None:
    """Write the flat admin shape (text/marks/image + option_a..option_f) onto a
    question, reusing existing option rows so submitted answers keep resolving.

    An option slot left blank is removed; a slot that gains text/an image is
    created. The correct answer must land on a slot that still has content.
    """
    if "text" in payload:
        question.text = (payload.get("text") or "").strip()
    if "image_url" in payload:
        question.image_url = (payload.get("image_url") or "").strip() or None
    if "marks" in payload:
        try:
            marks = int(payload.get("marks") or 0)
        except (TypeError, ValueError):
            marks = 0
        question.marks = marks if marks > 0 else default_marks
    for field in ("topic", "subtopic"):
        if field in payload:
            setattr(question, field, (payload.get(field) or "").strip() or None)

    by_label = {(o.label or "").upper(): o for o in question.options}
    correct = str(payload.get("correct_answer") or "").upper()
    if correct not in OPTION_LABELS:
        correct = next((label for label, o in by_label.items() if o.is_correct), "A")

    filled: List[str] = []
    for label in OPTION_LABELS:
        key = f"option_{label.lower()}"
        # Absent keys mean "leave this slot alone" (partial update); present but
        # empty means "clear it".
        if key not in payload and f"{key}_image" not in payload:
            if label in by_label:
                filled.append(label)
            continue
        existing = by_label.get(label)
        text = (payload.get(key) or "").strip() if key in payload else (existing.text if existing else "")
        image = (
            (payload.get(f"{key}_image") or "").strip()
            if f"{key}_image" in payload
            else (existing.image_url if existing else "")
        )
        if not text and not image:
            if existing:
                db.delete(existing)
                by_label.pop(label, None)
            continue
        if existing:
            existing.text = text
            existing.image_url = image or None
        else:
            option = QuestionOption(
                question_id=question.id,
                label=label,
                text=text,
                image_url=image or None,
                is_correct=False,
            )
            db.add(option)
            by_label[label] = option
        filled.append(label)

    if filled and correct not in filled:
        correct = filled[0]
    for label, option in by_label.items():
        option.is_correct = (label == correct)
    db.flush()


def _replace_questions(db: Session, test: Test, questions: List[Dict[str, Any]],
                       mode: str = "replace"):
    """Write questions/options onto a test from the admin flat shape.

    mode="replace" clears the existing questions first (the original behaviour);
    mode="append" keeps them and adds these after, which is what an admin wants
    when a sheet holds the NEXT batch rather than the whole paper. Appending
    never deletes a question row, so it is safe on a test that already has
    submitted attempts.
    """
    if mode == "replace":
        for q in list(test.questions):
            db.delete(q)
        db.flush()
        start = 0
    else:
        start = (
            db.query(func.coalesce(func.max(Question.order_index), -1))
            .filter(Question.test_id == test.id)
            .scalar()
        ) + 1

    default_marks = test.default_marks or 1
    for idx, q in enumerate(questions):
        question = Question(
            test_id=test.id,
            text=(q.get("text") or "").strip(),
            marks=default_marks,
            order_index=start + idx,
        )
        db.add(question)
        db.flush()
        _apply_question_fields(db, question, {**q, "marks": q.get("marks")}, default_marks)
    test.total_questions = db.query(Question).filter(Question.test_id == test.id).count()
    db.flush()


@router.get("/tests")
def get_admin_tests(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Return all DB tests with questions for admin management (district-scoped)."""
    stages = _district_stages(db, district)
    result = []
    for pos, stage in enumerate(stages, start=1):
        tests = db.query(Test).filter(Test.stage_id == stage.id).order_by(Test.id).all()
        for test in tests:
            result.append(_serialize_admin_test(db, test, pos))
    return result


@router.post("/tests")
def create_test(
    test: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Create a new DB test under the district's Nth stage."""
    stages = _district_stages(db, district)
    if not stages:
        raise HTTPException(status_code=404, detail="District has no stages to attach a test to")
    pos = int(test.get("stage_id", 1) or 1)
    stage = stages[pos - 1] if 1 <= pos <= len(stages) else stages[0]
    scheduled_at = _parse_client_datetime(test.get("scheduled_at"))
    new_test = Test(
        stage_id=stage.id,
        title=test.get("title", "New Test"),
        description=test.get("description", ""),
        total_questions=0,
        duration_minutes=test.get("duration_minutes", 10),
        passing_score_pct=test.get("passing_score_pct", 70),
        max_attempts=test.get("max_attempts", 3),
        default_marks=max(1, int(test.get("default_marks") or 1)),
        test_type=test.get("test_type"),
        scheduled_at=scheduled_at,
        status="scheduled" if scheduled_at else "draft",
    )
    db.add(new_test)
    db.flush()
    if test.get("questions"):
        _replace_questions(db, new_test, test["questions"])
    db.commit()
    db.refresh(new_test)
    return _serialize_admin_test(db, new_test, _stage_position(stages, new_test.stage_id))


@router.put("/tests/{test_id}")
def update_test(
    test_id: int,
    test: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Update an existing DB test (and optionally its stage / questions)."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")

    for key in ["title", "description", "duration_minutes", "passing_score_pct", "max_attempts", "test_type"]:
        if key in test:
            setattr(db_test, key, test[key])
    for flag in ("shuffle_questions", "shuffle_options", "answers_released"):
        if flag in test:
            setattr(db_test, flag, bool(test[flag]))
    if "default_marks" in test:
        db_test.default_marks = max(1, int(test.get("default_marks") or 1))

    if "scheduled_at" in test:
        db_test.scheduled_at = _parse_client_datetime(test.get("scheduled_at"))
        if db_test.status == "draft" and db_test.scheduled_at:
            db_test.status = "scheduled"

    stages = _district_stages(db, district)
    if "stage_id" in test and stages:
        pos = int(test["stage_id"] or 1)
        if 1 <= pos <= len(stages):
            db_test.stage_id = stages[pos - 1].id

    if "questions" in test:
        _guard_questions_replaceable(db, db_test)
        _replace_questions(db, db_test, test["questions"])

    db.commit()
    db.refresh(db_test)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


@router.delete("/tests/{test_id}")
def delete_test(
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Delete a DB test (questions cascade)."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    db.delete(db_test)
    db.commit()
    return {"message": "Test deleted"}


@router.post("/tests/{test_id}/start")
def start_test(
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Start a test — students can only take it while it is active."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    db_test.status = "active"
    db_test.started_at = utcnow()
    db_test.ended_at = None
    db.commit()
    db.refresh(db_test)
    stages = _district_stages(db, district)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


@router.post("/tests/{test_id}/end")
def end_test(
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """End a test — blocks any further student attempts."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    db_test.status = "ended"
    db_test.ended_at = utcnow()
    db.commit()
    db.refresh(db_test)
    stages = _district_stages(db, district)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


@router.put("/tests/{test_id}/schedule")
def schedule_test(
    test_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Set/clear a test's tentative go-live datetime (shown on the user dashboard)."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    db_test.scheduled_at = _parse_client_datetime(payload.get("scheduled_at"))
    if db_test.status in ("draft", "scheduled"):
        db_test.status = "scheduled" if db_test.scheduled_at else "draft"
    db.commit()
    db.refresh(db_test)
    stages = _district_stages(db, district)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


# ──────────────────────────────────────────────
# Manual question authoring (add / edit / reorder / delete one at a time)
# ──────────────────────────────────────────────
# The sheet upload replaces the whole paper; these let an admin correct or
# extend it in place — including attaching an image to the question or to
# individual options.

def _question_or_404(db: Session, question_id: int) -> Question:
    question = db.query(Question).filter(Question.id == question_id).first()
    if not question:
        raise HTTPException(status_code=404, detail="Question not found")
    return question


def _renumber_questions(db: Session, test_id: int) -> None:
    rows = (
        db.query(Question)
        .filter(Question.test_id == test_id)
        .order_by(Question.order_index, Question.id)
        .all()
    )
    for i, q in enumerate(rows):
        q.order_index = i
    db.flush()


@router.post("/tests/{test_id}/questions")
def add_question(
    test_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Append one question to a test (manual authoring)."""
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    if not (payload.get("text") or "").strip():
        raise HTTPException(status_code=400, detail="Question text is required")

    last = (
        db.query(func.max(Question.order_index))
        .filter(Question.test_id == test_id)
        .scalar()
    )
    question = Question(
        test_id=test_id,
        text=(payload.get("text") or "").strip(),
        marks=db_test.default_marks or 1,
        order_index=(last if last is not None else -1) + 1,
    )
    db.add(question)
    db.flush()
    _apply_question_fields(db, question, payload, db_test.default_marks or 1)
    db_test.total_questions = db.query(Question).filter(Question.test_id == test_id).count()
    db.commit()
    db.refresh(question)
    return _serialize_admin_question(question)


@router.put("/questions/{question_id}")
def update_question(
    question_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Edit one question in place — wording, marks, option text, option images,
    the correct answer.

    Allowed even after submitted attempts: the question and its option rows
    survive, so existing TestAnswers still point at real options. Clearing an
    option that somebody already selected is the one destructive case, and it
    is refused below.
    """
    question = _question_or_404(db, question_id)
    db_test = db.query(Test).filter(Test.id == question.test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")

    if _has_submitted_attempts(db, db_test):
        # Which option rows would this edit delete?
        doomed = [
            o.id for o in question.options
            if f"option_{(o.label or '').lower()}" in payload
            and not (payload.get(f"option_{(o.label or '').lower()}") or "").strip()
            and not (payload.get(f"option_{(o.label or '').lower()}_image") or "").strip()
        ]
        if doomed and db.query(TestAnswer.id).filter(
            TestAnswer.selected_option_id.in_(doomed)
        ).first():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Learners have already chosen an option you are removing. Reword it "
                    "instead of clearing it, or duplicate the test."
                ),
            )

    _apply_question_fields(db, question, payload, db_test.default_marks or 1)
    db.commit()
    db.refresh(question)
    return _serialize_admin_question(question)


@router.post("/questions/{question_id}/move")
def move_question(
    question_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Move a question one slot up or down ({"direction": "up" | "down"})."""
    question = _question_or_404(db, question_id)
    direction = str(payload.get("direction") or "").lower()
    if direction not in ("up", "down"):
        raise HTTPException(status_code=400, detail="direction must be 'up' or 'down'")

    _renumber_questions(db, question.test_id)
    db.refresh(question)
    neighbour = (
        db.query(Question)
        .filter(
            Question.test_id == question.test_id,
            Question.order_index == question.order_index + (-1 if direction == "up" else 1),
        )
        .first()
    )
    if neighbour:
        question.order_index, neighbour.order_index = neighbour.order_index, question.order_index
        db.commit()
    return {"message": "Question moved"}


@router.delete("/questions/{question_id}")
def delete_question(
    question_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Delete one question. Refused once the test has submitted attempts —
    the answer rows would cascade away with it."""
    question = _question_or_404(db, question_id)
    db_test = db.query(Test).filter(Test.id == question.test_id).first()
    if db_test:
        _guard_questions_replaceable(db, db_test)
    test_id = question.test_id
    db.delete(question)
    db.flush()
    _renumber_questions(db, test_id)
    if db_test:
        db_test.total_questions = db.query(Question).filter(Question.test_id == test_id).count()
    db.commit()
    return {"message": "Question deleted"}


# ---------------------------------------------------------------- bulk edits
# The single-question endpoints above are fine for a correction, but an admin
# reviewing a 100-question paper works in batches: tick fifteen, delete them,
# or set them all to 2 marks. Doing that one request at a time is slow and
# leaves the paper half-changed if the tab is closed midway, so these apply the
# whole batch in one transaction.

_BULK_ACTIONS = ("delete", "move_top", "move_bottom", "set_marks",
                 "set_topic", "set_subtopic")


@router.post("/tests/{test_id}/questions/bulk")
def bulk_question_action(
    test_id: int,
    payload: Dict[str, Any],
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Apply one action to many questions at once.

    {"action": "delete" | "move_top" | "move_bottom" | "set_marks" |
                "set_topic" | "set_subtopic",
     "question_ids": [...], "value": <for the set_* actions>}
    """
    action = str(payload.get("action") or "").strip()
    if action not in _BULK_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"action must be one of: {', '.join(_BULK_ACTIONS)}")

    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")

    wanted = [int(q) for q in (payload.get("question_ids") or [])]
    if not wanted:
        raise HTTPException(status_code=400, detail="Select at least one question")

    questions = (
        db.query(Question)
        .filter(Question.test_id == test_id, Question.id.in_(wanted))
        .all()
    )
    found = {q.id for q in questions}
    missing = [q for q in wanted if q not in found]
    if missing:
        # Named rather than ignored: a stale tick list means the admin is
        # looking at a paper that has changed underneath them.
        raise HTTPException(
            status_code=400,
            detail=f"These questions are not in this test any more: {missing[:5]}")

    if action == "delete":
        # Same rule as deleting one: answer rows cascade, so a submitted test
        # is protected.
        _guard_questions_replaceable(db, db_test)
        for q in questions:
            db.delete(q)
        db.flush()
        _renumber_questions(db, test_id)
        db_test.total_questions = db.query(Question).filter(
            Question.test_id == test_id).count()

    elif action in ("move_top", "move_bottom"):
        selected = sorted(questions, key=lambda q: (q.order_index or 0, q.id))
        others = (
            db.query(Question)
            .filter(Question.test_id == test_id, ~Question.id.in_(found))
            .order_by(Question.order_index, Question.id)
            .all()
        )
        # Selected questions keep their relative order within the block, so a
        # batch move is predictable rather than reshuffling the selection.
        ordered = selected + others if action == "move_top" else others + selected
        for i, q in enumerate(ordered):
            q.order_index = i

    elif action == "set_marks":
        try:
            marks = int(payload.get("value"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="value must be a whole number of marks")
        if marks < 1:
            raise HTTPException(status_code=400, detail="Marks must be at least 1")
        for q in questions:
            q.marks = marks

    else:  # set_topic / set_subtopic
        field = "topic" if action == "set_topic" else "subtopic"
        value = (str(payload.get("value") or "")).strip() or None
        for q in questions:
            setattr(q, field, value)

    db.commit()
    stages = _district_stages(db, district)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


# ------------------------------------------------------------- duplicate scan

def _normalise_question(text: str) -> str:
    """Collapse a question to a comparable key.

    Case, punctuation and whitespace differences are what make near-identical
    questions slip past a human reviewer, so they are exactly what this
    ignores. Deliberately NOT fuzzy matching: a reviewer can act on "these two
    are the same sentence", but a similarity score invites arguing with it.
    """
    lowered = (text or "").lower()
    kept = [c if c.isalnum() else " " for c in lowered]
    return " ".join("".join(kept).split())


@router.get("/tests/duplicates")
def find_duplicate_questions(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Find questions that repeat, within a test type and across types.

    Two groups, because they mean different things to a programme:
      - `within`  the same question twice in one type of test, which is
                  usually an upload mistake and inflates that topic's weight;
      - `across`  the same question in, say, the formative AND the screening
                  test, which may be deliberate (measuring change) or may leak
                  the screening paper into practice. The admin decides — this
                  only surfaces it.
    """
    stages = _district_stages(db, district)
    stage_ids = [s.id for s in stages]
    if not stage_ids:
        return {"within": [], "across": [], "scanned_tests": 0, "scanned_questions": 0}

    tests = db.query(Test).filter(Test.stage_id.in_(stage_ids)).all()
    by_test = {t.id: t for t in tests}
    if not by_test:
        return {"within": [], "across": [], "scanned_tests": 0, "scanned_questions": 0}

    questions = (
        db.query(Question)
        .filter(Question.test_id.in_(list(by_test)))
        .order_by(Question.test_id, Question.order_index, Question.id)
        .all()
    )

    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for q in questions:
        key = _normalise_question(q.text)
        if not key:
            continue
        test = by_test[q.test_id]
        buckets.setdefault(key, []).append({
            "question_id": q.id,
            "test_id": test.id,
            "test_title": test.title,
            "test_type": test.test_type or "unclassified",
            "position": (q.order_index or 0) + 1,
            "text": q.text,
            "topic": q.topic or "",
        })

    within, across = [], []
    for key, rows in buckets.items():
        if len(rows) < 2:
            continue
        types = {r["test_type"] for r in rows}
        entry = {"text": rows[0]["text"], "count": len(rows), "occurrences": rows}
        if len(types) > 1:
            across.append({**entry, "test_types": sorted(types)})
        else:
            # Repeated inside one type — but only report it when it really is a
            # repeat, i.e. more than one occurrence within a single test type.
            within.append({**entry, "test_type": rows[0]["test_type"]})

    within.sort(key=lambda e: (-e["count"], e["text"]))
    across.sort(key=lambda e: (-e["count"], e["text"]))
    return {
        "within": within,
        "across": across,
        "scanned_tests": len(by_test),
        "scanned_questions": len(questions),
    }


# ------------------------------------------------------------------- export

@router.get("/tests/{test_id}/questions/export")
def export_questions(
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """The test's questions in the SAME column order the upload expects.

    So the round trip works: export, edit in Excel, upload back. A different
    column order here would make that quietly wrong.
    """
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    questions = (
        db.query(Question)
        .filter(Question.test_id == test_id)
        .order_by(Question.order_index, Question.id)
        .all()
    )
    rows = []
    for q in questions:
        by_label = {(o.label or "").upper(): o for o in q.options}
        correct = next(((o.label or "").upper() for o in q.options if o.is_correct), "")
        row = {"Question Text": q.text}
        for label in OPTION_LABELS:
            opt = by_label.get(label)
            row[f"Option {label}"] = opt.text if opt else ""
        row["Correct Answer"] = correct
        row["Marks"] = q.marks
        row["Question Image URL"] = q.image_url or ""
        row["Topic"] = q.topic or ""
        row["Subtopic"] = q.subtopic or ""
        rows.append(row)
    return {"test_title": db_test.title, "rows": rows}


@router.post("/tests/{test_id}/upload-questions")
def upload_questions(
    test_id: int,
    questions: List[Dict[str, Any]],
    district: str = Query("jalna", description="District slug"),
    mode: str = Query("replace", description="'replace' | 'append'"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Load parsed sheet rows into a test.

    'replace' swaps the whole paper; 'append' adds the rows after what is
    already there. Only replacing needs the submitted-attempts guard — an
    append deletes nothing, so it cannot destroy anyone's answer history.
    """
    mode = (mode or "replace").lower()
    if mode not in ("replace", "append"):
        raise HTTPException(status_code=400, detail="mode must be 'replace' or 'append'")
    db_test = db.query(Test).filter(Test.id == test_id).first()
    if not db_test:
        raise HTTPException(status_code=404, detail="Test not found")
    if mode == "replace":
        _guard_questions_replaceable(db, db_test)
    _replace_questions(db, db_test, questions, mode=mode)
    db.commit()
    db.refresh(db_test)
    stages = _district_stages(db, district)
    return _serialize_admin_test(db, db_test, _stage_position(stages, db_test.stage_id))


def _build_test_results(db: Session, test: Test, questions: List[Question]) -> List[Dict[str, Any]]:
    """
    Build per-student result rows for a test. Uses REAL submitted attempts when they
    exist; otherwise falls back to random/mock rows over MOCK_USERS (demo-only —
    remove the fallback branch for production).
    """
    total_q = len(questions)
    attempts = (
        db.query(TestAttempt)
        .filter(TestAttempt.test_id == test.id, TestAttempt.submitted_at.isnot(None))
        .all()
    )

    if attempts:
        results = []
        for att in attempts:
            answers_by_q = {a.question_id: a for a in att.answers}
            row = {
                "user_name": att.user.full_name if att.user else f"User {att.user_id}",
                "answers": {},
            }
            tc = tw = tu = 0
            for q in questions:
                a = answers_by_q.get(q.id)
                if not a or a.selected_option_id is None:
                    st = "unattempted"; tu += 1
                elif a.is_correct:
                    st = "correct"; tc += 1
                else:
                    st = "wrong"; tw += 1
                row["answers"][f"Q{q.id}"] = st
            row["total_correct"] = tc
            row["total_wrong"] = tw
            row["total_unattempted"] = tu
            row["score_pct"] = round((tc / total_q) * 100, 1) if total_q > 0 else 0
            results.append(row)
        return results

    # Fallback: mock/random demo rows (demo builds only — production returns empty)
    if not settings.SEED_DEMO_DATA:
        return []
    results = []
    for user_name in MOCK_USERS:
        row = {"user_name": user_name, "answers": {}}
        tc = tw = tu = 0
        for q in questions:
            roll = random.random()
            if roll < 0.60:
                st = "correct"; tc += 1
            elif roll < 0.85:
                st = "wrong"; tw += 1
            else:
                st = "unattempted"; tu += 1
            row["answers"][f"Q{q.id}"] = st
        row["total_correct"] = tc
        row["total_wrong"] = tw
        row["total_unattempted"] = tu
        row["score_pct"] = round((tc / total_q) * 100, 1) if total_q > 0 else 0
        results.append(row)
    return results


@router.get("/tests/{test_id}/results")
def get_test_results(
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Test results for a specific DB test (real attempts if any, else demo rows)."""
    test = db.query(Test).filter(Test.id == test_id).first()
    if not test:
        raise HTTPException(status_code=404, detail="Test not found")
    questions = (
        db.query(Question).filter(Question.test_id == test_id).order_by(Question.order_index).all()
    )
    return {
        "test_title": test.title,
        "questions": [{"id": q.id, "text": q.text} for q in questions],
        "results": _build_test_results(db, test, questions),
    }


@router.get("/tests/{test_id}/results/download")
# Keyed by the signed-in ACCOUNT, not the source address, so a shared
# office connection is many buckets and a legitimate cohort is unaffected -
# while one stolen token cannot pull the database at machine speed. An
# export is the moment data leaves this system's custody (SECURITY.md).
@limiter.limit(lambda: settings.RATE_LIMIT_EXPORT, key_func=principal_key)
def download_test_results_csv(
    request: Request,
    test_id: int,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Download test results as CSV."""
    test = db.query(Test).filter(Test.id == test_id).first()
    if not test:
        raise HTTPException(status_code=404, detail="Test not found")
    questions = (
        db.query(Question).filter(Question.test_id == test_id).order_by(Question.order_index).all()
    )
    results = _build_test_results(db, test, questions)

    output = io.StringIO()
    headers = ["User Name"] + [f"Q{q.id}" for q in questions] + [
        "Total Correct", "Total Wrong", "Total Unattempted", "Score %"
    ]
    output.write(",".join(headers) + "\n")
    for r in results:
        row = [r["user_name"]]
        for q in questions:
            row.append(r["answers"].get(f"Q{q.id}", "unattempted").capitalize())
        row.extend([
            str(r["total_correct"]), str(r["total_wrong"]),
            str(r["total_unattempted"]), str(r["score_pct"]),
        ])
        output.write(",".join(row) + "\n")

    output.seek(0)
    return StreamingResponse(
        output,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="test_{test_id}_results.csv"'}
    )


# ──────────────────────────────────────────────
# Live Monitoring REST Endpoints
# ──────────────────────────────────────────────

from sqlalchemy.orm import joinedload, selectinload
from app.models_live import LiveSession, ActivityEvent, SuspiciousFlag, AdminAction as AdminActionModel
from app.event_processor import build_candidate_state_from_session


class FlagRequest(BaseModel):
    notes: str = ""

class WarningRequest(BaseModel):
    message: str = "You have been warned by the administrator."

class NoteRequest(BaseModel):
    notes: str


@router.get("/tests/{test_id}/live/candidates")
def get_live_candidates(
    test_id: int,
    search: str = Query("", description="Search by name or email"),
    sort_by: str = Query("risk_score", description="Sort field"),
    sort_order: str = Query("desc", description="asc or desc"),
    status_filter: str = Query("", description="Filter by status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=10, le=200),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Paginated list of all LiveSessions for an active test.
    Supports search, sort, and status filtering.
    """
    query = db.query(LiveSession).options(
        joinedload(LiveSession.user)
    ).filter(LiveSession.test_id == test_id)

    # Status filter
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]
        if statuses:
            query = query.filter(LiveSession.status.in_(statuses))

    # Search by user name or email
    if search:
        query = query.join(User).filter(
            (User.full_name.ilike(f"%{search}%")) |
            (User.email.ilike(f"%{search}%"))
        )

    # Total count before pagination
    total = query.count()

    # Sort
    sort_columns = {
        "risk_score": LiveSession.risk_score,
        "time_remaining": LiveSession.remaining_seconds,
        "questions_attempted": LiveSession.questions_attempted,
        "accuracy": LiveSession.accuracy_pct,
        "status": LiveSession.status,
        "connected_at": LiveSession.connected_at,
        "tab_switch_count": LiveSession.tab_switch_count,
    }
    sort_col = sort_columns.get(sort_by, LiveSession.risk_score)
    if sort_order == "asc":
        query = query.order_by(sort_col.asc())
    else:
        query = query.order_by(sort_col.desc())

    # Paginate
    offset = (page - 1) * page_size
    sessions = query.offset(offset).limit(page_size).all()

    candidates = [build_candidate_state_from_session(s) for s in sessions]

    return {
        "candidates": candidates,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


@router.get("/tests/{test_id}/live/stats")
def get_live_stats(
    test_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Aggregate statistics for the live monitoring dashboard.
    """
    sessions = db.query(LiveSession).filter(LiveSession.test_id == test_id).all()

    total = len(sessions)
    active = sum(1 for s in sessions if s.status == "active")
    idle = sum(1 for s in sessions if s.status == "idle")
    disconnected = sum(1 for s in sessions if s.status == "disconnected")
    submitted = sum(1 for s in sessions if s.status in ("submitted", "auto_submitted"))
    not_started = sum(1 for s in sessions if s.status == "not_started")
    flagged = sum(1 for s in sessions if s.is_flagged)
    high_risk = sum(1 for s in sessions if (s.risk_score or 0) >= 50)
    medium_risk = sum(1 for s in sessions if 20 <= (s.risk_score or 0) < 50)

    avg_progress = 0
    avg_accuracy = 0
    if total > 0:
        total_attempted = sum(s.questions_attempted or 0 for s in sessions)
        total_questions = sum(s.total_questions or 0 for s in sessions)
        avg_progress = round((total_attempted / total_questions * 100), 1) if total_questions > 0 else 0

        accuracies = [s.accuracy_pct or 0 for s in sessions if (s.questions_attempted or 0) > 0]
        avg_accuracy = round(sum(accuracies) / len(accuracies), 1) if accuracies else 0

    return {
        "total_candidates": total,
        "active": active,
        "idle": idle,
        "disconnected": disconnected,
        "submitted": submitted,
        "not_started": not_started,
        "flagged": flagged,
        "high_risk": high_risk,
        "medium_risk": medium_risk,
        "avg_progress": avg_progress,
        "avg_accuracy": avg_accuracy,
    }


@router.get("/tests/{test_id}/live/candidate/{session_id}")
def get_candidate_detail(
    test_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Detailed view of a single candidate, including their event timeline
    and suspicious flags.
    """
    session = db.query(LiveSession).options(
        joinedload(LiveSession.user),
        joinedload(LiveSession.suspicious_flags),
        joinedload(LiveSession.admin_actions),
    ).filter(
        LiveSession.id == session_id,
        LiveSession.test_id == test_id,
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Get recent events (last 100)
    events = db.query(ActivityEvent).filter(
        ActivityEvent.session_id == session_id
    ).order_by(ActivityEvent.timestamp.desc()).limit(100).all()

    state = build_candidate_state_from_session(session)

    state["events"] = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "question_id": e.question_id,
            "payload": e.payload,
            "timestamp": e.timestamp.isoformat() if e.timestamp else None,
        }
        for e in reversed(events)
    ]

    state["suspicious_flags"] = [
        {
            "id": f.id,
            "rule_name": f.rule_name,
            "severity": f.severity,
            "details": f.details,
            "detected_at": f.detected_at.isoformat() if f.detected_at else None,
        }
        for f in session.suspicious_flags
    ]

    state["admin_actions"] = [
        {
            "id": a.id,
            "action_type": a.action_type,
            "admin_email": a.admin_email,
            "notes": a.notes,
            "timestamp": a.timestamp.isoformat() if a.timestamp else None,
        }
        for a in session.admin_actions
    ]

    state["answer_state"] = session.answer_state or {}
    state["navigation_pattern"] = session.navigation_pattern or []

    return state


@router.post("/tests/{test_id}/live/candidate/{session_id}/flag")
def flag_candidate(
    test_id: int,
    session_id: int,
    req: FlagRequest,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Flag a candidate."""
    session = db.query(LiveSession).filter(
        LiveSession.id == session_id,
        LiveSession.test_id == test_id,
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    session.is_flagged = True
    session.flag_reason = req.notes or "Flagged by admin"

    action = AdminActionModel(
        session_id=session.id,
        admin_email=admin_email,
        action_type="FLAG",
        notes=req.notes,
    )
    db.add(action)
    db.commit()

    return {"message": "Candidate flagged", "session_id": session_id}


@router.post("/tests/{test_id}/live/candidate/{session_id}/warn")
def warn_candidate(
    test_id: int,
    session_id: int,
    req: WarningRequest,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Send a warning to a candidate."""
    session = db.query(LiveSession).filter(
        LiveSession.id == session_id,
        LiveSession.test_id == test_id,
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    action = AdminActionModel(
        session_id=session.id,
        admin_email=admin_email,
        action_type="SEND_WARNING",
        notes=req.message,
    )
    db.add(action)
    db.commit()

    # The actual WebSocket warning is sent via the admin WS endpoint
    return {"message": "Warning recorded", "session_id": session_id}


@router.post("/tests/{test_id}/live/candidate/{session_id}/force-submit")
def force_submit_candidate(
    test_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Force submit a candidate's test."""
    session = db.query(LiveSession).filter(
        LiveSession.id == session_id,
        LiveSession.test_id == test_id,
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    session.status = "auto_submitted"

    action = AdminActionModel(
        session_id=session.id,
        admin_email=admin_email,
        action_type="FORCE_SUBMIT",
        notes="Force submitted by admin",
    )
    db.add(action)
    db.commit()

    return {"message": "Test force-submitted", "session_id": session_id}


@router.post("/tests/{test_id}/live/candidate/{session_id}/notes")
def add_candidate_note(
    test_id: int,
    session_id: int,
    req: NoteRequest,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Add a violation note to a candidate."""
    session = db.query(LiveSession).filter(
        LiveSession.id == session_id,
        LiveSession.test_id == test_id,
    ).first()

    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    action = AdminActionModel(
        session_id=session.id,
        admin_email=admin_email,
        action_type="ADD_NOTE",
        notes=req.notes,
    )
    db.add(action)
    db.commit()

    return {"message": "Note added", "session_id": session_id}


# ──────────────────────────────────────────────
# Tutorial Tracking (watch time/%, quiz engagement, performance score)
# ──────────────────────────────────────────────

from sqlalchemy import func as sa_func

# Performance score = how honestly/thoroughly the user consumed the tutorials:
#   60% average watch percentage across all tutorials
#   20% quiz participation (answered instead of skipped, over quiz-enabled tutorials)
#   20% quiz accuracy (correct answers over questions answered)
# If a district has no quiz-enabled tutorials the score is just the watch average.
PERF_WEIGHT_WATCH = 0.6
PERF_WEIGHT_PARTICIPATION = 0.2
PERF_WEIGHT_ACCURACY = 0.2


def _district_stage_tutorials(db: Session, slug: str) -> List[tuple]:
    """[(stage, tutorial), ...] for a district, in phase + tutorial order."""
    out = []
    for stage in _district_stages(db, slug):
        tutorials = db.query(Tutorial).filter(
            Tutorial.stage_id == stage.id
        ).order_by(Tutorial.order_index).all()
        out.extend((stage, t) for t in tutorials)
    return out


def _performance_score(avg_watch_pct: float, participation_pct: float,
                       accuracy_pct: float, has_quizzes: bool) -> float:
    if not has_quizzes:
        return round(avg_watch_pct, 1)
    return round(
        PERF_WEIGHT_WATCH * avg_watch_pct
        + PERF_WEIGHT_PARTICIPATION * participation_pct
        + PERF_WEIGHT_ACCURACY * accuracy_pct,
        1,
    )


def _build_tutorial_tracking(db: Session, pd: ProgramDistrict) -> tuple:
    """(tutorials_meta, user_rows) powering /tutorial-tracking and /results."""
    stage_tutorials = _district_stage_tutorials(db, pd.slug)
    tutorial_ids = [t.id for _, t in stage_tutorials]

    quiz_counts: Dict[int, int] = {}
    if tutorial_ids:
        quiz_counts = dict(
            db.query(TutorialQuestion.tutorial_id, sa_func.count(TutorialQuestion.id))
            .filter(TutorialQuestion.tutorial_id.in_(tutorial_ids))
            .group_by(TutorialQuestion.tutorial_id)
            .all()
        )

    tutorials_meta = []
    for stage, t in stage_tutorials:
        has_quiz = (
            bool(stage.quiz_enabled) and bool(t.quiz_enabled)
            and quiz_counts.get(t.id, 0) > 0
        )
        tutorials_meta.append({
            "id": t.id,
            "title": t.title,
            "module_number": t.module_number or "",
            "stage_id": stage.id,
            "stage_title": stage.title,
            "stage_order": stage.order_index,
            "duration_minutes": t.duration_minutes or 0,
            "quiz_question_count": quiz_counts.get(t.id, 0),
            "has_quiz": has_quiz,
        })

    # A state project's learners sit in its district projects — count them all.
    users = db.query(User).options(
        joinedload(User.designation_rel), joinedload(User.department_ref),
        joinedload(User.block), joinedload(User.qualification),
        joinedload(User.experience_range), joinedload(User.district_rel),
        joinedload(User.program_district),
    ).filter(
        User.program_district_id.in_(projects.member_project_ids(db, pd)),
        User.is_admin == False,  # noqa: E712
    ).order_by(User.full_name).all()

    monitors = _monitor_names(db, users)

    progress_map: Dict[tuple, UserTutorialProgress] = {}
    if tutorial_ids and users:
        rows = db.query(UserTutorialProgress).filter(
            UserTutorialProgress.tutorial_id.in_(tutorial_ids),
            UserTutorialProgress.user_id.in_([u.id for u in users]),
        ).all()
        progress_map = {(r.user_id, r.tutorial_id): r for r in rows}

    quiz_tutorials = [m for m in tutorials_meta if m["has_quiz"]]

    user_rows = []
    for u in users:
        per_tutorial = {}
        watch_pcts = []
        total_watch_time = 0.0
        completed_count = 0
        quizzes_completed = 0
        quizzes_skipped = 0
        quiz_correct_total = 0.0
        quiz_question_total = 0

        for meta in tutorials_meta:
            p = progress_map.get((u.id, meta["id"]))
            watch_pct = round(p.watch_pct, 1) if p else 0.0
            watch_pcts.append(watch_pct)
            total_watch_time += p.watch_time_seconds if p else 0.0
            if p and p.is_completed:
                completed_count += 1
            quiz_status = p.quiz_status if p else "pending"
            if meta["has_quiz"]:
                if quiz_status == "completed":
                    quizzes_completed += 1
                    quiz_correct_total += p.quiz_score or 0
                    quiz_question_total += p.quiz_total or 0
                elif quiz_status == "skipped":
                    quizzes_skipped += 1
            per_tutorial[str(meta["id"])] = {
                "watch_time_seconds": round(p.watch_time_seconds, 1) if p else 0,
                "watch_pct": watch_pct,
                "is_completed": bool(p and p.is_completed),
                "completed_at": p.completed_at.isoformat() if p and p.completed_at else None,
                "quiz_status": quiz_status if meta["has_quiz"] else "n/a",
                "quiz_score": p.quiz_score if p else None,
                "quiz_total": p.quiz_total if p else None,
            }

        avg_watch_pct = round(sum(watch_pcts) / len(watch_pcts), 1) if watch_pcts else 0.0
        participation_pct = (
            round(quizzes_completed / len(quiz_tutorials) * 100, 1) if quiz_tutorials else 0.0
        )
        accuracy_pct = (
            round(quiz_correct_total / quiz_question_total * 100, 1) if quiz_question_total else 0.0
        )

        user_rows.append({
            "user_id": u.id,
            "name": u.full_name or u.email,
            "email": u.email,
            "profile": _learner_profile(u, monitors),
            "tutorials": per_tutorial,
            "summary": {
                "tutorials_completed": completed_count,
                "total_tutorials": len(tutorials_meta),
                "avg_watch_pct": avg_watch_pct,
                "total_watch_time_seconds": round(total_watch_time, 1),
                "quizzes_completed": quizzes_completed,
                "quizzes_skipped": quizzes_skipped,
                "quizzes_pending": max(0, len(quiz_tutorials) - quizzes_completed - quizzes_skipped),
                "quiz_participation_pct": participation_pct,
                "quiz_accuracy_pct": accuracy_pct,
                "performance_score": _performance_score(
                    avg_watch_pct, participation_pct, accuracy_pct, bool(quiz_tutorials)
                ),
            },
        })

    return tutorials_meta, user_rows


@router.get("/tutorial-tracking")
def get_tutorial_tracking(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Per-user tutorial engagement for a district: watch time, watch %, quiz
    results (or skipped), and the composite performance score.
    """
    pd = _get_district_or_404(db, district)
    tutorials_meta, user_rows = _build_tutorial_tracking(db, pd)
    return {
        "district": pd.slug,
        "district_name": pd.name,
        "tutorials": tutorials_meta,
        "users": user_rows,
    }


# ──────────────────────────────────────────────
# Live Monitoring Report Export
# ──────────────────────────────────────────────

@router.get("/tests/{test_id}/live/export")
@limiter.limit(lambda: settings.RATE_LIMIT_EXPORT, key_func=principal_key)
def export_live_report(
    request: Request,
    test_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Full performance + anti-cheat report for every candidate session of a test.
    Returns JSON rows; the admin UI turns them into a styled Excel sheet.
    """
    test = db.query(Test).filter(Test.id == test_id).first()
    if not test:
        raise HTTPException(status_code=404, detail="Test not found")

    sessions = db.query(LiveSession).options(
        joinedload(LiveSession.user),
        joinedload(LiveSession.suspicious_flags),
    ).filter(LiveSession.test_id == test_id).order_by(LiveSession.risk_score.desc()).all()

    attempt_ids = [s.attempt_id for s in sessions]
    attempts = {
        a.id: a for a in db.query(TestAttempt).filter(TestAttempt.id.in_(attempt_ids)).all()
    } if attempt_ids else {}

    rows = []
    for s in sessions:
        att = attempts.get(s.attempt_id)
        rows.append({
            "candidate_name": s.user.full_name if s.user else f"User {s.user_id}",
            "email": s.user.email if s.user else "",
            "status": s.status,
            "ip_address": s.ip_address or "",
            "connected_at": s.connected_at.isoformat() if s.connected_at else None,
            "questions_attempted": s.questions_attempted or 0,
            "total_questions": s.total_questions or 0,
            "correct_answers": s.correct_answers or 0,
            "wrong_answers": s.wrong_answers or 0,
            "accuracy_pct": s.accuracy_pct or 0,
            "time_spent_seconds": s.time_spent_seconds or 0,
            "avg_time_per_question_ms": s.avg_time_per_question_ms or 0,
            "fastest_question_ms": s.fastest_question_ms,
            "slowest_question_ms": s.slowest_question_ms,
            "tab_switch_count": s.tab_switch_count or 0,
            "fullscreen_exit_count": s.fullscreen_exit_count or 0,
            "window_blur_count": s.window_blur_count or 0,
            "copy_paste_count": s.copy_paste_count or 0,
            "question_switch_count": s.question_switch_count or 0,
            "idle_periods": s.idle_periods or 0,
            "risk_score": s.risk_score or 0,
            "is_flagged": bool(s.is_flagged),
            "flag_reason": s.flag_reason or "",
            "suspicious_flags": "; ".join(
                f"{f.rule_name} ({f.severity})" for f in s.suspicious_flags
            ),
            "final_score_pct": att.score if att else None,
            "is_passed": bool(att.is_passed) if att and att.submitted_at else None,
            "submitted_at": att.submitted_at.isoformat() if att and att.submitted_at else None,
        })

    return {
        "test_id": test_id,
        "test_title": test.title,
        "generated_at": datetime.utcnow().isoformat(),
        "rows": rows,
    }


# ──────────────────────────────────────────────
# Results Section (combined table + face-to-face selection)
# ──────────────────────────────────────────────

class FaceToFaceUploadRequest(BaseModel):
    emails: List[str]
    notify: bool = True


FACE_TO_FACE_NOTIFICATION_TITLE = "Selected for Face-to-Face Training"
NOT_SELECTED_NOTIFICATION_TITLE = "Selection result"


class SelectionAnnouncementRequest(BaseModel):
    announce: bool = True
    notify: bool = True


_CADRE_SHORT = {
    "staff nurse": "SN", "asha facilitator": "ASHA-F", "lady supervisor": "LS",
    "medical officer": "MO", "specialist medical officer": "SMO", "pharmacist": "Pharm",
    "lab technician": "LT", "health inspector": "HI", "nutrition counsellor": "NC",
    "data entry operator": "DEO", "programme manager": "PM", "counsellor": "Couns",
    "physiotherapist": "PT", "poshan coordinator": "PC", "district health officer": "DHO",
    "taluk health officer": "THO", "district epidemiologist": "DE",
    "district surveillance officer": "DSO", "district programme officer": "DPO",
    "block health education officer": "BHEO", "health assistant (female)": "HA-F",
    "health assistant (male)": "HA-M", "mphw (male)": "MPHW", "anganwadi supervisor": "AWS",
}


def short_cadre(cadre: Optional[str]) -> Optional[str]:
    """A cadre as people say it: "Anganwadi Worker (AWW)" -> "AWW",
    "Staff Nurse" -> "SN"; one-word cadres (ASHA, ANM) are already short."""
    if not cadre:
        return None
    name = cadre.strip()
    if name.lower() in _CADRE_SHORT:
        return _CADRE_SHORT[name.lower()]
    m = re.search(r"\(([A-Z]{2,8})\)", name)  # an acronym in brackets, not "(Specify)"
    if m:
        return m.group(1)
    head = re.split(r"\s*\(", name)[0].strip()
    return head if len(head) <= 12 else name


def _monitor_names(db: Session, users: List[User]) -> Dict[int, str]:
    """Names of the batch monitors watching these learners, in one query."""
    ids = {u.batch_monitor_id for u in users if u is not None and u.batch_monitor_id}
    return {uid: (name or email) for uid, name, email in
            db.query(User.id, User.full_name, User.email).filter(User.id.in_(ids)).all()} if ids else {}


def _learner_profile(u: Optional[User], monitors: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """Who a learner is and the attributes the Results insights compare them
    by — cadre, department, district, block, experience, schooling, age.

    Mobile is included because the review of 5 Oct 2026 asked that a learner
    be recognisable wherever listed (user ID, mobile, cadre — an email helps
    no one in the field); it reaches admins only, as on the Learners page."""
    if u is None:
        return {}
    exp = u.experience_range
    dept = u.department_ref
    cadre = (u.designation_rel.name if u.designation_rel else None) or u.designation_other or u.role or u.learner_category
    # In a state project the district that matters is the learner's district
    # project (Khasi, West Garo Hills …); elsewhere their home district.
    pd = u.program_district
    district = pd.name if pd is not None and pd.parent_id is not None else (
        (u.district_rel.name if u.district_rel else None) or u.district)
    return {
        "mobile": u.phone,
        "is_batch_monitor": bool(u.is_batch_monitor),
        "batch_monitor_id": u.batch_monitor_id,
        "batch_monitor": (monitors or {}).get(u.batch_monitor_id) if u.batch_monitor_id else None,
        "cadre_short": short_cadre(cadre),
        "district": district,
        "cadre": cadre,
        "department": (dept.name if dept else None) or u.department_other or u.department,
        "block": u.block.name if u.block else None,
        "experience": exp.label if exp else None,
        "experience_order": exp.order_index if exp else None,
        "qualification": u.qualification.qualification_name if u.qualification else None,
        "age": u.age or None,
        "gender": u.gender,
        "internet_workplace": u.internet_workplace,
        "nutrition_training": u.nutrition_training,
        "years_service": u.years_service,
    }


@router.get("/results")
def get_combined_results(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Combined per-user results for a district: tutorial engagement (watch %,
    quizzes, performance score) + every test (score, attempts, anti-cheat
    summary) + flow completion + face-to-face selection status.
    """
    pd = _get_district_or_404(db, district)
    tutorials_meta, user_rows = _build_tutorial_tracking(db, pd)

    stages = _district_stages(db, pd.slug)
    stage_ids = [s.id for s in stages]
    tests = db.query(Test).join(Stage, Test.stage_id == Stage.id).filter(
        Test.stage_id.in_(stage_ids)
    ).order_by(Stage.order_index).all() if stage_ids else []
    test_ids = [t.id for t in tests]

    user_ids = [r["user_id"] for r in user_rows]

    attempts_by_user_test: Dict[tuple, List[TestAttempt]] = {}
    if user_ids and test_ids:
        for att in db.query(TestAttempt).filter(
            TestAttempt.user_id.in_(user_ids),
            TestAttempt.test_id.in_(test_ids),
            TestAttempt.submitted_at.isnot(None),
        ).all():
            attempts_by_user_test.setdefault((att.user_id, att.test_id), []).append(att)

    sessions_by_user_test: Dict[tuple, List[LiveSession]] = {}
    if user_ids and test_ids:
        for s in db.query(LiveSession).filter(
            LiveSession.user_id.in_(user_ids),
            LiveSession.test_id.in_(test_ids),
        ).all():
            sessions_by_user_test.setdefault((s.user_id, s.test_id), []).append(s)

    selections = {
        sel.user_id: sel for sel in db.query(FaceToFaceSelection).filter(
            FaceToFaceSelection.user_id.in_(user_ids)
        ).all()
    } if user_ids else {}

    for row in user_rows:
        uid = row["user_id"]
        tests_out = {}
        all_submitted = True
        for t in tests:
            atts = attempts_by_user_test.get((uid, t.id), [])
            sessions = sessions_by_user_test.get((uid, t.id), [])
            if not atts:
                all_submitted = False
            first = min(atts, key=lambda a: (a.attempt_number or 0, a.id)) if atts else None
            tests_out[str(t.id)] = {
                "attempts_count": len(atts),
                "best_score": max((a.score or 0) for a in atts) if atts else None,
                "first_score": first.score if first else None,
                "passed_first_attempt": bool(first and first.is_passed),
                "is_passed": any(a.is_passed for a in atts),
                "last_submitted_at": max(
                    (a.submitted_at for a in atts), default=None
                ).isoformat() if atts else None,
                "max_risk_score": max((s.risk_score or 0) for s in sessions) if sessions else 0,
                "tab_switches": sum(s.tab_switch_count or 0 for s in sessions),
                "fullscreen_exits": sum(s.fullscreen_exit_count or 0 for s in sessions),
                "copy_paste_events": sum(s.copy_paste_count or 0 for s in sessions),
                "was_flagged": any(s.is_flagged for s in sessions),
            }
        summary = row["summary"]
        completed_flow = (
            summary["tutorials_completed"] == summary["total_tutorials"]
            and summary["total_tutorials"] > 0
            and bool(tests) and all_submitted
        )
        selection = selections.get(uid)
        row["tests"] = tests_out
        row["completed_flow"] = completed_flow
        row["face_to_face"] = {
            "selected": selection is not None,
            "selected_at": selection.selected_at.isoformat() if selection and selection.selected_at else None,
            "notified": bool(selection.notified) if selection else False,
        }

    return {
        "district": pd.slug,
        "district_name": pd.name,
        "tutorials": tutorials_meta,
        "tests": [
            {"id": t.id, "title": t.title, "test_type": t.test_type, "status": t.status,
             "passing_score_pct": t.passing_score_pct, "max_attempts": t.max_attempts}
            for t in tests
        ],
        "users": user_rows,
    }


@router.get("/results/questions")
def get_results_questions(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Question-by-question results for each of a project's tests: how many
    answered each question correctly, how many left it blank, how many chose
    each option (so every wrong answer can be shown), and the question's
    topic and subtopic from the upload sheet.

    Counted on each learner's FIRST submitted attempt — what they knew before
    they had seen the paper. A retake after reading the questions says more
    about memory than about the topic.
    """
    pd = _get_district_or_404(db, district)
    stages = _district_stages(db, pd.slug)
    tests = db.query(Test).join(Stage, Test.stage_id == Stage.id).filter(
        Test.stage_id.in_([s.id for s in stages])
    ).order_by(Stage.order_index).all() if stages else []
    learner_ids = [uid for (uid,) in db.query(User.id).filter(
        User.program_district_id.in_(projects.member_project_ids(db, pd)),
        User.is_admin == False,  # noqa: E712
    ).all()]

    out = []
    for test in tests:
        questions, first, chosen = _first_attempt_answers(db, test, learner_ids)
        rows = []
        writers = len(first)
        for q in questions:
            options = sorted(q.options, key=lambda o: o.label or "")
            correct_ids = {o.id for o in options if o.is_correct}
            answered = {o.id: 0 for o in options}
            for picks in chosen.values():
                for oid in picks.get(q.id, ()):
                    if oid in answered:
                        answered[oid] += 1
            n_correct = sum(1 for picks in chosen.values() if set(picks.get(q.id, ())) & correct_ids)
            n_answered = sum(1 for picks in chosen.values() if picks.get(q.id))
            wrong = [(n, o) for o in options if o.id not in correct_ids for n in [answered[o.id]] if n > 0]
            top_wrong = max(wrong, key=lambda x: x[0]) if wrong else None
            right = next((o for o in options if o.is_correct), None)
            rows.append({
                "id": q.id,
                "number": len(rows) + 1,
                "text": q.text,
                "topic": q.topic or None,
                "subtopic": q.subtopic or None,
                # Every option and how many chose it, so the dashboard can show
                # all the wrong answers, not only the most common one.
                "options": [{"label": o.label, "text": o.text, "count": answered[o.id],
                             "correct": o.id in correct_ids} for o in options],
                "correct_label": right.label if right else None,
                "correct_text": right.text if right else None,
                "writers": writers,
                "correct": n_correct,
                "unanswered": max(0, writers - n_answered),
                "top_wrong_label": top_wrong[1].label if top_wrong else None,
                "top_wrong_text": top_wrong[1].text if top_wrong else None,
                "top_wrong_count": top_wrong[0] if top_wrong else 0,
            })
        # Each learner's first-attempt answers, one entry per question in the
        # order above ("" = left blank): lets the dashboard recount every
        # question for whichever groups are filtered, and compare easy, medium
        # and difficult questions across cadres and blocks.
        label_of = {o.id: (o.label or "") for q in questions for o in q.options}
        answers = {
            str(uid): "|".join("+".join(label_of.get(oid, "") for oid in picks.get(q.id, ())) for q in questions)
            for uid, picks in chosen.items()
        }
        out.append({"test_id": test.id, "writers": writers, "questions": rows, "answers": answers})
    return {"district": pd.slug, "tests": out}


from datetime import timedelta as dt_timedelta, timezone as dt_timezone  # noqa: E402

from app.timeutils import to_utc  # noqa: E402

# Question difficulty by the share who got it right on their first attempt
# (mirrors DIFFICULTY_CUTOFFS in the dashboard): 80%+ easy, below 50% difficult.
DIFFICULTY_EASY_FROM = 80
_IST = dt_timezone(dt_timedelta(hours=5, minutes=30))
DIFFICULTY_MEDIUM_FROM = 50


def _difficulty(correct: int, writers: int) -> str:
    if not writers:
        return ""
    pct = correct * 100 / writers
    return "Easy" if pct >= DIFFICULTY_EASY_FROM else "Medium" if pct >= DIFFICULTY_MEDIUM_FROM else "Difficult"


@router.get("/results/answers.xlsx")
def download_test_answers(
    district: str = Query("jalna", description="District slug"),
    test_id: Optional[int] = Query(None, description="One test only"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """The raw test data in one workbook (review of 5 Oct 2026): for each test,
    learners down the rows and questions across — the answer each picked on
    their first attempt, and the same grid scored 1/0 — plus a question
    reference sheet (correct answer, every wrong answer, how many chose it,
    easy / medium / difficult). Everything the dashboard's question analysis
    is built from, ready for Excel or any other tool."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    pd = _get_district_or_404(db, district)
    stages = _district_stages(db, pd.slug)
    q = db.query(Test).join(Stage, Test.stage_id == Stage.id).filter(
        Test.stage_id.in_([st.id for st in stages])) if stages else None
    tests = q.order_by(Stage.order_index).all() if q is not None else []
    if test_id is not None:
        tests = [t for t in tests if t.id == test_id]
        if not tests:
            raise HTTPException(status_code=404, detail="Test not found in this project")

    learners = db.query(User).options(
        joinedload(User.designation_rel), joinedload(User.department_ref), joinedload(User.block),
        joinedload(User.district_rel), joinedload(User.program_district),
    ).filter(
        User.program_district_id.in_(projects.member_project_ids(db, pd)),
        User.is_admin == False,  # noqa: E712
    ).order_by(User.full_name).all()
    by_id = {u.id: u for u in learners}

    wb = Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1F2937")
    green = PatternFill("solid", fgColor="DCFCE7")
    red = PatternFill("solid", fgColor="FEE2E2")

    readme = wb.active
    readme.title = "Read me"
    for row in (
        ["EduPoshan — test answers", f"{pd.name} · {datetime.now(_IST).strftime('%d %b %Y %H:%M')} IST"],
        [],
        ["Answers", "One row per learner who wrote the test, one column per question: the option they picked on their FIRST attempt (blank = left unanswered)."],
        ["Scored", "The same grid marked 1 = right, 0 = wrong, blank = unanswered. Sum a row for the learner's first-attempt marks; average a column for the question's % right."],
        ["Questions", "The reference sheet: each question, its correct answer, every option with how many chose it, % right and its difficulty."],
        ["Difficulty", f"Easy: {DIFFICULTY_EASY_FROM}%+ answered right · Medium: {DIFFICULTY_MEDIUM_FROM}–{DIFFICULTY_EASY_FROM - 1}% · Difficult: below {DIFFICULTY_MEDIUM_FROM}%."],
        ["Why first attempt", "A retake after seeing the paper measures memory of the questions, not knowledge of the topic."],
    ):
        readme.append(row)
    readme["A1"].font = Font(bold=True, size=14)
    readme.column_dimensions["A"].width = 20
    readme.column_dimensions["B"].width = 120

    def header(ws, cols):
        ws.append(cols)
        for c in ws[1]:
            c.font = head_font
            c.fill = head_fill
            c.alignment = Alignment(wrap_text=True, vertical="center")

    id_cols = ["User ID", "Learner", "Mobile", "Cadre", "Department", "Block", "District",
               "Submitted (first attempt)", "First attempt score %", "Best score %", "Attempts"]

    for test in tests:
        questions, first, chosen = _first_attempt_answers(db, test, list(by_id))
        label = {"formative": "Formative", "screening": "Screening"}.get(test.test_type or "", test.title)[:20]
        attempts = {}
        for att in db.query(TestAttempt).filter(
                TestAttempt.test_id == test.id, TestAttempt.submitted_at.isnot(None),
                TestAttempt.user_id.in_(list(first))).all():
            attempts.setdefault(att.user_id, []).append(att)
        att_by_id = {a.id: a for rows in attempts.values() for a in rows}
        correct_of = {q.id: {o.id for o in q.options if o.is_correct} for q in questions}
        label_of = {o.id: (o.label or "") for q in questions for o in q.options}

        ans = wb.create_sheet(f"{label} – answers"[:31])
        scored = wb.create_sheet(f"{label} – scored"[:31])
        qcols = [f"Q{i}" for i in range(1, len(questions) + 1)]
        header(ans, id_cols + qcols)
        header(scored, id_cols + qcols + ["Total right", "Out of"])
        for uid in sorted(first, key=lambda x: ((by_id[x].full_name or "").lower(), x)):
            u = by_id[uid]
            prof = _learner_profile(u)
            att = att_by_id.get(first[uid])
            mine = attempts.get(uid, [])
            ident = [uid, u.full_name or u.email, prof.get("mobile") or "", prof.get("cadre") or "",
                     prof.get("department") or "", prof.get("block") or "", prof.get("district") or "",
                     to_utc(att.submitted_at).astimezone(_IST).strftime("%d/%m/%Y %H:%M") if att and att.submitted_at else "",
                     round(att.score or 0, 1) if att else "", round(max((a.score or 0) for a in mine), 1) if mine else "",
                     len(mine)]
            picks = chosen.get(uid, {})
            ans.append(ident + ["+".join(label_of.get(o, "") for o in picks.get(q.id, ())) for q in questions])
            marks = [("" if not picks.get(q.id) else (1 if set(picks[q.id]) & correct_of[q.id] else 0)) for q in questions]
            scored.append(ident + marks + [sum(m for m in marks if m != ""), len(questions)])
            r = scored.max_row
            for j, m in enumerate(marks, start=len(id_cols) + 1):
                if m != "":
                    scored.cell(r, j).fill = green if m == 1 else red
        for ws in (ans, scored):
            ws.freeze_panes = ws.cell(2, 3)
            for j, w in enumerate([9, 26, 13, 22, 26, 16, 16, 18, 12, 12, 9], start=1):
                ws.column_dimensions[get_column_letter(j)].width = w
            ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{max(1, ws.max_row)}"

        ref = wb.create_sheet(f"{label} – questions"[:31])
        max_opts = max((len(q.options) for q in questions), default=0)
        opt_cols = []
        for k in range(max_opts):
            opt_cols += [f"Option {k + 1}", f"Option {k + 1} chosen by"]
        header(ref, ["Q", "Question", "Topic", "Subtopic", "Correct answer", "Wrote", "Right", "% right",
                     "Left blank", "Difficulty"] + opt_cols)
        writers = len(first)
        for i, q in enumerate(questions, start=1):
            right = sum(1 for picks in chosen.values() if set(picks.get(q.id, ())) & correct_of[q.id])
            blank = sum(1 for picks in chosen.values() if not picks.get(q.id))
            correct = next((o for o in q.options if o.is_correct), None)
            opts = []
            for o in sorted(q.options, key=lambda o: o.label or ""):
                n = sum(1 for picks in chosen.values() if o.id in picks.get(q.id, ()))
                opts += [f"{o.label}. {o.text}{'  ✓' if o.is_correct else ''}", n]
            ref.append([f"Q{i}", q.text, q.topic or "", q.subtopic or "",
                        f"{correct.label}. {correct.text}" if correct else "", writers, right,
                        round(right * 100 / writers, 1) if writers else "", blank,
                        _difficulty(right, writers)] + opts)
        for j, w in enumerate([6, 60, 18, 18, 36, 8, 8, 9, 10, 11], start=1):
            ref.column_dimensions[get_column_letter(j)].width = w
        for row in ref.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ref.freeze_panes = "C2"
        ref.auto_filter.ref = f"A1:{get_column_letter(ref.max_column)}{max(1, ref.max_row)}"

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    suffix = f"_{tests[0].test_type or tests[0].id}" if test_id is not None and tests else ""
    filename = f"test_answers_{pd.slug}{suffix}_{datetime.now(_IST).strftime('%d%m%y')}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _first_attempt_answers(db: Session, test: Test, learner_ids: List[int]):
    """(questions in paper order, {user: first submitted attempt id},
    {user: {question id: [option ids picked]}}) for one test.

    Everything here is counted on a learner's FIRST submitted attempt — what
    they knew before they had seen the paper; a retake after reading the
    questions says more about memory than about the topic."""
    questions = db.query(Question).options(selectinload(Question.options)).filter(
        Question.test_id == test.id).order_by(Question.order_index, Question.id).all()
    first: Dict[int, int] = {}
    if learner_ids:
        for att_id, uid in (
            db.query(TestAttempt.id, TestAttempt.user_id)
            .filter(TestAttempt.test_id == test.id, TestAttempt.submitted_at.isnot(None),
                    TestAttempt.user_id.in_(learner_ids))
            .order_by(TestAttempt.user_id, TestAttempt.attempt_number, TestAttempt.id).all()
        ):
            first.setdefault(uid, att_id)
    user_of = {att: uid for uid, att in first.items()}
    chosen: Dict[int, Dict[int, List[int]]] = {uid: {} for uid in first}
    attempt_ids = list(user_of)
    for i in range(0, len(attempt_ids), 1000):
        for att_id, qid, oid in (
            db.query(TestAnswer.attempt_id, TestAnswer.question_id, TestAnswer.selected_option_id)
            .filter(TestAnswer.attempt_id.in_(attempt_ids[i:i + 1000]),
                    TestAnswer.selected_option_id.isnot(None)).all()
        ):
            chosen[user_of[att_id]].setdefault(qid, []).append(oid)
    return questions, first, chosen


@router.get("/results/face-to-face")
def list_face_to_face_selections(
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Users currently selected for face-to-face training in a district."""
    pd = _get_district_or_404(db, district)
    selections = db.query(FaceToFaceSelection).join(
        User, FaceToFaceSelection.user_id == User.id
    ).options(
        joinedload(FaceToFaceSelection.user).joinedload(User.designation_rel),
        joinedload(FaceToFaceSelection.user).joinedload(User.program_district),
        joinedload(FaceToFaceSelection.user).joinedload(User.district_rel),
    ).filter(
        User.program_district_id.in_(projects.member_project_ids(db, pd)),
    ).order_by(FaceToFaceSelection.selected_at).all()
    monitors = _monitor_names(db, [sel.user for sel in selections])
    return [
        {
            "user_id": sel.user_id,
            "name": sel.user.full_name or sel.user.email,
            "email": sel.user.email,
            "profile": _learner_profile(sel.user, monitors),
            "uploaded_by": sel.uploaded_by,
            "notified": sel.notified,
            "selected_at": sel.selected_at.isoformat() if sel.selected_at else None,
            # The F2F batch the learner trained in (its last day starts their
            # MASD follow-up); assigned on this page or the MASD dashboard.
            "batch_id": sel.batch_id,
            "batch": sel.batch.name if sel.batch else None,
            "training_end": sel.batch.end_date.isoformat() if sel.batch else None,
        }
        for sel in selections
    ]


@router.post("/results/face-to-face/upload")
def upload_face_to_face_selection(
    payload: FaceToFaceUploadRequest,
    district: str = Query("jalna", description="District slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """
    Register the admin-uploaded list of users selected for face-to-face
    training (the Excel sheet is parsed to emails client-side) and notify each
    newly selected user to await further instructions.
    """
    pd = _get_district_or_404(db, district)
    district_users = db.query(User).filter(
        User.program_district_id.in_(projects.member_project_ids(db, pd))).all()
    by_email = {u.email.lower(): u for u in district_users}

    seen = set()
    matched, unmatched, already_selected = [], [], []
    for raw in payload.emails:
        email = (raw or "").strip().lower()
        if not email or email in seen:
            continue
        seen.add(email)
        user = by_email.get(email)
        if not user:
            unmatched.append(email)
            continue
        existing = db.query(FaceToFaceSelection).filter(
            FaceToFaceSelection.user_id == user.id
        ).first()
        if existing:
            # A selection may linger from a district the user was previously in.
            # Re-home it to the current district (and notify if not yet notified)
            # rather than reporting a confusing "already selected".
            if existing.program_district_id != pd.id:
                existing.program_district_id = pd.id
                existing.uploaded_by = admin_email
                if payload.notify and not existing.notified:
                    existing.notified = True
                    create_notification(
                        db,
                        user.id,
                        FACE_TO_FACE_NOTIFICATION_TITLE,
                        (
                            "Congratulations! You have been selected for the face-to-face "
                            "training. Please await further instructions."
                        ),
                        link="/dashboard", category="training",
                    )
                    matched.append(email)
                    continue
            already_selected.append(email)
            continue
        db.add(FaceToFaceSelection(
            user_id=user.id,
            program_district_id=pd.id,
            uploaded_by=admin_email,
            notified=payload.notify,
        ))
        if payload.notify:
            create_notification(
                db,
                user.id,
                FACE_TO_FACE_NOTIFICATION_TITLE,
                (
                    "Congratulations! You have been selected for the face-to-face "
                    "training. Please await further instructions."
                ),
                link="/dashboard", category="training",
            )
        matched.append(email)
    db.commit()

    return {
        "matched": matched,
        "unmatched": unmatched,
        "already_selected": already_selected,
        "notified_count": len(matched) if payload.notify else 0,
    }


def _finished_not_selected(db: Session, pd) -> List[User]:
    """Learners of the project who finished every video and test and are not
    on the face-to-face selection list."""
    from app.flow import is_awaiting_results

    selected = {uid for (uid,) in db.query(FaceToFaceSelection.user_id)}
    learners = db.query(User).filter(User.program_district_id.in_(projects.member_project_ids(db, pd))).all()
    return [u for u in learners if u.id not in selected and is_awaiting_results(db, u)]


@router.get("/results/face-to-face/announcement")
def get_selection_announcement(
    district: str = Query(..., description="Project slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Whether the project's face-to-face selection has been announced
    (review of 19 Oct 2026), and how many learners finished but are not on
    the list — they wait for the result until it is, and are told they were
    not selected once it is."""
    pd = _get_district_or_404(db, district)
    return {"announced_at": pd.selection_announced_at.isoformat() if pd.selection_announced_at else None,
            "finished_not_selected": len(_finished_not_selected(db, pd))}


@router.post("/results/face-to-face/announcement")
def set_selection_announcement(
    payload: SelectionAnnouncementRequest,
    district: str = Query(..., description="Project slug"),
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Announce the selection to the whole project, or take it back. On
    announcing, every learner who finished but is not selected is told (the
    selected ones were told when their names were uploaded)."""
    pd = _get_district_or_404(db, district)
    told = 0
    if payload.announce:
        pd.selection_announced_at = datetime.now(dt_timezone.utc)
        if payload.notify:
            for user in _finished_not_selected(db, pd):
                create_notification(
                    db, user.id, NOT_SELECTED_NOTIFICATION_TITLE,
                    ("Thank you for completing the training and the tests. You were not selected for the "
                     "face-to-face training this time. The videos stay open for you to revise."),
                    link="/dashboard", category="training",
                )
                told += 1
    else:
        pd.selection_announced_at = None
    db.commit()
    return {"announced_at": pd.selection_announced_at.isoformat() if pd.selection_announced_at else None,
            "notified": told}


@router.delete("/results/face-to-face/{user_id}")
def remove_face_to_face_selection(
    user_id: int,
    db: Session = Depends(get_db),
    admin_email: str = Depends(get_admin_email),
):
    """Remove a user from the face-to-face selection list."""
    selection = db.query(FaceToFaceSelection).filter(
        FaceToFaceSelection.user_id == user_id
    ).first()
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")
    db.delete(selection)
    db.commit()
    return {"message": "Selection removed", "user_id": user_id}

