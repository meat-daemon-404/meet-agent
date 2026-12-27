"""Offline regressions for session history listing races."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path

import pytest

from meet_agent.store import SessionStore


def _write_session(store: SessionStore, name: str, mtime: int) -> Path:
    path = store.sessions_dir / f"{name}.json"
    path.write_text(json.dumps({
        "id": name,
        "meeting_title": f"Synthetic {name}",
        "memory": {"decisions": [{}], "ideas": [], "action_items": [{}, {}]},
        "artifacts": [{}],
    }), encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.mark.asyncio
async def test_sessions_endpoint_keeps_healthy_history_after_vanish(tmp_path, monkeypatch):
    # ASGI calls stay in-process and use only this temporary data directory.
    from httpx import ASGITransport, AsyncClient
    from meet_agent.config import Settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEET_AGENT_DATA_DIR", str(tmp_path / "default"))
    monkeypatch.setenv("MEET_AGENT_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setenv("MEET_AGENT_DEFAULT_BRAIN", "demo")
    monkeypatch.setenv("MEET_AGENT_ASR_PROVIDER", "mock")
    monkeypatch.setenv("MEET_AGENT_TTS_PROVIDER", "mock")
    from meet_agent.main import create_app

    app = create_app(Settings(
        _env_file=None, data_dir=tmp_path / "data", workspace_dir=tmp_path,
        default_brain="demo", asr_provider="mock", tts_provider="mock",
    ))
    store = app.state.orchestrator.store
    older = _write_session(store, "older", 100)
    gone = _write_session(store, "gone", 200)
    newer = _write_session(store, "newer", 300)
    before = {path: path.read_bytes() for path in (older, newer)}
    original_glob = Path.glob

    def race_glob(path, pattern, *args, **kwargs):
        paths = list(original_glob(path, pattern, *args, **kwargs))
        if path == store.sessions_dir and pattern == "*.json":
            gone.unlink()
        return iter(paths)

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://fixture",
    ) as client:
        with monkeypatch.context() as race:
            race.setattr(Path, "glob", race_glob)
            response = await client.get("/api/sessions")
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == ["newer", "older"]
        assert all(item["actions_count"] == 2 for item in response.json())
        assert (await client.get("/api/sessions")).json() == response.json()
    assert before == {path: path.read_bytes() for path in before}


def test_list_sessions_isolates_stat_error_and_preserves_ties(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    a = _write_session(store, "a", 100)
    b = _write_session(store, "b", 100)
    bad = _write_session(store, "bad", 400)
    latest = _write_session(store, "latest", 500)
    corrupt = store.sessions_dir / "broken.json"
    corrupt.write_text("{not json", encoding="utf-8")
    listing = [b, bad, a, latest, corrupt]
    before = {path: path.read_bytes() for path in listing}
    original_stat = Path.stat
    original_glob = Path.glob

    def stat(path, *args, **kwargs):
        if path == bad:
            raise PermissionError(errno.EACCES, "synthetic unavailable metadata")
        return original_stat(path, *args, **kwargs)

    def glob(path, pattern, *args, **kwargs):
        if path == store.sessions_dir and pattern == "*.json":
            return iter(listing)
        return original_glob(path, pattern, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "stat", stat)
        fault.setattr(Path, "glob", glob)
        rows = store.list_sessions()
    assert [r["id"] for r in rows] == ["latest", "b", "a"]
    assert all(r["decisions_count"] == 1 and r["artifacts_count"] == 1 for r in rows)
    assert before == {path: path.read_bytes() for path in before}
    assert "bad" in [r["id"] for r in store.list_sessions()]


def test_list_sessions_preserves_directory_scan_error(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)

    def glob(*args, **kwargs):
        raise PermissionError("synthetic whole-directory failure")

    with monkeypatch.context() as fault:
        fault.setattr(Path, "glob", glob)
        with pytest.raises(PermissionError):
            store.list_sessions()
