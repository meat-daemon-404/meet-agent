"""CLI entrypoint for MeetAgent (`meet-agent serve`, `doctor`, `mcp`, `export`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import uvicorn

from .audio.devices import inspect_environment
from .config import load_settings
from .exporter import export_session_files
from .mcp_server import create_stdio_proxy_mcp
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

    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    print(f"🚀 MeetAgent Daemon starting on http://{host}:{port}")
    print(f"🔌 Streamable HTTP MCP endpoint: http://{host}:{port}/mcp")
    uvicorn.run("meet_agent.main:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
