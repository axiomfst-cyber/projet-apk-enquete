from __future__ import annotations

import csv
import hmac
import io
import json
import math
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Generator

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, UniqueConstraint, create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BASE_DIR.parent
WEB_DIR = PROJECT_DIR / "www"
load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./enquete_locative.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://") and "+psycopg" not in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
JWT_SECRET = os.getenv("JWT_SECRET", "")
ADMIN_BOOTSTRAP_TOKEN = os.getenv("ADMIN_BOOTSTRAP_TOKEN", "")
TOKEN_DAYS = max(1, min(int(os.getenv("TOKEN_DAYS", "30")), 90))
ENVIRONMENT = os.getenv("ENVIRONMENT", "production").lower()
if ENVIRONMENT == "production" and (len(JWT_SECRET) < 32 or len(ADMIN_BOOTSTRAP_TOKEN) < 32):
    raise RuntimeError("JWT_SECRET et ADMIN_BOOTSTRAP_TOKEN doivent être des secrets aléatoires d'au moins 32 caractères.")
if not JWT_SECRET:
    JWT_SECRET = "local-development-only-" + secrets.token_urlsafe(32)
if not ADMIN_BOOTSTRAP_TOKEN:
    ADMIN_BOOTSTRAP_TOKEN = secrets.token_urlsafe(32)

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(20), default="enumerator", index=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    enumerator: Mapped["Enumerator | None"] = relationship(back_populates="user", uselist=False)


class Enumerator(Base):
    __tablename__ = "enumerators"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    code: Mapped[str] = mapped_column(String(4), unique=True, index=True)
    user: Mapped[User] = relationship(back_populates="enumerator")


class Survey(Base):
    __tablename__ = "surveys"
    __table_args__ = (UniqueConstraint("local_uid", name="uq_survey_local_uid"), Index("ix_surveys_status_updated", "status", "updated_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    uid: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuid.uuid4()), index=True)
    local_uid: Mapped[str] = mapped_column(String(80), index=True)
    local_id: Mapped[str] = mapped_column(String(80), index=True)
    enumerator_id: Mapped[int] = mapped_column(ForeignKey("enumerators.id", ondelete="RESTRICT"), index=True)
    enumerator_code: Mapped[str] = mapped_column(String(4), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    commune: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    quartier: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    gps_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class LoginInput(BaseModel):
    code: str = Field(pattern=r"^(?:E(?:[1-9]|10)|COORDINATEUR)$")
    password: str = Field(min_length=1, max_length=200)


class PasswordInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=12, max_length=200)


class BootstrapInput(BaseModel):
    code: str = Field(pattern=r"^(?:E(?:[1-9]|10)|COORDINATEUR)$")
    password: str = Field(min_length=12, max_length=200)
    active: bool = True


class SurveyInput(BaseModel):
    model_config = ConfigDict(extra="allow")
    uid: str = Field(min_length=1, max_length=80)
    id: str = Field(min_length=1, max_length=80)
    status: str = Field(pattern=r"^(?:brouillon|terminee|refus)$")
    createdAt: datetime
    updatedAt: datetime
    completedAt: datetime | None = None
    answers: dict[str, Any] = Field(default_factory=dict)
    gps: dict[str, Any] | None = None
    segment: str | None = Field(default=None, max_length=120)
    server_version: int | None = Field(default=None, ge=1)


class SyncInput(BaseModel):
    surveys: list[SurveyInput] = Field(min_length=1, max_length=100)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _hash_password(password: str) -> str:
    return password_hasher.hash(password)


def _verify_password(password: str, encoded: str) -> bool:
    try:
        return password_hasher.verify(encoded, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError, ValueError, TypeError):
        return False


def _admin(x_admin_key: str | None = Header(default=None)) -> None:
    if not x_admin_key or not hmac.compare_digest(x_admin_key, ADMIN_BOOTSTRAP_TOKEN):
        raise HTTPException(status_code=401, detail="Clé administrateur invalide.")


def _current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentification requise.")
    try:
        claims = jwt.decode(authorization[7:], JWT_SECRET, algorithms=["HS256"])
        user = db.get(User, int(claims["sub"]))
        if not user or not user.active or user.token_version != int(claims.get("ver", -1)):
            raise HTTPException(status_code=401, detail="Session expirée ou révoquée.")
        return user
    except HTTPException:
        raise
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Session expirée ou invalide.")


def _coordinator(user: User = Depends(_current_user)) -> User:
    if user.role != "coordinator":
        raise HTTPException(status_code=403, detail="Accès réservé au coordinateur.")
    return user


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _location_values(answers: dict[str, Any]) -> tuple[str | None, str | None]:
    # Questionnaire version 1 stores commune and quartier under q2/h1 and q3.
    commune = answers.get("q2") or answers.get("h1")
    quartier = answers.get("q3")
    return (str(commune)[:120] if commune else None, str(quartier)[:160] if quartier else None)


def _serialize_survey(row: Survey) -> dict[str, Any]:
    item = dict(row.payload)
    item.update({"uid": row.local_uid, "id": row.local_id, "enq": row.enumerator_code,
                 "status": row.status, "serverVersion": row.version,
                 "syncedAt": row.synced_at.isoformat(),
                 "gps": item.get("gps") or ({"lat": row.latitude, "lng": row.longitude, "acc": row.gps_accuracy} if row.latitude is not None else None)})
    return item


def _survey_query(db: Session, user: User, enumerator: str | None = None, status: str | None = None,
                  commune: str | None = None, quartier: str | None = None, search: str | None = None):
    query = select(Survey)
    if user.role != "coordinator":
        if not user.enumerator:
            return query.where(Survey.id == -1)
        query = query.where(Survey.enumerator_id == user.enumerator.id)
    elif enumerator:
        query = query.where(Survey.enumerator_code == enumerator)
    if status:
        query = query.where(Survey.status == status)
    if commune:
        query = query.where(Survey.commune.ilike(f"%{commune}%"))
    if quartier:
        query = query.where(Survey.quartier.ilike(f"%{quartier}%"))
    if search:
        query = query.where(Survey.local_id.ilike(f"%{search}%"))
    return query


app = FastAPI(title="Enquête locative – API", version="2.0.0",
              docs_url="/docs" if ENVIRONMENT != "production" else None,
              redoc_url="/redoc" if ENVIRONMENT != "production" else None,
              openapi_url="/openapi.json" if ENVIRONMENT != "production" else None)
origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type", "X-Admin-Key"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok", "database": "ok", "utc": datetime.now(timezone.utc).isoformat()}


@app.post("/api/auth/login")
def login(data: LoginInput, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.code == data.code))
    if not user or not user.active or not _verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Identifiant ou mot de passe incorrect.")
    expires = datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS)
    token = jwt.encode({"sub": str(user.id), "role": user.role, "ver": user.token_version, "exp": expires}, JWT_SECRET, algorithm="HS256")
    return {"access_token": token, "token_type": "bearer", "expires_at": expires.isoformat(), "code": user.code, "role": user.role}


@app.get("/api/auth/me")
def auth_me(user: User = Depends(_current_user)):
    return {"id": user.id, "code": user.code, "role": user.role}


@app.post("/api/auth/change-password")
def change_password(data: PasswordInput, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    if not _verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Mot de passe actuel incorrect.")
    user.password_hash = _hash_password(data.new_password)
    user.token_version += 1
    db.commit()
    return {"ok": True, "message": "Mot de passe modifié. Reconnectez-vous."}


@app.post("/api/admin/accounts", dependencies=[Depends(_admin)])
@app.post("/api/admin/enumerators", dependencies=[Depends(_admin)])
def bootstrap_account(data: BootstrapInput, db: Session = Depends(get_db)):
    """Create or reset a single account; the secret is supplied out-of-band."""
    role = "coordinator" if data.code == "COORDINATEUR" else "enumerator"
    user = db.scalar(select(User).where(User.code == data.code))
    if user is None:
        user = User(code=data.code, role=role, password_hash=_hash_password(data.password), active=data.active)
        db.add(user)
        db.flush()
    else:
        user.role, user.password_hash, user.active = role, _hash_password(data.password), data.active
        user.token_version += 1
    if role == "enumerator" and user.enumerator is None:
        db.add(Enumerator(code=data.code, user_id=user.id))
    db.commit()
    return {"code": data.code, "role": role, "active": user.active}


@app.get("/api/enumerators/me")
def enumerator_me(user: User = Depends(_current_user)):
    if user.role != "enumerator":
        raise HTTPException(status_code=403, detail="Ce compte n'est pas un enquêteur.")
    return {"code": user.code, "active": user.active}


@app.get("/api/enumerators")
def enumerators(db: Session = Depends(get_db), _: User = Depends(_coordinator)):
    rows = db.scalars(select(User).where(User.role == "enumerator").order_by(User.code)).all()
    counts = dict(db.execute(select(Survey.enumerator_code, func.count(Survey.id)).group_by(Survey.enumerator_code)).all())
    return [{"code": row.code, "active": row.active, "surveys": counts.get(row.code, 0)} for row in rows]


@app.post("/api/surveys")
def create_survey(data: SurveyInput, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    if user.role != "enumerator" or not user.enumerator:
        raise HTTPException(status_code=403, detail="Un compte enquêteur est requis.")
    row = db.scalar(select(Survey).where(Survey.enumerator_id == user.enumerator.id, Survey.local_uid == data.uid))
    if row:
        raise HTTPException(status_code=409, detail={"message": "Cette fiche existe déjà.", "server_version": row.version})
    return _upsert_survey(data, user, db, require_existing=False)


def _upsert_survey(data: SurveyInput, user: User, db: Session, require_existing: bool = True):
    if user.role != "enumerator" or not user.enumerator:
        raise HTTPException(status_code=403, detail="Un compte enquêteur est requis.")
    row = db.scalar(select(Survey).where(Survey.enumerator_id == user.enumerator.id, Survey.local_uid == data.uid))
    if row is None and require_existing:
        raise HTTPException(status_code=404, detail="Fiche introuvable.")
    if row is not None:
        same_content = (data.status == row.status and data.answers == row.payload.get("answers")
                        and (data.gps or None) == (row.payload.get("gps") or None)
                        and (data.segment or "") == (row.payload.get("segment") or ""))
        if same_content:
            return {"ok": True, "uid": row.local_uid, "id": row.local_id, "server_version": row.version,
                    "synced_at": row.synced_at.isoformat(), "unchanged": True}
        if data.server_version is None or data.server_version != row.version or _as_utc(data.updatedAt) <= _as_utc(row.updated_at):
            raise HTTPException(status_code=409, detail={"message": "Conflit de synchronisation : la copie serveur a changé ou la version locale est ancienne.", "server_version": row.version, "server_updated_at": row.updated_at.isoformat()})
    if row is not None:
        row.version += 1
    else:
        row = Survey(local_uid=data.uid, local_id=data.id, enumerator_id=user.enumerator.id,
                     enumerator_code=user.code, status=data.status, payload={}, version=1,
                     created_at=_as_utc(data.createdAt), updated_at=_as_utc(data.updatedAt), synced_at=datetime.now(timezone.utc))
        db.add(row)
    answers = data.answers
    commune, quartier = _location_values(answers)
    gps = data.gps or {}
    try:
        latitude = float(gps["lat"]) if gps.get("lat") is not None else None
        longitude = float(gps["lng"]) if gps.get("lng") is not None else None
        accuracy = float(gps["acc"]) if gps.get("acc") is not None else None
    except (ValueError, TypeError, KeyError):
        raise HTTPException(status_code=422, detail="Coordonnées GPS invalides.")
    if (latitude is not None and (not math.isfinite(latitude) or not -90 <= latitude <= 90)):
        raise HTTPException(status_code=422, detail="Latitude GPS invalide.")
    if (longitude is not None and (not math.isfinite(longitude) or not -180 <= longitude <= 180)):
        raise HTTPException(status_code=422, detail="Longitude GPS invalide.")
    if (latitude is None) != (longitude is None) or (accuracy is not None and (not math.isfinite(accuracy) or accuracy < 0)):
        raise HTTPException(status_code=422, detail="Latitude, longitude ou précision GPS incohérentes.")
    row.local_id, row.status = data.id, data.status
    row.commune, row.quartier = commune, quartier
    row.latitude, row.longitude, row.gps_accuracy = latitude, longitude, accuracy
    preserved = data.model_dump(mode="json", exclude={"server_version"})
    preserved.update({"uid": data.uid, "id": data.id, "enq": user.code, "status": data.status,
                      "createdAt": _as_utc(data.createdAt).isoformat(), "updatedAt": _as_utc(data.updatedAt).isoformat(),
                      "completedAt": _as_utc(data.completedAt).isoformat() if data.completedAt else None,
                      "segment": data.segment or "", "answers": answers, "gps": data.gps})
    row.payload = preserved
    row.synced_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Identifiant local déjà synchronisé.")
    db.refresh(row)
    return {"ok": True, "uid": row.local_uid, "id": row.local_id, "server_version": row.version, "synced_at": row.synced_at.isoformat()}


@app.put("/api/surveys/{survey_uid}")
def update_survey(survey_uid: str, data: SurveyInput, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    if data.uid != survey_uid:
        raise HTTPException(status_code=422, detail="L'identifiant de fiche ne correspond pas à l'URL.")
    return _upsert_survey(data, user, db)


@app.post("/api/sync")
def sync_batch(data: SyncInput, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    if user.role != "enumerator" or not user.enumerator:
        raise HTTPException(status_code=403, detail="Un compte enquêteur est requis.")
    results, conflicts = [], []
    for item in data.surveys:
        try:
            results.append(_upsert_survey(item, user, db, require_existing=False))
        except HTTPException as exc:
            if exc.status_code == 409:
                conflicts.append({"uid": item.uid, "detail": exc.detail})
            else:
                raise
    return {"ok": not conflicts, "synced": results, "conflicts": conflicts}


@app.get("/api/sync/status")
def sync_status(user: User = Depends(_current_user), db: Session = Depends(get_db)):
    if user.role == "coordinator":
        rows = db.scalars(select(Survey)).all()
    else:
        rows = db.scalars(select(Survey).where(Survey.enumerator_code == user.code)).all()
    return {"records_on_server": len(rows), "last_synced_at": max((row.synced_at for row in rows), default=None),
            "local_pending_and_conflicts": "not visible to the server; shown on the device"}


@app.get("/api/surveys")
def list_surveys(enumerator: str | None = None, status: str | None = None, commune: str | None = None,
                 quartier: str | None = None, search: str | None = None,
                 limit: int = Query(default=500, ge=1, le=2000), offset: int = Query(default=0, ge=0),
                 user: User = Depends(_current_user), db: Session = Depends(get_db)):
    base = _survey_query(db, user, enumerator, status, commune, quartier, search)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    q = base.order_by(Survey.created_at.desc()).limit(limit).offset(offset)
    rows = db.scalars(q).all()
    return {"items": [_serialize_survey(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@app.get("/api/surveys/{survey_uid}")
def get_survey(survey_uid: str, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(Survey).where(Survey.local_uid == survey_uid))
    if not row or (user.role != "coordinator" and row.enumerator_code != user.code):
        raise HTTPException(status_code=404, detail="Fiche introuvable.")
    return _serialize_survey(row)


@app.delete("/api/surveys/{survey_uid}")
def delete_survey(survey_uid: str, user: User = Depends(_current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(Survey).where(Survey.local_uid == survey_uid))
    if not row or (user.role != "coordinator" and row.enumerator_code != user.code):
        raise HTTPException(status_code=404, detail="Fiche introuvable.")
    db.delete(row)
    db.commit()
    return {"ok": True, "deleted": survey_uid}


@app.get("/api/dashboard/stats")
def dashboard_stats(_: User = Depends(_coordinator), db: Session = Depends(get_db)):
    rows = db.scalars(select(Survey)).all()
    return {"total": len(rows), "terminees": sum(row.status == "terminee" for row in rows),
            "brouillons": sum(row.status == "brouillon" for row in rows), "refus": sum(row.status == "refus" for row in rows),
            "avec_gps": sum(row.latitude is not None for row in rows),
            "par_enqueteur": {f"E{i}": sum(row.enumerator_code == f"E{i}" for row in rows) for i in range(1, 11)}}


@app.get("/api/dashboard/enumerators")
def dashboard_enumerators(user: User = Depends(_coordinator), db: Session = Depends(get_db)):
    return enumerators(db=db, _=user)


@app.get("/api/exports/json")
def export_json(enumerator: str | None = None, status: str | None = None, commune: str | None = None,
                quartier: str | None = None, search: str | None = None,
                user: User = Depends(_coordinator), db: Session = Depends(get_db)):
    rows = db.scalars(_survey_query(db, user, enumerator, status, commune, quartier, search).order_by(Survey.created_at)).all()
    return {"type": "enquete-locatif-central-export", "version": 1,
            "exportedAt": datetime.now(timezone.utc).isoformat(), "count": len(rows),
            "fiches": [_serialize_survey(row) for row in rows]}


@app.get("/api/exports/csv")
def export_csv(enumerator: str | None = None, status: str | None = None, commune: str | None = None,
               quartier: str | None = None, search: str | None = None,
               user: User = Depends(_coordinator), db: Session = Depends(get_db)):
    rows = db.scalars(_survey_query(db, user, enumerator, status, commune, quartier, search).order_by(Survey.created_at)).all()
    stream = io.StringIO(newline="")
    answer_keys = sorted({key for row in rows for key in (row.payload.get("answers") or {}).keys()})
    base_fields = ["id", "uid", "enq", "status", "createdAt", "updatedAt", "completedAt", "segment", "commune", "quartier", "latitude", "longitude", "gpsAccuracy"]
    fields = base_fields + ["answers." + key for key in answer_keys]
    writer = csv.DictWriter(stream, fieldnames=fields, delimiter=";", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        item = _serialize_survey(row)
        output = {"id": row.local_id, "uid": row.local_uid, "enq": row.enumerator_code,
                         "status": row.status, "createdAt": item.get("createdAt"), "updatedAt": item.get("updatedAt"),
                         "completedAt": item.get("completedAt"), "segment": item.get("segment"),
                         "commune": row.commune, "quartier": row.quartier,
                         "latitude": row.latitude, "longitude": row.longitude, "gpsAccuracy": row.gps_accuracy}
        output.update({"answers." + key: _csv_safe(item.get("answers", {}).get(key)) for key in answer_keys})
        writer.writerow(output)
    data = "\ufeff" + stream.getvalue()
    return StreamingResponse(iter([data]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=enquete_locative.csv"})


@app.get("/api/admin/stats", dependencies=[Depends(_admin)])
def legacy_admin_stats(db: Session = Depends(get_db)):
    rows = db.scalars(select(Survey)).all()
    return {"total": len(rows), "terminees": sum(row.status == "terminee" for row in rows),
            "refus": sum(row.status == "refus" for row in rows),
            "par_enqueteur": {f"E{i}": sum(row.enumerator_code == f"E{i}" for row in rows) for i in range(1, 11)}}


@app.get("/api/admin/surveys", dependencies=[Depends(_admin)])
def legacy_admin_surveys(db: Session = Depends(get_db)):
    rows = db.scalars(select(Survey).order_by(Survey.created_at)).all()
    return {"type": "enquete-locatif-central-export", "version": 1,
            "exportedAt": datetime.now(timezone.utc).isoformat(), "count": len(rows),
            "fiches": [_serialize_survey(row) for row in rows]}


@app.get("/api/admin/enumerators", dependencies=[Depends(_admin)])
def legacy_admin_enumerators(db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.role == "enumerator").order_by(User.code)).all()
    return [{"code": row.code, "active": row.active} for row in rows]


@app.get("/")
def home():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/coordinateur")
def coordinator_page():
    return FileResponse(WEB_DIR / "coordinateur.html")


@app.get("/coordinateur.html")
def coordinator_page_html():
    return FileResponse(WEB_DIR / "coordinateur.html")


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web-files")


def _csv_safe(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value

