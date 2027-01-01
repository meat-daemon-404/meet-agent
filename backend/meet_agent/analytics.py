"""Meeting Analytics, Speaker Talk-Ratio & Action-Item SLA Tracker (MeetAgent v0.3.0)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from typing import Any

from .models import ActionItem, MeetingSession

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9_'-]+")
_DATE_ONLY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _count_units(text: str) -> tuple[int, int]:
    """Return (word_units, char_count) with bilingual CJK + Latin accounting."""
    stripped = (text or "").strip()
    if not stripped:
        return 0, 0
    cjk_chars = len(_CJK_RE.findall(stripped))
    latin_words = len(_LATIN_WORD_RE.findall(_CJK_RE.sub(" ", stripped)))
    non_ws_chars = sum(1 for ch in stripped if not ch.isspace())
    return cjk_chars + latin_words, non_ws_chars


def _parse_due_date(value: str | None) -> date | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    m = _DATE_ONLY_RE.match(raw)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    try:
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = datetime.fromisoformat(iso)
        return _ensure_utc(parsed).date()
    except ValueError:
        return None


def compute_action_item_sla(
    action_items: list[ActionItem],
    *,
    as_of: datetime | date | None = None,
    due_soon_days: int = 2,
    stale_after_days: int = 7,
) -> dict[str, Any]:
    """Classify each action item's SLA status and summarize team follow-through health."""
    if as_of is None:
        ref_dt = datetime.now(timezone.utc)
    elif isinstance(as_of, datetime):
        ref_dt = _ensure_utc(as_of)
    else:
        ref_dt = datetime(as_of.year, as_of.month, as_of.day, tzinfo=timezone.utc)
    ref_date = ref_dt.date()

    items: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    unassigned = 0
    stale_count = 0

    for act in action_items:
        due = _parse_due_date(act.due_date)
        created = _ensure_utc(act.timestamp)
        age_days = max(0.0, (ref_dt - created).total_seconds() / 86400.0)
        days_remaining = (due - ref_date).days if due is not None else None

        if act.completed:
            status = "completed"
        elif due is not None:
            if days_remaining is not None and days_remaining < 0:
                status = "overdue"
            elif days_remaining is not None and days_remaining <= due_soon_days:
                status = "due_soon"
            else:
                status = "on_track"
        else:
            status = "unscheduled"

        is_stale = (not act.completed) and act.needs_owner and age_days >= stale_after_days
        if act.needs_owner and not act.completed:
            unassigned += 1
        if is_stale:
            stale_count += 1
        counts[status] += 1

        items.append(
            {
                "id": act.id,
                "task": act.task,
                "owner": act.owner,
                "needs_owner": act.needs_owner,
                "completed": act.completed,
                "due_date": act.due_date,
                "days_remaining": days_remaining,
                "age_days": round(age_days, 2),
                "stale": is_stale,
                "status": status,
            }
        )

    total = len(action_items)
    completed = counts["completed"]
    overdue = counts["overdue"]
    due_soon = counts["due_soon"]
    completion_rate = round(completed / total, 4) if total > 0 else 0.0

    if overdue > 0:
        health = "critical"
    elif due_soon > 0 or unassigned > 0 or stale_count > 0:
        health = "at_risk"
    else:
        health = "healthy"

    return {
        "as_of": ref_date.isoformat(),
        "due_soon_days": due_soon_days,
        "stale_after_days": stale_after_days,
        "total": total,
        "completed": completed,
        "overdue": overdue,
        "due_soon": due_soon,
        "on_track": counts["on_track"],
        "unscheduled": counts["unscheduled"],
        "unassigned": unassigned,
        "stale": stale_count,
        "completion_rate": completion_rate,
        "sla_health": health,
        "items": items,
    }


def _build_timeline_buckets(session: MeetingSession, bucket_count: int = 5) -> list[dict[str, Any]]:
    if not session.transcript:
        return []
    times = [_ensure_utc(s.timestamp) for s in session.transcript]
    start = min(times)
    end = max(times)
    span = max(1.0, (end - start).total_seconds())
    n = max(1, min(bucket_count, len(session.transcript)))
    width = span / n

    buckets: list[dict[str, Any]] = [
        {"index": i, "offset_start_s": round(i * width, 1), "offset_end_s": round((i + 1) * width, 1), "segments": 0, "_speakers": Counter()}
        for i in range(n)
    ]
    for seg, ts in zip(session.transcript, times):
        offset = (ts - start).total_seconds()
        idx = min(n - 1, int(offset / width))
        buckets[idx]["segments"] += 1
        buckets[idx]["_speakers"][seg.speaker] += 1

    for b in buckets:
        sp: Counter[str] = b.pop("_speakers")
        b["dominant_speaker"] = sp.most_common(1)[0][0] if sp else None
    return buckets


def compute_meeting_analytics(
    session: MeetingSession,
    *,
    as_of: datetime | date | None = None,
    due_soon_days: int = 2,
    stale_after_days: int = 7,
    policy_events: list[dict[str, Any]] | None = None,
    bucket_count: int = 5,
) -> dict[str, Any]:
    """Compute speaker talk-ratio, decision guardrail effectiveness, activity timeline, and action SLA."""
    started = _ensure_utc(session.started_at)
    ended = _ensure_utc(session.ended_at) if session.ended_at else None
    seg_times = [_ensure_utc(s.timestamp) for s in session.transcript]
    if ended is None and seg_times:
        ended = max(max(seg_times), started)
    duration_seconds = round(max(0.0, ((ended or started) - started).total_seconds()), 2)

    speaker_units: dict[str, int] = defaultdict(int)
    speaker_chars: dict[str, int] = defaultdict(int)
    speaker_segs: dict[str, int] = defaultdict(int)
    speaker_conf_sum: dict[str, float] = defaultdict(float)
    speaker_sources: dict[str, Counter[str]] = defaultdict(Counter)
    speaker_first: dict[str, datetime] = {}
    speaker_last: dict[str, datetime] = {}

    total_units = 0
    total_chars = 0
    for seg, ts in zip(session.transcript, seg_times):
        name = (seg.speaker or "Unknown").strip() or "Unknown"
        units, chars = _count_units(seg.text)
        total_units += units
        total_chars += chars
        speaker_units[name] += units
        speaker_chars[name] += chars
        speaker_segs[name] += 1
        speaker_conf_sum[name] += float(seg.confidence)
        speaker_sources[name][seg.source] += 1
        if name not in speaker_first or ts < speaker_first[name]:
            speaker_first[name] = ts
        if name not in speaker_last or ts > speaker_last[name]:
            speaker_last[name] = ts

    decisions_by = Counter(d.decided_by for d in session.memory.decisions if d.decided_by)
    actions_by = Counter(a.owner for a in session.memory.action_items if a.owner and not a.needs_owner)
    questions_by = Counter(q.raised_by for q in session.memory.open_questions if q.raised_by)

    speakers: list[dict[str, Any]] = []
    for name in sorted(speaker_segs.keys(), key=lambda k: (-speaker_units[k], -speaker_segs[k], k)):
        units = speaker_units[name]
        segs = speaker_segs[name]
        ratio = round(units / total_units, 4) if total_units > 0 else round(segs / len(session.transcript), 4)
        speakers.append(
            {
                "speaker": name,
                "segments": segs,
                "words_units": units,
                "chars": speaker_chars[name],
                "talk_ratio": ratio,
                "talk_percent": round(ratio * 100.0, 1),
                "avg_confidence": round(speaker_conf_sum[name] / segs, 4),
                "first_seen": speaker_first[name].isoformat(),
                "last_seen": speaker_last[name].isoformat(),
                "sources": dict(speaker_sources[name]),
                "decisions_owned": decisions_by.get(name, 0),
                "actions_owned": actions_by.get(name, 0),
                "questions_raised": questions_by.get(name, 0),
            }
        )

    top_ratio = speakers[0]["talk_ratio"] if speakers else 0.0
    balance_index = (
        round(1.0 - sum((s["talk_ratio"] - (1.0 / len(speakers))) ** 2 for s in speakers), 4)
        if len(speakers) > 1
        else (1.0 if len(speakers) == 1 else 0.0)
    )

    total_decisions = len(session.memory.decisions)
    downgraded = sum(
        1 for i in session.memory.ideas if i.status == "needs_confirmation" or i.downgraded_reason
    )
    candidate_total = total_decisions + downgraded
    guardrail_rate = round(downgraded / candidate_total, 4) if candidate_total > 0 else 0.0
    avg_decision_conf = (
        round(sum(d.confidence for d in session.memory.decisions) / total_decisions, 4)
        if total_decisions > 0
        else 0.0
    )

    total_questions = len(session.memory.open_questions)
    resolved_questions = sum(1 for q in session.memory.open_questions if q.resolved)
    question_resolution_rate = round(resolved_questions / total_questions, 4) if total_questions > 0 else 0.0

    blocked_policy = sum(
        1 for ev in (policy_events or []) if ev.get("action") in ("deny", "rate_limit", "quiet_hours", "require_hitl")
    )

    sla = compute_action_item_sla(
        session.memory.action_items,
        as_of=as_of,
        due_soon_days=due_soon_days,
        stale_after_days=stale_after_days,
    )

    return {
        "schema_version": "meet-agent/0.3-analytics",
        "session_id": session.id,
        "meeting_title": session.meeting_title,
        "status": session.status.value,
        "duration_seconds": duration_seconds,
        "summary": {
            "total_segments": len(session.transcript),
            "total_words_units": total_units,
            "total_chars": total_chars,
            "unique_speakers": len(speakers),
            "dominant_speaker": speakers[0]["speaker"] if speakers else None,
            "dominant_talk_ratio": top_ratio,
            "balance_index": max(0.0, min(1.0, balance_index)),
            "chat_messages": len(session.chat_history),
            "decisions": total_decisions,
            "downgraded_ideas": downgraded,
            "decision_guardrail_rate": guardrail_rate,
            "avg_decision_confidence": avg_decision_conf,
            "open_questions": total_questions,
            "resolved_questions": resolved_questions,
            "question_resolution_rate": question_resolution_rate,
            "artifacts": len(session.artifacts),
            "permissions_denied": sum(1 for p in session.permissions if p.status == "denied"),
            "policy_blocked": blocked_policy,
        },
        "speakers": speakers,
        "timeline_buckets": _build_timeline_buckets(session, bucket_count=bucket_count),
        "sla": sla,
    }


def format_analytics_markdown(report: dict[str, Any]) -> str:
    """Render an analytics report as a compact GitHub-flavored Markdown summary."""
    s = report["summary"]
    sla = report["sla"]
    lines = [
        f"# Meeting Analytics: {report['meeting_title']} (`{report['session_id']}`)",
        "",
        f"- **Duration**: `{report['duration_seconds']}s` | **Segments**: `{s['total_segments']}` | **Speakers**: `{s['unique_speakers']}` | **Balance Index**: `{s['balance_index']:.2f}`",
        f"- **Decisions**: `{s['decisions']}` (Guardrail downgraded `{s['downgraded_ideas']}`, rate `{s['decision_guardrail_rate']:.0%}`, avg conf `{s['avg_decision_confidence']:.0%}`)",
        f"- **Questions Resolved**: `{s['resolved_questions']}/{s['open_questions']}` (`{s['question_resolution_rate']:.0%}`)",
        f"- **Policy Blocked**: `{s['policy_blocked']}` | **Permissions Denied**: `{s['permissions_denied']}`",
        "",
        "## Speaker Talk-Ratio",
        "",
        "| Speaker | Segments | Units | Share | Avg Conf | Decisions | Actions | Questions |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if report["speakers"]:
        for sp in report["speakers"]:
            lines.append(
                f"| {sp['speaker']} | {sp['segments']} | {sp['words_units']} | {sp['talk_percent']:.1f}% | "
                f"{sp['avg_confidence']:.2f} | {sp['decisions_owned']} | {sp['actions_owned']} | {sp['questions_raised']} |"
            )
    else:
        lines.append("| _No transcript data_ | 0 | 0 | 0.0% | 0.00 | 0 | 0 | 0 |")

    lines.extend(
        [
            "",
            f"## Action-Item SLA (`{sla['sla_health'].upper()}` as of `{sla['as_of']}`)",
            "",
            f"- Total: `{sla['total']}` | Completed: `{sla['completed']}` | Overdue: `{sla['overdue']}` | Due Soon: `{sla['due_soon']}` | Unscheduled: `{sla['unscheduled']}` | Unassigned: `{sla['unassigned']}` | Stale: `{sla['stale']}`",
            "",
        ]
    )
    if sla["items"]:
        lines.append("| Status | Task | Owner | Due Date | Days Remaining | Age (d) |")
        lines.append("| :--- | :--- | :--- | :--- | ---: | ---: |")
        for item in sla["items"]:
            rem = "-" if item["days_remaining"] is None else str(item["days_remaining"])
            lines.append(
                f"| `{item['status']}` | {item['task']} | {item['owner']} | {item['due_date'] or '-'} | {rem} | {item['age_days']} |"
            )
    else:
        lines.append("_No action items recorded._")
    return "\n".join(lines) + "\n"
