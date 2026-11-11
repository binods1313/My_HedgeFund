"""Offline provider fixtures for point-in-time replay.

Each record carries explicit provenance so historical evaluation can gate it
by availability at the decision timestamp:

- ``source``: provider identity (e.g. "calendar", "cot", "worldbank")
- ``request``: request key (e.g. "USD", "EUR", "US") the record answers
- ``payload``: the data handed to the agent
- ``event_period``: the period the observation describes (e.g. "2026-Q3")
- ``event_time``: the observation/event time (calendar event time, COT report
  date, World Bank observation year). NOT the availability time.
- ``available_at``: the publication/available-at time (UTC). This is the
  ONLY field that decides eligibility for historical evaluation.
- ``retrieval_at``: when we fetched it (informational).
- ``vintage``: revision label when known (e.g. "v1" vs "v2").
- ``schema_version``: payload schema version.

Rules enforced here:
- Unknown ``available_at`` => NOT available for historical evaluation
  (fail closed).
- ``available_at`` is never inferred from ``event_time``/``event_period``/
  ``retrieval_at``.
- No vintage is invented to make an existing snapshot eligible.

The store is deterministic: records for a (source, request) are returned in
stable id order so repeated runs and fixture ordering cannot change results.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.research.pit import PitContext, is_available_at


def _utc(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(dt).replace("Z", "+00:00"))


@dataclass(frozen=True)
class FixtureRecord:
    id: str
    source: str
    request: str
    payload: dict
    available_at: datetime | None
    event_time: datetime | None = None
    event_period: str | None = None
    retrieval_at: datetime | None = None
    vintage: str | None = None
    schema_version: str = "1.0"


def record_from_dict(d: dict) -> FixtureRecord:
    return FixtureRecord(
        id=str(d.get("id", "")),
        source=str(d.get("source", "")),
        request=str(d.get("request", "")),
        payload=dict(d.get("payload", {}) or {}),
        available_at=_utc(d.get("available_at")),
        event_time=_utc(d.get("event_time")),
        event_period=d.get("event_period"),
        retrieval_at=_utc(d.get("retrieval_at")),
        vintage=d.get("vintage"),
        schema_version=str(d.get("schema_version", "1.0")),
    )


class FixtureStore:
    """In-memory store of provider fixtures, gated by PitContext."""

    def __init__(self, records: list[FixtureRecord] | None = None):
        self._records: dict[tuple[str, str], list[FixtureRecord]] = {}
        for rec in records or []:
            self._records.setdefault((rec.source, rec.request), []).append(rec)
        # Deterministic ordering for reproducibility.
        for key in self._records:
            self._records[key].sort(key=lambda r: (r.id, r.vintage or ""))

    @classmethod
    def load_dir(cls, path: Path | str) -> "FixtureStore":
        root = Path(path)
        records: list[FixtureRecord] = []
        for f in sorted(root.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            items = data.get("observations", data) if isinstance(data, dict) else data
            for item in items:
                records.append(record_from_dict(item))
        return cls(records)

    @classmethod
    def load_file(cls, path: Path | str) -> "FixtureStore":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data.get("observations", data) if isinstance(data, dict) else data
        return cls([record_from_dict(i) for i in items])

    @classmethod
    def empty(cls) -> "FixtureStore":
        return cls()

    def all_for(self, source: str, request: str) -> list[FixtureRecord]:
        return list(self._records.get((source, request), []))

    def available_for(
        self, source: str, request: str, ctx: PitContext
    ) -> list[FixtureRecord]:
        """Records whose available_at is established and <= decision ts."""
        out = []
        for rec in self._records.get((source, request), []):
            if is_available_at(_record_as_observation(rec), ctx):
                out.append(rec)
        return out

    def latest_available(
        self, source: str, request: str, ctx: PitContext
    ) -> FixtureRecord | None:
        """Most recently published eligible record (by available_at, then id)."""
        avail = self.available_for(source, request, ctx)
        if not avail:
            return None
        return max(avail, key=lambda r: (r.available_at or datetime.min.replace(tzinfo=timezone.utc), r.id))

    def has_any_for(self, source: str, request: str) -> bool:
        return (source, request) in self._records


def _record_as_observation(rec: FixtureRecord):
    from engine.research.pit import Observation

    return Observation(
        id=rec.id,
        value=rec.payload,
        available_at=rec.available_at,
        event_time=rec.event_time,
        retrieval_at=rec.retrieval_at,
        vintage=rec.vintage,
    )
