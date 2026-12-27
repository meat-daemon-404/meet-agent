"""Regression tests for the downloadable action-item table in meeting minutes."""
from datetime import datetime, timezone

from meet_agent.models import ActionItem, MeetingSession, MemoryGraph
from meet_agent.store import SessionStore


def _session(actions: list[ActionItem]) -> MeetingSession:
    return MeetingSession(
        meeting_code="SYNTHETIC",
        meeting_title="合成会议",
        display_name="Synthetic",
        adapter_name="simulator",
        brain_id="demo",
        workspace_dir="synthetic",
        started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        memory=MemoryGraph(action_items=actions),
    )


def _action_rows(markdown: str) -> list[str]:
    section = markdown.split("## 2. 行动项与责任人 (Action Items)", 1)[1]
    return section.split("## 3.", 1)[0].strip().splitlines()[2:]


def test_markdown_action_values_stay_in_their_cells(tmp_path):
    store = SessionStore(tmp_path)
    action = ActionItem(
        task="检查 A | B\n下一行",
        owner="Synthetic | QA",
        due_date="周五\r\n18:00",
        evidence_quote="`echo A | B`\r确认",
        needs_owner=True,
    )
    normal = ActionItem(
        task="**普通任务**",
        owner="Synthetic",
        due_date=None,
        evidence_quote=r"C:\archive\notes",
        needs_owner=False,
        completed=True,
    )
    sess = _session([action, normal])
    source = store.save(sess)
    before = source.read_bytes()
    saved = store.load(sess.id)
    assert saved is not None
    got = store.export_markdown(saved)
    assert source.read_bytes() == before
    assert _action_rows(got) == [
        r"| ☐ | 检查 A \| B<br>下一行 | ⚠️ Synthetic \| QA（待确认） | 周五<br>18:00 | `echo A \| B`<br>确认 |",
        r"| ☑ | **普通任务** | Synthetic | - | C:\archive\notes |",
    ]


def test_markdown_action_pipe_escapes_and_blank_lines(tmp_path):
    store = SessionStore(tmp_path)
    sess = _session([
        ActionItem(
            task=r"已有 \| 与反斜杠 \\| 分隔",
            owner="Synthetic",
            due_date="第一行\n\n第三行",
            evidence_quote="末尾反斜杠\\\n后续",
            needs_owner=False,
        ),
    ])
    assert _action_rows(store.export_markdown(sess)) == [
        r"| ☐ | 已有 \| 与反斜杠 \\\| 分隔 | Synthetic | 第一行<br><br>第三行 | 末尾反斜杠\\<br>后续 |",
    ]
