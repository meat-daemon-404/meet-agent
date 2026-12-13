"""Regression checks for the collaborative editor's save-and-broadcast endpoint."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from meet_agent.config import Settings
from meet_agent.engine.artifacts import upsert_artifact
from meet_agent.main import create_app
from meet_agent.models import Artifact, MeetingSession


@pytest.mark.parametrize("kind", ["doc", "whiteboard"])
@pytest.mark.parametrize(
    ("changes", "expected"),
    [({"content": ""}, ""), ({}, "OLD"), ({"content": "新正文"}, "新正文")],
)
async def test_editor_save_and_broadcast(tmp_path: Path, kind: str, changes: dict, expected: str):
    app = create_app(Settings(data_dir=tmp_path, workspace_dir=tmp_path, default_brain="demo"))
    orch = app.state.orchestrator
    orch.session = MeetingSession(
        meeting_code="fixture", meeting_title="Offline", display_name="Test",
        adapter_name="simulator", brain_id="demo", workspace_dir=str(tmp_path),
    )
    endpoint = "/api/session/artifacts"
    fields = {"kind": kind, "title": "Notes"}
    diagram = "graph LR; A-->B" if kind == "whiteboard" else None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(endpoint, json={**fields, "content": "OLD", "mermaid": diagram})
        assert created.status_code == 200
        original = created.json()
        queue = orch.subscribe()
        try:
            response = await client.post(
                endpoint, json={**fields, "artifact_id": original["id"], "updated_by": "Editor", **changes}
            )
            assert response.status_code == 200
            saved = response.json()
            assert saved["content"] == expected
            assert saved["id"] == original["id"]
            assert saved["version"] == original["version"] + 1
            assert saved["updated_by"] == "Editor"
            assert saved["mermaid"] == diagram
            assert queue.get_nowait() == {"type": "artifact_update", "data": saved}
            assert queue.empty()
            assert (await client.get("/api/session")).json()["session"]["artifacts"] == [saved]
            reopened = orch.store.load(orch.session.id)
            assert reopened is not None
            assert [a.model_dump(mode="json") for a in reopened.artifacts] == [saved]
        finally:
            orch.unsubscribe(queue)


def test_clear_only_the_target_even_with_duplicate_titles():
    first = Artifact(title="Notes", content="FIRST")
    second = Artifact(title="Notes", content="SECOND")
    upsert_artifact([first, second], kind="doc", title="Notes", content="", artifact_id=second.id)
    assert (first.content, first.version) == ("FIRST", 1)
    assert (second.content, second.version) == ("", 2)


def test_title_only_updates_keep_body_when_content_defaults_to_empty():
    doc = Artifact(title="Notes", content="OLD")
    upsert_artifact([doc], kind="doc", title="Notes", content="", mermaid="graph LR; A-->B")
    assert doc.content == "OLD"
    assert doc.mermaid == "graph LR; A-->B"
