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
    enumerator_id: 