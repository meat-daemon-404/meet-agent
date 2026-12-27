"""The existing Mermaid payload must remain inside its own Markdown block."""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from meet_agent.config import Settings
from meet_agent.main import create_app
from meet_agent.models import Artifact, MeetingSession, SessionStatus, TranscriptSegment


@pytest.mark.parametrize(
    ("source", "expected_fence"),
    [
        ("flowchart LR\n A --> B", "```"),
        ('flowchart LR\n A["inline ``` text"] --> B', "```"),
        ("flowchart LR\n```\n A --> B", "````"),
        ("flowchart LR\r\n  ````` \r\n A --> B", "``````"),
        ("flowchart LR\r   ````\r A --> B", "`````"),
        ("```mermaid\nflowchart LR\n A --> B\n```", "````"),
        ("flowchart LR\n```\n``````\n A --> B\n", "```````"),
    ],
)
@pytest.mark.asyncio
async def test_export_mermaid_preserves_literal_body_and_following_sections(
    tmp_path: Path, source: str, expected_fence: str
):
    app = create_app(Settings(data_dir=tmp_path, workspace_dir=tmp_path, default_brain="demo"))
    orch = app.state.orchestrator
    session = MeetingSession(
        meeting_code="synthetic",
        meeting_title="Synthetic meeting",
        display_name="Synthetic assistant",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir="synthetic",
        status=SessionStatus.ENDED,
        started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        artifacts=[
            Artifact(kind="whiteboard", title="Fixture board", content="", mermaid=source),
            Artifact(kind="doc", title="Following memo", content="FOLLOWING-SYNTHETIC-DOC"),
        ],
        transcript=[TranscriptSegment(speaker="Fixture speaker", text="TRANSCRIPT-SYNTHETIC")],
    )
    saved = orch.store.save(session)
    original = saved.read_bytes()
    url = f"/api/sessions/{session.id}/export"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(url)
        assert response.status_code == 200
        expected = f"{expected_fence}mermaid\n{source}\n{expected_fence}\n\n"
        assert expected in response.text
        assert response.text.index(expected) < response.text.index("FOLLOWING-SYNTHETIC-DOC")
        assert response.text.index(expected) < response.text.index("## 6. 完整逐字稿")
        assert "TRANSCRIPT-SYNTHETIC" in response.text
        # The normal active-session read route should provide the same report.
        orch.session = session
        active = await client.get(url)
        assert active.status_code == 200
        assert active.text == response.text
    assert saved.read_bytes() == original
