"""SQLAlchemy declarative base and PostgreSQL-aware column helpers."""

from __future__ import annotations

from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all QueryCoach app-database ORM models."""


JSONType = JSON().with_variant(JSONB(), "postgresql")
