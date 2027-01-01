"""Regression tests covering security, guardrail, concurrency, and timeout hardening."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from meet_agent.adapters.mumu_android import MuMuAndroidAdapter
from meet_agent.config import Settings
from meet_agent.engine.memory_graph import apply_memory_ops, promote_idea_to_decision
from meet_agent.engine.orchestrator import MeetingOrchestrator
from meet_agent.main import create_app
from meet_agent.mcp_server import create_embedded_mcp
from meet_agent.models import (
    JoinSessionRequest,
    MeetingSession,
    MemoryGraph,
    PermissionRequest,
)
from meet_agent.providers.asr import MockAsrProvider
from meet_agent.providers.tts import MockTtsProvider
from meet_agent.store import SessionStore


def test_decision_guardrail_rejects_nan_and_inf_confidence():
    mem = MemoryGraph()
    ops = {
        "decisions": [
            {
                "summary": "Adopt unverified rewrite",
                "decided_by": "Alice",
                "evidence_quote": "Maybe we should try rewriting it",
                "confidence": float("nan"),
            },
            {
                "summary": "Infinite confidence claim",
                "decided_by": "Bob",
                "evidence_quote": "We discussed scaling later",
                "confidence": "inf",
            },
        ]
    }
    counts = apply_memory_ops(mem, ops, min_decision_confidence=0.75)
    assert counts["decisions"] == 0
    assert counts["downgraded"] == 2
    assert len(mem.decisions) == 0
    assert len(mem.ideas) == 2
    assert all(i.status == "needs_confirmation" for i in mem.ideas)


def test_promote_idea_to_decision_is_idempotent():
    mem = MemoryGraph()
    apply_memory_ops(mem, {"ideas": [{"content": "Ship v1 with SQLite", "proposer": "Carol"}]})
    idea_id = mem.ideas[0].id
    d1 = promote_idea_to_decision(mem, idea_id, decided_by="Carol")
    d2 = promote_idea_to_decision(mem, idea_id, decided_by="Carol")
    assert d1 is not None and d2 is not None
    assert d1.id == d2.id
    assert len(mem.decisions) == 1


def test_session_store_blocks_traversal_and_writes_atomically(tmp_path: Path):
    store = SessionStore(tmp_path)
    for bad_id in ("", "../secret", "a/b", "a\\b", "..", "id with spaces"):
        with pytest.raises(ValueError):
            store._path_for(bad_id)
        assert store.load(bad_id) is None

    sess = MeetingSession(
        id="meet_safe_01",
        meeting_code="123456789",
        meeting_title="Hardening Test",
        display_name="MeetAgent",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
    )
    saved = store.save(sess)
    assert saved.exists()
    assert not list(store.sessions_dir.glob("*.tmp"))
    loaded = store.load("meet_safe_01")
    assert loaded is not None and loaded.meeting_title == "Hardening Test"


def test_mumu_send_chat_shell_quotes_untrusted_text(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    adapter = MuMuAndroidAdapter(settings=settings, asr=MockAsrProvider(), tts=MockTtsProvider())
    captured_cmds: list[tuple[str, ...]] = []

    def fake_adb(*args: str, timeout: float = 10.0):
        captured_cmds.append(args)
        return subprocess.CompletedProcess(args=list(args), returncode=0, stdout=b"", stderr=b"")

    adapter._adb = fake_adb  # type: ignore[method-assign]
    payload = "hello; rm -rf / $(id)"
    assert adapter._send_chat_sync(payload) is True
    bcast = [c for c in captured_cmds if "broadcast" in c]
    assert len(bcast) == 1
    msg_arg = bcast[0][-1]
    assert msg_arg.startswith("'") and msg_arg.endswith("'")
    assert ";" in msg_arg and "$(id)" in msg_arg


async def test_resolve_permission_cannot_overwrite_decided_status(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    orch = MeetingOrchestrator(settings)
    await orch.start_session(JoinSessionRequest(adapter="simulator", brain="demo", send_join_notice=False))
    try:
        assert orch.session is not None
        req = PermissionRequest(brain_id="demo", tool_name="write_file", summary="test")
        orch.session.permissions.append(req)
        res1 = await orch.resolve_permission(req.id, approved=False)
        res2 = await orch.resolve_permission(req.id, approved=True)
        assert res1 is not None and res1.status == "denied"
        assert res2 is not None and res2.status == "denied"
    finally:
        await orch.leave_session()


def test_cors_restricts_external_origins(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        bad = client.get("/api/health", headers={"Origin": "https://evil.example"})
        assert bad.status_code == 200
        assert bad.headers.get("access-control-allow-origin") is None

        ok = client.get("/api/health", headers={"Origin": "http://127.0.0.1:5173"})
        assert ok.status_code == 200
        assert ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"


async def test_mcp_join_rejects_unknown_adapter(tmp_path: Path):
    orch = MeetingOrchestrator(Settings(data_dir=tmp_path))
    mcp = create_embedded_mcp(orch)
    with pytest.raises(Exception) as exc_info:
        await mcp.call_tool("meeting_join", {"meeting_code": "123", "adapter": "typo-adapter"})
    cause = exc_info.value.__cause__ or exc_info.value.__context__
    assert cause is not None and "Unsupported adapter" in str(cause)
    assert orch.session is None
