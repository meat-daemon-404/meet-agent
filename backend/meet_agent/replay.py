"""Deterministic Event-Log JSONL Export & Replay Engine (MeetAgent v0.3.0)."""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .analytics import compute_meeting_analytics
from .engine.memory_graph import apply_memory_ops
from .models import (
    ActionItem,
    Artifact,
    ChatMessage,
    DecisionItem,
    IdeaItem,
    MeetingSession,
    OpenQuestion,
    PermissionRequest,
    SessionStatus,
    TranscriptSegment,
)

SCHEMA_VERSION = "meet-agent/0.3-events"

_TYPE_ORDER: dict[str, int] = {
    "session_start": 0,
    "transcript": 10,
    "chat": 20,
    "idea": 30,
    "open_question": 31,
    "decision": 32,
    "action_item": 33,
    "artifact": 40,
    "permission": 50,
    "policy_event": 60,
    "session_end": 99,
}


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_ts(raw: Any, fallback: datetime) -> datetime:
    if isinstance(raw, datetime):
        return _ensure_utc(raw)
    if not raw:
        return _ensure_utc(fallback)
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _ensure_utc(datetime.fromisoformat(text))
    except ValueError:
        return _ensure_utc(fallback)


def session_to_event_log(
    session: MeetingSession,
    *,
    policy_events: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Convert a MeetingSession into a chronologically ordered JSONL event stream."""
    base_ts = _ensure_utc(session.started_at)
    raw: list[tuple[datetime, int, str, dict[str, Any]]] = [
        (
            base_ts,
            _TYPE_ORDER["session_start"],
            "session_start",
            {
                "id": session.id,
                "meeting_code": session.meeting_code,
                "meeting_title": session.meeting_title,
                "display_name": session.display_name,
                "adapter_name": session.adapter_name,
                "brain_id": session.brain_id,
                "workspace_dir": session.workspace_dir,
            },
        )
    ]

    for seg in session.transcript:
        raw.append((_ensure_utc(seg.timestamp), _TYPE_ORDER["transcript"], "transcript", seg.model_dump(mode="json")))
    for msg in session.chat_history:
        raw.append((_ensure_utc(msg.timestamp), _TYPE_ORDER["chat"], "chat", msg.model_dump(mode="json")))
    for idea in session.memory.ideas:
        raw.append((_ensure_utc(idea.evidence_ts), _TYPE_ORDER["idea"], "idea", idea.model_dump(mode="json")))
    for q in session.memory.open_questions:
        raw.append((_ensure_utc(q.timestamp), _TYPE_ORDER["open_question"], "open_question", q.model_dump(mode="json")))
    for dec in session.memory.decisions:
        raw.append((_ensure_utc(dec.evidence_ts), _TYPE_ORDER["decision"], "decision", dec.model_dump(mode="json")))
    for act in session.memory.action_items:
        raw.append((_ensure_utc(act.timestamp), _TYPE_ORDER["action_item"], "action_item", act.model_dump(mode="json")))
    for art in session.artifacts:
        raw.append((_ensure_utc(art.updated_at), _TYPE_ORDER["artifact"], "artifact", art.model_dump(mode="json")))
    for perm in session.permissions:
        raw.append((_ensure_utc(perm.timestamp), _TYPE_ORDER["permission"], "permission", perm.model_dump(mode="json")))
    for ev in policy_events or []:
        ev_ts = _parse_ts(ev.get("timestamp"), base_ts)
        raw.append((ev_ts, _TYPE_ORDER["policy_event"], "policy_event", dict(ev)))
    if session.ended_at is not None:
        raw.append(
            (
                _ensure_utc(session.ended_at),
                _TYPE_ORDER["session_end"],
                "session_end",
                {"status": session.status.value},
            )
        )

    def _sort_key(item: tuple[datetime, int, str, dict[str, Any]]) -> tuple[int, datetime, int]:
        ts, prio, ev_type, _ = item
        if ev_type == "session_start":
            return (0, ts, prio)
        if ev_type == "session_end":
            return (2, ts, prio)
        return (1, ts, prio)

    raw.sort(key=_sort_key)
    events: list[dict[str, Any]] = []
    for seq, (ts, _prio, ev_type, payload) in enumerate(raw, 1):
        offset_ms = max(0, int(round((ts - base_ts).total_seconds() * 1000)))
        events.append(
            {
                "schema": SCHEMA_VERSION,
                "seq": seq,
                "ts": ts.isoformat(),
                "offset_ms": offset_ms,
                "type": ev_type,
                "payload": payload,
            }
        )
    return events


def format_event_log_jsonl(events: Iterable[dict[str, Any]]) -> str:
    lines = [json.dumps(ev, ensure_ascii=False) for ev in events]
    return ("\n".join(lines) + "\n") if lines else ""


def write_event_log_jsonl(events: Iterable[dict[str, Any]], dest: Path) -> Path:
    target = Path(dest).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(format_event_log_jsonl(events), encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def parse_event_log_jsonl(text: str, *, skip_invalid: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            msg = f"Invalid JSON on line {line_no}: {exc.msg}"
            if skip_invalid:
                warnings.append(msg)
                continue
            raise ValueError(msg) from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("type"), str):
            msg = f"Event on line {line_no} must be a JSON object with a string 'type' field."
            if skip_invalid:
                warnings.append(msg)
                continue
            raise ValueError(msg)
        events.append(obj)
    return events, warnings


def load_event_log_jsonl(path: Path, *, skip_invalid: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    content = Path(path).read_text(encoding="utf-8")
    return parse_event_log_jsonl(content, skip_invalid=skip_invalid)


def replay_event_log(
    events: Iterable[dict[str, Any]],
    *,
    apply_guardrail: bool = True,
    as_of: datetime | date | None = None,
) -> dict[str, Any]:
    """Deterministically reconstruct a MeetingSession and analytics from an event log."""
    event_list = list(events)
    if not event_list:
        raise ValueError("Cannot replay an empty event log.")

    fallback_ts = datetime.now(timezone.utc)
    start_ev = next((e for e in event_list if e.get("type") == "session_start"), None)
    start_payload = start_ev.get("payload", {}) if isinstance(start_ev, dict) and isinstance(start_ev.get("payload"), dict) else {}
    started_at = _parse_ts(start_ev.get("ts") if start_ev else event_list[0].get("ts"), fallback_ts)

    session = MeetingSession(
        id=str(start_payload.get("id") or "meet_replay"),
        meeting_code=str(start_payload.get("meeting_code") or "REPLAY"),
        meeting_title=str(start_payload.get("meeting_title") or "Replayed Meeting"),
        display_name=str(start_payload.get("display_name") or "MeetAgent"),
        adapter_name=str(start_payload.get("adapter_name") or "simulator"),
        brain_id=str(start_payload.get("brain_id") or "replay"),
        workspace_dir=str(start_payload.get("workspace_dir") or "."),
        started_at=started_at,
        status=SessionStatus.IN_MEETING,
    )

    type_counts: Counter[str] = Counter()
    policy_events: list[dict[str, Any]] = []
    warnings: list[str] = []
    downgraded_decisions = 0

    for idx, ev in enumerate(event_list, 1):
        ev_type = str(ev.get("type") or "")
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            warnings.append(f"Event #{idx} ({ev_type}) has non-object payload; skipped.")
            continue
        ev_ts = _parse_ts(ev.get("ts"), started_at)
        type_counts[ev_type] += 1

        try:
            if ev_type == "session_start":
                continue
            if ev_type == "transcript":
                seg_data = dict(payload)
                seg_data.setdefault("timestamp", ev_ts.isoformat())
                session.transcript.append(TranscriptSegment.model_validate(seg_data))
            elif ev_type == "chat":
                chat_data = dict(payload)
                chat_data.setdefault("timestamp", ev_ts.isoformat())
                session.chat_history.append(ChatMessage.model_validate(chat_data))
            elif ev_type == "idea":
                idea_data = dict(payload)
                idea_data.setdefault("evidence_ts", ev_ts.isoformat())
                session.memory.ideas.append(IdeaItem.model_validate(idea_data))
            elif ev_type == "open_question":
                q_data = dict(payload)
                q_data.setdefault("timestamp", ev_ts.isoformat())
                session.memory.open_questions.append(OpenQuestion.model_validate(q_data))
            elif ev_type == "decision":
                if apply_guardrail:
                    before_ideas = len(session.memory.ideas)
                    counts = apply_memory_ops(session.memory, {"decisions": [payload]})
                    if counts.get("decisions", 0) == 0 and len(session.memory.ideas) > before_ideas:
                        downgraded_decisions += 1
                else:
                    dec_data = dict(payload)
                    dec_data.setdefault("evidence_ts", ev_ts.isoformat())
                    session.memory.decisions.append(DecisionItem.model_validate(dec_data))
            elif ev_type == "action_item":
                if apply_guardrail:
                    apply_memory_ops(session.memory, {"action_items": [payload]})
                else:
                    act_data = dict(payload)
                    act_data.setdefault("timestamp", ev_ts.isoformat())
                    session.memory.action_items.append(ActionItem.model_validate(act_data))
            elif ev_type == "artifact":
                art_data = dict(payload)
                art_data.setdefault("updated_at", ev_ts.isoformat())
                art = Artifact.model_validate(art_data)
                existing_idx = next((i for i, a in enumerate(session.artifacts) if a.id == art.id), None)
                if existing_idx is not None:
                    session.artifacts[existing_idx] = art
                else:
                    session.artifacts.append(art)
            elif ev_type == "permission":
                perm_data = dict(payload)
                perm_data.setdefault("timestamp", ev_ts.isoformat())
                session.permissions.append(PermissionRequest.model_validate(perm_data))
            elif ev_type == "policy_event":
                policy_events.append(dict(payload))
            elif ev_type == "session_end":
                session.ended_at = ev_ts
                status_raw = str(payload.get("status") or "ended")
                try:
                    session.status = SessionStatus(status_raw)
                except ValueError:
                    session.status = SessionStatus.ENDED
            else:
                warnings.append(f"Unknown event type '{ev_type}' at #{idx}; ignored.")
        except Exception as exc:
            warnings.append(f"Failed to apply event #{idx} ({ev_type}): {exc}")

    analytics = compute_meeting_analytics(session, as_of=as_of, policy_events=policy_events)
    return {
        "schema_version": "meet-agent/0.3-replay",
        "event_count": len(event_list),
        "event_type_counts": dict(type_counts),
        "apply_guardrail": apply_guardrail,
        "downgraded_decisions": downgraded_decisions,
        "warnings": warnings,
        "session": session.model_dump(mode="json"),
        "analytics": analytics,
    }
