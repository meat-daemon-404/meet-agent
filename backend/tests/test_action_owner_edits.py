"""Manual owner edits and extracted actions must share the same claimability rules."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from meet_agent.config import Settings
from meet_agent.main import create_app
from meet_agent.models import MeetingSession


@pytest.fixture
async def workspace(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path, workspace_dir=tmp_path, default_brain="demo"))
    orch = app.state.orchestrator
    orch.session = MeetingSession(
        meeting_code="fixture",
        meeting_title="Offline synthetic meeting",
        display_name="Test",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir=str(tmp_path),
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        original = await client.post(
            "/api/session/memory",
            json={
                "action_items": [
                    {
                        "task": "Synthetic action",
                        "owner": "初始负责人",
                        "due_date": "周五",
                        "evidence_quote": "Synthetic evidence",
                    }
                ]
            },
        )
        assert original.status_code == 200
        action = orch.session.memory.action_items[0]
        yield client, orch, action.id


async def _snapshot(client, orch):
    session = (await client.get("/api/session")).json()["session"]
    reopened = orch.store.load(session["id"])
    assert reopened is not None
    assert reopened.model_dump(mode="json")["memory"] == session["memory"]
    return session


@pytest.mark.parametrize(
    "placeholder",
    [
        "", " \t ", "待认领", " 待定 ", "未指定", "未知",
        "tbd", " TBD ", "UNASSIGNED", "Unknown", "none", " Null ",
    ],
)
async def test_manual_release_matches_memory_rule_and_can_be_claimed(workspace, placeholder):
    client, orch, action_id = workspace
    queue = orch.subscribe()
    try:
        response = await client.patch(
            f"/api/session/actions/{action_id}",
            json={"owner": placeholder},
        )
        assert response.status_code == 200
        state = await _snapshot(client, orch)
        action = state["memory"]["action_items"][0]
        assert action["id"] == action_id
        assert action["owner"] == "待认领"
        assert action["needs_owner"] is True
        assert action["due_date"] == "周五"
        assert action["evidence_quote"] == "Synthetic evidence"
        assert action["completed"] is False
        assert queue.get_nowait() == {"type": "memory_update", "data": state["memory"]}
        assert queue.empty()

        markdown = (await client.get(f"/api/sessions/{state['id']}/export")).text
        assert "⚠️ 待认领（待确认）" in markdown

        # A follow-up utterance/agent operation should claim the released action,
        # not create a duplicate or leave the placeholder assigned.
        response = await client.post(
            "/api/session/memory",
            json={
                "action_items": [
                    {"task": action["task"], "owner": "新负责人", "evidence_quote": "I will do it"}
                ]
            },
        )
        assert response.status_code == 200
        assert response.json()["counts"]["actions"] == 1
        state = await _snapshot(client, orch)
        actions = state["memory"]["action_items"]
        assert len(actions) == 1
        assert actions[0]["id"] == action_id
        assert actions[0]["owner"] == "新负责人"
        assert actions[0]["needs_owner"] is False
        assert actions[0]["due_date"] == "周五"
        assert actions[0]["evidence_quote"] == "Synthetic evidence / I will do it"
        assert queue.get_nowait() == {"type": "memory_update", "data": state["memory"]}
        assert queue.empty()
        markdown = (await client.get(f"/api/sessions/{state['id']}/export")).text
        assert "⚠️ 待认领（待确认）" not in markdown
    finally:
        orch.unsubscribe(queue)


@pytest.mark.parametrize("owner", [" 张三 ", "TBD-team", "unassigned_contact", "Li", "待定组", "007"])
async def test_manual_real_name_remains_assigned(workspace, owner):
    client, orch, action_id = workspace
    result = await client.patch(
        f"/api/session/actions/{action_id}",
        json={"owner": owner, "due_date": " 下周一 ", "completed": True},
    )
    assert result.status_code == 200
    state = await _snapshot(client, orch)
    action = state["memory"]["action_items"][0]
    assert action["owner"] == owner.strip()
    assert action["needs_owner"] is False
    assert action["due_date"] == "下周一"
    assert action["completed"] is True

    result = await client.post(
        "/api/session/memory",
        json={"action_items": [{"task": action["task"], "owner": "非当前负责人"}]},
    )
    assert result.status_code == 200
    assert result.json()["counts"]["actions"] == 0
    assert (await _snapshot(client, orch))["memory"]["action_items"][0] == action


@pytest.mark.parametrize("payload", [{"due_date": ""}, {"completed": True}, {"owner": None}])
async def test_unrelated_patch_does_not_reset_owner(workspace, payload):
    client, orch, action_id = workspace
    result = await client.patch(f"/api/session/actions/{action_id}", json=payload)
    assert result.status_code == 200
    action = (await _snapshot(client, orch))["memory"]["action_items"][0]
    assert action["owner"] == "初始负责人"
    assert action["needs_owner"] is False
    assert action["due_date"] == (None if "due_date" in payload else "周五")
    assert action["completed"] == payload.get("completed", False)


async def test_invalid_action_patch_does_not_mutate_saved_session(workspace):
    client, orch, action_id = workspace
    before = await _snapshot(client, orch)
    path = orch.store._path_for(before["id"])
    original = path.read_bytes()

    result = await client.patch(f"/api/session/actions/{action_id}", json={"owner": ["invalid"]})
    assert result.status_code == 422
    result = await client.patch("/api/session/actions/unknown", json={"owner": "待定"})
    assert result.status_code == 404
    assert path.read_bytes() == original
    assert (await _snapshot(client, orch)) == before


@pytest.mark.parametrize("invalid_owner", [
    ["Synthetic person"], {"name": "Synthetic person"}, True, 7, 1.5,
    [{"name": "Synthetic person"}], None, [], {}, False, 0,
])
@pytest.mark.parametrize("backfill", [False, True])
async def test_extracted_non_string_owner_remains_claimable(workspace, invalid_owner, backfill):
    client, orch, assigned_id = workspace
    if backfill:
        result = await client.patch(
            f"/api/session/actions/{assigned_id}", json={"owner": "待定"},
        )
        assert result.status_code == 200
        task = "Synthetic action"
    else:
        task = "Second synthetic action"

    result = await client.post("/api/session/memory", json={"action_items": [{
        "task": task, "owner": invalid_owner,
        "due_date": "周五", "evidence_quote": "Synthetic evidence",
    }]})
    assert result.status_code == 200
    state = await _snapshot(client, orch)
    action = next(a for a in state["memory"]["action_items"] if a["task"] == task)
    action_id = action["id"]
    if backfill:
        assert action_id == assigned_id
    assert action["owner"] == "待认领" and action["needs_owner"] is True
    assert action["due_date"] == "周五"
    assert action["evidence_quote"] == "Synthetic evidence"
    markdown = (await client.get(f"/api/sessions/{state['id']}/export")).text
    assert "⚠️ 待认领（待确认）" in markdown

    # A genuine later mention can claim the same action, including a numeric string ID.
    result = await client.post("/api/session/memory", json={"action_items": [{
        "task": task, "owner": " 007 ", "evidence_quote": "Synthetic follow-up",
    }]})
    assert result.status_code == 200 and result.json()["counts"]["actions"] == 1
    state = await _snapshot(client, orch)
    matches = [a for a in state["memory"]["action_items"] if a["task"] == task]
    assert len(matches) == 1
    assert matches[0]["id"] == action_id
    assert matches[0]["owner"] == "007" and matches[0]["needs_owner"] is False
    assert matches[0]["due_date"] == "周五"
    assert matches[0]["evidence_quote"] == "Synthetic evidence / Synthetic follow-up"

    # Neither a malformed extraction nor a manual PATCH may replace a confirmed owner.
    result = await client.post("/api/session/memory", json={"action_items": [{
        "task": task, "owner": invalid_owner,
    }]})
    assert result.status_code == 200 and result.json()["counts"]["actions"] == 0
    result = await client.patch(f"/api/session/actions/{action_id}", json={"owner": invalid_owner})
    assert result.status_code == (200 if invalid_owner is None else 422)
    current = (await _snapshot(client, orch))["memory"]["action_items"]
    assert next(a for a in current if a["id"] == action_id) == matches[0]
