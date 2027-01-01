"""Comprehensive tests for MeetAgent v0.2.0 safety policy engine and structured recap exporter."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meet_agent.config import Settings
from meet_agent.engine.memory_graph import apply_memory_ops
from meet_agent.engine.orchestrator import MeetingOrchestrator
from meet_agent.exporter import (
    export_session_files,
    export_session_json,
    export_session_srt,
    format_srt_time,
)
from meet_agent.main import create_app
from meet_agent.mcp_server import create_embedded_mcp
from meet_agent.models import (
    JoinSessionRequest,
    MeetingSession,
    PermissionRequest,
    TranscriptSegment,
)
from meet_agent.policy import (
    MeetingPolicy,
    MeetingPolicyEngine,
    QuietHours,
    is_within_quiet_hours,
    load_policy_file,
)
from meet_agent.store import SessionStore


def _sample_session(tmp_path: Path) -> MeetingSession:
    start = datetime(2027, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
    sess = MeetingSession(
        id="meet_v02_demo",
        meeting_code="999888777",
        meeting_title="v0.2.0 Architecture Review",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
        started_at=start,
        transcript=[
            TranscriptSegment(
                speaker="Alice",
                text="我们今天确认采用 SQLite 本地优先存储方案。",
                timestamp=start + timedelta(seconds=1),
            ),
            TranscriptSegment(
                speaker="Bob",
                text="Agreed, let us also benchmark latency across 1000 turns before launching.",
                timestamp=start + timedelta(seconds=2),
            ),
            TranscriptSegment(
                speaker="Carol",
                text="谁来负责下周的兼容性验收文档？",
                timestamp=start + timedelta(seconds=8),
            ),
        ],
    )
    apply_memory_ops(
        sess.memory,
        {
            "decisions": [
                {
                    "summary": "Adopt SQLite local-first storage",
                    "decided_by": "Alice",
                    "evidence_quote": "我们今天确认采用 SQLite 本地优先存储方案",
                    "confidence": 0.92,
                },
                {
                    "summary": "Rewrite web client in Svelte",
                    "decided_by": "Bob",
                    "evidence_quote": "maybe later",
                    "confidence": 0.4,
                },
            ],
            "action_items": [
                {"task": "Write compatibility checklist", "owner": "待认领", "due_date": "2027-01-08"},
            ],
            "open_questions": [
                {"question": "Should quiet hours follow UTC or local timezone?", "raised_by": "Carol"},
            ],
        },
    )
    sess.permissions.append(
        PermissionRequest(
            brain_id="demo",
            tool_name="delete_file",
            summary="Attempted cleanup of old log",
            status="denied",
        )
    )
    return sess


def test_policy_blocks_secrets_and_custom_patterns():
    engine = MeetingPolicyEngine(MeetingPolicy(blocked_patterns=["CONFIDENTIAL_CODENAME", "[invalid-regex"]))

    d_key = engine.evaluate_chat("Here is sk-proj-0123456789abcdefghij for testing")
    assert not d_key.allowed and d_key.rule == "secret_leak_guard"

    d_gh = engine.evaluate_speak("Token ghp_abcdefghijklmnopqrstuvwxyz012345")
    assert not d_gh.allowed and d_gh.rule == "secret_leak_guard"

    d_custom = engine.evaluate_chat("Mentioned confidential_codename on air")
    assert not d_custom.allowed and d_custom.rule == "blocked_pattern"

    # Literal fallback for invalid regex must not crash
    d_lit = engine.evaluate_chat("contains [invalid-regex verbatim")
    assert not d_lit.allowed and d_lit.rule == "blocked_pattern"

    assert engine.evaluate_chat("Normal meeting summary message").allowed is True
    assert len(engine.get_events()) == 4


def test_policy_rate_limits_quiet_hours_mute_and_hitl():
    qh = QuietHours(start="23:00", end="07:00")
    assert is_within_quiet_hours(qh, datetime(2027, 1, 1, 23, 30, tzinfo=timezone.utc)) is True
    assert is_within_quiet_hours(qh, datetime(2027, 1, 1, 6, 59, tzinfo=timezone.utc)) is True
    assert is_within_quiet_hours(qh, datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)) is False

    engine = MeetingPolicyEngine(
        MeetingPolicy(
            max_speaks_per_minute=2,
            max_chats_per_minute=2,
            quiet_hours=qh,
            allow_chat_during_quiet_hours=True,
        )
    )
    noon = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    midnight = datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc)

    # Speak rate limiting + window expiration
    assert engine.evaluate_speak("one", now_mono=100.0, now_dt=noon).allowed is True
    assert engine.evaluate_speak("two", now_mono=110.0, now_dt=noon).allowed is True
    blocked = engine.evaluate_speak("three", now_mono=120.0, now_dt=noon)
    assert not blocked.allowed and blocked.action == "rate_limit"
    assert engine.evaluate_speak("four", now_mono=165.0, now_dt=noon).allowed is True

    # Overnight quiet hours silences TTS while allowing chat
    q_speak = engine.evaluate_speak("late message", now_mono=200.0, now_dt=midnight)
    assert not q_speak.allowed and q_speak.action == "quiet_hours"
    assert engine.evaluate_chat("quiet chat", now_mono=200.0, now_dt=midnight).allowed is True

    # High-risk tool HITL trigger
    t_dec = engine.evaluate_tool("git_push_force")
    assert not t_dec.allowed and t_dec.action == "require_hitl"
    assert engine.evaluate_tool("read_transcript").allowed is True

    # Global mute
    engine.update_policy(MeetingPolicy(muted=True))
    assert engine.evaluate_chat("hello").action == "deny"
    assert engine.evaluate_speak("hello").action == "deny"


def test_load_policy_file(tmp_path: Path):
    p = tmp_path / "policy.json"
    p.write_text(json.dumps({"max_speaks_per_minute": 3, "muted": False, "blocked_patterns": ["secretword"]}), encoding="utf-8")
    loaded = load_policy_file(p)
    assert loaded.max_speaks_per_minute == 3
    assert loaded.blocked_patterns == ["secretword"]


def test_export_session_srt_json_and_atomic_files(tmp_path: Path):
    sess = _sample_session(tmp_path)
    store = SessionStore(tmp_path)

    assert format_srt_time(3723456) == "01:02:03,456"
    srt = export_session_srt(sess)
    assert srt.count(" --> ") == 3
    ranges = re.findall(r"(\d\d:\d\d:\d\d,\d{3}) --> (\d\d:\d\d:\d\d,\d{3})", srt)
    assert len(ranges) == 3
    for i in range(len(ranges)):
        assert ranges[i][1] > ranges[i][0]
        if i > 0:
            assert ranges[i][0] >= ranges[i - 1][1]

    archive = export_session_json(
        sess,
        policy_events=[{"action": "deny", "rule": "secret_leak_guard", "reason": "blocked key"}],
    )
    assert archive["schema_version"] == "meet-agent/0.2"
    assert len(archive["decisions"]) == 1
    assert len(archive["action_items"]) == 1
    risk_kinds = {r["kind"] for r in archive["risks"]}
    assert {"unverified_decision", "unassigned_action", "open_question", "permission_denied", "policy_blocked"}.issubset(risk_kinds)

    out_dir = tmp_path / "exports"
    written = export_session_files(sess, out_dir, store=store, formats=("md", "srt", "json"))
    assert set(written.keys()) == {"md", "srt", "json"}
    assert all(p.exists() for p in written.values())
    assert not list(out_dir.glob("*.tmp"))

    # Reject traversal session ID and unknown format
    bad_sess = sess.model_copy(update={"id": "../escape"})
    with pytest.raises(ValueError):
        export_session_files(bad_sess, out_dir, store=store)
    with pytest.raises(ValueError):
        export_session_files(sess, out_dir, store=store, formats=("xml",))


async def test_api_policy_export_and_mcp_export_recap(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        joined = client.post(
            "/api/session/join",
            json={"meeting_code": "123456", "adapter": "simulator", "brain": "demo", "send_join_notice": False},
        ).json()
        sid = joined["id"]

        client.post("/api/session/input", json={"kind": "audio", "speaker": "Alice", "text": "大家好，开始评审。"})

        # Update policy & verify secret leak blocked in chat
        p_resp = client.post("/api/policy", json={"muted": False, "max_speaks_per_minute": 2, "blocked_patterns": ["DO_NOT_SAY"]})
        assert p_resp.status_code == 200
        blocked_chat = client.post("/api/session/chat", json={"text": "Here is sk-proj-0123456789abcdefghij"}).json()
        assert "BLOCKED:secret_leak_guard" in blocked_chat["text"]

        md_resp = client.get(f"/api/sessions/{sid}/export?format=md")
        assert md_resp.status_code == 200 and "# " in md_resp.text

        srt_resp = client.get(f"/api/sessions/{sid}/export?format=srt")
        assert srt_resp.status_code == 200 and " --> " in srt_resp.text

        json_resp = client.get(f"/api/sessions/{sid}/export?format=json")
        assert json_resp.status_code == 200
        assert json_resp.json()["schema_version"] == "meet-agent/0.2"

        bad_fmt = client.get(f"/api/sessions/{sid}/export?format=pdf")
        assert bad_fmt.status_code == 400

        # MCP export recap tool
        orch: MeetingOrchestrator = app.state.orchestrator
        mcp = create_embedded_mcp(orch)
        res = await mcp.call_tool("meeting_export_recap", {"format": "json"})
        assert "meet-agent/0.2" in str(res)

        client.post("/api/session/leave")
