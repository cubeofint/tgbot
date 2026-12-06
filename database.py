"""Compatibility shim — use app.db instead."""
from app.db.connection import Database, db

__all__ = ["Database", "db"]
