from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Integer, JSON, String, UniqueConstraint, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./enquete_locative.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://") and "+psycopg" not in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

JWT_SECRET = os.getenv("JWT_SECRET")
ADMIN_BOOTSTRAP_TOKEN = os.getenv("ADMIN_BOOTSTRAP_TOKEN")
TOKEN_DAYS = int(os.getenv("TOKEN_DAYS", "30"))
if not JWT_SECRET or not ADMIN_BOOTSTRAP_TOKEN:
    raise RuntimeError("JWT_SECRET et ADMIN_BOOTSTRAP_TOKEN doivent être définis.")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


class Enumerator(Base):
    __tablename__ = "enumerators"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(4), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    active: Mapped[bool] = mapped_column(default=True)


class Survey(Base):
    __tablename__ = "surveys"
    __table_args__ = (UniqueConstraint("uid", name="uq_surveys_uid"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    uid: Mapped[str] = mapped_column(String(80), index=True)
    survey_id: Mapped[str] = mapped_column(String(40), index=True)
    enumerator_code: Mapped[str] = mapped_column(String(4), index=True)
    status: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


Base.metadata.create_all(bind=engine)
app = FastAPI(title="API – Enquête locative Libreville & Akanda", version="1.0.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        actual = hash_password(password, bytes.fromhex(salt_hex)).split("$", 1)[1]
        return hmac.compare_digest(actual, digest_hex)
    except (ValueError, TypeError):
        return False


class LoginInput(BaseModel):
    code: str = Field(pattern=r"^E(?:[1-9]|10)$")
    password: str = Field(min_length=8, max_length=200)


class EnumeratorInput(BaseModel):
    code: str = Field(pattern=r"^E(?:[1-9]|10)$")
    password: str = Field(min_length=12, max_length=200)
    active: bool = True


class SyncInput(BaseModel):
    fiche: dict[str, Any]


def require_admin(x_admin_key: str | None = Header(default=None)):
    if not x_admin_key or not hmac.compare_digest(x_admin_key, ADMIN_BOOTSTRAP_TOKEN):
        raise HTTPException(status_code=401, detail="Clé administrateur invalide.")


def current_enumerator(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentification requise.")
    try:
        claims = jwt.decode(authorization[7:], JWT_SECRET, algorithms=["HS256"])
        code = claims.get("sub")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Session expirée ou invalide.")
    user = db.scalar(select(Enumerator).where(Enumerator.code == code, Enumerator.active.is_(True)))
    if not user:
        raise HTTPException(status_code=401, detail="Compte enquêteur désactivé ou inconnu.")
    return user


@app.get("/")
def root():
    return {"service": "enquete-locative-api", "status": "ok", "docs": "/docs"}


@app.get("/health")
def health():
    return {"status": "ok", "utc": datetime.now(timezone.utc).isoformat()}


@app.post("/api/auth/login")
def login(data: LoginInput, db: Session = Depends(get_db)):
    user = db.scalar(select(Enumerator).where(Enumerator.code == data.code))
    if not user or not user.active or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Code enquêteur ou mot de passe incorrect.")
    expires = datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS)
    token = jwt.encode({"sub": user.code, "exp": expires}, JWT_SECRET, algorithm="HS256")
    return {"access_token": token, "token_type": "bearer", "expires_at": expires.isoformat(), "code": user.code}


@app.post("/api/admin/enumerators", dependencies=[Depends(require_admin)])
def create_or_update_enumerator(data: EnumeratorInput, db: Session = Depends(get_db)):
    user = db.scalar(select(Enumerator).where(Enumerator.code == data.code))
    if user is None:
        user = Enumerator(code=data.code, password_hash=hash_password(data.password), active=data.active)
        db.add(user)
    else:
        user.password_hash, user.active = hash_password(data.password), data.active
    db.commit()
    return {"code": user.code, "active": user.active, "message": "Compte enregistré."}


@app.get("/api/admin/enumerators", dependencies=[Depends(require_admin)])
def list_enumerators(db: Session = Depends(get_db)):
    rows = db.scalars(select(Enumerator).order_by(Enumerator.code)).all()
    return [{"code": row.code, "active": row.active} for row in rows]


@app.post("/api/sync")
def sync_fiche(data: SyncInput, user: Enumerator = Depends(current_enumerator), db: Session = Depends(get_db)):
    fiche = data.fiche
    if fiche.get("enq") != user.code:
        raise HTTPException(status_code=403, detail="Cette fiche n'appartient pas à ce compte enquêteur.")
    if fiche.get("status") not in {"terminee", "refus"}:
        raise HTTPException(status_code=422, detail="Seules les fiches terminées ou les refus sont synchronisés.")
    uid = str(fiche.get("uid") or "")
    if not uid or len(uid) > 80:
        raise HTTPException(status_code=422, detail="Identifiant de fiche absent ou invalide.")
    now = datetime.now(timezone.utc)
    row = db.scalar(select(Survey).where(Survey.uid == uid))
    if row is None:
        row = Survey(uid=uid, survey_id=str(fiche.get("id") or uid)[:40],
                     enumerator_code=user.code, status=fiche["status"],
                     payload=fiche, created_at=now, updated_at=now)
        db.add(row)
    else:
        if row.enumerator_code != user.code:
            raise HTTPException(status_code=409, detail="Identifiant déjà utilisé par un autre enquêteur.")
        row.survey_id, row.status, row.payload, row.updated_at = (
            str(fiche.get("id") or uid)[:40], fiche["status"], fiche, now
        )
    db.commit()
    return {"ok": True, "uid": uid, "survey_id": row.survey_id, "synced_at": now.isoformat()}


@app.get("/api/admin/surveys", dependencies=[Depends(require_admin)])
def export_surveys(db: Session = Depends(get_db)):
    rows = db.scalars(select(Survey).order_by(Survey.created_at)).all()
    return {"type": "enquete-locatif-central-export", "version": 1,
            "exportedAt": datetime.now(timezone.utc).isoformat(),
            "count": len(rows), "fiches": [row.payload for row in rows]}


@app.get("/api/admin/stats", dependencies=[Depends(require_admin)])
def stats(db: Session = Depends(get_db)):
    rows = db.scalars(select(Survey)).all()
    return {"total": len(rows),
            "terminees": sum(row.status == "terminee" for row in rows),
            "refus": sum(row.status == "refus" for row in rows),
            "par_enqueteur": {f"E{i}": sum(row.enumerator_code == f"E{i}" for row in rows)
                              for i in range(1, 11)}}
