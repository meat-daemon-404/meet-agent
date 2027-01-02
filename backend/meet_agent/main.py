"""MeetAgent FastAPI + WebSocket + Streamable HTTP MCP Daemon."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .audio.devices import inspect_environment
from .brains.base import discover_local_agents
from .config import Settings, load_settings
from .analytics import compute_meeting_analytics
from .engine.orchestrator import MeetingOrchestrator
from .exporter import export_session_json, export_session_srt
from .insights import compute_meeting_insights, format_insights_markdown
from .mcp_server import create_embedded_mcp
from .models import JoinSessionRequest
from .policy import MeetingPolicy
from .replay import format_event_log_jsonl, parse_event_log_jsonl, replay_event_log, session_to_event_log


class TextPayload(BaseModel):
    text: str


class ManualInputPayload(BaseModel):
    kind: str = "audio"  # audio | chat
    speaker: str = "参会者"
    text: str


class LeavePayload(BaseModel):
    reason: str = "用户主动结束"


class PermissionDecisionPayload(BaseModel):
    approved: bool


class ArtifactPayload(BaseModel):
    artifact_id: str | None = None
    expected_version: int | None = None
    kind: str = "doc"
    title: str
    content: str = ""
    mermaid: str | None = None
    sticky_notes: list[dict[str, Any]] | None = None
    updated_by: str = "协同编辑"


class MemoryOpsPayload(BaseModel):
    ideas: list[dict[str, Any]] = []
    open_questions: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    action_items: list[dict[str, Any]] = []


class PromoteIdeaPayload(BaseModel):
    decided_by: str = "人工复核"


class ResolveQuestionPayload(BaseModel):
    resolution: str


class UpdateActionPayload(BaseModel):
    owner: str | None = None
    due_date: str | None = None
    completed: bool | None = None


class TilePayload(BaseModel):
    visual_state: str = "listening"
    subtitle: str = ""


class ReplayPayload(BaseModel):
    events: list[dict[str, Any]] | None = None
    jsonl: str | None = None
    apply_guardrail: bool = True
    as_of: str | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    orchestrator = MeetingOrchestrator(cfg)
    mcp_server = create_embedded_mcp(orchestrator)
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with mcp_server.session_manager.run():
            yield
        if orchestrator.session and orchestrator.session.status.value in ("joining", "in_meeting", "paused"):
            await orchestrator.leave_session(reason="服务关闭")

    app = FastAPI(
        title="MeetAgent Presence Runtime",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.orchestrator = orchestrator
    app.state.settings = cfg

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Mount native Streamable HTTP MCP Server at /mcp for Antigravity / Claude Code / Cursor / OpenCode
    app.mount("/mcp", mcp_http_app)

    # ── REST Endpoints ────────────────────────────────────────────────────────

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "version": __version__,
            "mcp_endpoint": f"{cfg.base_url}/mcp",
            "active_session_id": orchestrator.session.id if orchestrator.session else None,
        }

    @app.get("/api/environment")
    async def get_environment():
        return inspect_environment().model_dump(mode="json")

    @app.get("/api/agents")
    async def get_agents():
        return [a.model_dump(mode="json") for a in discover_local_agents()]

    @app.get("/api/session")
    async def get_active_session():
        if not orchestrator.session:
            return {"active": False, "session": None}
        return {"active": True, "session": orchestrator.session.model_dump(mode="json")}

    @app.get("/api/sessions")
    async def list_sessions():
        return orchestrator.store.list_sessions()

    @app.get("/api/sessions/{session_id}")
    async def get_saved_session(session_id: str):
        if orchestrator.session and orchestrator.session.id == session_id:
            return orchestrator.session.model_dump(mode="json")
        loaded = orchestrator.store.load(session_id)
        if not loaded:
            raise HTTPException(status_code=404, detail="Session not found")
        return loaded.model_dump(mode="json")

    @app.get("/api/policy")
    async def get_policy():
        return {
            "policy": orchestrator.policy_engine.policy.model_dump(mode="json"),
            "events": orchestrator.policy_engine.get_events(),
        }

    @app.post("/api/policy")
    async def update_policy(policy: MeetingPolicy):
        orchestrator.policy_engine.update_policy(policy)
        return {"ok": True, "policy": orchestrator.policy_engine.policy.model_dump(mode="json")}

    @app.get("/api/sessions/{session_id}/export")
    async def export_session(session_id: str, format: str = "md"):
        sess = (
            orchestrator.session
            if orchestrator.session and orchestrator.session.id == session_id
            else orchestrator.store.load(session_id)
        )
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        fmt = format.strip().lower()
        if fmt == "md":
            return PlainTextResponse(orchestrator.store.export_markdown(sess))
        if fmt == "srt":
            return Response(
                content=export_session_srt(sess),
                media_type="application/x-subrip; charset=utf-8",
            )
        if fmt == "json":
            return export_session_json(sess, policy_events=orchestrator.policy_engine.get_events())
        raise HTTPException(status_code=400, detail="Unsupported format. Expected md, srt, or json.")

    @app.get("/api/sessions/{session_id}/analytics")
    async def session_analytics(
        session_id: str,
        due_soon_days: int = 2,
        stale_after_days: int = 7,
        as_of: str | None = None,
    ):
        sess = (
            orchestrator.session
            if orchestrator.session and orchestrator.session.id == session_id
            else orchestrator.store.load(session_id)
        )
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        if due_soon_days < 0 or stale_after_days < 0:
            raise HTTPException(status_code=400, detail="SLA day thresholds must be non-negative.")
        ref_date = None
        if as_of:
            try:
                from datetime import date as _date

                ref_date = _date.fromisoformat(as_of.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="as_of must be YYYY-MM-DD.") from exc
        return compute_meeting_analytics(
            sess,
            as_of=ref_date,
            due_soon_days=due_soon_days,
            stale_after_days=stale_after_days,
            policy_events=orchestrator.policy_engine.get_events(),
        )

    @app.get("/api/sessions/{session_id}/insights")
    async def session_insights(
        session_id: str,
        include_ideas: bool = True,
        bucket_count: int = 5,
        format: str = "json",
    ):
        sess = (
            orchestrator.session
            if orchestrator.session and orchestrator.session.id == session_id
            else orchestrator.store.load(session_id)
        )
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        if bucket_count < 1 or bucket_count > 24:
            raise HTTPException(status_code=400, detail="bucket_count must be between 1 and 24.")
        report = compute_meeting_insights(
            sess,
            include_ideas=include_ideas,
            bucket_count=bucket_count,
        )
        fmt = format.strip().lower()
        if fmt == "json":
            return report
        if fmt == "md":
            return PlainTextResponse(format_insights_markdown(report))
        raise HTTPException(status_code=400, detail="Unsupported format. Expected json or md.")

    @app.get("/api/sessions/{session_id}/events.jsonl")
    async def session_events_jsonl(session_id: str):
        sess = (
            orchestrator.session
            if orchestrator.session and orchestrator.session.id == session_id
            else orchestrator.store.load(session_id)
        )
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        events = session_to_event_log(sess, policy_events=orchestrator.policy_engine.get_events())
        return Response(
            content=format_event_log_jsonl(events),
            media_type="application/x-ndjson; charset=utf-8",
        )

    @app.post("/api/replay")
    async def replay_events(payload: ReplayPayload):
        ref_date = None
        if payload.as_of:
            try:
                from datetime import date as _date

                ref_date = _date.fromisoformat(payload.as_of.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="as_of must be YYYY-MM-DD.") from exc
        if payload.jsonl is not None:
            try:
                events, parse_warnings = parse_event_log_jsonl(payload.jsonl)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif payload.events is not None:
            events, parse_warnings = payload.events, []
        else:
            raise HTTPException(status_code=400, detail="Provide either 'events' or 'jsonl'.")
        try:
            result = replay_event_log(events, apply_guardrail=payload.apply_guardrail, as_of=ref_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if parse_warnings:
            result["warnings"].extend(parse_warnings)
        return result

    @app.post("/api/session/join")
    async def join_session(req: JoinSessionRequest):
        try:
            sess = await orchestrator.start_session(req)
            return sess.model_dump(mode="json")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/session/leave")
    async def leave_session(payload: LeavePayload | None = None):
        reason = payload.reason if payload else "用户主动结束"
        sess = await orchestrator.leave_session(reason=reason)
        return {"ok": True, "session": sess.model_dump(mode="json") if sess else None}

    @app.post("/api/session/pause")
    async def pause_session():
        await orchestrator.pause_session()
        return {"ok": True}

    @app.post("/api/session/resume")
    async def resume_session():
        await orchestrator.resume_session()
        return {"ok": True}

    @app.post("/api/session/input")
    async def inject_input(payload: ManualInputPayload):
        try:
            await orchestrator.inject_manual_input(payload.kind, payload.speaker, payload.text)
            return {"ok": True}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/session/simulator/next")
    async def simulator_next():
        progressed = await orchestrator.trigger_simulator_next()
        return {"ok": progressed}

    @app.post("/api/session/chat")
    async def send_chat(payload: TextPayload):
        msg = await orchestrator.send_chat(payload.text)
        return msg.model_dump(mode="json")

    @app.post("/api/session/speak")
    async def speak_text(payload: TextPayload):
        ok = await orchestrator.speak(payload.text)
        return {"ok": ok}

    @app.post("/api/session/memory")
    async def record_memory(payload: MemoryOpsPayload):
        try:
            counts = await orchestrator.record_memory_external(payload.model_dump())
            return {"ok": True, "counts": counts}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/session/ideas/{idea_id}/promote")
    async def promote_idea(idea_id: str, payload: PromoteIdeaPayload | None = None):
        decided_by = payload.decided_by if payload else "人工复核"
        ok = await orchestrator.promote_idea(idea_id, decided_by=decided_by)
        if not ok:
            raise HTTPException(status_code=404, detail="Idea not found")
        return {"ok": True}

    @app.patch("/api/session/questions/{question_id}")
    async def patch_question(question_id: str, payload: ResolveQuestionPayload):
        ok = await orchestrator.resolve_question(question_id, resolution=payload.resolution)
        if not ok:
            raise HTTPException(status_code=404, detail="Open question not found")
        return {"ok": True}

    @app.patch("/api/session/actions/{action_id}")
    async def patch_action(action_id: str, payload: UpdateActionPayload):
        ok = await orchestrator.update_action(
            action_id,
            owner=payload.owner,
            due_date=payload.due_date,
            completed=payload.completed,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Action item not found")
        return {"ok": True}

    @app.post("/api/session/artifacts")
    async def upsert_artifact(payload: ArtifactPayload):
        # An editor may have missed a broadcast. Never fall back to a same-title
        # artifact when the caller is updating a specific revision.
        if payload.expected_version is not None:
            session = orchestrator.session
            artifacts = session.artifacts if session else []
            current = next((a for a in artifacts if a.id == payload.artifact_id), None)
            if current is None or current.version != payload.expected_version:
                raise HTTPException(status_code=409, detail="协同产物已变更，请核对最新版本。")
        try:
            art = await orchestrator.upsert_artifact_external(
                kind=payload.kind,
                title=payload.title,
                content=payload.content if "content" in payload.model_fields_set else None,
                mermaid=payload.mermaid,
                sticky_notes=payload.sticky_notes,
                updated_by=payload.updated_by,
                artifact_id=payload.artifact_id,
            )
            return art.model_dump(mode="json")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/session/tile")
    async def update_tile(payload: TilePayload):
        await orchestrator.update_tile_external(payload.visual_state, payload.subtitle)
        return {"ok": True}

    @app.post("/api/session/permissions/{permission_id}")
    async def resolve_permission(permission_id: str, payload: PermissionDecisionPayload):
        res = await orchestrator.resolve_permission(permission_id, payload.approved)
        if not res:
            raise HTTPException(status_code=404, detail="Permission request not found")
        return res.model_dump(mode="json")

    @app.get("/api/tile.jpg")
    async def get_live_tile_jpg():
        jpg = orchestrator.get_tile_jpeg()
        return Response(
            content=jpg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    # ── WebSocket Live Event Bus ──────────────────────────────────────────────

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        await websocket.accept()
        queue = orchestrator.subscribe()
        try:
            if orchestrator.session:
                await websocket.send_json(
                    {"type": "session_snapshot", "data": orchestrator.session.model_dump(mode="json")}
                )
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=25.0)
                    await websocket.send_json(event)
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "ping", "data": {}})
        except WebSocketDisconnect:
            pass
        finally:
            orchestrator.unsubscribe(queue)

    # Serve built frontend bundle if available
    web_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    if not web_dist.exists():
        web_dist = Path.cwd() / "web" / "dist"
    if web_dist.exists():
        app.mount("/", StaticFiles(directory=str(web_dist), html=True), name="web")

    return app


app = create_app()
