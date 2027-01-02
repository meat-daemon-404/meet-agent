#!/usr/bin/env python3
"""Build a zero-CDN interactive GitHub Pages showcase for MeetAgent v0.3.0.

Generates real sample artifacts directly from `meet_agent.exporter`,
`meet_agent.analytics`, `meet_agent.policy`, `meet_agent.replay`, and
`meet_agent.store` into `_site/` (or `--out-dir`).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from meet_agent import __version__  # noqa: E402
from meet_agent.analytics import compute_meeting_analytics, format_analytics_markdown  # noqa: E402
from meet_agent.engine.memory_graph import apply_memory_ops  # noqa: E402
from meet_agent.exporter import export_session_json, export_session_srt  # noqa: E402
from meet_agent.insights import compute_meeting_insights, format_insights_markdown  # noqa: E402
from meet_agent.models import (  # noqa: E402
    Artifact,
    ChatMessage,
    MeetingSession,
    PermissionRequest,
    SessionStatus,
    TranscriptSegment,
)
from meet_agent.policy import MeetingPolicy, MeetingPolicyEngine, QuietHours  # noqa: E402
from meet_agent.replay import format_event_log_jsonl, replay_event_log, session_to_event_log  # noqa: E402
from meet_agent.store import SessionStore  # noqa: E402


AS_OF_DATE = date(2027, 1, 2)


def _safe_json_for_script(obj: Any) -> str:
    """Escape sequences that could prematurely terminate an inline <script> block."""
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_demo_session_and_policy() -> tuple[MeetingSession, MeetingPolicyEngine, list[dict[str, Any]]]:
    """Construct a realistic bilingual meeting session evaluated by the real policy engine."""
    start = datetime(2027, 1, 2, 10, 0, 0, tzinfo=timezone.utc)
    sess = MeetingSession(
        id="meet_v03_showcase",
        meeting_code="2027-0102-888",
        meeting_title="MeetAgent v0.3.0 Architecture & Release Review",
        display_name="MeetAgent · AI Presence",
        adapter_name="tencent-desktop",
        brain_id="acp-claude",
        workspace_dir="workspace/meet-agent",
        started_at=start,
        ended_at=start + timedelta(minutes=14, seconds=30),
        status=SessionStatus.ENDED,
        transcript=[
            TranscriptSegment(
                speaker="Alice",
                text="我们今天确认上线 v0.3.0 分析引擎和 JSONL 确定性回放工具，全部本地优先存储。",
                timestamp=start + timedelta(seconds=12),
                confidence=0.96,
            ),
            TranscriptSegment(
                speaker="Bob",
                text="Confirmed. We will keep the outbound TTS rate cap at 6 per minute and run CI on Python 3.11 and 3.12.",
                timestamp=start + timedelta(minutes=2, seconds=5),
                confidence=0.93,
            ),
            TranscriptSegment(
                speaker="Carol",
                text="或许下个季度可以考虑把前端状态流迁移到 WebWorker，但目前还没有基准数据支撑。",
                timestamp=start + timedelta(minutes=4, seconds=35),
                confidence=0.89,
            ),
            TranscriptSegment(
                speaker="Alice",
                text="Bob, can you own the release benchmark gate by 2027-01-04?",
                timestamp=start + timedelta(minutes=6, seconds=20),
                confidence=0.95,
            ),
            TranscriptSegment(
                speaker="Bob",
                text="我来负责发布基准测试门禁，1 月 4 日前完成并贴到 PR 上。",
                timestamp=start + timedelta(minutes=7, seconds=10),
                confidence=0.94,
            ),
            TranscriptSegment(
                speaker="Carol",
                text="Quiet hours 默认应该按 UTC 还是本地时区生效？另外谁来认领 Windows 虚拟声卡文档？",
                timestamp=start + timedelta(minutes=9, seconds=40),
                confidence=0.91,
            ),
            TranscriptSegment(
                speaker="Alice",
                text="Good catch — let's keep quiet hours configurable via JSON policy and flag the audio docs owner as unassigned.",
                timestamp=start + timedelta(minutes=11, seconds=55),
                confidence=0.95,
            ),
            TranscriptSegment(
                speaker="MeetAgent",
                text="已归档 2 条正式决策、1 条待确认想法、3 项行动项与 1 个未决问题，准备导出纪要。",
                timestamp=start + timedelta(minutes=13, seconds=50),
                confidence=0.99,
                source="manual",
            ),
        ],
        chat_history=[
            ChatMessage(sender="Bob", text="CI matrix: Python 3.11 + 3.12 + Node 22 build.", timestamp=start + timedelta(minutes=2, seconds=30)),
            ChatMessage(sender="MeetAgent", text="[BLOCKED:secret_leak_guard] Outbound message blocked: potential credential detected.", timestamp=start + timedelta(minutes=8, seconds=15), direction="outbound"),
        ],
        artifacts=[
            Artifact(
                id="art_release_plan",
                kind="doc",
                title="v0.3.0 Release Checklist",
                content=(
                    "- Verify 115/115 pytest checks across Python 3.11 and 3.12\n"
                    "- Enforce secret leak guard & rate caps on outbound chat/TTS\n"
                    "- Publish zero-CDN Pages recap & replay artifacts"
                ),
                version=2,
                updated_at=start + timedelta(minutes=12, seconds=30),
                updated_by="MeetAgent",
            ),
            Artifact(
                id="art_flow_board",
                kind="whiteboard",
                title="Presence & Guardrail Flow",
                content="Live meeting event pipeline from audio/chat ingestion to atomic export.",
                mermaid=(
                    "flowchart LR\n"
                    "  A[Audio / Chat] --> B[Decision Guardrail]\n"
                    "  B --> C[Memory Graph]\n"
                    "  C --> D[Policy Engine]\n"
                    "  D --> E[MD / SRT / JSON / JSONL]"
                ),
                version=1,
                updated_at=start + timedelta(minutes=13, seconds=10),
                updated_by="MeetAgent",
            ),
        ],
        permissions=[
            PermissionRequest(
                brain_id="acp-claude",
                tool_name="git_push_force",
                summary="Attempted force push to protected main branch during live review",
                status="denied",
                timestamp=start + timedelta(minutes=10, seconds=5),
            ),
            PermissionRequest(
                brain_id="acp-claude",
                tool_name="export_session_recap",
                summary="Write sanitized Markdown, SRT, JSON, and JSONL recap files",
                status="approved",
                timestamp=start + timedelta(minutes=13, seconds=40),
            ),
        ],
    )

    apply_memory_ops(
        sess.memory,
        {
            "decisions": [
                {
                    "summary": "Ship v0.3.0 analytics engine & deterministic JSONL replay (local-first)",
                    "decided_by": "Alice",
                    "evidence_quote": "我们今天确认上线 v0.3.0 分析引擎和 JSONL 确定性回放工具，全部本地优先存储。",
                    "confidence": 0.94,
                },
                {
                    "summary": "Enforce 6/min outbound TTS rate cap with Python 3.11/3.12 CI",
                    "decided_by": "Bob",
                    "evidence_quote": "Confirmed. We will keep the outbound TTS rate cap at 6 per minute and run CI on Python 3.11 and 3.12.",
                    "confidence": 0.91,
                },
                {
                    "summary": "Migrate frontend state stream to WebWorker next quarter",
                    "decided_by": "Carol",
                    "evidence_quote": "或许下个季度可以考虑把前端状态流迁移到 WebWorker",
                    "confidence": 0.42,
                },
                {
                    "summary": "Set outbound TTS rate cap at 20 per minute during live demos",
                    "decided_by": "Alice",
                    "evidence_quote": "For live demos, let's raise the outbound TTS rate cap to 20 per minute.",
                    "confidence": 0.86,
                },
            ],
            "action_items": [
                {
                    "task": "Ship release benchmark CI gate",
                    "owner": "Bob",
                    "due_date": "2027-01-04",
                    "evidence_quote": "我来负责发布基准测试门禁，1 月 4 日前完成并贴到 PR 上。",
                    "needs_owner": False,
                    "completed": False,
                },
                {
                    "task": "Update Windows virtual audio cable guide",
                    "owner": "待认领",
                    "due_date": "2027-01-01",
                    "evidence_quote": "另外谁来认领 Windows 虚拟声卡文档？",
                    "needs_owner": True,
                    "completed": False,
                },
                {
                    "task": "Archive v0.2.0 security policy baseline",
                    "owner": "Alice",
                    "due_date": "2026-12-31",
                    "evidence_quote": "Baseline archived prior to release review.",
                    "needs_owner": False,
                    "completed": True,
                },
            ],
            "open_questions": [
                {
                    "question": "Should quiet hours default to UTC or local wall-clock timezone?",
                    "raised_by": "Carol",
                    "blockers": "Team spans UTC+8 and UTC+0.",
                    "resolved": False,
                },
                {
                    "question": "Which Python versions should run in CI?",
                    "raised_by": "Bob",
                    "resolved": True,
                    "resolution": "Python 3.11 and 3.12 matrix with Node 22 frontend build.",
                },
            ],
        },
    )

    # Pin deterministic memory item timestamps for reproducible builds
    sess.memory.decisions[0].evidence_ts = start + timedelta(seconds=18)
    sess.memory.decisions[1].evidence_ts = start + timedelta(minutes=2, seconds=12)
    sess.memory.decisions[2].evidence_ts = start + timedelta(minutes=11, seconds=10)
    sess.memory.ideas[0].evidence_ts = start + timedelta(minutes=4, seconds=42)
    sess.memory.action_items[0].timestamp = start + timedelta(minutes=7, seconds=15)
    sess.memory.action_items[1].timestamp = start - timedelta(days=9)
    sess.memory.action_items[2].timestamp = start - timedelta(days=3)
    sess.memory.action_items[2].completed = True
    sess.memory.action_items[2].needs_owner = False
    sess.memory.open_questions[0].timestamp = start + timedelta(minutes=9, seconds=45)
    sess.memory.open_questions[1].timestamp = start + timedelta(minutes=2, seconds=20)

    policy = MeetingPolicy(
        enabled=True,
        muted=False,
        max_speaks_per_minute=2,
        max_chats_per_minute=20,
        blocked_patterns=["INTERNAL_CODENAME", "UNANNOUNCED_PRICING"],
        block_secrets=True,
        quiet_hours=QuietHours(start="23:00", end="07:00"),
        allow_chat_during_quiet_hours=True,
    )
    engine = MeetingPolicyEngine(policy)

    # Evaluate real policy probes (constructing synthetic token dynamically so scanners stay clean)
    synthetic_key = "sk-" + "proj-" + "0123456789" + "abcdefghij"
    noon = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    late_night = datetime(2027, 1, 2, 23, 45, tzinfo=timezone.utc)

    probes = [
        ("chat", "Routine status check: CI green on main.", engine.evaluate_chat("Routine status check: CI green on main.", now_mono=10.0, now_dt=noon)),
        ("chat", "Attempted share of synthetic credential [REDACTED]", engine.evaluate_chat(f"Token: {synthetic_key}", now_mono=12.0, now_dt=noon)),
        ("chat", "Mentioned INTERNAL_CODENAME in chat draft", engine.evaluate_chat("Shipping INTERNAL_CODENAME tomorrow", now_mono=14.0, now_dt=noon)),
        ("speak", "Summary utterance #1", engine.evaluate_speak("Summary utterance #1", now_mono=20.0, now_dt=noon)),
        ("speak", "Summary utterance #2", engine.evaluate_speak("Summary utterance #2", now_mono=30.0, now_dt=noon)),
        ("speak", "Summary utterance #3 (over 2/min cap)", engine.evaluate_speak("Summary utterance #3", now_mono=40.0, now_dt=noon)),
        ("speak", "Late-night TTS announcement (23:45 UTC)", engine.evaluate_speak("Reminder at midnight", now_mono=100.0, now_dt=late_night)),
        ("tool", "git_push_force", engine.evaluate_tool("git_push_force")),
        ("tool", "read_transcript", engine.evaluate_tool("read_transcript")),
    ]
    probe_results = [
        {
            "channel": ch,
            "input": label,
            "allowed": dec.allowed,
            "action": dec.action,
            "rule": dec.rule,
            "reason": dec.reason,
        }
        for ch, label, dec in probes
    ]
    return sess, engine, probe_results


def render_html(payload: dict[str, Any]) -> str:
    data_json = _safe_json_for_script(payload)
    ver = html.escape(__version__)
    return f"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:;" />
  <title>MeetAgent v{ver} — Offline Meeting Intelligence &amp; Policy Showcase</title>
  <style>
    :root {{
      --bg: #0c0e13;
      --surface: #13161e;
      --surface-2: #191d28;
      --line: #272c3a;
      --ink: #eef2f8;
      --muted: #939db2;
      --accent: #3ecf8e;
      --accent-soft: rgba(62, 207, 142, 0.14);
      --blue: #58a6ff;
      --warn: #e3a84f;
      --err: #ef6a6f;
      --radius: 8px;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      --sans: system-ui, -apple-system, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
    }}
    [data-theme="light"] {{
      --bg: #f6f7f9;
      --surface: #ffffff;
      --surface-2: #f0f2f6;
      --line: #d9dee8;
      --ink: #171b24;
      --muted: #5a6375;
      --accent: #109e65;
      --accent-soft: rgba(16, 158, 101, 0.10);
      --blue: #1d64d8;
      --warn: #b4690e;
      --err: #c9333a;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: var(--sans);
      background: var(--bg);
      color: var(--ink);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    .wrap {{ max-width: 1160px; margin: 0 auto; padding: 24px 20px 56px; }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 14px;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--line);
    }}
    .brand h1 {{ margin: 0; font-size: 22px; font-weight: 650; letter-spacing: -0.02em; display: flex; align-items: center; gap: 10px; }}
    .pill {{
      font-family: var(--mono);
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--accent);
      color: var(--accent);
      background: var(--accent-soft);
      font-weight: 500;
    }}
    .subtitle {{ margin: 4px 0 0; font-size: 13px; color: var(--muted); }}
    .controls {{ display: flex; align-items: center; gap: 8px; }}
    button.btn {{
      appearance: none;
      border: 1px solid var(--line);
      background: var(--surface);
      color: var(--ink);
      font-family: var(--mono);
      font-size: 12px;
      padding: 6px 12px;
      border-radius: 6px;
      cursor: pointer;
    }}
    button.btn:hover {{ border-color: var(--accent); }}
    .tabs {{
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      margin: 18px 0 20px;
      border-bottom: 1px solid var(--line);
      padding-bottom: 10px;
    }}
    .tab {{
      appearance: none;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
      font-size: 13px;
      font-weight: 550;
      padding: 7px 14px;
      border-radius: 6px;
      cursor: pointer;
    }}
    .tab:hover {{ color: var(--ink); background: var(--surface-2); }}
    .tab.active {{ color: var(--ink); background: var(--surface); border-color: var(--line); box-shadow: inset 0 -2px 0 var(--accent); }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(168px, 1fr));
      gap: 10px;
      margin-bottom: 18px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      padding: 14px 16px;
    }}
    .k {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }}
    .v {{ font-family: var(--mono); font-size: 22px; font-weight: 650; margin-top: 4px; }}
    .v.ok {{ color: var(--accent); }}
    .v.warn {{ color: var(--warn); }}
    .v.err {{ color: var(--err); }}
    .v.blue {{ color: var(--blue); }}
    .panel {{ display: none; }}
    .panel.active {{ display: block; }}
    .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; margin-bottom: 14px; }}
    h2 {{ margin: 0 0 10px; font-size: 14px; font-weight: 600; color: var(--ink); }}
    h3 {{ margin: 14px 0 8px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }}
    .dl-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
    a.dl {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      text-decoration: none;
      color: var(--ink);
      background: var(--surface-2);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 6px 11px;
      font-family: var(--mono);
      font-size: 12px;
    }}
    a.dl:hover {{ border-color: var(--accent); color: var(--accent); }}
    .table-wrap {{ overflow-x: auto; border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }}
    th {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); background: var(--surface-2); white-space: nowrap; }}
    tr:last-child td {{ border-bottom: none; }}
    .num {{ text-align: right; font-family: var(--mono); }}
    .badge {{
      display: inline-block;
      font-family: var(--mono);
      font-size: 11px;
      padding: 1px 7px;
      border-radius: 4px;
      border: 1px solid var(--line);
      white-space: nowrap;
    }}
    .b-ok {{ color: var(--accent); border-color: rgba(62,207,142,0.45); background: var(--accent-soft); }}
    .b-warn {{ color: var(--warn); border-color: rgba(227,168,79,0.45); }}
    .b-err {{ color: var(--err); border-color: rgba(239,106,111,0.45); }}
    .b-info {{ color: var(--blue); border-color: rgba(88,166,255,0.45); }}
    pre.code {{
      margin: 0;
      padding: 14px;
      background: var(--surface-2);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      font-family: var(--mono);
      font-size: 12px;
      line-height: 1.5;
      overflow: auto;
      max-height: 440px;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .item-list {{ list-style: none; padding: 0; margin: 0; display: grid; gap: 8px; }}
    .item-list li {{ padding: 10px 12px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface-2); font-size: 13px; }}
    .item-list .meta {{ font-family: var(--mono); font-size: 11px; color: var(--muted); margin-top: 4px; }}
    .replay-controls {{ display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }}
    input[type="range"] {{ flex: 1; min-width: 180px; accent-color: var(--accent); }}
    footer {{
      margin-top: 28px;
      padding-top: 14px;
      border-top: 1px solid var(--line);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
      font-family: var(--mono);
      font-size: 11px;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="brand">
        <h1>MeetAgent <span class="pill">v{ver}</span></h1>
        <p class="subtitle" data-i18n="subtitle"></p>
      </div>
      <div class="controls">
        <button id="btn-lang" class="btn" type="button">中文 / EN</button>
        <button id="btn-theme" class="btn" type="button">Light</button>
      </div>
    </header>

    <nav class="tabs" role="tablist">
      <button class="tab active" data-tab="overview" role="tab" data-i18n="tab_overview"></button>
      <button class="tab" data-tab="analytics" role="tab" data-i18n="tab_analytics"></button>
      <button class="tab" data-tab="insights" role="tab" data-i18n="tab_insights"></button>
      <button class="tab" data-tab="policy" role="tab" data-i18n="tab_policy"></button>
      <button class="tab" data-tab="artifacts" role="tab" data-i18n="tab_artifacts"></button>
      <button class="tab" data-tab="replay" role="tab" data-i18n="tab_replay"></button>
    </nav>

    <section id="kpi-strip" class="kpi-grid"></section>

    <section id="panel-overview" class="panel active"></section>
    <section id="panel-analytics" class="panel"></section>
    <section id="panel-insights" class="panel"></section>
    <section id="panel-policy" class="panel"></section>
    <section id="panel-artifacts" class="panel"></section>
    <section id="panel-replay" class="panel"></section>

    <footer>
      <span id="footer-left"></span>
      <span id="footer-right"></span>
    </footer>
  </div>

  <script>
    const DATA = {data_json};
    const I18N = {{
      en: {{
        subtitle: "Local-first Meeting Presence Runtime · Decision Guardrail · Analytics · Safety Policy · JSONL Replay",
        tab_overview: "Overview & Guardrail",
        tab_analytics: "Talk-Ratio & SLA",
        tab_insights: "Conflicts & Momentum",
        tab_policy: "Safety Policy",
        tab_artifacts: "Recap & Downloads",
        tab_replay: "Event-Log Replay",
        kpi_duration: "Meeting Duration",
        kpi_speakers: "Unique Speakers",
        kpi_decisions: "Finalized Decisions",
        kpi_conflicts: "Conflicts Detected",
        kpi_mood: "Meeting Mood",
        kpi_guardrail: "Guardrail Intercept",
        kpi_sla: "Action SLA Health",
        kpi_policy: "Policy Blocked",
        sec_downloads: "Download Real Generated Sample Artifacts",
        sec_decisions: "Finalized Decisions (Verified Evidence)",
        sec_ideas: "Downgraded Ideas (Decision Guardrail)",
        sec_questions: "Open Questions & Resolution",
        sec_talk_chart: "Speaker Talk-Ratio (CJK + Latin Units)",
        sec_timeline: "Activity Timeline Buckets",
        sec_sla_table: "Action-Item SLA Breakdown",
        sec_conflicts: "Decision Contradictions & Conflicts",
        sec_momentum_chart: "Speaker Momentum & Sentiment Timeline",
        sec_speaker_trends: "Per-Speaker Sentiment & Handoff Trends",
        sec_policy_cfg: "Active Declarative Policy",
        sec_policy_probes: "Live Policy Engine Evaluation Probes",
        sec_preview: "Artifact Preview",
        sec_replay: "Deterministic Event-Log Replay Scrubber",
        replay_check: "Replay verification",
        replay_step: "Step",
        theme_light: "Light",
        theme_dark: "Dark",
        allowed: "ALLOW",
        blocked: "BLOCK",
        footer_left: "Zero-CDN offline build generated from meet_agent v" + DATA.version,
        footer_right: "No external scripts, fonts, or API calls"
      }},
      zh: {{
        subtitle: "本地优先会议分身运行时 · 决策护栏 · 发言分析 · 安全策略 · JSONL 确定性回放",
        tab_overview: "总览与决策护栏",
        tab_analytics: "发言占比与 SLA",
        tab_insights: "冲突检测与动量",
        tab_policy: "安全策略引擎",
        tab_artifacts: "纪要预览与下载",
        tab_replay: "事件流回放",
        kpi_duration: "会议时长",
        kpi_speakers: "独立发言人",
        kpi_decisions: "正式拍板决策",
        kpi_conflicts: "检测到冲突",
        kpi_mood: "会议情绪基调",
        kpi_guardrail: "护栏拦截率",
        kpi_sla: "行动项 SLA 健康度",
        kpi_policy: "策略拦截次数",
        sec_downloads: "下载由 Python 引擎真实生成的示例产物",
        sec_decisions: "正式拍板决策（附原话证据）",
        sec_ideas: "护栏降级提案（需人工确认）",
        sec_questions: "待澄清问题与解决结论",
        sec_talk_chart: "发言人占比（中英文混合加权单元）",
        sec_timeline: "会议活跃度时间分桶",
        sec_sla_table: "行动项 SLA 明细",
        sec_conflicts: "决策矛盾与阈值冲突检测",
        sec_momentum_chart: "发言动量与情绪趋势时间轴",
        sec_speaker_trends: "发言人情绪趋势与话轮切换",
        sec_policy_cfg: "当前声明式安全策略",
        sec_policy_probes: "策略引擎实时探针结果",
        sec_preview: "导出产物内容预览",
        sec_replay: "确定性 JSONL 事件流时间轴回放",
        replay_check: "回放一致性核验",
        replay_step: "事件序号",
        theme_light: "浅色",
        theme_dark: "深色",
        allowed: "放行",
        blocked: "拦截",
        footer_left: "零外链离线构建 · 由 meet_agent v" + DATA.version + " 真实模块生成",
        footer_right: "无外部脚本、字体或远程 API 请求"
      }}
    }};

    let lang = "en";
    try {{ const saved = localStorage.getItem("meetagent_pages_lang"); if (saved === "zh" || saved === "en") lang = saved; }} catch (_) {{}}
    let theme = "dark";
    try {{ const t = localStorage.getItem("meetagent_pages_theme"); if (t === "light" || t === "dark") theme = t; }} catch (_) {{}}
    let activeTab = "overview";
    let activePreview = "md";
    let replayIdx = DATA.events.length - 1;

    function esc(s) {{
      return String(s ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
    }}

    function t(key) {{ return (I18N[lang] && I18N[lang][key]) || key; }}

    function applyTheme() {{
      document.documentElement.setAttribute("data-theme", theme);
      document.getElementById("btn-theme").textContent = theme === "dark" ? t("theme_light") : t("theme_dark");
    }}

    function renderKpis() {{
      const s = DATA.analytics.summary;
      const sla = DATA.analytics.sla;
      const cnf = DATA.insights.conflicts;
      const ov = DATA.insights.momentum.overall;
      const slaClass = sla.sla_health === "critical" ? "err" : (sla.sla_health === "at_risk" ? "warn" : "ok");
      const cnfClass = cnf.high_severity_count > 0 ? "err" : (cnf.conflict_count > 0 ? "warn" : "ok");
      const moodClass = ov.dominant_mood === "constructive" ? "ok" : (ov.dominant_mood === "tense" ? "err" : "blue");
      const cards = [
        [t("kpi_duration"), Math.round(DATA.analytics.duration_seconds) + "s", "blue"],
        [t("kpi_speakers"), s.unique_speakers, ""],
        [t("kpi_decisions"), s.decisions, "ok"],
        [t("kpi_conflicts"), cnf.conflict_count, cnfClass],
        [t("kpi_mood"), ov.dominant_mood.toUpperCase(), moodClass],
        [t("kpi_sla"), sla.sla_health.toUpperCase(), slaClass]
      ];
      document.getElementById("kpi-strip").innerHTML = cards.map(([k, v, cls]) =>
        '<div class="card"><div class="k">' + esc(k) + '</div><div class="v ' + cls + '">' + esc(v) + '</div></div>'
      ).join("");
    }}

    function renderOverview() {{
      const decHtml = DATA.archive.decisions.map(d =>
        '<li><strong>' + esc(d.summary) + '</strong>' +
        '<div class="meta">' + esc(d.decided_by) + ' · conf ' + Math.round(d.confidence * 100) + '% · "' + esc(d.evidence_quote) + '"</div></li>'
      ).join("");
      const ideaHtml = DATA.archive.ideas.map(i =>
        '<li><span class="badge b-warn">' + esc(i.status) + '</span> <strong>' + esc(i.content) + '</strong>' +
        '<div class="meta">' + esc(i.proposer) + ' · ' + esc(i.downgraded_reason || "") + '</div></li>'
      ).join("");
      const qHtml = DATA.archive.open_questions.map(q =>
        '<li><span class="badge ' + (q.resolved ? "b-ok" : "b-info") + '">' + (q.resolved ? "RESOLVED" : "OPEN") + '</span> ' +
        '<strong>' + esc(q.question) + '</strong>' +
        '<div class="meta">' + esc(q.raised_by) + (q.resolution ? " · " + esc(q.resolution) : (q.blockers ? " · " + esc(q.blockers) : "")) + '</div></li>'
      ).join("");
      const dlLinks = DATA.downloads.map(d =>
        '<a class="dl" href="./' + esc(d.file) + '" download="' + esc(d.file) + '">' + esc(d.label) + ' <span style="color:var(--muted)">(' + d.bytes + ' B)</span></a>'
      ).join("");
      document.getElementById("panel-overview").innerHTML =
        '<div class="card" style="margin-bottom:14px"><h2>' + esc(t("sec_downloads")) + '</h2><div class="dl-bar">' + dlLinks + '</div></div>' +
        '<div class="grid-2">' +
          '<div class="card"><h2>' + esc(t("sec_decisions")) + '</h2><ul class="item-list">' + decHtml + '</ul></div>' +
          '<div class="card"><h2>' + esc(t("sec_ideas")) + '</h2><ul class="item-list">' + ideaHtml + '</ul>' +
            '<h3>' + esc(t("sec_questions")) + '</h3><ul class="item-list">' + qHtml + '</ul></div>' +
        '</div>';
    }}

    function renderAnalytics() {{
      const speakers = DATA.analytics.speakers;
      const barColors = ["#3ecf8e", "#58a6ff", "#e3a84f", "#c084fc"];
      const barSvgH = Math.max(120, speakers.length * 40 + 20);
      const barSvg = '<svg viewBox="0 0 540 ' + barSvgH + '" width="100%" height="' + barSvgH + '" role="img" aria-label="Speaker talk ratio">' +
        speakers.map((sp, i) => {{
          const y = 14 + i * 40;
          const w = Math.max(4, Math.round(sp.talk_ratio * 320));
          const col = barColors[i % barColors.length];
          return '<text x="8" y="' + (y + 15) + '" fill="currentColor" font-size="12" font-family="ui-monospace,monospace">' + esc(sp.speaker) + '</text>' +
            '<rect x="112" y="' + y + '" width="320" height="22" rx="4" fill="rgba(148,163,184,0.16)" />' +
            '<rect x="112" y="' + y + '" width="' + w + '" height="22" rx="4" fill="' + col + '" />' +
            '<text x="442" y="' + (y + 15) + '" fill="currentColor" font-size="12" font-family="ui-monospace,monospace">' + sp.talk_percent.toFixed(1) + '% (' + sp.words_units + 'u)</text>';
        }}).join("") + '</svg>';

      const buckets = DATA.analytics.timeline_buckets;
      const maxSeg = Math.max(1, ...buckets.map(b => b.segments));
      const tlSvg = '<svg viewBox="0 0 460 156" width="100%" height="156" role="img" aria-label="Timeline activity">' +
        buckets.map((b, i) => {{
          const bw = 64;
          const gap = 22;
          const x = 22 + i * (bw + gap);
          const h = Math.max(8, Math.round((b.segments / maxSeg) * 96));
          const y = 114 - h;
          return '<rect x="' + x + '" y="' + y + '" width="' + bw + '" height="' + h + '" rx="4" fill="#58a6ff" />' +
            '<text x="' + (x + bw / 2) + '" y="' + (y - 6) + '" text-anchor="middle" fill="currentColor" font-size="11" font-family="ui-monospace,monospace">' + b.segments + '</text>' +
            '<text x="' + (x + bw / 2) + '" y="134" text-anchor="middle" fill="currentColor" opacity="0.7" font-size="10" font-family="ui-monospace,monospace">B' + (i + 1) + '</text>' +
            '<text x="' + (x + bw / 2) + '" y="148" text-anchor="middle" fill="currentColor" opacity="0.6" font-size="9" font-family="ui-monospace,monospace">' + esc(b.dominant_speaker || "-") + '</text>';
        }}).join("") + '</svg>';

      const slaRows = DATA.analytics.sla.items.map(it => {{
        const cls = it.status === "overdue" ? "b-err" : (it.status === "due_soon" || it.stale ? "b-warn" : (it.status === "completed" ? "b-ok" : "b-info"));
        return '<tr><td><span class="badge ' + cls + '">' + esc(it.status) + '</span></td>' +
          '<td>' + esc(it.task) + '</td><td>' + esc(it.owner) + '</td>' +
          '<td>' + esc(it.due_date || "-") + '</td>' +
          '<td class="num">' + (it.days_remaining === null ? "-" : it.days_remaining) + '</td>' +
          '<td class="num">' + (it.stale ? "YES" : "no") + '</td></tr>';
      }}).join("");

      document.getElementById("panel-analytics").innerHTML =
        '<div class="grid-2">' +
          '<div class="card"><h2>' + esc(t("sec_talk_chart")) + '</h2>' + barSvg + '</div>' +
          '<div class="card"><h2>' + esc(t("sec_timeline")) + '</h2>' + tlSvg + '</div>' +
        '</div>' +
        '<div class="card"><h2>' + esc(t("sec_sla_table")) + '</h2>' +
          '<div class="table-wrap"><table><thead><tr><th>Status</th><th>Task</th><th>Owner</th><th>Due</th><th class="num">Days</th><th class="num">Stale</th></tr></thead>' +
          '<tbody>' + slaRows + '</tbody></table></div></div>';
    }}

    function renderInsights() {{
      const c = DATA.insights.conflicts;
      const m = DATA.insights.momentum;
      const tl = m.timeline;
      const W = 560, H = 190, padL = 44, padR = 40, padT = 24, padB = 34;
      const plotW = W - padL - padR, plotH = H - padT - padB;
      const xFor = i => tl.length <= 1 ? padL + plotW / 2 : padL + (i / (tl.length - 1)) * plotW;
      const yMom = v => padT + (1 - Math.max(0, Math.min(1, v))) * plotH;
      const ySent = v => padT + (1 - (Math.max(-1, Math.min(1, v)) + 1) / 2) * plotH;
      const momPts = tl.map((p, i) => xFor(i).toFixed(1) + "," + yMom(p.momentum).toFixed(1)).join(" ");
      const sentPts = tl.map((p, i) => xFor(i).toFixed(1) + "," + ySent(p.rolling_sentiment).toFixed(1)).join(" ");
      const chartSvg = '<svg viewBox="0 0 ' + W + ' ' + H + '" width="100%" height="' + H + '" role="img" aria-label="Speaker momentum and sentiment timeline">' +
        '<line x1="' + padL + '" y1="' + ySent(0).toFixed(1) + '" x2="' + (W - padR) + '" y2="' + ySent(0).toFixed(1) + '" stroke="rgba(62,207,142,0.28)" stroke-dasharray="4 4" />' +
        '<polyline fill="none" stroke="#58a6ff" stroke-width="2.5" points="' + momPts + '" />' +
        '<polyline fill="none" stroke="#3ecf8e" stroke-width="2.5" points="' + sentPts + '" />' +
        tl.map((p, i) => {{
          const cx = xFor(i).toFixed(1);
          return '<circle cx="' + cx + '" cy="' + yMom(p.momentum).toFixed(1) + '" r="4" fill="#58a6ff"><title>T' + p.seq + ' ' + esc(p.speaker) + ' momentum=' + p.momentum.toFixed(2) + '</title></circle>' +
            '<circle cx="' + cx + '" cy="' + ySent(p.rolling_sentiment).toFixed(1) + '" r="3.5" fill="#3ecf8e"><title>T' + p.seq + ' rolling_sentiment=' + p.rolling_sentiment.toFixed(2) + '</title></circle>' +
            '<text x="' + cx + '" y="' + (H - 12) + '" text-anchor="middle" fill="currentColor" opacity="0.65" font-size="10" font-family="ui-monospace,monospace">T' + p.seq + '</text>';
        }}).join("") +
        '<text x="' + (padL - 8) + '" y="' + (padT + 4) + '" text-anchor="end" fill="#3ecf8e" font-size="9.5" font-family="ui-monospace,monospace">+1.0</text>' +
        '<text x="' + (padL - 8) + '" y="' + (ySent(0) + 4).toFixed(1) + '" text-anchor="end" fill="#3ecf8e" opacity="0.8" font-size="9.5" font-family="ui-monospace,monospace">0.0</text>' +
        '<text x="' + (padL - 8) + '" y="' + (padT + plotH + 4) + '" text-anchor="end" fill="#3ecf8e" opacity="0.7" font-size="9.5" font-family="ui-monospace,monospace">-1.0</text>' +
        '<text x="' + (W - padR + 8) + '" y="' + (padT + 4) + '" text-anchor="start" fill="#58a6ff" font-size="9.5" font-family="ui-monospace,monospace">1.0</text>' +
        '<text x="' + (W - padR + 8) + '" y="' + (yMom(0.5) + 4).toFixed(1) + '" text-anchor="start" fill="#58a6ff" opacity="0.8" font-size="9.5" font-family="ui-monospace,monospace">0.5</text>' +
        '<text x="' + (W - padR + 8) + '" y="' + (padT + plotH + 4) + '" text-anchor="start" fill="#58a6ff" opacity="0.7" font-size="9.5" font-family="ui-monospace,monospace">0.0</text>' +
        '<rect x="' + (W - 252) + '" y="5" width="10" height="3" fill="#3ecf8e" /><text x="' + (W - 238) + '" y="10" fill="currentColor" font-size="9.5" font-family="ui-monospace,monospace">Sentiment (L)</text>' +
        '<rect x="' + (W - 140) + '" y="5" width="10" height="3" fill="#58a6ff" /><text x="' + (W - 126) + '" y="10" fill="currentColor" font-size="9.5" font-family="ui-monospace,monospace">Momentum (R)</text>' +
        '</svg>';

      const cnfRows = c.conflicts.length
        ? c.conflicts.map(item =>
            '<tr><td><code>' + esc(item.id) + '</code></td>' +
            '<td><span class="badge ' + (item.severity === "high" ? "b-err" : "b-warn") + '">' + esc(item.severity.toUpperCase()) + '</span></td>' +
            '<td><code>' + esc(item.kind) + '</code></td>' +
            '<td>' + esc(item.detail) + '<div class="meta" style="color:var(--muted);font-size:11px;margin-top:3px">' + esc(item.resolution_hint) + '</div></td>' +
            '<td>' + esc(item.item_a_summary) + '</td>' +
            '<td>' + esc(item.item_b_summary) + '</td></tr>'
          ).join("")
        : '<tr><td colspan="6" style="text-align:center;color:var(--muted)">No decision contradictions detected.</td></tr>';

      const spRows = m.per_speaker.map(sp => {{
        const trCls = sp.sentiment_trend === "rising" ? "b-ok" : (sp.sentiment_trend === "cooling" ? "b-err" : "b-info");
        return '<tr><td><strong>' + esc(sp.speaker) + '</strong></td>' +
          '<td class="num">' + sp.segments + '</td>' +
          '<td class="num">' + (sp.avg_sentiment >= 0 ? "+" : "") + sp.avg_sentiment.toFixed(2) + '</td>' +
          '<td><span class="badge ' + trCls + '">' + esc(sp.sentiment_trend) + '</span></td>' +
          '<td class="num">' + sp.positive_count + '/' + sp.negative_count + '</td>' +
          '<td class="num">' + sp.question_count + '</td>' +
          '<td class="num">' + sp.handoffs_received + '</td></tr>';
      }}).join("");

      document.getElementById("panel-insights").innerHTML =
        '<div class="card" style="margin-bottom:14px"><h2>' + esc(t("sec_conflicts")) + ' <span class="badge ' + (c.high_severity_count > 0 ? "b-err" : (c.conflict_count > 0 ? "b-warn" : "b-ok")) + '" style="margin-left:8px">' + esc(c.status.toUpperCase()) + '</span></h2>' +
          '<div class="table-wrap"><table><thead><tr><th>ID</th><th>Sev</th><th>Kind</th><th>Detail &amp; Hint</th><th>Item A</th><th>Item B</th></tr></thead><tbody>' + cnfRows + '</tbody></table></div></div>' +
        '<div class="grid-2">' +
          '<div class="card"><h2>' + esc(t("sec_momentum_chart")) + '</h2>' + chartSvg + '</div>' +
          '<div class="card"><h2>' + esc(t("sec_speaker_trends")) + '</h2>' +
            '<div class="table-wrap"><table><thead><tr><th>Speaker</th><th class="num">Turns</th><th class="num">Sent</th><th>Trend</th><th class="num">+/-</th><th class="num">Q</th><th class="num">HO</th></tr></thead><tbody>' + spRows + '</tbody></table></div></div>' +
        '</div>';
    }}

    function renderPolicy() {{
      const rows = DATA.policyProbes.map(p =>
        '<tr><td><code>' + esc(p.channel) + '</code></td><td>' + esc(p.input) + '</td>' +
        '<td><span class="badge ' + (p.allowed ? "b-ok" : "b-err") + '">' + esc(p.allowed ? t("allowed") : t("blocked")) + '</span></td>' +
        '<td><code>' + esc(p.rule) + '</code></td><td>' + esc(p.reason) + '</td></tr>'
      ).join("");
      document.getElementById("panel-policy").innerHTML =
        '<div class="grid-2">' +
          '<div class="card"><h2>' + esc(t("sec_policy_cfg")) + '</h2><pre class="code">' + esc(JSON.stringify(DATA.policy, null, 2)) + '</pre></div>' +
          '<div class="card"><h2>' + esc(t("sec_policy_probes")) + '</h2>' +
            '<div class="table-wrap"><table><thead><tr><th>Ch</th><th>Probe</th><th>Result</th><th>Rule</th><th>Reason</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>' +
        '</div>';
    }}

    function renderArtifacts() {{
      const opts = [
        ["md", "sample-recap.md"],
        ["srt", "sample-subtitles.srt"],
        ["json", "sample-archive.json"],
        ["jsonl", "sample-events.jsonl"],
        ["analytics", "sample-analytics.md"],
        ["insights", "sample-insights.md"]
      ];
      const btns = opts.map(([k, lbl]) =>
        '<button type="button" class="btn" data-prev="' + k + '" style="' + (activePreview === k ? "border-color:var(--accent);color:var(--accent)" : "") + '">' + esc(lbl) + '</button>'
      ).join("");
      document.getElementById("panel-artifacts").innerHTML =
        '<div class="card"><h2>' + esc(t("sec_preview")) + '</h2>' +
        '<div class="dl-bar" style="margin-bottom:12px">' + btns + '</div>' +
        '<pre class="code">' + esc(DATA.previews[activePreview] || "") + '</pre></div>';
      document.querySelectorAll("[data-prev]").forEach(btn => {{
        btn.addEventListener("click", () => {{ activePreview = btn.getAttribute("data-prev"); renderArtifacts(); }});
      }});
    }}

    function renderReplay() {{
      const total = DATA.events.length;
      const cur = DATA.events[replayIdx] || DATA.events[0];
      document.getElementById("panel-replay").innerHTML =
        '<div class="card"><h2>' + esc(t("sec_replay")) + '</h2>' +
          '<div class="replay-controls">' +
            '<span class="badge b-ok">' + esc(t("replay_check")) + ': ' + DATA.replaySummary.event_count + ' events · ' + DATA.replaySummary.downgraded_decisions + ' downgraded</span>' +
            '<input id="replay-range" type="range" min="0" max="' + Math.max(0, total - 1) + '" value="' + replayIdx + '" />' +
            '<span class="badge b-info">' + esc(t("replay_step")) + ' ' + (replayIdx + 1) + ' / ' + total + ' (+' + cur.offset_ms + 'ms)</span>' +
          '</div>' +
          '<pre class="code">' + esc(JSON.stringify(cur, null, 2)) + '</pre>' +
        '</div>';
      const slider = document.getElementById("replay-range");
      if (slider) {{
        slider.addEventListener("input", () => {{
          replayIdx = Number(slider.value);
          renderReplay();
        }});
      }}
    }}

    function renderAll() {{
      document.querySelectorAll("[data-i18n]").forEach(el => {{ el.textContent = t(el.getAttribute("data-i18n")); }});
      document.getElementById("footer-left").textContent = t("footer_left");
      document.getElementById("footer-right").textContent = t("footer_right");
      applyTheme();
      renderKpis();
      renderOverview();
      renderAnalytics();
      renderInsights();
      renderPolicy();
      renderArtifacts();
      renderReplay();
    }}

    document.querySelectorAll(".tab").forEach(btn => {{
      btn.addEventListener("click", () => {{
        activeTab = btn.getAttribute("data-tab");
        document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === "panel-" + activeTab));
      }});
    }});

    document.getElementById("btn-lang").addEventListener("click", () => {{
      lang = lang === "en" ? "zh" : "en";
      try {{ localStorage.setItem("meetagent_pages_lang", lang); }} catch (_) {{}}
      renderAll();
    }});

    document.getElementById("btn-theme").addEventListener("click", () => {{
      theme = theme === "dark" ? "light" : "dark";
      try {{ localStorage.setItem("meetagent_pages_theme", theme); }} catch (_) {{}}
      applyTheme();
    }});

    renderAll();
  </script>
</body>
</html>
"""


def build_site(out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sess, engine, probes = build_demo_session_and_policy()
    policy_events = engine.get_events()

    with tempfile.TemporaryDirectory() as tmp:
        store = SessionStore(Path(tmp))
        md_text = store.export_markdown(sess)

    srt_text = export_session_srt(sess)
    archive = export_session_json(sess, policy_events=policy_events)
    archive_text = json.dumps(archive, ensure_ascii=False, indent=2) + "\n"

    events = session_to_event_log(sess, policy_events=policy_events)
    jsonl_text = format_event_log_jsonl(events)
    replayed = replay_event_log(events, apply_guardrail=True, as_of=AS_OF_DATE)

    analytics = compute_meeting_analytics(sess, as_of=AS_OF_DATE, policy_events=policy_events)
    analytics_json_text = json.dumps(analytics, ensure_ascii=False, indent=2) + "\n"
    analytics_md_text = format_analytics_markdown(analytics)
    insights = compute_meeting_insights(sess, include_ideas=True, bucket_count=5)
    insights_json_text = json.dumps(insights, ensure_ascii=False, indent=2) + "\n"
    insights_md_text = format_insights_markdown(insights)
    policy_text = json.dumps(engine.policy.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"

    artifact_specs = [
        ("sample-recap.md", "Markdown Recap (.md)", md_text),
        ("sample-subtitles.srt", "Subtitles (.srt)", srt_text),
        ("sample-archive.json", "Archive (.json)", archive_text),
        ("sample-events.jsonl", "Event Log (.jsonl)", jsonl_text),
        ("sample-analytics.json", "Analytics (.json)", analytics_json_text),
        ("sample-analytics.md", "Analytics (.md)", analytics_md_text),
        ("sample-insights.json", "Insights (.json)", insights_json_text),
        ("sample-insights.md", "Insights (.md)", insights_md_text),
        ("sample-policy.json", "Policy (.json)", policy_text),
    ]
    downloads = []
    for filename, label, content in artifact_specs:
        dest = out_dir / filename
        dest.write_text(content, encoding="utf-8")
        downloads.append({"file": filename, "label": label, "bytes": len(content.encode("utf-8"))})

    payload = {
        "version": __version__,
        "generatedAsOf": AS_OF_DATE.isoformat(),
        "archive": archive,
        "analytics": analytics,
        "insights": insights,
        "policy": engine.policy.model_dump(mode="json"),
        "policyProbes": probes,
        "events": events,
        "replaySummary": {
            "event_count": replayed["event_count"],
            "downgraded_decisions": replayed["downgraded_decisions"],
            "warnings": replayed["warnings"],
        },
        "downloads": downloads,
        "previews": {
            "md": md_text,
            "srt": srt_text,
            "json": archive_text,
            "jsonl": jsonl_text,
            "analytics": analytics_md_text,
            "insights": insights_md_text,
        },
    }

    html_text = render_html(payload)
    (out_dir / "index.html").write_text(html_text, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    return {
        "out_dir": str(out_dir),
        "index_bytes": len(html_text.encode("utf-8")),
        "downloads": downloads,
        "has_http_url": ("http://" in html_text.lower()) or ("https://" in html_text.lower()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build zero-CDN GitHub Pages showcase for MeetAgent")
    parser.add_argument("--out-dir", default="_site", help="Output directory (default: _site)")
    args = parser.parse_args()
    summary = build_site(Path(args.out_dir).resolve())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["has_http_url"]:
        raise SystemExit("ERROR: External URL detected in generated index.html")


if __name__ == "__main__":
    main()
