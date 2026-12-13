"""Stale editor requests must not replace someone else's newer work."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from meet_agent.config import Settings
from meet_agent.main import create_app
from meet_agent.models import Artifact, MeetingSession


@pytest.mark.parametrize("kind", ["doc", "whiteboard"])
@pytest.mark.parametrize("reason", ["stale", "missing_id", "unknown_id"])
async def test_conflicting_editor_save_does_not_write_or_broadcast(tmp_path: Path, kind: str, reason: str):
    app = create_app(Settings(data_dir=tmp_path, workspace_dir=tmp_path, default_brain="demo"))
    orch = app.state.orchestrator
    original = Artifact(kind=kind, title="Notes", content="old")
    session = MeetingSession(
        meeting_code="fixture", meeting_title="Offline", display_name="Test",
        adapter_name="simulator", brain_id="demo", workspace_dir=str(tmp_path), artifacts=[original],
    )
    orch.session = session
    payload = {"kind": kind, "title": original.title, "artifact_id": original.id, "expected_version": 1}
    endpoint = "/api/session/artifacts"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(endpoint, json={**payload, "content": "new", "mermaid": "graph LR; A-->B"})
        assert first.status_code == 200
        saved = first.json()
        assert saved["id"] == original.id and saved["version"] == 2
        if reason != "stale":
            payload["expected_version"] = 2
            payload["artifact_id"] = "unknown" if reason == "unknown_id" else None
        queue = orch.subscribe()
        try:
            late = await client.post(endpoint, json={**payload, "content": "other", "mermaid": ""})
            assert late.status_code == 409
            assert queue.empty()
            assert (await client.get("/api/session")).json()["session"]["artifacts"] == [saved]
            reopened = orch.store.load(session.id)
            assert reopened is not None
            assert [a.model_dump(mode="json") for a in reopened.artifacts] == [saved]
        finally:
            orch.unsubscribe(queue)
