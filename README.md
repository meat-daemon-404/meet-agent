# Meet-Agent (`meet-agent` v0.4.0)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://github.com/meat-daemon-404/meet-agent)
[![CI](https://github.com/meat-daemon-404/meet-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/meat-daemon-404/meet-agent/actions/workflows/ci.yml)
[![Live Showcase](https://img.shields.io/badge/Pages-Live%20Showcase-3ecf8e)](https://meat-daemon-404.github.io/meet-agent/)

[English](README.md) | [简体中文](README.zh-CN.md)

> **Universal Meeting Presence & Embodied Runtime for Tencent Meeting** — Join or shadow live meetings via Windows desktop client or MuMu Android emulator audio/vision bindings, build an incremental in-meeting **Memory Graph** (claims, decisions, action items, open questions, contradictions), trigger proactive turn-taking interventions, and export audit-ready Markdown recaps and MCP tools.

## Key Capabilities (v0.2.0)

1. **Incremental Meeting Memory Graph (`src/meet_agent/memory_graph.py`)**
   - Tracks speakers, claims, decisions, action items, open questions, and factual contradictions in real time.
   - **Multi-Turn Action-Item Owner & Due-Date Backfill**: Automatically resolves pending `needs_owner` action items when a speaker volunteers ownership (`我来负责` / `交给我` / `I'll take that`) or specifies a deadline in a subsequent turn, clearing `needs_owner` once assigned.
   - **Open Question Resolution Loop**: Supports deterministic resolution via `resolve_open_question(question_id, resolution)` across REST (`PATCH /api/session/questions/{question_id}`) and MCP (`meeting_resolve_question`).
2. **Audit-Ready Markdown Recap Exporter**
   - Generates structured post-meeting Markdown minutes featuring an **Executive Summary Audit Metrics Table** (total utterances, speaker count, decisions, assigned vs. unassigned `needs_owner` action items, open vs. resolved questions, and flagged contradictions).
3. **Dual-Runtime Presence & Audio Routing**
   - Supports Windows WASAPI loopback / virtual cable (`scripts/auto_bind_mumu_audio.py`, reading `MEET_AGENT_INPUT_DEVICE` and `MEET_AGENT_OUTPUT_DEVICE` directly from `.env`), ASR streaming, TTS voice synthesis, and MCP Server integration (`src/meet_agent/mcp_server.py`).

## Quick Start

```bash
git clone https://github.com/meat-daemon-404/meet-agent.git
cd meet-agent
python -m pip install -e ".[dev]"

# Auto-detect and bind MuMu / virtual audio devices into .env
python scripts/auto_bind_mumu_audio.py

# Start the FastAPI + WebSocket meeting console
python -m meet_agent.server --host 127.0.0.1 --port 8765

# Run the full 47-test verification suite
pytest -q
```

## REST & MCP Interfaces

| Interface | Endpoint / Tool | Purpose |
| :--- | :--- | :--- |
| **REST API** | `POST /api/session/ingest` | Ingest a live transcript segment into the Memory Graph |
| **REST API** | `GET /api/session/state` | Inspect current claims, decisions, action items, and open questions |
| **REST API** | `PATCH /api/session/questions/{question_id}` | Mark an open question as resolved with a verified answer |
| **REST API** | `GET /api/session/export/markdown` | Export full Markdown minutes with Executive Summary metrics table |
| **MCP Tool** | `meeting_get_summary` / `meeting_list_actions` | Query live meeting state from Claude Code / Cursor / DSH |
| **MCP Tool** | `meeting_resolve_question` | Resolve an open question in the active meeting graph |

## Structured Recap Exporter & Safety Policy (v0.2.0)

- **Multi-Format Recap Exporter (`backend/meet_agent/exporter.py`)**: Export any session atomically (traversal-safe + temp-file `os.replace`) into:
  - **Markdown (`.md`)** — Executive audit summary, Decisions, Action Items table, Ideas, Open Questions, Artifacts, and full transcript.
  - **SubRip Subtitles (`.srt`)** — CJK/Latin visual-width wrapped, strictly monotonic non-overlapping cues.
  - **Structured Archive (`.json`, `meet-agent/0.2`)** — Decisions, Action Items, Ideas, Open Questions, derived **Risks** (unverified decisions, unassigned actions, unresolved questions, denied permissions, blocked policy events), and policy audit trail.
- **Declarative Meeting Safety Policy (`backend/meet_agent/policy.py`)**: Outbound TTS/chat sliding-window rate limits, credential/secret leak guard (`sk-`, `ghp_`, `AKIA`, PEM private keys, Bearer tokens), custom blocked patterns, overnight quiet-hours muting, global mute toggle, and high-risk tool `force_hitl_tools` enforcement.

```bash
# Export saved session to Markdown, SRT subtitles, and structured JSON
meet-agent export <session_id> --format all --out-dir exports
```

| Interface | Endpoint / Tool | Purpose |
| :--- | :--- | :--- |
| **REST API** | `GET /api/sessions/{id}/export?format=md\|srt\|json` | Export session recap in Markdown, SRT, or structured JSON |
| **REST API** | `GET / POST /api/policy` | Inspect or update active safety policy & blocked event ledger |
| **MCP Tool** | `meeting_export_recap(format="md\|srt\|json")` | Export active meeting recap directly from any MCP Agent |

## Meeting Analytics, Action-Item SLA & JSONL Replay (v0.3.0)

- **Speaker Talk-Ratio & SLA Tracker (`backend/meet_agent/analytics.py`)**: Bilingual CJK/Latin talk-ratio breakdown, balance index, activity timeline buckets, decision guardrail rate, question resolution rate, and action-item SLA health (`healthy` / `at_risk` / `critical`: `completed`, `overdue`, `due_soon`, `on_track`, `unscheduled`, `unassigned`, `stale`).
- **Event-Log JSONL Export & Deterministic Replay (`backend/meet_agent/replay.py`)**: Chronologically ordered, atomic JSONL event logs (`meet-agent/0.3-events`) supporting deterministic offline replay with optional Decision Guardrail re-verification.

```bash
# Compute speaker talk-ratio & action-item SLA report
meet-agent analytics <session_id> --format md --as-of 2027-01-01

# Export session as deterministic JSONL event log and replay it
meet-agent export-events <session_id> --out exports/session.jsonl
meet-agent replay exports/session.jsonl --format json --out exports/replayed.json
```

| Interface | Endpoint / Tool | Purpose |
| :--- | :--- | :--- |
| **REST API** | `GET /api/sessions/{id}/analytics` | Speaker talk-ratio, timeline buckets, guardrail & SLA metrics |
| **REST API** | `GET /api/sessions/{id}/events.jsonl` | Download canonical JSONL event stream |
| **REST API** | `POST /api/replay` | Replay JSONL text or event list and return reconstructed analytics |
| **MCP Tool** | `meeting_get_analytics` | Read live speaker balance & action-item SLA health from any MCP Agent |

## Decision Conflicts, Sentiment & Momentum Insights (v0.4.0)

- **Decision-Conflict / Contradiction Detector (`backend/meet_agent/insights.py`)**: Detects `polarity` reversals, diverging `numeric`/unit thresholds (e.g., `6/min` vs `20/min`), conflicting `timeline` dates/quarters, exclusive `option` clashes (e.g., `SQLite` vs `PostgreSQL`, `UTC` vs `local`), and `idea_tension` against finalized decisions.
- **Speaker Momentum & Sentiment Timeline**: Bilingual EN/ZH deterministic sentiment scoring (`-1.0` to `+1.0`, handling negation & `没问题`), rolling sentiment curve, turn-pacing momentum, handoff detection, and per-speaker `rising`/`steady`/`cooling` trends.

```bash
# Detect decision contradictions & speaker momentum (exits 2 on high-severity conflicts with --fail-on-conflict)
meet-agent insights <session_id> --format md
meet-agent insights <session_id> --no-ideas --fail-on-conflict
```

| Interface | Endpoint / Tool | Purpose |
| :--- | :--- | :--- |
| **REST API** | `GET /api/sessions/{id}/insights?format=json\|md` | Decision contradictions + speaker momentum/sentiment timeline |
| **MCP Tool** | `meeting_get_insights` | Query live contradiction alerts & mood shifts from any MCP Agent |

## License

Released under the [MIT License](LICENSE).
