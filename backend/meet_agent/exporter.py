"""Structured Meeting Recap Exporter (Markdown, SRT subtitles, JSON archive) for MeetAgent v0.2.0.

All disk writes enforce session ID validation, target-directory containment,
and atomic temporary-file replacement (`os.replace`).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import MeetingSession
from .store import SessionStore

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
_VALID_FORMATS = ("md", "srt", "json")


def _visual_width(text: str) -> int:
    width = 0
    for ch in text:
        code = ord(ch)
        if (
            0x1100 <= code <= 0x115F
            or 0x2E80 <= code <= 0xA4CF
            or 0xAC00 <= code <= 0xD7A3
            or 0xF900 <= code <= 0xFAFF
            or 0xFE10 <= code <= 0xFE6F
            or 0xFF00 <= code <= 0xFF60
            or 0xFFE0 <= code <= 0xFFE6
            or code >= 0x20000
        ):
            width += 2
        else:
            width += 1
    return width


def _wrap_srt_lines(text: str, max_chars: int = 42, max_lines: int = 2) -> list[str]:
    clean = " ".join(str(text or "").split())
    if not clean:
        return []
    if _visual_width(clean) <= max_chars:
        return [clean]

    cjk_count = sum(1 for c in clean if "\u4e00" <= c <= "\u9fff")
    is_cjk = cjk_count > len(clean) * 0.3
    parts = list(clean) if is_cjk else clean.split(" ")
    joiner = "" if is_cjk else " "

    lines: list[str] = []
    current = ""
    for part in parts:
        if not current:
            current = part
            continue
        candidate = f"{current}{joiner}{part}"
        if _visual_width(candidate) <= max_chars:
            current = candidate
        elif len(lines) < max_lines - 1:
            lines.append(current.strip())
            current = part
        else:
            current = candidate
    if current:
        lines.append(current.strip())
    return lines


def format_srt_time(ms: int) -> str:
    total = max(0, int(round(ms)))
    hours, rem = divmod(total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def export_session_srt(
    session: MeetingSession,
    *,
    max_chars: int = 42,
    default_duration_ms: int = 3200,
    min_duration_ms: int = 900,
) -> str:
    """Export meeting transcript segments as strictly monotonic, non-overlapping SubRip (`.srt`)."""
    segments = list(session.transcript or [])
    if not segments:
        return ""

    base_ts = session.started_at
    if base_ts.tzinfo is None:
        base_ts = base_ts.replace(tzinfo=timezone.utc)

    raw_items: list[tuple[int, int, str]] = []
    for idx, seg in enumerate(segments):
        seg_ts = seg.timestamp if seg.timestamp.tzinfo is not None else seg.timestamp.replace(tzinfo=timezone.utc)
        start_ms = max(0, int(round((seg_ts - base_ts).total_seconds() * 1000)))
        text_width = _visual_width(seg.text)
        est_dur = max(min_duration_ms, min(8000, max(default_duration_ms, text_width * 95)))
        if idx + 1 < len(segments):
            next_ts = segments[idx + 1].timestamp
            if next_ts.tzinfo is None:
                next_ts = next_ts.replace(tzinfo=timezone.utc)
            next_start = max(start_ms, int(round((next_ts - base_ts).total_seconds() * 1000)))
            if next_start > start_ms + min_duration_ms:
                est_dur = min(est_dur, next_start - start_ms)
        label = f"{seg.speaker}: {seg.text}".strip()
        raw_items.append((start_ms, start_ms + est_dur, label))

    blocks: list[str] = []
    prev_end = 0
    for cue_idx, (start_ms, end_ms, label) in enumerate(raw_items, 1):
        safe_start = max(prev_end, start_ms)
        safe_end = max(safe_start + min_duration_ms, end_ms)
        prev_end = safe_end
        wrapped = "\n".join(_wrap_srt_lines(label, max_chars=max_chars, max_lines=2))
        blocks.append(f"{cue_idx}\n{format_srt_time(safe_start)} --> {format_srt_time(safe_end)}\n{wrapped}")

    return "\n\n".join(blocks) + "\n"


def _derive_risks(session: MeetingSession, policy_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    for idea in session.memory.ideas:
        if idea.status == "needs_confirmation" or idea.downgraded_reason:
            risks.append(
                {
                    "kind": "unverified_decision",
                    "severity": "medium",
                    "summary": idea.content,
                    "detail": idea.downgraded_reason or "Needs human confirmation before treating as final decision.",
                    "ref_id": idea.id,
                }
            )
    for act in session.memory.action_items:
        if act.needs_owner and not act.completed:
            risks.append(
                {
                    "kind": "unassigned_action",
                    "severity": "medium",
                    "summary": act.task,
                    "detail": "Action item has no assigned owner yet.",
                    "ref_id": act.id,
                }
            )
    for q in session.memory.open_questions:
        if not q.resolved:
            risks.append(
                {
                    "kind": "open_question",
                    "severity": "low",
                    "summary": q.question,
                    "detail": q.blockers or "Open question remains unresolved.",
                    "ref_id": q.id,
                }
            )
    for perm in session.permissions:
        if perm.status == "denied":
            risks.append(
                {
                    "kind": "permission_denied",
                    "severity": "high",
                    "summary": f"Tool '{perm.tool_name}' denied",
                    "detail": perm.summary,
                    "ref_id": perm.id,
                }
            )
    for ev in policy_events:
        if ev.get("action") in ("deny", "rate_limit", "quiet_hours"):
            risks.append(
                {
                    "kind": "policy_blocked",
                    "severity": "high" if ev.get("rule") == "secret_leak_guard" else "low",
                    "summary": f"Policy {ev.get('action')}: {ev.get('rule')}",
                    "detail": str(ev.get("reason") or ""),
                    "ref_id": None,
                }
            )
    return risks


def export_session_json(
    session: MeetingSession,
    *,
    policy_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a structured JSON archive containing decisions, actions, ideas, questions, and risks."""
    events = list(policy_events or [])
    risks = _derive_risks(session, events)
    return {
        "schema_version": "meet-agent/0.2",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "session": {
            "id": session.id,
            "meeting_code": session.meeting_code,
            "meeting_title": session.meeting_title,
            "display_name": session.display_name,
            "adapter_name": session.adapter_name,
            "brain_id": session.brain_id,
            "status": session.status.value,
            "started_at": session.started_at.isoformat(),
            "ended_at": session.ended_at.isoformat() if session.ended_at else None,
            "transcript_count": len(session.transcript),
            "chat_count": len(session.chat_history),
        },
        "decisions": [d.model_dump(mode="json") for d in session.memory.decisions],
        "action_items": [a.model_dump(mode="json") for a in session.memory.action_items],
        "ideas": [i.model_dump(mode="json") for i in session.memory.ideas],
        "open_questions": [q.model_dump(mode="json") for q in session.memory.open_questions],
        "risks": risks,
        "artifacts": [
            {
                "id": a.id,
                "kind": a.kind,
                "title": a.title,
                "version": a.version,
                "updated_by": a.updated_by,
                "content": a.content,
                "mermaid": a.mermaid,
            }
            for a in session.artifacts
        ],
        "policy_events": events,
    }


def _atomic_write_text(dest: Path, content: str) -> None:
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def export_session_files(
    session: MeetingSession,
    out_dir: Path,
    *,
    store: SessionStore,
    formats: Iterable[str] = ("md", "srt", "json"),
    policy_events: list[dict[str, Any]] | None = None,
) -> dict[str, Path]:
    """Atomically write meeting recap artifacts into `out_dir`, rejecting unsafe session IDs."""
    if not _SAFE_SESSION_ID_RE.match(session.id):
        raise ValueError(f"Unsafe session_id for export: {session.id!r}")

    target_dir = Path(out_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    for fmt in formats:
        norm = str(fmt).strip().lower()
        if norm not in _VALID_FORMATS:
            raise ValueError(f"Unsupported export format '{fmt}'. Expected one of: {', '.join(_VALID_FORMATS)}.")
        dest = (target_dir / f"{session.id}.{norm}").resolve()
        if dest.parent != target_dir:
            raise ValueError(f"Export path escaped target directory: {dest}")
        if norm == "md":
            content = store.export_markdown(session)
        elif norm == "srt":
            content = export_session_srt(session)
        else:
            content = json.dumps(
                export_session_json(session, policy_events=policy_events),
                ensure_ascii=False,
                indent=2,
            ) + "\n"
        _atomic_write_text(dest, content)
        written[norm] = dest

    return written
