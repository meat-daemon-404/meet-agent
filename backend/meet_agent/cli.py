"""CLI entrypoint for MeetAgent (`meet-agent serve`, `doctor`, `mcp`, `export`, `analytics`, `insights`, `export-events`, `replay`)."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import uvicorn

from .analytics import compute_meeting_analytics, format_analytics_markdown
from .audio.devices import inspect_environment
from .config import load_settings
from .exporter import export_session_files
from .insights import compute_meeting_insights, format_insights_markdown
from .mcp_server import create_stdio_proxy_mcp
from .replay import (
    load_event_log_jsonl,
    replay_event_log,
    session_to_event_log,
    write_event_log_jsonl,
)
from .store import SessionStore


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="meet-agent",
        description="MeetAgent — Connect Antigravity / OpenCode / Claude Code / ACP Agents into Tencent Meeting.",
    )
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Start the MeetAgent Presence Daemon (HTTP + WebSocket + Streamable HTTP MCP)")
    p_serve.add_argument("--host", default=None, help="Bind host (default 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=None, help="Bind port (default 8765)")

    sub.add_parser("doctor", help="Inspect local Tencent Meeting client, A/V devices, and installed Agent CLIs")

    p_mcp = sub.add_parser("mcp", help="Run MeetAgent stdio MCP bridge pointing to a running daemon")
    p_mcp.add_argument("--daemon-url", default="http://127.0.0.1:8765")

    p_exp = sub.add_parser("export", help="Export a saved meeting session to Markdown, SRT subtitles, and/or JSON archive")
    p_exp.add_argument("session_id", help="Saved session identifier")
    p_exp.add_argument("--format", default="all", choices=["md", "srt", "json", "all"])
    p_exp.add_argument("--out-dir", default="exports", help="Target directory for exported files")

    p_ana = sub.add_parser("analytics", help="Compute speaker talk-ratio and action-item SLA analytics")
    p_ana.add_argument("session_id", help="Saved session identifier")
    p_ana.add_argument("--format", default="json", choices=["json", "md"])
    p_ana.add_argument("--due-soon-days", type=int, default=2)
    p_ana.add_argument("--stale-after-days", type=int, default=7)
    p_ana.add_argument("--as-of", default=None, help="Reference UTC date YYYY-MM-DD")

    p_ins = sub.add_parser("insights", help="Detect decision contradictions and compute speaker momentum/sentiment timeline")
    p_ins.add_argument("session_id", help="Saved session identifier")
    p_ins.add_argument("--format", default="json", choices=["json", "md"])
    p_ins.add_argument("--no-ideas", action="store_true", help="Compare only finalized decisions (exclude ideas)")
    p_ins.add_argument("--buckets", type=int, default=5, help="Timeline bucket count (1..24)")
    p_ins.add_argument("--fail-on-conflict", action="store_true", help="Exit 2 when high-severity contradictions are found")

    p_ev = sub.add_parser("export-events", help="Export a saved meeting session as a deterministic JSONL event log")
    p_ev.add_argument("session_id", help="Saved session identifier")
    p_ev.add_argument("--out", required=True, help="Output .jsonl path")

    p_rep = sub.add_parser("replay", help="Deterministically replay a JSONL event log and report analytics")
    p_rep.add_argument("events_file", help="Path to .jsonl event log")
    p_rep.add_argument("--format", default="json", choices=["json", "md"])
    p_rep.add_argument("--out", default=None, help="Optional path to save replayed MeetingSession JSON")
    p_rep.add_argument("--no-guardrail", action="store_true", help="Skip Decision Guardrail re-evaluation")
    p_rep.add_argument("--as-of", default=None, help="Reference UTC date YYYY-MM-DD")
    p_rep.add_argument("--skip-invalid", action="store_true", help="Warn and skip malformed JSONL lines")

    args = parser.parse_args()
    settings = load_settings()

    if args.command == "doctor":
        report = inspect_environment()
        print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return

    if args.command == "mcp":
        server = create_stdio_proxy_mcp(args.daemon_url)
        server.run(transport="stdio")
        return

    if args.command == "export":
        store = SessionStore(settings.data_dir)
        sess = store.load(args.session_id)
        if not sess:
            raise SystemExit(f"Session not found: {args.session_id}")
        fmts = ("md", "srt", "json") if args.format == "all" else (args.format,)
        written = export_session_files(sess, Path(args.out_dir), store=store, formats=fmts)
        print(json.dumps({k: str(v) for k, v in written.items()}, ensure_ascii=False, indent=2))
        return

    if args.command == "analytics":
        store = SessionStore(settings.data_dir)
        sess = store.load(args.session_id)
        if not sess:
            raise SystemExit(f"Session not found: {args.session_id}")
        ref_date = date.fromisoformat(args.as_of) if args.as_of else None
        report = compute_meeting_analytics(
            sess,
            as_of=ref_date,
            due_soon_days=args.due_soon_days,
            stale_after_days=args.stale_after_days,
        )
        if args.format == "md":
            print(format_analytics_markdown(report))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    if args.command == "insights":
        store = SessionStore(settings.data_dir)
        sess = store.load(args.session_id)
        if not sess:
            raise SystemExit(f"Session not found: {args.session_id}")
        report = compute_meeting_insights(
            sess,
            include_ideas=not args.no_ideas,
            bucket_count=max(1, min(24, args.buckets)),
        )
        if args.format == "md":
            print(format_insights_markdown(report))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.fail_on_conflict and report["conflicts"]["high_severity_count"] > 0:
            raise SystemExit(2)
        return

    if args.command == "export-events":
        store = SessionStore(settings.data_dir)
        sess = store.load(args.session_id)
        if not sess:
            raise SystemExit(f"Session not found: {args.session_id}")
        events = session_to_event_log(sess)
        dest = write_event_log_jsonl(events, Path(args.out))
        print(json.dumps({"out": str(dest), "events": len(events)}, ensure_ascii=False, indent=2))
        return

    if args.command == "replay":
        events, parse_warnings = load_event_log_jsonl(Path(args.events_file), skip_invalid=args.skip_invalid)
        ref_date = date.fromisoformat(args.as_of) if args.as_of else None
        result = replay_event_log(events, apply_guardrail=not args.no_guardrail, as_of=ref_date)
        if parse_warnings:
            result["warnings"].extend(parse_warnings)
        if args.out:
            out_path = Path(args.out).resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result["session"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.format == "md":
            print(format_analytics_markdown(result["analytics"]))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    print(f"🚀 MeetAgent Daemon starting on http://{host}:{port}")
    print(f"🔌 Streamable HTTP MCP endpoint: http://{host}:{port}/mcp")
    uvicorn.run("meet_agent.main:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
