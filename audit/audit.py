from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any, cast

from approval.store import canonical_json


class AuditLog:
    """Process/thread-locked JSONL writer with a SHA-256 integrity chain."""

    _thread_lock = threading.Lock()

    def __init__(self, path: str | Path | None = None) -> None:
        root = Path(__file__).resolve().parent.parent
        self.path = Path(path or root / "data" / "audit" / "audit.jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def sanitize(value: Any, depth: int = 0) -> Any:
        if depth > 12:
            return "[truncated]"
        if isinstance(value, str):
            return value[:500]
        if isinstance(value, dict):
            return {str(key)[:100]: AuditLog.sanitize(item, depth + 1) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [AuditLog.sanitize(item, depth + 1) for item in value[:1000]]
        if value is None or type(value) in (bool, int, float):
            return value
        return str(value)[:500]

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        body = self.sanitize(event)
        body.setdefault("ts", datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"))
        with self._thread_lock:
            with self.path.open("a+", encoding="utf-8") as stream:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                stream.seek(0, os.SEEK_END)
                if stream.tell():
                    stream.seek(0)
                    lines = stream.read().splitlines()
                    previous: str | None = None
                    if lines:
                        try:
                            previous = json.loads(lines[-1]).get("hash")
                        except (json.JSONDecodeError, AttributeError):
                            previous = None
                    body["prev_hash"] = previous
                else:
                    body["prev_hash"] = None
                body["hash"] = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
                stream.seek(0, os.SEEK_END)
                stream.write(canonical_json(body) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        return cast(dict[str, Any], body)

    def tail(self, limit: int = 100) -> list[dict[str, Any]]:
        count = max(1, min(int(limit), 1000))
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_SH)
            lines = stream.readlines()[-count:]
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        result = []
        for line in lines:
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                result.append(parsed)
        return result

    def verify_chain(self) -> bool:
        if not self.path.exists():
            return True
        previous: str | None = None
        with self.path.open("r", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_SH)
            for line in stream:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    return False
                current_hash = item.pop("hash", None)
                if item.get("prev_hash") != previous:
                    return False
                expected = hashlib.sha256(canonical_json(item).encode("utf-8")).hexdigest()
                if current_hash != expected:
                    return False
                previous = current_hash
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        return True
