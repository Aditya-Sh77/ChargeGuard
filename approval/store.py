from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def action_hash(tool: str, args: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json({"tool": tool, "args": args}).encode("utf-8")).hexdigest()


def context_hash(context: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(context).encode("utf-8")).hexdigest()


def utc_timestamp(value: datetime | None = None) -> str:
    instant = value or datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return instant.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class ApprovalStore:
    """SQLite-backed immutable action queue and single-approver state machine."""

    def __init__(self, path: str | Path | None = None) -> None:
        root = Path(__file__).resolve().parent.parent
        self.path = str(path or root / "data" / "approvals.db")
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level="IMMEDIATE")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL CHECK(status IN ('pending','approved','executed','failed','denied','expired')),
                    agent_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    action_hash TEXT NOT NULL,
                    context_hash TEXT NOT NULL,
                    command TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    reasons_json TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    approver TEXT,
                    completed_at TEXT,
                    outcome_json TEXT
                )
            """)
            connection.execute("CREATE INDEX IF NOT EXISTS approvals_status_created ON approvals(status, created_at)")

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        for column, key in (("args_json", "args"), ("payload_json", "payload"),
                            ("reasons_json", "reasons"), ("outcome_json", "outcome")):
            raw = result.pop(column)
            result[key] = json.loads(raw) if raw is not None else None
        return result

    def create_pending(
        self,
        *,
        agent_id: str,
        tool: str,
        args: dict[str, Any],
        context: dict[str, Any],
        command: str,
        payload: dict[str, Any],
        reasons: list[str],
        request_id: str,
        ttl_s: int = 600,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if ttl_s < 1:
            raise ValueError("ttl_s must be positive")
        created = now or datetime.now(timezone.utc)
        expires = created + timedelta(seconds=ttl_s)
        approval_id = str(uuid.uuid4())
        frozen_args = json.loads(canonical_json(args))
        row = {
            "approval_id": approval_id,
            "status": "pending",
            "agent_id": agent_id,
            "tool": tool,
            "args": frozen_args,
            "action_hash": action_hash(tool, frozen_args),
            "context_hash": context_hash(context),
            "command": command,
            "payload": json.loads(canonical_json(payload)),
            "reasons": list(reasons),
            "request_id": request_id,
            "created_at": utc_timestamp(created),
            "expires_at": utc_timestamp(expires),
        }
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO approvals (
                    approval_id,status,agent_id,tool,args_json,action_hash,context_hash,
                    command,payload_json,reasons_json,request_id,created_at,expires_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                row["approval_id"], row["status"], row["agent_id"], row["tool"],
                canonical_json(row["args"]), row["action_hash"], row["context_hash"],
                row["command"], canonical_json(row["payload"]), canonical_json(row["reasons"]),
                row["request_id"], row["created_at"], row["expires_at"],
            ))
        return row

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return self._row(row)

    def list_approvals(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status is not None and status not in {"pending", "approved", "executed", "failed", "denied", "expired"}:
            raise ValueError("invalid status")
        limit = max(1, min(int(limit), 500))
        with self._connect() as connection:
            if status:
                rows = connection.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [item for row in rows if (item := self._row(row)) is not None]

    def approve(self, approval_id: str, approver: str, now: datetime | None = None) -> dict[str, Any]:
        return self._transition_pending(approval_id, "approved", approver, now)

    def deny(self, approval_id: str, approver: str, now: datetime | None = None) -> dict[str, Any]:
        return self._transition_pending(approval_id, "denied", approver, now)

    def _transition_pending(
        self, approval_id: str, target: str, approver: str, now: datetime | None
    ) -> dict[str, Any]:
        instant = now or datetime.now(timezone.utc)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._row(connection.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone())
            if row is None:
                raise KeyError(approval_id)
            if row["status"] != "pending":
                raise ValueError(f"approval is {row['status']}")
            if action_hash(row["tool"], row["args"]) != row["action_hash"]:
                connection.execute(
                    "UPDATE approvals SET status='failed', completed_at=? WHERE approval_id=? AND status='pending'",
                    (utc_timestamp(instant), approval_id),
                )
                connection.commit()
                raise ValueError("stored action hash mismatch")
            if instant >= _parse_timestamp(row["expires_at"]):
                connection.execute(
                    "UPDATE approvals SET status='expired', completed_at=? WHERE approval_id=? AND status='pending'",
                    (utc_timestamp(instant), approval_id),
                )
                row["status"] = "expired"
                connection.commit()
                return row
            updated = connection.execute("""
                UPDATE approvals SET status=?, approver=?, decided_at=?
                WHERE approval_id=? AND status='pending'
            """, (target, approver, utc_timestamp(instant), approval_id))
            if updated.rowcount != 1:
                raise ValueError("approval is no longer pending")
            row["status"] = target
            row["approver"] = approver
            row["decided_at"] = utc_timestamp(instant)
            return row

    def finish(self, approval_id: str, status: str, outcome: dict[str, Any]) -> dict[str, Any]:
        if status not in {"executed", "failed"}:
            raise ValueError("terminal execution status must be executed or failed")
        with self._connect() as connection:
            updated = connection.execute("""
                UPDATE approvals SET status=?, completed_at=?, outcome_json=?
                WHERE approval_id=? AND status='approved'
            """, (status, utc_timestamp(), canonical_json(outcome), approval_id))
            if updated.rowcount != 1:
                raise ValueError("approval is not awaiting execution")
        result = self.get(approval_id)
        if result is None:
            raise KeyError(approval_id)
        return result

    def fail_pending(self, approval_id: str, reason: str) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute("""
                UPDATE approvals SET status='failed', completed_at=?, outcome_json=?
                WHERE approval_id=? AND status='pending'
            """, (utc_timestamp(), canonical_json({"reason": reason}), approval_id))
        result = self.get(approval_id)
        if result is None:
            raise KeyError(approval_id)
        return result

    def expire_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        instant = utc_timestamp(now)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM approvals WHERE status='pending' AND expires_at <= ?", (instant,)
            ).fetchall()
            if rows:
                connection.execute(
                    "UPDATE approvals SET status='expired', completed_at=? "
                    "WHERE status='pending' AND expires_at <= ?", (instant, instant)
                )
        expired = []
        for raw in rows:
            row = self._row(raw)
            if row is not None:
                row["status"] = "expired"
                row["completed_at"] = instant
                expired.append(row)
        return expired
