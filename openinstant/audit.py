"""Tamper-evident audit log (JSONL, each line hashes the previous one) with secret redaction.

Verify a log:  openinstant audit verify results/<run>/audit.jsonl
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

REDACTED = "[REDACTED]"
GENESIS = "0" * 64


class Redactor:
    """Replaces every known secret value inside strings, lists and dicts."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def add(self, *values: str | None) -> None:
        for value in values:
            if value and len(value) >= 3:
                self._secrets.add(value)

    def contains_secret(self, text: str) -> bool:
        return any(secret in text for secret in self._secrets)

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, str):
            for secret in sorted(self._secrets, key=len, reverse=True):
                if secret in obj:
                    obj = obj.replace(secret, REDACTED)
            return obj
        if isinstance(obj, dict):
            return {key: self(value) for key, value in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self(value) for value in obj]
        return obj


def _hash(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path, redact: Redactor | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redact = redact or Redactor()
        self._lock = threading.Lock()
        self._prev, self._seq = GENESIS, 0
        if self.path.exists():
            lines = self.path.read_text().splitlines()
            if lines:
                last = json.loads(lines[-1])
                self._prev, self._seq = last["hash"], last["seq"]

    def write(self, kind: str, **data: Any) -> None:
        with self._lock:
            self._seq += 1
            record = {"seq": self._seq, "ts": round(time.time(), 3), "kind": kind,
                      "data": self.redact(data), "prev": self._prev}
            record["hash"] = _hash(record)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._prev = record["hash"]


def verify(path: Path) -> tuple[bool, int, str]:
    prev, count = GENESIS, 0
    for number, line in enumerate(Path(path).read_text().splitlines(), start=1):
        record = json.loads(line)
        claimed = record.pop("hash")
        if record["prev"] != prev:
            return False, count, f"line {number}: chain broken (prev hash does not match)"
        if _hash(record) != claimed:
            return False, count, f"line {number}: content was changed"
        prev, count = claimed, count + 1
    return True, count, "ok"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "verify":
        print("usage: openinstant audit verify FILE")
        return 2
    ok, count, message = verify(Path(argv[1]))
    print(f"{'OK' if ok else 'FAILED'}: {count} records checked - {message}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
