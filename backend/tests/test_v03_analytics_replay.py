"""Tests for MeetAgent v0.3.0 analytics, speaker talk-ratio, action-item SLA, and JSONL replay."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meet_agent import __version__
from meet_agent.analytics import (
    compute_action_item_sla,
    compute_meeting_analytics,
    format_analytics_markdown,
)
from meet_agent.config import Settings
from meet_agent.engine.orchestrator import MeetingOrchestrator
from meet_agent.main import create_app
from meet_agent.mcp_server import create_embedded_mcp
from meet_agent.models import (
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
from meet_agent.replay import (
    format_event_log_jsonl,
    load_event_log_jsonl,
    parse_event_log_jsonl,
    replay_event_log,
    session_to_event_log,
    write_event_log_jsonl,
)
from meet_agent.store import SessionStore


def _build_rich_session(tmp_path: Path) -> MeetingSession:
    start = datetime(2027, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    return MeetingSession(
        id="meet_v03_demo",
        meeting_code="555666777",
        meeting_title="v0.3.0 Sprint Retro & Architecture",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
        started_at=start,
        ended_at=start + timedelta(minutes=10),
        status=SessionStatus.ENDED,
        transcript=[
            TranscriptSegment(
                speaker="Alice",
                text="我们今天确认上线 v0.3.0 分析引擎和 JSONL 回放工具。",
                timestamp=start + timedelta(seconds=10),
                confidence=0.95,
            ),
            TranscriptSegment(
                speaker="Bob",
                text="Sounds good, I will ship the CI benchmark gate by Friday.",
                timestamp=start + timedelta(minutes=3),
                confidence=0.90,
            ),
            TranscriptSegment(
                speaker="Alice",
                text="另外请确保 SLA 过期告警覆盖未认领任务。",
                timestamp=start + timedelta(minutes=6),
                confidence=0.92,
            ),
            TranscriptSegment(
                speaker="Carol",
                text="OK",
                timestamp=start + timedelta(minutes=9),
                confidence=0.80,
            ),
        ],
        chat_history=[
            ChatMessage(sender="Bob", text="Posting dashboard link", timestamp=start + timedelta(minutes=4)),
        ],
        artifacts=[
            Artifact(kind="doc", title="Retro Notes", content="Summary body", version=2, updated_at=start + timedelta(minutes=7)),
        ],
        permissions=[
            PermissionRequest(brain_id="demo", tool_name="shell_exec", summary="Blocked command", status="denied", timestamp=start + timedelta(minutes=5)),
        ],
    )


def _populate_memory(sess: MeetingSession) -> None:
    start = sess.started_at
    sess.memory.decisions.append(
        DecisionItem(
            summary="Ship v0.3.0 analytics & JSONL replay",
            decided_by="Alice",
            evidence_quote="我们今天确认上线 v0.3.0 分析引擎和 JSONL 回放工具",
            evidence_ts=start + timedelta(seconds=20),
            confidence=0.93,
        )
    )
    sess.memory.ideas.append(
        IdeaItem(
            content="Maybe move UI to WebAssembly",
            proposer="Carol",
            status="needs_confirmation",
            downgraded_reason="confidence below threshold",
            evidence_ts=start + timedelta(minutes=2),
        )
    )
    sess.memory.open_questions.extend(
        [
            OpenQuestion(question="Retention policy for JSONL?", raised_by="Carol", resolved=True, resolution="30 days", timestamp=start + timedelta(minutes=1)),
            OpenQuestion(question="Enable quiet hours globally?", raised_by="Bob", resolved=False, timestamp=start + timedelta(minutes=5)),
        ]
    )
    sess.memory.action_items.extend(
        [
            ActionItem(task="Ship CI gate", owner="Bob", due_date="2027-01-03", needs_owner=False, completed=False, timestamp=start),
            ActionItem(task="Write migration guide", owner="Alice", due_date="2026-12-30", needs_owner=False, completed=False, timestamp=start - timedelta(days=3)),
            ActionItem(task="Verify replay CLI", owner="Bob", due_date="2026-12-31", needs_owner=False, completed=True, timestamp=start - timedelta(days=2)),
            ActionItem(task="Assign security owner", owner="待认领", due_date=None, needs_owner=True, completed=False, timestamp=start - timedelta(days=10)),
            ActionItem(task="Draft Q2 roadmap", owner="Alice", due_date="2027-01-20", needs_owner=False, completed=False, timestamp=start),
        ]
    )


def test_version_is_040():
    assert __version__ == "0.4.0"


def test_speaker_talk_ratio_and_bilingual_units(tmp_path: Path):
    sess = _build_rich_session(tmp_path)
    _populate_memory(sess)
    report = compute_meeting_analytics(
        sess,
        as_of=date(2027, 1, 1),
        policy_events=[{"action": "deny", "rule": "secret_leak_guard"}],
    )

    assert report["schema_version"] == "meet-agent/0.3-analytics"
    assert report["duration_seconds"] == 600.0
    assert report["summary"]["unique_speakers"] == 3
    assert report["summary"]["decisions"] == 1
    assert report["summary"]["downgraded_ideas"] == 1
    assert report["summary"]["decision_guardrail_rate"] == 0.5
    assert report["summary"]["question_resolution_rate"] == 0.5
    assert report["summary"]["policy_blocked"] == 1
    assert report["summary"]["permissions_denied"] == 1
    assert report["summary"]["dominant_speaker"] == "Alice"

    total_ratio = sum(sp["talk_ratio"] for sp in report["speakers"])
    assert 0.99 <= total_ratio <= 1.01
    alice = next(sp for sp in report["speakers"] if sp["speaker"] == "Alice")
    assert alice["decisions_owned"] == 1
    assert alice["actions_owned"] == 2
    assert len(report["timeline_buckets"]) == 4


def test_empty_session_analytics(tmp_path: Path):
    sess = MeetingSession(
        id="meet_empty",
        meeting_code="000",
        meeting_title="Empty Room",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
    )
    report = compute_meeting_analytics(sess, as_of=date(2027, 1, 1))
    assert report["summary"]["unique_speakers"] == 0
    assert report["summary"]["dominant_speaker"] is None
    assert report["summary"]["balance_index"] == 0.0
    assert report["timeline_buckets"] == []
    assert report["sla"]["sla_health"] == "healthy"
    md = format_analytics_markdown(report)
    assert "_No transcript data_" in md
    assert "_No action items recorded._" in md


def test_action_item_sla_classification():
    ref = date(2027, 1, 10)
    base = datetime(2027, 1, 1, tzinfo=timezone.utc)
    items = [
        ActionItem(task="Done", owner="A", due_date="2027-01-05", needs_owner=False, completed=True, timestamp=base),
        ActionItem(task="Late", owner="B", due_date="2027-01-08", needs_owner=False, completed=False, timestamp=base),
        ActionItem(task="Soon", owner="C", due_date="2027-01-12", needs_owner=False, completed=False, timestamp=base),
        ActionItem(task="Future", owner="D", due_date="2027-01-25", needs_owner=False, completed=False, timestamp=base),
        ActionItem(task="Stale Unassigned", owner="待认领", due_date="not-a-date", needs_owner=True, completed=False, timestamp=base),
    ]
    sla = compute_action_item_sla(items, as_of=ref, due_soon_days=2, stale_after_days=7)
    assert sla["sla_health"] == "critical"
    assert sla["completed"] == 1
    assert sla["overdue"] == 1
    assert sla["due_soon"] == 1
    assert sla["on_track"] == 1
    assert sla["unscheduled"] == 1
    assert sla["unassigned"] == 1
    assert sla["stale"] == 1
    assert sla["completion_rate"] == 0.2


def test_action_item_sla_at_risk_health():
    ref = date(2027, 1, 10)
    items = [
        ActionItem(task="Soon", owner="A", due_date="2027-01-11", needs_owner=False, completed=False, timestamp=datetime(2027, 1, 9, tzinfo=timezone.utc)),
    ]
    sla = compute_action_item_sla(items, as_of=ref)
    assert sla["sla_health"] == "at_risk"
    assert sla["overdue"] == 0 and sla["due_soon"] == 1


def test_action_item_sla_iso_timestamp_due_date():
    sla = compute_action_item_sla(
        [ActionItem(task="ISO due", owner="A", due_date="2027-01-15T23:59:59Z", needs_owner=False, completed=False)],
        as_of=date(2027, 1, 10),
    )
    assert sla["items"][0]["status"] == "on_track"
    assert sla["items"][0]["days_remaining"] == 5


def test_analytics_markdown_rendering(tmp_path: Path):
    sess = _build_rich_session(tmp_path)
    _populate_memory(sess)
    md = format_analytics_markdown(compute_meeting_analytics(sess, as_of=date(2027, 1, 1)))
    assert "# Meeting Analytics:" in md
    assert "## Speaker Talk-Ratio" in md
    assert "## Action-Item SLA (`CRITICAL`" in md
    assert "| Alice |" in md


def test_event_log_export_monotonic_and_roundtrip(tmp_path: Path):
    sess = _build_rich_session(tmp_path)
    _populate_memory(sess)
    events = session_to_event_log(sess, policy_events=[{"action": "deny", "rule": "secret_leak_guard", "timestamp": sess.started_at.isoformat()}])
    assert events[0]["type"] == "session_start"
    assert events[-1]["type"] == "session_end"
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    offsets = [e["offset_ms"] for e in events]
    assert offsets == sorted(offsets)

    out_path = tmp_path / "events" / "session.jsonl"
    write_event_log_jsonl(events, out_path)
    assert out_path.exists()
    assert not list(out_path.parent.glob("*.tmp"))

    loaded, warns = load_event_log_jsonl(out_path)
    assert warns == [] and len(loaded) == len(events)

    replayed = replay_event_log(loaded, apply_guardrail=True, as_of=date(2027, 1, 1))
    assert replayed["schema_version"] == "meet-agent/0.3-replay"
    assert replayed["event_count"] == len(events)
    assert len(replayed["session"]["transcript"]) == 4
    assert len(replayed["session"]["memory"]["decisions"]) == 1
    assert replayed["analytics"]["summary"]["policy_blocked"] == 1
    assert replayed["session"]["status"] == "ended"


def test_replay_guardrail_downgrades_weak_decision():
    events = [
        {"type": "session_start", "ts": "2027-01-01T00:00:00+00:00", "payload": {"id": "meet_g", "meeting_title": "Guard"}},
        {
            "type": "decision",
            "ts": "2027-01-01T00:01:00+00:00",
            "payload": {"summary": "Rewrite in Rust", "decided_by": "", "evidence_quote": "idk", "confidence": 0.3},
        },
    ]
    with_guard = replay_event_log(events, apply_guardrail=True)
    assert with_guard["downgraded_decisions"] == 1
    assert len(with_guard["session"]["memory"]["decisions"]) == 0
    assert len(with_guard["session"]["memory"]["ideas"]) == 1

    no_guard = replay_event_log(events, apply_guardrail=False)
    assert no_guard["downgraded_decisions"] == 0
    assert len(no_guard["session"]["memory"]["decisions"]) == 1


def test_parse_event_log_jsonl_validation():
    with pytest.raises(ValueError, match="line 2"):
        parse_event_log_jsonl('{"type":"session_start"}\n{bad-json\n')
    with pytest.raises(ValueError, match="string 'type'"):
        parse_event_log_jsonl('{"payload":{}}\n')

    events, warnings = parse_event_log_jsonl('{"type":"session_start"}\n{bad-json\n{"foo":1}\n', skip_invalid=True)
    assert len(events) == 1
    assert len(warnings) == 2


def test_replay_empty_raises_and_unknown_event_warns():
    with pytest.raises(ValueError, match="empty"):
        replay_event_log([])

    res = replay_event_log(
        [
            {"type": "session_start", "ts": "2027-01-01T00:00:00+00:00", "payload": {"id": "meet_u"}},
            {"type": "custom_future_event", "ts": "2027-01-01T00:01:00+00:00", "payload": {"x": 1}},
            {"type": "transcript", "ts": "2027-01-01T00:02:00+00:00", "payload": "bad-payload"},
        ]
    )
    assert len(res["warnings"]) == 2
    assert any("Unknown event type" in w for w in res["warnings"])


def test_replay_dedupes_updated_artifact():
    events = [
        {"type": "session_start", "ts": "2027-01-01T00:00:00+00:00", "payload": {"id": "meet_art"}},
        {"type": "artifact", "ts": "2027-01-01T00:01:00+00:00", "payload": {"id": "art_1", "kind": "doc", "title": "Spec", "content": "v1", "version": 1}},
        {"type": "artifact", "ts": "2027-01-01T00:02:00+00:00", "payload": {"id": "art_1", "kind": "doc", "title": "Spec", "content": "v2", "version": 2}},
    ]
    res = replay_event_log(events)
    assert len(res["session"]["artifacts"]) == 1
    assert res["session"]["artifacts"][0]["version"] == 2
    assert res["session"]["artifacts"][0]["content"] == "v2"


async def test_api_analytics_events_replay_and_mcp_tool(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["version"] == "0.4.0"
        joined = client.post(
            "/api/session/join",
            json={"meeting_code": "111222", "adapter": "simulator", "brain": "demo", "send_join_notice": False},
        ).json()
        sid = joined["id"]

        client.post("/api/session/input", json={"kind": "audio", "speaker": "Alice", "text": "大家好，今天确认发布版本。"})
        client.post("/api/session/input", json={"kind": "audio", "speaker": "Bob", "text": "I agree with shipping v0.3.0."})

        ana = client.get(f"/api/sessions/{sid}/analytics?as_of=2027-01-01")
        assert ana.status_code == 200
        body = ana.json()
        assert body["schema_version"] == "meet-agent/0.3-analytics"
        assert body["summary"]["unique_speakers"] == 2

        assert client.get(f"/api/sessions/{sid}/analytics?as_of=bad-date").status_code == 400
        assert client.get(f"/api/sessions/{sid}/analytics?due_soon_days=-1").status_code == 400

        ev_resp = client.get(f"/api/sessions/{sid}/events.jsonl")
        assert ev_resp.status_code == 200
        assert "application/x-ndjson" in ev_resp.headers["content-type"]

        rep = client.post("/api/replay", json={"jsonl": ev_resp.text, "as_of": "2027-01-01"})
        assert rep.status_code == 200
        assert rep.json()["analytics"]["summary"]["unique_speakers"] == 2

        assert client.post("/api/replay", json={}).status_code == 400
        assert client.post("/api/replay", json={"jsonl": "{bad"}).status_code == 400

        orch: MeetingOrchestrator = app.state.orchestrator
        mcp = create_embedded_mcp(orch)
        mcp_res = await mcp.call_tool("meeting_get_analytics", {"due_soon_days": 3})
        assert "meet-agent/0.3-analytics" in str(mcp_res)

        client.post("/api/session/leave")


def test_api_analytics_404_missing_session(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        assert client.get("/api/sessions/nonexistent_id/analytics").status_code == 404
        assert client.get("/api/sessions/nonexistent_id/events.jsonl").status_code == 404


def test_cli_analytics_export_events_and_replay(tmp_path: Path):
    store = SessionStore(tmp_path)
    sess = _build_rich_session(tmp_path)
    _populate_memory(sess)
    store.save(sess)

    env = dict(**__import__("os").environ, MEET_AGENT_DATA_DIR=str(tmp_path))
    events_path = tmp_path / "out.jsonl"
    replayed_path = tmp_path / "replayed.json"

    r1 = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "analytics", sess.id, "--format", "md", "--as-of", "2027-01-01"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r1.returncode == 0 and "Speaker Talk-Ratio" in r1.stdout

    r2 = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "export-events", sess.id, "--out", str(events_path)],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r2.returncode == 0 and events_path.exists()

    r3 = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "replay", str(events_path), "--out", str(replayed_path), "--as-of", "2027-01-01"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r3.returncode == 0 and replayed_path.exists()
    data = json.loads(r3.stdout)
    assert data["schema_version"] == "meet-agent/0.3-replay"
    assert json.loads(replayed_path.read_text(encoding="utf-8"))["id"] == sess.id


def test_format_event_log_empty():
    assert format_event_log_jsonl([]) == ""


def test_gitignore_ignores_tests_pycache():
    repo_root = Path(__file__).resolve().parents[2]
    res = subprocess.run(
        ["git", "check-ignore", "backend/tests/__pycache__/dummy.pyc"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0


def test_replay_list_payload_and_bad_as_of(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        events = [
            {"type": "session_start", "ts": "2027-01-01T00:00:00+00:00", "payload": {"id": "meet_list"}},
            {"type": "transcript", "ts": "2027-01-01T00:01:00+00:00", "payload": {"speaker": "Dev", "text": "Ready"}},
        ]
        ok = client.post("/api/replay", json={"events": events})
        assert ok.status_code == 200
        assert ok.json()["analytics"]["summary"]["total_segments"] == 1
        assert client.post("/api/replay", json={"events": events, "as_of": "nope"}).status_code == 400
