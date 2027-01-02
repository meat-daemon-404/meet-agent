"""Tests for MeetAgent v0.4.0 decision-conflict detector and speaker momentum/sentiment timeline."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from meet_agent import __version__
from meet_agent.config import Settings
from meet_agent.engine.orchestrator import MeetingOrchestrator
from meet_agent.insights import (
    SCHEMA_VERSION,
    compute_meeting_insights,
    compute_speaker_momentum_timeline,
    detect_decision_conflicts,
    format_insights_markdown,
    score_utterance_sentiment,
)
from meet_agent.main import create_app
from meet_agent.mcp_server import create_embedded_mcp
from meet_agent.models import DecisionItem, IdeaItem, MeetingSession, TranscriptSegment
from meet_agent.store import SessionStore


def _make_session(tmp_path: Path, *, conflicts: bool = True) -> MeetingSession:
    start = datetime(2027, 1, 2, 10, 0, 0, tzinfo=timezone.utc)
    sess = MeetingSession(
        id="meet_v04_demo",
        meeting_code="888777666",
        meeting_title="v0.4.0 Insights Review",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
        started_at=start,
        ended_at=start + timedelta(minutes=8),
        transcript=[
            TranscriptSegment(
                speaker="Alice",
                text="We have a serious blocker and delay risk on the database migration.",
                timestamp=start + timedelta(seconds=10),
            ),
            TranscriptSegment(
                speaker="Bob",
                text="Should we switch quiet hours to UTC or keep local timezone?",
                timestamp=start + timedelta(minutes=2),
            ),
            TranscriptSegment(
                speaker="Alice",
                text="Agreed, let's confirm and ship the release now. Everything looks great and clear!",
                timestamp=start + timedelta(minutes=4),
            ),
            TranscriptSegment(
                speaker="Carol",
                text="没问题，方案很清晰，支持上线！",
                timestamp=start + timedelta(minutes=6),
            ),
        ],
    )
    if conflicts:
        sess.memory.decisions.extend(
            [
                DecisionItem(
                    summary="Keep outbound TTS rate cap at 6 per minute for live meetings",
                    decided_by="Bob",
                    evidence_quote="6 per minute",
                    confidence=0.9,
                ),
                DecisionItem(
                    summary="Set outbound TTS rate cap at 20 per minute for live meetings",
                    decided_by="Alice",
                    evidence_quote="20 per minute",
                    confidence=0.88,
                ),
            ]
        )
    else:
        sess.memory.decisions.append(
            DecisionItem(
                summary="Adopt SQLite local-first storage for v0.4.0",
                decided_by="Alice",
                evidence_quote="采用 SQLite 本地优先存储",
                confidence=0.94,
            )
        )
    return sess


def test_version_is_040():
    assert __version__ == "0.4.0"


def test_detect_polarity_conflict_en():
    d1 = DecisionItem(summary="Enable automatic recording for all meetings", decided_by="A", evidence_quote="yes")
    d2 = DecisionItem(summary="Disable automatic recording for all meetings", decided_by="B", evidence_quote="no")
    res = detect_decision_conflicts([d1, d2])
    assert res["status"] == "critical"
    assert any(c["kind"] == "polarity" and c["severity"] == "high" for c in res["conflicts"])


def test_detect_polarity_conflict_zh():
    d1 = DecisionItem(summary="采用云端同步会议录音方案", decided_by="A", evidence_quote="采用")
    d2 = DecisionItem(summary="不采用云端同步会议录音方案", decided_by="B", evidence_quote="不采用")
    res = detect_decision_conflicts([d1, d2])
    assert res["conflict_count"] >= 1
    assert res["high_severity_count"] >= 1
    assert any(c["kind"] == "polarity" for c in res["conflicts"])


def test_detect_numeric_threshold_conflict():
    d1 = DecisionItem(summary="Enforce outbound TTS rate limit of 6/min", decided_by="A", evidence_quote="6/min")
    d2 = DecisionItem(summary="Raise outbound TTS rate limit to 20 per minute", decided_by="B", evidence_quote="20 per minute")
    res = detect_decision_conflicts([d1, d2])
    assert res["status"] == "critical"
    assert any(c["kind"] == "numeric" and c["group"] == "per_min" for c in res["conflicts"])


def test_detect_numeric_same_value_not_flagged():
    d1 = DecisionItem(summary="Enforce outbound TTS rate limit of 6/min", decided_by="A", evidence_quote="6/min")
    d2 = DecisionItem(summary="Confirm outbound TTS rate limit at 6 per minute", decided_by="B", evidence_quote="6/min")
    res = detect_decision_conflicts([d1, d2])
    assert res["conflict_count"] == 0
    assert res["status"] == "clean"


def test_detect_timeline_conflict():
    d1 = DecisionItem(summary="Ship mobile adapter beta release on 2027-01-15", decided_by="A", evidence_quote="Jan 15")
    d2 = DecisionItem(summary="Ship mobile adapter beta release on 2027-02-01", decided_by="B", evidence_quote="Feb 1")
    res = detect_decision_conflicts([d1, d2])
    assert res["status"] == "review_required"
    assert any(c["kind"] == "timeline" for c in res["conflicts"])


def test_detect_quarter_and_zh_date_conflict():
    d1 = DecisionItem(summary="发布移动端适配器灰度版本 Q1 2027", decided_by="A", evidence_quote="Q1")
    d2 = DecisionItem(summary="发布移动端适配器灰度版本 Q3 2027", decided_by="B", evidence_quote="Q3")
    res = detect_decision_conflicts([d1, d2])
    assert any(c["kind"] == "timeline" for c in res["conflicts"])


def test_detect_exclusive_option_conflicts():
    d1 = DecisionItem(summary="Use SQLite as the primary metadata store", decided_by="A", evidence_quote="SQLite")
    d2 = DecisionItem(summary="Use PostgreSQL as the primary metadata store", decided_by="B", evidence_quote="PostgreSQL")
    res = detect_decision_conflicts([d1, d2])
    assert res["status"] == "critical"
    assert any(c["kind"] == "option" and c["group"] == "database" for c in res["conflicts"])

    t1 = DecisionItem(summary="Evaluate quiet hours in UTC timezone", decided_by="A", evidence_quote="UTC")
    t2 = DecisionItem(summary="Evaluate quiet hours in local timezone", decided_by="B", evidence_quote="local")
    res_tz = detect_decision_conflicts([t1, t2])
    assert any(c["kind"] == "option" and c["group"] == "timezone" for c in res_tz["conflicts"])


def test_idea_tension_respects_include_ideas_flag():
    d1 = DecisionItem(summary="Adopt SQLite local-first storage", decided_by="A", evidence_quote="SQLite")
    i1 = IdeaItem(content="Maybe migrate to PostgreSQL later", proposer="B", status="needs_confirmation")
    i2 = IdeaItem(content="Or maybe MySQL later", proposer="C", status="exploring")

    with_ideas = detect_decision_conflicts([d1], [i1, i2], include_ideas=True)
    assert with_ideas["status"] == "review_required"
    assert all(c["kind"] == "idea_tension" and c["severity"] == "medium" for c in with_ideas["conflicts"])
    assert with_ideas["conflict_count"] == 2  # ideas vs decision only, never idea vs idea

    no_ideas = detect_decision_conflicts([d1], [i1, i2], include_ideas=False)
    assert no_ideas["conflict_count"] == 0
    assert no_ideas["status"] == "clean"


def test_unrelated_decisions_stay_clean():
    d1 = DecisionItem(summary="Approve design typography guidelines for mobile cards", decided_by="A", evidence_quote="ok")
    d2 = DecisionItem(summary="Reject legacy fax gateway retry queue", decided_by="B", evidence_quote="drop")
    res = detect_decision_conflicts([d1, d2])
    assert res["status"] == "clean"
    assert res["conflict_count"] == 0


def test_sentiment_scoring_bilingual_and_negation():
    pos_en = score_utterance_sentiment("Agreed, looks great and ready to ship!")
    assert pos_en["label"] == "positive" and pos_en["score"] > 0

    neg_en = score_utterance_sentiment("Blocked by critical error and delay risk.")
    assert neg_en["label"] == "negative" and neg_en["score"] < 0

    neg_flip = score_utterance_sentiment("This is not ready yet.")
    assert neg_flip["score"] <= 0

    pos_zh = score_utterance_sentiment("没问题，方案非常清晰，支持上线！")
    assert pos_zh["label"] == "positive" and pos_zh["score"] > 0

    neg_zh = score_utterance_sentiment("担心有严重风险和阻塞问题，需要延期。")
    assert neg_zh["label"] == "negative" and neg_zh["score"] < 0

    q = score_utterance_sentiment("谁来负责下周的验收？")
    assert q["is_question"] is True

    empty = score_utterance_sentiment("   ")
    assert empty["label"] == "neutral" and empty["score"] == 0.0 and empty["is_question"] is False


def test_speaker_momentum_timeline_and_trends(tmp_path: Path):
    sess = _make_session(tmp_path)
    mom = compute_speaker_momentum_timeline(sess, bucket_count=3)
    assert mom["overall"]["total_segments"] == 4
    assert mom["overall"]["handoff_count"] == 3
    assert mom["overall"]["question_count"] == 1
    assert mom["overall"]["peak_momentum_seq"] is not None
    assert mom["overall"]["sentiment_shift"] > 0
    assert len(mom["buckets"]) == 3
    assert len(mom["timeline"]) == 4

    alice = next(s for s in mom["per_speaker"] if s["speaker"] == "Alice")
    assert alice["sentiment_trend"] == "rising"
    assert alice["positive_count"] == 1 and alice["negative_count"] == 1


def test_empty_session_insights_and_markdown(tmp_path: Path):
    sess = MeetingSession(
        id="meet_empty_ins",
        meeting_code="000",
        meeting_title="Silent Room",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
    )
    report = compute_meeting_insights(sess)
    assert report["schema_version"] == SCHEMA_VERSION
    assert report["conflicts"]["status"] == "clean"
    assert report["momentum"]["overall"]["dominant_mood"] == "neutral"
    md = format_insights_markdown(report)
    assert "_No decision contradictions detected._" in md
    assert "_No transcript turns recorded._" in md


def test_insights_markdown_with_conflicts(tmp_path: Path):
    sess = _make_session(tmp_path, conflicts=True)
    md = format_insights_markdown(compute_meeting_insights(sess))
    assert "# Meeting Insights:" in md
    assert "## Decision Conflicts & Contradictions" in md
    assert "## Speaker Sentiment & Momentum" in md
    assert "`HIGH`" in md


async def test_api_insights_endpoint_and_mcp_tool(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["version"] == "0.4.0"
        joined = client.post(
            "/api/session/join",
            json={"meeting_code": "444333", "adapter": "simulator", "brain": "demo", "send_join_notice": False},
        ).json()
        sid = joined["id"]
        client.post("/api/session/input", json={"kind": "audio", "speaker": "Alice", "text": "Agreed, great plan!"})
        client.post("/api/session/input", json={"kind": "audio", "speaker": "Bob", "text": "Should we verify latency?"})

        j_resp = client.get(f"/api/sessions/{sid}/insights?bucket_count=4")
        assert j_resp.status_code == 200
        data = j_resp.json()
        assert data["schema_version"] == SCHEMA_VERSION
        assert data["momentum"]["overall"]["total_segments"] == 2

        md_resp = client.get(f"/api/sessions/{sid}/insights?format=md")
        assert md_resp.status_code == 200 and "# Meeting Insights:" in md_resp.text

        assert client.get(f"/api/sessions/{sid}/insights?format=xml").status_code == 400
        assert client.get(f"/api/sessions/{sid}/insights?bucket_count=0").status_code == 400
        assert client.get("/api/sessions/does_not_exist/insights").status_code == 404

        orch: MeetingOrchestrator = app.state.orchestrator
        mcp = create_embedded_mcp(orch)
        mcp_res = await mcp.call_tool("meeting_get_insights", {"bucket_count": 3})
        assert SCHEMA_VERSION in str(mcp_res)

        client.post("/api/session/leave")


def test_cli_insights_json_md_and_fail_on_conflict(tmp_path: Path):
    store = SessionStore(tmp_path)
    bad = _make_session(tmp_path, conflicts=True)
    clean = _make_session(tmp_path, conflicts=False).model_copy(update={"id": "meet_v04_clean"})
    store.save(bad)
    store.save(clean)

    env = dict(**os.environ, MEET_AGENT_DATA_DIR=str(tmp_path))

    r_json = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "insights", bad.id, "--format", "json"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r_json.returncode == 0
    assert json.loads(r_json.stdout)["conflicts"]["status"] == "critical"

    r_md = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "insights", bad.id, "--format", "md"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r_md.returncode == 0 and "Decision Conflicts" in r_md.stdout

    r_fail = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "insights", bad.id, "--fail-on-conflict"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r_fail.returncode == 2

    r_ok = subprocess.run(
        [sys.executable, "-m", "meet_agent.cli", "insights", clean.id, "--fail-on-conflict"],
        capture_output=True, text=True, env=env, encoding="utf-8",
    )
    assert r_ok.returncode == 0


def test_momentum_single_turn_and_default_speaker(tmp_path: Path):
    sess = MeetingSession(
        id="meet_single",
        meeting_code="111",
        meeting_title="One Turn",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
        transcript=[TranscriptSegment(speaker=" ", text="Confirmed!", timestamp=datetime(2027, 1, 2, tzinfo=timezone.utc))],
    )
    mom = compute_speaker_momentum_timeline(sess)
    assert mom["overall"]["handoff_count"] == 0
    assert mom["overall"]["sentiment_shift"] == 0.0
    assert mom["per_speaker"][0]["speaker"] == "Unknown"
    assert mom["per_speaker"][0]["sentiment_trend"] == "steady"


def test_insights_reexports_from_cli_and_pages_build(tmp_path: Path):
    res = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts" / "build_pages.py"), "--out-dir", str(tmp_path / "site")],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr
    summary = json.loads(res.stdout)
    assert summary["has_http_url"] is False
    files = {d["file"] for d in summary["downloads"]}
    assert "sample-insights.json" in files and "sample-insights.md" in files
