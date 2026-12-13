"""FastAPI entrypoint for 知间（Between Us）openJiuwen Agent Server."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from typing import Annotated, Any, AsyncIterator, Literal, Union
from uuid import UUID

import openjiuwen
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.admin import AdminMonitorService

from app.agents.advice_engine import ACEMemory, FeedbackVote, SelfEvolvingAdviceEngine
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.personal_assistant import PersonalAssistantEngine
from app.agents.recap_engine import CrossDomainRecapEngine
from app.auth import SupabaseBridge, SupabaseRpcError, extract_bearer_token
from app.config import Settings, get_settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService
from app.model_metrics import start_model_metrics
from app.readiness import Readiness
from app.workers.background import (
    BackgroundWorkerOrchestrator,
    fetch_all_confirmed_memories_for_vectors,
    make_memory_version_revalidator,
)

logger = logging.getLogger(__name__)


class PersonalChatRequest(BaseModel):
    requestId: UUID
    relationshipId: UUID
    threadId: UUID | None = None
    message: str = Field(..., min_length=1, max_length=2000)
    consent: bool


class NegotiationRequest(BaseModel):
    action: str
    negotiationId: UUID | None = None
    relationshipId: UUID | None = None
    version: int | None = None
    requestId: UUID | None = None
    proposalId: UUID | None = None
    decision: str | None = None
    topic: str | None = None
    brief: str | None = None
    consent: bool | None = None
    taskId: UUID | None = None
    status: str | None = None
    revisionFeedback: str | None = None


class MemoryRecallRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    relationshipId: UUID
    confirmedMemories: list[dict[str, Any]] = Field(default_factory=list)
    topK: int = Field(default=6, ge=1, le=20)


class AdviceGenerateRequest(BaseModel):
    relationshipId: UUID
    senderPrivateSignals: list[str] = Field(default_factory=list)
    recipientPreferences: list[str] = Field(default_factory=list)
    sharedMemories: list[str] = Field(default_factory=list)
    recentFeedbackSummary: str = ""


class AdviceFeedbackRequest(BaseModel):
    relationshipId: UUID
    adviceId: UUID | None = None
    vote: FeedbackVote
    appliedRuleIds: list[str] = Field(default_factory=list)
    suggestionText: str = ""
    reason: str = ""


class WorkerRunRequest(BaseModel):
    tasks: list[Literal["memory", "recap", "advice", "mango_care"]] = Field(
        default_factory=lambda: ["memory", "recap", "advice", "mango_care"]
    )
    dryRun: bool = False
    force: bool = False


_TrimmedName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
_TrimmedCardText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
_InviteTokenHex = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
_SHORT_CODE_CLEAN_RE = re.compile(r"^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{8}$")


def _normalize_invite_short_code(raw: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z]", "", raw or "").upper()
    if not _SHORT_CODE_CLEAN_RE.match(cleaned):
        raise ValueError("INVALID_SHORT_CODE")
    return f"{cleaned[:4]}-{cleaned[4:]}"


class RelationshipCreateReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["create"]
    name: _TrimmedName
    type: Literal["couple", "friend", "roommate", "family", "partner", "custom"]


class RelationshipInviteReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["invite"]
    relationshipId: UUID


class RelationshipAcceptReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accept"]
    token: _InviteTokenHex | None = None
    code: str | None = None

    @model_validator(mode="after")
    def _validate_token_or_code(self) -> "RelationshipAcceptReq":
        has_token = self.token is not None
        has_code = self.code is not None and self.code.strip() != ""
        if has_token == has_code:
            raise ValueError("Provide either token or code")
        if has_code and self.code is not None:
            self.code = _normalize_invite_short_code(self.code)
        return self


class RelationshipIdActionReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["revoke-invite", "leave"]
    relationshipId: UUID


RelationshipRequest = Annotated[
    Union[
        RelationshipCreateReq,
        RelationshipInviteReq,
        RelationshipAcceptReq,
        RelationshipIdActionReq,
    ],
    Field(discriminator="action"),
]


class WishCardSendReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["send"]
    relationshipId: UUID
    requestId: UUID
    content: _TrimmedCardText
    confirm: Literal[True]
    kind: Literal["invitation", "message"] = "invitation"


class WishCardReplyReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["reply"]
    cardId: UUID
    decision: Literal["accepted", "revise", "declined"]
    note: _TrimmedCardText | None = None


class WishCardTextReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["respond", "repropose"]
    cardId: UUID
    content: _TrimmedCardText


class WishCardIdReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["withdraw", "delete"]
    cardId: UUID


class WishCardCompleteReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["complete"]
    cardId: UUID
    done: bool


WishCardRequest = Annotated[
    Union[
        WishCardSendReq,
        WishCardReplyReq,
        WishCardTextReq,
        WishCardIdReq,
        WishCardCompleteReq,
    ],
    Field(discriminator="action"),
]


class AppRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        supabase: SupabaseBridge | None = None,
        memory: DualDomainMemoryService | None = None,
        personal_engine: PersonalAssistantEngine | None = None,
        mediator_engine: NeutralMediatorEngine | None = None,
        recap_engine: CrossDomainRecapEngine | None = None,
        advice_engine: SelfEvolvingAdviceEngine | None = None,
        consolidation_service: MemoryConsolidationService | None = None,
        mango_care_engine: MangoCareEngine | None = None,
        worker_orchestrator: BackgroundWorkerOrchestrator | None = None,
        admin_monitor: AdminMonitorService | None = None,
    ) -> None:
        self.settings = settings
        self.supabase = supabase or SupabaseBridge(settings)
        self.memory = memory or DualDomainMemoryService(settings)
        self.readiness = Readiness(settings, self.supabase, self.memory)
        self.personal_engine = personal_engine or PersonalAssistantEngine(
            settings, self.supabase, self.memory
        )
        self.mediator_engine = mediator_engine or NeutralMediatorEngine(settings)
        self.recap_engine = recap_engine or CrossDomainRecapEngine(settings)
        self.advice_engine = advice_engine or SelfEvolvingAdviceEngine(
            settings, supabase=self.supabase
        )
        self.consolidation_service = consolidation_service or MemoryConsolidationService(
            settings, self.memory
        )
        self.mango_care_engine = mango_care_engine or MangoCareEngine(settings)
        self.worker_orchestrator = worker_orchestrator or BackgroundWorkerOrchestrator(
            settings,
            self.supabase,
            self.memory,
            self.consolidation_service,
            self.recap_engine,
            self.advice_engine,
            self.mango_care_engine,
        )
        self.admin_monitor = admin_monitor or AdminMonitorService(settings)


def _sse_frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(runtime_override: AppRuntime | None = None) -> FastAPI:
    settings = runtime_override.settings if runtime_override else get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        rt = runtime_override or AppRuntime(settings)
        app.state.runtime = rt
        if runtime_override is None:
            start_model_metrics()
        try:
            await rt.memory.initialize()
        except Exception as exc:
            logger.warning("Memory init degraded gracefully: %s", exc)
        if runtime_override is None:
            await rt.worker_orchestrator.start_scheduler()
        yield
        if runtime_override is None:
            await rt.worker_orchestrator.stop_scheduler()
            await rt.admin_monitor.close()
            await rt.memory.close()
            await rt.supabase.close()

    app = FastAPI(
        title="知间 openJiuwen Agent Server",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(SupabaseRpcError)
    async def _handle_rpc_error(_req: Request, exc: SupabaseRpcError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(_req: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled agent-server error")
        return JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "message": "服务暂时不可用，请稍后重试。"},
        )

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        return {
            "status": "ok",
            "service": "zhijian-agent-server",
            "openjiuwen_version": getattr(openjiuwen, "__version__", "installed"),
            "engines": {
                "personal_assistant": "openjiuwen.ReActAgent+ContextEngine",
                "neutral_mediator": "openjiuwen.Workflow(neutral-privacy-mediator)",
                "longitudinal_recap": "openjiuwen.Workflow+TiktokenCounter+Dreaming",
                "self_evolving_advice": "openjiuwen.ContextEvolver(ACEMemory)+PrivacyFirewallRail",
                "memory_consolidation": "openjiuwen.Model+MemUpdateChecker+pgvectorSync",
                "mango_proactive_care": "openjiuwen.Model+PrivacyFirewallRail",
                "privacy_firewall": "openjiuwen.AgentRail(PrivacyFirewallRail)",
                "memory_backend": rt.memory.vector_backend,
            },
            "configured": {
                "supabase": rt.settings.supabase_configured,
                "llm": rt.settings.llm_configured,
                "embedding": rt.settings.embedding_configured,
                "pgvector": rt.settings.pgvector_ready,
                "background_workers": rt.settings.enable_background_workers,
            },
        }

    @app.get("/ready")
    async def ready(request: Request) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        checks = await rt.readiness.check()
        is_ready = all(status in {"ok", "disabled"} for status in checks.values())
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={"status": "ready" if is_ready else "not_ready", "checks": checks},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/personal-agent")
    async def personal_agent(body: PersonalChatRequest, request: Request) -> StreamingResponse:
        if body.consent is not True:
            raise HTTPException(
                status_code=400,
                detail={"code": "CONSENT_REQUIRED", "message": "需要明确授权后才能使用私人助手。"},
            )
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token)

        req_id = str(body.requestId)
        rel_id = str(body.relationshipId)
        claim = await rt.supabase.rpc_as_user(
            token,
            "begin_chat_request",
            {
                "p_request": req_id,
                "p_relationship": rel_id,
                "p_thread": str(body.threadId) if body.threadId else None,
                "p_message": body.message.strip(),
            },
        )

        async def event_stream() -> AsyncIterator[str]:
            mode = claim.get("mode") or "stream"
            yield _sse_frame({"type": "mode", "mode": mode})

            if not claim.get("claimed"):
                status = claim.get("status")
                if status == "completed" and claim.get("answer"):
                    yield _sse_frame({"type": "delta", "text": claim["answer"]})
                    yield _sse_frame(
                        {
                            "type": "done",
                            "status": "completed",
                            "threadId": claim["threadId"],
                            "answer": claim["answer"],
                            "userMessageId": claim["userMessageId"],
                            "assistantMessageId": claim["assistantMessageId"],
                            "requestId": req_id,
                        }
                    )
                elif status == "running":
                    yield _sse_frame({"type": "pending"})
                else:
                    yield _sse_frame(
                        {"type": "error", "code": claim.get("code") or "REQUEST_UNAVAILABLE"}
                    )
                return

            lease_token = claim.get("token")
            if not lease_token:
                yield _sse_frame({"type": "error", "code": "CONFLICT"})
                return

            lease = {
                "p_owner": user.user_id,
                "p_request": req_id,
                "p_token": lease_token,
            }
            try:
                ctx_data = await rt.supabase.rpc_as_admin("chat_request_context", lease)
                history = ctx_data.get("history") or []
                confirmed_memories = ctx_data.get("confirmed_memories") or []

                result = None
                streamed_any = False
                is_buffered = mode == "buffered"
                stream_fn = getattr(rt.personal_engine, "stream_turn", None)
                if callable(stream_fn):
                    async for ev in stream_fn(
                        user_id=user.user_id,
                        access_token=token,
                        relationship_id=rel_id,
                        session_id=str(body.threadId or req_id),
                        message=body.message.strip(),
                        history=history,
                        confirmed_memories=confirmed_memories,
                    ):
                        ev_type = ev.get("type")
                        if ev_type == "status" and ev.get("text"):
                            yield _sse_frame({"type": "status", "text": ev["text"]})
                        elif ev_type == "reset":
                            if not is_buffered:
                                streamed_any = False
                                yield _sse_frame({"type": "reset"})
                        elif ev_type == "delta" and ev.get("text"):
                            # In buffered mode (when private memory context is active), hold all
                            # answer deltas until finish_chat_request validates the snapshot!
                            if not is_buffered:
                                streamed_any = True
                                yield _sse_frame({"type": "delta", "text": ev["text"]})
                        elif ev_type == "result":
                            result = ev["result"]
                else:
                    result = await rt.personal_engine.run_turn(
                        user_id=user.user_id,
                        access_token=token,
                        relationship_id=rel_id,
                        session_id=str(body.threadId or req_id),
                        message=body.message.strip(),
                        history=history,
                        confirmed_memories=confirmed_memories,
                    )

                if result is None:
                    raise RuntimeError("MODEL_UNAVAILABLE: empty assistant result")

                saved = await rt.supabase.rpc_as_admin(
                    "finish_chat_request",
                    {
                        **lease,
                        "p_message": body.message.strip(),
                        "p_answer": result.answer,
                    },
                )

                has_thought_or_draft = bool(
                    result.recalled_memories or result.tool_calls or result.draft_actions
                )
                if has_thought_or_draft:
                    insight_meta = {
                        "recalledMemories": result.recalled_memories,
                        "toolCalls": result.tool_calls,
                        "draftActions": result.draft_actions,
                        "privacyAudit": result.privacy_audit,
                        "contextStats": result.context_stats,
                    }
                    try:
                        await rt.supabase.rpc_as_admin(
                            "save_agent_message_metadata",
                            {
                                "p_owner": user.user_id,
                                "p_message": saved["assistantMessageId"],
                                "p_metadata": insight_meta,
                            },
                        )
                    except Exception:
                        logger.warning("Failed to persist message metadata for %s", saved.get("assistantMessageId"))

                    # Emit observability insight frame (ignored safely by older clients)
                    yield _sse_frame({"type": "insight", **insight_meta})

                if not streamed_any:
                    # Fallback delivery when engine did not emit live token deltas
                    chunk_size = 24
                    for idx in range(0, len(result.answer), chunk_size):
                        yield _sse_frame({"type": "delta", "text": result.answer[idx : idx + chunk_size]})
                        await asyncio.sleep(0)

                yield _sse_frame(
                    {
                        "type": "done",
                        "status": "completed",
                        "threadId": saved["threadId"],
                        "answer": saved["answer"],
                        "userMessageId": saved["userMessageId"],
                        "assistantMessageId": saved["assistantMessageId"],
                        "requestId": req_id,
                    }
                )
            except asyncio.CancelledError:
                try:
                    await rt.supabase.rpc_as_admin(
                        "fail_chat_request", {**lease, "p_code": "CANCELLED"}
                    )
                except Exception:
                    pass
                raise
            except Exception as exc:
                logger.exception("personal-agent failed for request=%s", req_id)
                code = exc.code if isinstance(exc, SupabaseRpcError) else "MODEL_UNAVAILABLE"
                try:
                    await rt.supabase.rpc_as_admin(
                        "fail_chat_request", {**lease, "p_code": code}
                    )
                except Exception:
                    pass
                yield _sse_frame({"type": "error", "code": code})

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/v1/negotiation")
    async def negotiation(body: NegotiationRequest, request: Request) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token)

        payload = body.model_dump(mode="json", exclude_none=True)
        if body.action != "generate":
            data = await rt.supabase.rpc_as_user(
                token,
                "negotiation_action",
                {"action": body.action, "payload": payload},
            )
            return JSONResponse(content=data)

        if not body.negotiationId or not body.version or not body.requestId:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_INPUT", "message": "缺少协商编号、版本或请求编号。"},
            )

        params = {
            "actor": user.user_id,
            "nid": str(body.negotiationId),
            "version": body.version,
            "request_id": str(body.requestId),
        }
        claim = await rt.supabase.rpc_as_admin("start_negotiation_generation", params)
        if isinstance(claim, dict) and claim.get("existing"):
            return JSONResponse(content={"existing": True})

        try:
            mediation = await rt.mediator_engine.generate_proposal(
                briefs=claim.get("briefs") if isinstance(claim, dict) else [],
                shared_facts=(claim.get("shared_facts") or []) if isinstance(claim, dict) else [],
                revision_feedback=body.revisionFeedback or "",
            )
            raw_prop = mediation.proposal
            raw_steps = [
                str(s).strip()
                for s in (raw_prop.get("steps") or [])
                if str(s).strip()
            ]
            proposal_tasks = [
                {"title": step[:120]} for step in raw_steps[:5]
            ] or [{"title": str(raw_prop.get("title") or "共同小约定")[:120]}]
            db_proposal = {
                "title": str(raw_prop.get("title") or "共同建议")[:80],
                "description": str(raw_prop.get("summary") or raw_prop.get("description") or "")[:600],
                "rationale_public": str(raw_prop.get("reason") or raw_prop.get("rationale_public") or "")[:400],
                "tasks": proposal_tasks,
                "privacy_risk_flag": False,
            }
            saved = await rt.supabase.rpc_as_admin(
                "generation_action",
                {"action": "finish", **params, "result": db_proposal},
            )
            if isinstance(saved, dict):
                saved = {
                    **saved,
                    "_agentMeta": {
                        "privacyAudit": mediation.privacy_audit,
                        "workflow": mediation.workflow_meta,
                    },
                }
            return JSONResponse(content=saved)
        except PermissionError as exc:
            await rt.supabase.rpc_as_admin("generation_action", {"action": "fail", **params})
            raise HTTPException(
                status_code=422,
                detail={"code": "PRIVACY_DISCLOSURE_BLOCKED", "message": str(exc)},
            ) from exc
        except Exception as exc:
            await rt.supabase.rpc_as_admin("generation_action", {"action": "fail", **params})
            logger.exception("negotiation generation failed")
            raise HTTPException(
                status_code=502,
                detail={"code": "MODEL_UNAVAILABLE", "message": "生成建议失败，请稍后重试。"},
            ) from exc

    @app.post("/v1/relationships")
    async def relationships(body: RelationshipRequest, request: Request) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        await rt.supabase.verify_jwt(token)

        raw_token: str | None = None
        if isinstance(body, RelationshipInviteReq):
            raw_token = secrets.token_hex(32)
            payload: dict[str, Any] = {
                "relationshipId": str(body.relationshipId),
                "tokenHash": hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
            }
        elif isinstance(body, RelationshipAcceptReq):
            if body.code is not None:
                payload = {"shortCode": body.code}
            else:
                assert body.token is not None
                payload = {
                    "tokenHash": hashlib.sha256(body.token.encode("utf-8")).hexdigest(),
                }
        else:
            payload = body.model_dump(mode="json", exclude_none=True)

        data = await rt.supabase.rpc_as_user(
            token,
            "relationship_action",
            {"action": body.action, "payload": payload},
        )
        result = dict(data) if isinstance(data, dict) else {"data": data}
        if raw_token is not None:
            result["token"] = raw_token
        return JSONResponse(content=result)

    @app.post("/v1/wish-cards")
    async def wish_cards(body: WishCardRequest, request: Request) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        await rt.supabase.verify_jwt(token)

        payload = body.model_dump(mode="json", exclude_none=True)
        data = await rt.supabase.rpc_as_user(
            token,
            "wish_card_action",
            {"action": body.action, "payload": payload},
        )
        return JSONResponse(content=data)

    async def _require_relationship_member(
        rt: AppRuntime, token: str, relationship_id: UUID
    ) -> None:
        if not rt.settings.supabase_configured:
            return
        is_member = await rt.supabase.rpc_as_user(
            token,
            "verify_relationship_membership",
            {"p_relationship": str(relationship_id)},
        )
        if is_member is not True:
            raise HTTPException(
                status_code=403,
                detail={"code": "FORBIDDEN", "message": "你不是该关系空间的活跃成员。"},
            )

    @app.post("/v1/memory/recall")
    async def memory_recall(body: MemoryRecallRequest, request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token)
        await _require_relationship_member(rt, token, body.relationshipId)
        # Never trust browser-supplied confirmedMemories when Supabase is configured;
        # always load the user's live authorized ledger from DB.
        if rt.settings.supabase_configured:
            authorized_ledger, _ = await fetch_all_confirmed_memories_for_vectors(
                rt.supabase,
                user_id=user.user_id,
                page_size=200,
                max_pages=2,
            )
            confirmed = [
                row
                for row in authorized_ledger
                if row.get("scope_type") != "shared"
                or str(row.get("relationship_id") or "") == str(body.relationshipId)
            ]
        else:
            confirmed = body.confirmedMemories
        items = await rt.memory.recall_for_chat(
            query=body.query,
            user_id=user.user_id,
            relationship_id=str(body.relationshipId),
            confirmed_memories=confirmed,
            top_k=body.topK,
        )
        return {
            "vectorBackend": rt.memory.vector_backend,
            "items": [m.to_dict() for m in items],
        }

    @app.post("/v1/memory/sync")
    async def memory_sync(request: Request) -> dict[str, Any]:
        """Per-user incremental vector sync right after UI confirm/archive/forget actions."""
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token)
        active_mems, _ = await fetch_all_confirmed_memories_for_vectors(
            rt.supabase,
            user_id=user.user_id,
            page_size=200,
            max_pages=5,
        )
        # Migration 073 trigger already prunes revoked/archived vectors in 0ms;
        # foreground sync only inspects this user's active doc fingerprints and rechecks
        # ledger versions right before writing to prevent resurrecting revoked memories.
        sync_res = await rt.memory.sync_ledger_vectors(
            active_mems,
            prune_missing=False,
            revalidate_fn=make_memory_version_revalidator(rt.supabase),
        )
        return {"ok": True, "vectorBackend": rt.memory.vector_backend, **sync_res}

    @app.post("/v1/advice/generate")
    async def advice_generate(body: AdviceGenerateRequest, request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        await rt.supabase.verify_jwt(token)
        await _require_relationship_member(rt, token, body.relationshipId)
        try:
            res = await rt.advice_engine.generate_advice(
                relationship_id=str(body.relationshipId),
                sender_private_signals=body.senderPrivateSignals,
                recipient_preferences=body.recipientPreferences,
                shared_memories=body.sharedMemories,
                recent_feedback_summary=body.recentFeedbackSummary,
            )
        except PermissionError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "ADVICE_PRIVACY_BLOCKED", "message": str(exc)},
            ) from exc
        return {
            "advice": res.advice,
            "activePlaybook": res.active_playbook,
            "privacyAudit": res.privacy_audit,
            "evolution": res.evolution_meta,
        }

    @app.post("/v1/advice/feedback")
    async def advice_feedback(body: AdviceFeedbackRequest, request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token)
        await _require_relationship_member(rt, token, body.relationshipId)
        relationship_id = str(body.relationshipId)
        if not rt.settings.supabase_configured:
            return await rt.advice_engine.record_feedback(
                relationship_id=relationship_id,
                vote=body.vote,
                applied_rule_ids=body.appliedRuleIds,
                suggestion_text=body.suggestionText,
                reason=body.reason,
            )
        if body.adviceId is None:
            raise HTTPException(
                status_code=400,
                detail={"code": "ADVICE_ID_REQUIRED", "message": "缺少对应的建议编号"},
            )

        advice_id = str(body.adviceId)
        claim = await rt.supabase.rpc_as_user(
            token,
            "claim_advice_feedback_evolution",
            {"p_advice": advice_id, "p_relationship": relationship_id},
        )
        if not isinstance(claim, dict):
            raise HTTPException(status_code=502, detail="无法读取建议反馈状态。")
        if claim.get("duplicate") is True:
            return {"ok": True, "deduplicated": True, "vote": claim["vote"], "distilled_rule": None}
        if claim.get("claimed") is not True:
            raise HTTPException(
                status_code=409,
                detail={"code": "FEEDBACK_IN_PROGRESS", "message": "建议反馈正在处理中，请稍后重试。"},
            )

        lease = {"p_advice": advice_id, "p_user": user.user_id, "p_token": claim["token"]}

        async def commit(rules: list[ACEMemory]) -> None:
            await rt.supabase.rpc_as_admin(
                "finish_advice_feedback_evolution",
                {**lease, "p_rules": [rule.model_dump(mode="json") for rule in rules]},
            )

        try:
            return await rt.advice_engine.record_feedback(
                relationship_id=relationship_id,
                vote=claim["vote"],
                applied_rule_ids=claim["applied_rule_ids"],
                suggestion_text=claim["suggestion_text"],
                reason=claim["reason"],
                commit=commit,
            )
        except (Exception, asyncio.CancelledError):
            try:
                await rt.supabase.rpc_as_admin("release_advice_feedback_evolution", lease)
            except Exception:
                logger.warning("Could not release advice feedback lease; it will expire")
            raise

    @app.get("/v1/advice/playbook/{relationship_id}")
    async def advice_playbook(relationship_id: UUID, request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        await rt.supabase.verify_jwt(token)
        # Enforce relationship membership via user-scoped RLS RPC when Supabase is configured
        if rt.settings.supabase_configured:
            member_rules = await rt.supabase.rpc_as_user(
                token, "get_my_ace_playbook", {"p_relationship": str(relationship_id)}
            )
            return {
                "relationshipId": str(relationship_id),
                "rules": member_rules if isinstance(member_rules, list) else [],
            }
        return {
            "relationshipId": str(relationship_id),
            "rules": await rt.advice_engine.get_playbook_async(str(relationship_id)),
        }

    @app.post("/v1/internal/workers/run")
    async def internal_workers_run(body: WorkerRunRequest, request: Request) -> dict[str, Any]:
        """Machine-only endpoint for cron/ops execution of openJiuwen background workers."""
        rt: AppRuntime = request.app.state.runtime
        expected = rt.settings.effective_worker_secret
        if not expected:
            raise HTTPException(
                status_code=503,
                detail={"code": "WORKER_SECRET_NOT_CONFIGURED", "message": "未配置后台调度密钥。"},
            )
        provided = request.headers.get("x-worker-secret", "").strip()
        if not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=401,
                detail={"code": "UNAUTHORIZED", "message": "缺少或无效的后台调度密钥。"},
            )
        summary = await rt.worker_orchestrator.run_tasks(
            list(body.tasks),
            dry_run=body.dryRun,
            force=body.force,
        )
        return {
            "ok": True,
            "tasks": list(body.tasks),
            "dryRun": body.dryRun,
            "force": body.force,
            "results": summary,
        }

    def _verify_admin_secret(request: Request, rt: AppRuntime) -> None:
        expected = rt.settings.effective_admin_secret
        if not expected:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "ADMIN_SECRET_NOT_CONFIGURED",
                    "message": "服务端尚未配置 ADMIN_DASHBOARD_SECRET。",
                },
            )
        provided = request.headers.get("x-admin-secret", "").strip()
        if not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=401,
                detail={"code": "UNAUTHORIZED", "message": "管理员口令无效。"},
            )

    _admin_html_path = Path(__file__).resolve().parent / "admin_ui.html"

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_dashboard_page() -> HTMLResponse:
        html = _admin_html_path.read_text(encoding="utf-8")
        return HTMLResponse(
            content=html,
            headers={
                "Cache-Control": "no-store",
                "X-Robots-Tag": "noindex, nofollow",
            },
        )

    @app.get("/v1/admin/overview")
    async def admin_overview(
        request: Request,
        days: int = 7,
        refreshBalance: bool = False,
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        data = await rt.admin_monitor.build_overview(
            days=days,
            force_refresh_balance=refreshBalance,
            last_scheduler_success_at=rt.worker_orchestrator.last_scheduler_success_at,
        )
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/admin/users")
    async def admin_users(
        request: Request,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        data = await rt.admin_monitor.list_users(q=q, limit=limit, offset=offset)
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/admin/spaces")
    async def admin_spaces(
        request: Request,
        kind: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        data = await rt.admin_monitor.list_spaces(kind=kind, limit=limit, offset=offset)
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/admin/vectors")
    async def admin_vectors(
        request: Request,
        collection: str = "",
        userId: str = "",
        includePreview: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        allow_preview = bool(includePreview and rt.settings.admin_allow_content_preview)
        data = await rt.admin_monitor.list_vectors(
            collection=collection,
            user_id=userId,
            include_preview=allow_preview,
            limit=limit,
            offset=offset,
        )
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/admin/memories")
    async def admin_memories(
        request: Request,
        scopeType: str = "",
        confirmationState: str = "",
        userId: str = "",
        includePreview: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        allow_preview = bool(includePreview and rt.settings.admin_allow_content_preview)
        data = await rt.admin_monitor.list_memories(
            scope_type=scopeType,
            confirmation_state=confirmationState,
            user_id=userId,
            include_preview=allow_preview,
            limit=limit,
            offset=offset,
        )
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/admin/jobs")
    async def admin_jobs(
        request: Request, limit: int = 50, view: Literal["attention", "recent"] = "recent"
    ) -> JSONResponse:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        data = await rt.admin_monitor.list_jobs(limit=limit, attention_only=view == "attention")
        return JSONResponse(content=data, headers={"Cache-Control": "no-store"})

    @app.post("/v1/admin/workers/run")
    async def admin_workers_run(body: WorkerRunRequest, request: Request) -> dict[str, Any]:
        rt: AppRuntime = request.app.state.runtime
        _verify_admin_secret(request, rt)
        summary = await rt.worker_orchestrator.run_tasks(
            list(body.tasks),
            dry_run=body.dryRun,
            force=body.force,
        )
        return {
            "ok": True,
            "tasks": list(body.tasks),
            "dryRun": body.dryRun,
            "force": body.force,
            "results": summary,
        }

    return app


app = create_app()
