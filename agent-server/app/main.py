"""FastAPI entrypoint for 知间（Between Us）openJiuwen Agent Server."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
from contextlib import aclosing, asynccontextmanager
from time import monotonic
from typing import Annotated, Any, AsyncIterator, Literal, Union
from uuid import UUID

import anyio
import openjiuwen
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from starlette.requests import ClientDisconnect
from starlette.types import Receive

from app.admin import AdminMonitorService
from app.personal_keys import PersonalModel, TicketStore, binding, read_secret

from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.brief_alignment import AlignmentOutputError, align_brief, stream_align_brief
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine, negotiation_context_allowed
from app.agents.chat_context import history_encoder
from app.agents.chat_filters import wants_next_page
from app.agents.chat_reads import plan_access
from app.agents.chat_search import BEIJING
from app.agents.chat_sources import public_traces
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.agents.recap_engine import CrossDomainRecapEngine
from app.auth import SupabaseBridge, SupabaseRpcError, extract_bearer_token
from app.chat_metrics import ChatTiming
from app.config import Settings, get_settings
from app.foreground_ai import AIBusy, ForegroundAI, ReleaseSlot
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService, lexical_overlap_score
from app.memory.negotiation import negotiation_facts
from app.memory.recall_trace import RecallStep
from app.model_metrics import start_model_metrics
from app.rails.audit_logger import record_audit_event
from app.rails.log_sanitizer import redact_exception_text
from app.readiness import Readiness
from app.traffic_metrics import TrafficMetricsMiddleware
from app.workers.background import BackgroundWorkerOrchestrator

logger = logging.getLogger(__name__)


class PersonalChatRequest(BaseModel):
    requestId: UUID
    relationshipId: UUID
    threadId: UUID | None = None
    message: str = Field(..., min_length=1, max_length=2000)
    consent: bool


class ModelTicket(BaseModel):
    ticket: str = Field(min_length=40, max_length=512, repr=False)


class PersonalKeyChat(PersonalChatRequest, ModelTicket):
    pass


class AlignmentMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000, repr=False)

    @model_validator(mode="after")
    def non_blank(self):
        if not self.content.strip():
            raise ValueError("Empty alignment message")
        return self


class AlignmentRequest(BaseModel):
    """Private, non-persistent multi-turn alignment chat. Never forward to voting RPC."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["align"]
    negotiationId: UUID
    version: int = Field(ge=1)
    briefRevision: UUID | None = None
    brief: str = Field(min_length=1, max_length=2000, repr=False)
    messages: list[AlignmentMessage] = Field(default_factory=list, max_length=24, repr=False)
    referenceContext: bool = Field(default=True, strict=True)
    stream: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def valid_turn(self):
        if not self.brief.strip():
            raise ValueError("Invalid alignment turn")
        return self


class NegotiationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["start", "join", "draft", "approve", "revoke", "cancel", "vote", "generate"]
    negotiationId: UUID | None = None
    relationshipId: UUID | None = None
    version: int | None = None
    requestId: UUID | None = None
    proposalId: UUID | None = None
    decision: str | None = None
    topic: str | None = None
    brief: str | None = None
    consent: bool | None = None
    briefRevision: UUID | None = None
    shareWithPeer: bool | None = None
    shareOriginal: bool | None = Field(default=None, strict=True)
    referenceOriginal: bool | None = Field(default=None, strict=True)
    referenceContext: bool | None = Field(default=None, strict=True)
    originalBrief: str | None = Field(default=None, min_length=1, max_length=2000, repr=False)
    expectedAttempts: int = Field(default=0, ge=0)
    revisionFeedback: str | None = Field(default=None, max_length=600)


class WorkerRunRequest(BaseModel):
    tasks: list[Literal["memory", "recap", "advice", "mango_care"]] = Field(
        default_factory=lambda: ["memory", "recap", "advice", "mango_care"]
    )
    dryRun: bool = False
    force: bool = False


class MemoryRecallRequest(BaseModel):
    """Read-only fast memory recall request (zero LLM calls, user-JWT scoped)."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(..., min_length=1, max_length=500)
    relationshipId: UUID | None = None
    topK: int = Field(default=6, ge=1, le=12)
    aliases: list[str] = Field(default_factory=list, max_length=4)
    scope: Literal["all", "personal", "shared"] = "all"

    @model_validator(mode="after")
    def _non_blank_query(self) -> "MemoryRecallRequest":
        if not self.query.strip():
            raise ValueError("Empty recall query")
        return self


_PREF_INTENT_RE = re.compile(r"偏好|沟通|怎么聊|相处|雷区|忌口|习惯|风格|性格|目标|关注|关心|安慰|提醒|语气|吵架|分歧")
_PREF_FIELD_LABELS: dict[str, str] = {
    "care": "希望被关心的方式",
    "conflict": "分歧时的沟通偏好",
    "tone": "喜欢的建议语气",
    "avoid": "不喜欢的提醒方式",
    "focus": "近期关注的目标",
}


def _build_alignment_context(snapshot: dict[str, Any], include: bool) -> list[dict[str, str]]:
    if not include or not isinstance(snapshot, dict):
        return []
    out: list[dict[str, str]] = [
        {"kind": str(item["kind"]), "text": str(item["text"])}
        for item in (snapshot.get("items") or [])
        if isinstance(item, dict) and item.get("kind") and item.get("text")
    ]
    for agr in (snapshot.get("shared_agreements") or [])[:4]:
        if isinstance(agr, dict) and str(agr.get("text") or "").strip():
            out.append({"kind": "agreement", "text": str(agr["text"]).strip()[:160]})
    prev = snapshot.get("previous_proposal")
    if isinstance(prev, dict):
        parts: list[str] = []
        title = str(prev.get("title") or "").strip()
        desc = str(prev.get("description") or "").strip()
        if title:
            parts.append(title[:60])
        if desc:
            parts.append(desc[:120])
        steps_raw = prev.get("tasks_json")
        if isinstance(steps_raw, list):
            step_titles = [
                str(s.get("title") if isinstance(s, dict) else s).strip()[:40]
                for s in steps_raw[:4]
                if (isinstance(s, dict) and str(s.get("title") or "").strip())
                or (isinstance(s, str) and s.strip())
            ]
            if step_titles:
                parts.append("步骤：" + " / ".join(step_titles))
        if parts:
            out.append({"kind": "previous_proposal", "text": "；".join(parts)[:240]})
    return out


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
    requestId: UUID | None = None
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
    mood: Literal["平静", "肯定", "期待", "想念"] | None = None
    sourceMessageId: UUID | None = None
    draftIndex: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_source(self) -> "WishCardSendReq":
        if (self.sourceMessageId is None) != (self.draftIndex is None):
            raise ValueError("Provide both sourceMessageId and draftIndex")
        return self


class WishCardReplyReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["reply"]
    cardId: UUID
    expectedRevision: int = Field(ge=1)
    decision: Literal["accepted", "revise", "declined"]
    note: _TrimmedCardText | None = None


class WishCardTextReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["respond", "repropose"]
    expectedRevision: int = Field(ge=1)
    cardId: UUID
    content: _TrimmedCardText


class WishCardIdReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["withdraw", "delete"]
    expectedRevision: int = Field(ge=1)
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
        self.memory = memory or DualDomainMemoryService(settings, supabase=self.supabase)
        self.readiness = Readiness(settings, self.supabase, self.memory)
        self.personal_engine = personal_engine or PersonalAssistantEngine(
            settings, self.supabase, self.memory
        )
        self.mediator_engine = mediator_engine or NeutralMediatorEngine(settings)
        self.recap_engine = recap_engine or CrossDomainRecapEngine(settings)
        self.advice_engine = advice_engine or SelfEvolvingAdviceEngine(settings)
        self.consolidation_service = consolidation_service or MemoryConsolidationService(settings)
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
        self.memory_wake = self.worker_orchestrator.memory_wake
        self.foreground_ai = ForegroundAI(settings)
        self.admin_monitor = admin_monitor or AdminMonitorService(settings, foreground_ai=self.foreground_ai)


_CHAT_BUDGET_SECONDS = 80.0
_CHAT_SEND_TIMEOUT_SECONDS = 10.0
_CHAT_PROGRESS_MS = 600
_AI_JSON_BUDGET_SECONDS = 100.0  # Within the two-minute negotiation snapshot.
_AI_CLAIM_SECONDS = 15.0


class _PeerGone(Exception):
    """An explicit http.disconnect, including before response headers."""


@asynccontextmanager
async def _watch_disconnect(receive: Receive) -> AsyncIterator[None]:
    """Listen only after FastAPI consumed the body, with one reader per request."""
    with anyio.CancelScope() as scope:
        async def listen() -> None:
            while True:
                if (await receive())["type"] == "http.disconnect":
                    scope.cancel()
                    return

        listener = asyncio.create_task(listen())
        try:
            yield
        finally:
            listener.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(listener, return_exceptions=True)
    if scope.cancel_called:
        raise _PeerGone


async def _admit(request: Request, *, chat=False, personal=False) -> ReleaseSlot:
    gate: ForegroundAI = request.app.state.runtime.foreground_ai
    release = None
    try:
        if gate.busy:
            async with _watch_disconnect(request.receive):
                release = await gate.acquire(chat=chat, personal=personal)
        else:
            release = await gate.acquire(chat=chat, personal=personal)
        # Catch disconnects during authentication or the queue hand-off.
        if await request.is_disconnected():
            raise _PeerGone
        return release
    except BaseException:
        if release is not None:
            release()
        raise


@asynccontextmanager
async def _json_ai(request: Request) -> AsyncIterator[None]:
    release = await _admit(request)
    try:
        async with _watch_disconnect(request.receive), asyncio.timeout(_AI_JSON_BUDGET_SECONDS):
            yield
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504, detail={"code": "AI_TIMEOUT", "message": "生成超时，请刷新后重试。"},
        ) from exc
    finally:
        release()


async def _release_ai_lease(rt: AppRuntime, rpc: str, params: dict[str, Any]) -> None:
    # Each RPC checks its original lease/request ID. Never mask cancellation
    # or retry an uncertain commit with another generation.
    with anyio.move_on_after(3, shield=True) as cleanup:
        try:
            await rt.supabase.rpc_as_admin(rpc, params)
        except Exception:
            logger.warning("Could not release %s lease; it will expire", rpc)
    if cleanup.cancel_called:
        logger.warning("Timed out releasing %s lease; it will expire", rpc)


class _ChatResponse(StreamingResponse):
    """Close the generator even if sending headers or a body frame fails."""

    def __init__(self, content, *, release, **kwargs):
        super().__init__(content, **kwargs)
        self._release = release

    async def __call__(self, scope, receive, send):
        async def send_frame(message):
            # A client may stop reading without closing the socket. Bound each
            # ASGI write, including the initial headers, independently of model time.
            try:
                with anyio.fail_after(_CHAT_SEND_TIMEOUT_SECONDS):
                    await send(message)
            except TimeoutError as exc:
                raise OSError("Chat response write timed out") from exc

        try:
            # ASGI 2.4's send-only detection otherwise misses disconnects while
            # the model is silent. There must never be two receive() readers.
            async with _watch_disconnect(receive):
                await anyio.lowlevel.checkpoint()
                await self.stream_response(send_frame)
            if self.background is not None:
                await self.background()
        except _PeerGone:
            # The peer is gone, so no final error frame can be delivered.
            return
        except OSError as exc:
            raise ClientDisconnect from exc
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()
                finally:
                    await self._release()


def _sse_frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(runtime_override: AppRuntime | None = None) -> FastAPI:
    settings = runtime_override.settings if runtime_override else get_settings()
    tickets = TicketStore()
    waiting: set[tuple[str, str]] = set()
    aligning: set[tuple[str, str]] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        rt = runtime_override or AppRuntime(settings)
        app.state.runtime = rt
        if runtime_override is None:
            start_model_metrics()
            if settings.llm_configured:
                # Load the image's tokenizer before accepting concurrent first turns.
                await asyncio.to_thread(history_encoder)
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
    app.add_middleware(TrafficMetricsMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Retry-After"],
    )

    @app.exception_handler(AIBusy)
    async def _busy(_req: Request, _exc: AIBusy) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"code": "AI_BUSY", "message": "AI 服务繁忙，请稍后重试。"},
            headers={"Retry-After": "2", "Cache-Control": "no-store"},
        )

    @app.exception_handler(_PeerGone)
    async def _disconnected(_req: Request, _exc: _PeerGone) -> JSONResponse:
        return JSONResponse(status_code=499, content={"code": "CLIENT_DISCONNECTED"})

    @app.exception_handler(SupabaseRpcError)
    async def _handle_rpc_error(_req: Request, exc: SupabaseRpcError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(_req: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled agent-server error (%s)\n%s",
            type(exc).__name__,
            redact_exception_text(exc),
        )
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
                "longitudinal_recap": "openjiuwen.Workflow+TiktokenCounter",
                "self_evolving_advice": "openjiuwen.ContextEvolver(ACEMemory)+PrivacyFirewallRail",
                "memory_consolidation": "openjiuwen.Model+structuredComparison+pgvectorSync",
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

    async def model_owner(request: Request) -> tuple[str, bytes]:
        token = extract_bearer_token(request)
        user = await request.app.state.runtime.supabase.verify_jwt(token, fresh=True)
        return user.user_id, binding(user.user_id, token)

    @app.post("/v1/personal-agent/key")
    async def connect_key(request: Request):
        account_id, owner = await model_owner(request)
        result = await tickets.issue(owner, await read_secret(request), account_id=account_id)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/v1/personal-agent/key/remove")
    async def remove_key(body: ModelTicket, request: Request):
        _, owner = await model_owner(request)
        tickets.revoke(owner, body.ticket)
        return {"ok": True}

    @app.get("/v1/personal-agent/queue/{request_id}")
    async def queue_status(request_id: UUID, request: Request):
        user = await request.app.state.runtime.supabase.verify_jwt(extract_bearer_token(request))
        return JSONResponse({"waiting": (user.user_id, str(request_id)) in waiting},
                            headers={"Cache-Control": "no-store"})

    @app.post("/v1/personal-agent/own")
    async def own_chat(body: PersonalKeyChat, request: Request) -> StreamingResponse:
        return await start_chat(body, request, body.ticket)

    @app.post("/v1/personal-agent")
    async def personal_agent(body: PersonalChatRequest, request: Request) -> StreamingResponse:
        return await start_chat(body, request, None)

    async def start_chat(body: PersonalChatRequest, request: Request, ticket: str | None) -> StreamingResponse:
        timing = ChatTiming()
        deadline = asyncio.get_running_loop().time() + _CHAT_BUDGET_SECONDS
        if body.consent is not True:
            raise HTTPException(
                status_code=400,
                detail={"code": "CONSENT_REQUIRED", "message": "需要明确授权后才能使用私人助手。"},
            )
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        req_id = str(body.requestId)
        rel_id = str(body.relationshipId)
        # Claim an ID once after admission. Never replay an uncertain write.
        release_slot = None
        personal = None
        try:
            async with asyncio.timeout_at(deadline):
                user = await rt.supabase.verify_jwt(token, fresh=True) if ticket else await rt.supabase.verify_jwt(token)
                if ticket:
                    personal = PersonalModel(tickets, binding(user.user_id, token), ticket)
                    personal.check()
                pending = (user.user_id, req_id)
                waiting.add(pending)
                try:
                    release_slot = await _admit(request, chat=True, personal=personal is not None)
                finally:
                    waiting.discard(pending)
                if personal:
                    personal.check()
                flags = plan_access(body.message.strip()).context_flags()
                if wants_next_page(body.message.strip()):
                    # The authorized thread tail is required to validate pagination.
                    flags.update(profile=False, personal=False, shared=False)
                async with asyncio.timeout(_AI_CLAIM_SECONDS):
                    claim = await rt.supabase.rpc_as_user(
                        token,
                        "begin_chat_request",
                        {
                            "p_request": req_id,
                            "p_relationship": rel_id,
                            "p_thread": str(body.threadId) if body.threadId else None,
                            "p_message": body.message.strip(),
                            **({"p_context": flags} if not all(flags.values()) else {}),
                        },
                    )
                lease_token = claim.get("token") if claim.get("claimed") else None
        except BaseException as exc:
            if release_slot is not None:
                release_slot()
            if isinstance(exc, TimeoutError):
                raise SupabaseRpcError("AI_TIMEOUT", "请求超时，请重试恢复结果。", 504) from exc
            raise

        if not lease_token:
            release_slot()  # Replays and pending notifications do no model work.
        timing.claim_ms = timing.elapsed_ms()
        lease = {"p_owner": user.user_id, "p_request": req_id, "p_token": lease_token}
        settled = not bool(lease_token)

        async def release(code: str = "CANCELLED") -> None:
            nonlocal settled
            if settled:
                return
            # The event stream and ASGI finalizer share a single cleanup budget.
            settled = True
            await _release_ai_lease(rt, "fail_chat_request", {**lease, "p_code": code})

        async def close_response() -> None:
            # Called once even on a failed header write. Replays and polls
            # did not generate an answer, so never enter the timing window.
            try:
                await release()
                if lease_token:
                    timing.record()
            finally:
                release_slot()

        streamed_any = False

        async def generate(mode: str) -> AsyncIterator[str]:
            nonlocal settled, streamed_any
            context_started = monotonic()
            ctx = await rt.supabase.rpc_as_admin("chat_request_context", lease)
            timing.context_ms = timing.elapsed_ms(context_started)
            history = ctx.get("history") or []
            confirmed_memories = ctx.get("confirmed_memories") or []
            buffered = mode == "buffered"
            chat_grant = ctx.get("chat_memory_version")
            can_write_memory = type(chat_grant) is int and chat_grant > 0
            # Live-stream ordinary conversational turns (even with thread history or dormant
            # memories); any live tool call emits a `status` frame and switches to `buffered`
            # before tool data or memory writes can commit, while mid-turn STALE_CONTEXT emits `reset`.
            if not buffered and ctx.get("mode") == "buffered":
                buffered = True
                yield _sse_frame({"type": "mode", "mode": "buffered"})

            params = dict(
                user_id=user.user_id,
                access_token=token,
                request_id=req_id,
                lease_token=lease_token,
                relationship_id=rel_id,
                session_id=str(body.threadId or req_id),
                message=body.message.strip(),
                history=history,
                confirmed_memories=confirmed_memories,
                expanded_history=ctx.get("expanded_history") is True,
                is_companion=ctx.get("is_companion") is True,
            )
            if can_write_memory:
                params["chat_memory_version"] = chat_grant
            style_playbook = ctx.get("style_playbook")
            if isinstance(style_playbook, list) and style_playbook:
                params["style_playbook"] = style_playbook
            if wants_next_page(params["message"]):
                # Only the authorized, still-current tail of this thread can
                # supply a continuation. Missing or stale pages fail closed.
                page = await rt.supabase.rpc_as_admin("chat_search_resume", lease)
                params["search_resume"] = page or {
                    "tool": "", "filters": {}, "has_more": False, "limit": 1,
                }
            if personal:
                params["personal_model"] = personal
            result = None
            progress_sent = False
            generation_started = monotonic()
            stream_fn = getattr(rt.personal_engine, "stream_turn", None)
            if callable(stream_fn):
                async with aclosing(stream_fn(**params)) as events:
                    async for ev in events:
                        ev_type = ev.get("type")
                        if ev_type == "status":
                            # Each live tool enqueues status before its first read.
                            progress_sent = False
                            if not buffered:
                                if streamed_any:
                                    yield _sse_frame({"type": "reset"})
                                    streamed_any = False
                                    timing.first_answer_ms = None
                                buffered = True
                                yield _sse_frame({"type": "mode", "mode": "buffered"})
                            if ev.get("text"):
                                yield _sse_frame({"type": "status", "text": ev["text"]})
                        elif ev_type == "reset" and not buffered:
                            streamed_any = False
                            timing.first_answer_ms = None
                            yield _sse_frame({"type": "reset"})
                        elif ev_type == "delta" and ev.get("text"):
                            visible = bool(ev["text"].strip())
                            if visible and timing.first_model_text_ms is None:
                                timing.first_model_text_ms = timing.elapsed_ms()
                            if buffered:
                                # Never send draft text or metadata before the
                                # database rechecks every revocable dependency.
                                if visible and not progress_sent and timing.elapsed_ms() >= _CHAT_PROGRESS_MS:
                                    progress_sent = True
                                    yield _sse_frame({"type": "status", "text": "正在整理回复…"})
                                continue
                            if not streamed_any and not visible:
                                continue
                            streamed_any = True
                            yield _sse_frame({"type": "delta", "text": ev["text"]})
                            # Resumed only after the ASGI write succeeded.
                            if visible and timing.first_answer_ms is None:
                                timing.first_answer_ms = timing.elapsed_ms()
                        elif ev_type == "result":
                            result = ev["result"]
            else:
                result = await rt.personal_engine.run_turn(**params)
            timing.generation_ms = timing.elapsed_ms(generation_started)
            if result is None:
                raise RuntimeError("MODEL_UNAVAILABLE: empty assistant result")
            validate_chat_output(result)
            if result.privacy_audit.get("passed") is False:
                if streamed_any:
                    streamed_any = False
                    timing.first_answer_ms = None
                    yield _sse_frame({"type": "reset"})
                await record_audit_event(
                    rt.supabase,
                    actor_id=user.user_id,
                    operation="privacy_firewall_block",
                    purpose="personal_chat",
                    status="blocked",
                    scope_type="personal",
                    relationship_id=rel_id,
                    layer="firewall",
                    decision="block",
                    reason_code="privacy_violation",
                    request_id=req_id,
                    detail={
                        "violations": list(result.privacy_audit.get("violations") or []),
                        "mode": result.context_stats.get("mode", "space"),
                    },
                )

            cred_rules = tuple(getattr(result, "credential_rule_ids", ()) or ())
            cred_cats = tuple(getattr(result, "credential_categories", ()) or ())
            if getattr(result, "memory_action_blocked", False) or cred_rules:
                await record_audit_event(
                    rt.supabase,
                    actor_id=user.user_id,
                    operation="credential_guard_block",
                    purpose="personal_chat",
                    status="blocked",
                    scope_type="personal",
                    relationship_id=rel_id,
                    layer="firewall",
                    decision="block",
                    reason_code="credential_detected" if cred_rules else "memory_action_blocked",
                    request_id=req_id,
                    detail={
                        "rule_ids": list(cred_rules),
                        "categories": list(cred_cats),
                        "violations": ["CREDENTIAL_LEAK"] if cred_rules else ["MEMORY_ACTION_BLOCKED"],
                        "mode": result.context_stats.get("mode", "space"),
                    },
                )

            metadata = None
            public_drafts = [
                {k: v for k, v in d.items() if k != "targetId"} if isinstance(d, dict) else d
                for d in (result.draft_actions or [])
            ]
            if result.recalled_memories or result.tool_calls or result.draft_actions:
                metadata = {
                    "recalledMemories": [],
                    "toolCalls": public_traces(result),
                    "draftActions": public_drafts,
                    "privacyAudit": result.privacy_audit,
                    "contextStats": result.context_stats,
                }
            # The DB checks these IDs against this turn's authorized snapshot.
            # They belong only to its private dependency graph, never to SSE.
            save_metadata = metadata
            if metadata and (result.recalled_memories or result.draft_actions):
                save_metadata = {
                    **metadata,
                    "recalledMemories": [{"id": item["id"]} for item in result.recalled_memories],
                    "draftActions": result.draft_actions,
                }
            # A private proposal goes only to the atomic finish RPC. The
            # client never sees target IDs, source text or pending changes.
            raw_mem_action = getattr(result, "memory_action", None)
            mem_ops: list[dict[str, Any]] = []
            if isinstance(raw_mem_action, dict):
                mem_ops = [raw_mem_action]
            elif isinstance(raw_mem_action, list):
                if not 1 <= len(raw_mem_action) <= 3 or not all(isinstance(op, dict) for op in raw_mem_action):
                    raise RuntimeError("Invalid chat memory batch")
                mem_ops = raw_mem_action
            if mem_ops:
                for mem_item in mem_ops:
                    mem_op = mem_item.get("op")
                    action_grant = mem_item.get("grantVersion")
                    if mem_op in ("forget", "forget_batch") and not can_write_memory:
                        if action_grant is not None:
                            raise RuntimeError("Chat memory authorization changed")
                    elif not can_write_memory or action_grant != chat_grant:
                        raise RuntimeError("Chat memory authorization changed")
                save_metadata = {**(save_metadata or {}), "memoryAction": raw_mem_action}
            save_started = monotonic()
            args = {**lease, "p_message": body.message.strip(), "p_answer": result.answer, "p_metadata": save_metadata}
            saved = await rt.supabase.rpc_as_admin("finish_chat_request", args)
            if not isinstance(saved, dict) or saved.get("status") != "completed":
                raise RuntimeError("Chat result is unavailable")
            timing.save_ms = timing.elapsed_ms(save_started)
            settled = True
            release_slot(committed=True)  # A slow reader must not occupy a slot after commit.
            if (
                any(
                    op.get("op") in ("remember", "update", "forget", "forget_batch")
                    for op in mem_ops
                )
                and rt.settings.memory_wake_enabled
                and getattr(rt, "memory_wake", None) is not None
            ):
                try:
                    rt.memory_wake.notify(user.user_id)
                except Exception as exc:
                    logger.warning("MemoryWake notify degraded (%s)", type(exc).__name__)
            # The client handles gradual reveal. A single committed frame
            # avoids per-24-character writes and puts the answer ahead of metadata.
            timing.buffered = not streamed_any
            if not streamed_any:
                yield _sse_frame({"type": "delta", "text": saved["answer"]})
                timing.first_answer_ms = timing.elapsed_ms()
            # Zero-PII status enum only (never leaks content, memory ID, or grantVersion).
            memory_action_status: str | None = None
            if mem_ops:
                op_names = [str(op.get("op") or "") for op in mem_ops]
                if len(op_names) == 1:
                    memory_action_status = {
                        "remember": "saved",
                        "update": "updated",
                        "forget": "forgotten",
                        "forget_batch": "forgotten",
                    }.get(op_names[0])
                elif all(name in ("forget", "forget_batch") for name in op_names):
                    memory_action_status = "forgotten"
                elif "update" in op_names:
                    memory_action_status = "updated"
                elif "remember" in op_names:
                    memory_action_status = "saved"
            elif getattr(result, "memory_action_blocked", False):
                memory_action_status = "blocked"
            sse_insight = dict(metadata) if metadata else None
            if memory_action_status:
                sse_insight = {**(sse_insight or {}), "memoryActionStatus": memory_action_status}
            if sse_insight:
                yield _sse_frame({"type": "insight", **sse_insight})
            yield _sse_frame(done_frame(saved))

        def done_frame(saved: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "done", "status": "completed", "requestId": req_id,
                "threadId": saved["threadId"], "answer": saved["answer"],
                "userMessageId": saved["userMessageId"], "assistantMessageId": saved["assistantMessageId"],
            }

        async def event_stream() -> AsyncIterator[str]:
            mode = "stream" if claim.get("mode") == "stream" else "buffered"
            try:
                yield _sse_frame({"type": "mode", "mode": mode})
                if not lease_token:
                    status = claim.get("status")
                    if status == "completed" and claim.get("answer"):
                        yield _sse_frame({"type": "delta", "text": claim["answer"]})
                        yield _sse_frame(done_frame(claim))
                    elif status == "running" and not claim.get("claimed"):
                        yield _sse_frame({"type": "pending"})
                    else:
                        yield _sse_frame({"type": "error", "code": claim.get("code") or "REQUEST_UNAVAILABLE"})
                    return
                # Time only the work, never an ASGI send while suspended at yield.
                # All tool/model iterations and the commit share one deadline.
                async with aclosing(generate(mode)) as frames:
                    while True:
                        async with asyncio.timeout_at(deadline):
                            frame = await anext(frames, None)
                        if frame is None:
                            break
                        yield frame
                timing.outcome = "completed"
            except Exception as exc:
                timing.outcome = "failed"
                if isinstance(exc, TimeoutError):
                    code = "AI_TIMEOUT"
                elif isinstance(exc, SupabaseRpcError):
                    code = exc.code
                elif isinstance(exc, HTTPException) and exc.status_code == 409:
                    code = "KEY_EXPIRED"
                else:
                    code = "MODEL_UNAVAILABLE"
                if personal and code == "MODEL_UNAVAILABLE":
                    try:
                        personal.check()
                        code = "PERSONAL_MODEL_UNAVAILABLE"
                    except HTTPException:
                        code = "KEY_EXPIRED"
                logger.warning("Chat request failed (%s)", code)
                await release(code)
                if streamed_any:
                    yield _sse_frame({"type": "reset"})
                yield _sse_frame({"type": "error", "code": code})
            finally:
                await release()

        return _ChatResponse(
            event_stream(), release=close_response,
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/v1/negotiation")
    async def negotiation(
        body: Annotated[Union[NegotiationRequest, AlignmentRequest], Field(discriminator="action")],
        request: Request,
    ) -> Response:
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token, fresh=body.action in ("generate", "align"))

        if isinstance(body, AlignmentRequest):
            align_key = (user.user_id, str(body.negotiationId))
            if align_key in aligning:
                raise HTTPException(status_code=409, detail={"code": "ALIGN_IN_PROGRESS", "message": "正在整理，请稍等。"})
            aligning.add(align_key)
            if body.stream:
                try:
                    return await _align_stream(rt, body, token, request, align_key, actor=user.user_id)
                except BaseException:
                    aligning.discard(align_key)
                    raise
            try:
                async with _json_ai(request):
                    return await _align(rt, body, token, actor=user.user_id)
            finally:
                aligning.discard(align_key)

        if (body.action != "approve" and any(value is not None for value in (
            body.shareOriginal, body.originalBrief, body.referenceOriginal, body.referenceContext
        ))) or (body.referenceOriginal and not (body.originalBrief and body.consent)) or (
            body.shareOriginal and not (body.shareWithPeer and body.originalBrief and body.originalBrief.strip())
        ):
            raise HTTPException(status_code=400, detail={"message": "请重新核对要分享的内容。"})

        payload = body.model_dump(mode="json", exclude_none=True)
        if body.action == "approve":
            payload["referenceContext"] = body.referenceContext is not False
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

        async with _json_ai(request):
            return await _generate_proposal(rt, body, user.user_id)

    async def _align(rt: AppRuntime, body: AlignmentRequest, token: str, *, actor: str) -> JSONResponse:
        include = body.referenceContext
        params = {
            "p_negotiation_id": str(body.negotiationId), "p_version": body.version,
            "p_revision": str(body.briefRevision) if body.briefRevision else None, "p_context": include,
        }
        snapshot = await rt.supabase.rpc_as_user(token, "negotiation_alignment_input", params)
        context_items = _build_alignment_context(snapshot, include)
        try:
            result = await align_brief(
                rt.settings,
                topic=snapshot["topic"],
                brief=body.brief,
                messages=[{"role": m.role, "content": m.content.strip()} for m in body.messages],
                context=context_items,
            )
        except AlignmentOutputError:
            await record_audit_event(
                rt.supabase,
                actor_id=actor,
                operation="privacy_firewall_block",
                purpose="negotiation_align",
                status="blocked",
                scope_type="personal",
                layer="firewall",
                decision="block",
                reason_code="alignment_output_invalid",
                detail={"violations": ["ALIGNMENT_OUTPUT_INVALID"], "mode": "negotiation_align"},
            )
            raise HTTPException(status_code=422, detail={
                "code": "ALIGNMENT_OUTPUT_INVALID", "message": "整理稿没有通过核对，原稿仍在，可自行调整或重试。",
            }) from None
        except Exception:
            # Upstream exceptions may include a whole private prompt or a malformed response.
            raise HTTPException(
                status_code=502, detail={"message": "暂时没能整理好，原文仍在，可以自己修改或直接提交。"},
            ) from None
        if await rt.supabase.rpc_as_user(token, "negotiation_alignment_input", params) != snapshot:
            raise HTTPException(status_code=409, detail={"message": "想法或参考资料已变，请重新整理。"})
        if not include:
            result["referenceContext"] = False
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    async def _align_stream(
        rt: AppRuntime,
        body: AlignmentRequest,
        token: str,
        request: Request,
        align_key: tuple[str, str],
        *,
        actor: str,
    ) -> _ChatResponse:
        include = body.referenceContext
        params = {
            "p_negotiation_id": str(body.negotiationId), "p_version": body.version,
            "p_revision": str(body.briefRevision) if body.briefRevision else None, "p_context": include,
        }
        release_slot = await _admit(request)
        released = False

        async def release_all() -> None:
            nonlocal released
            if released:
                return
            released = True
            aligning.discard(align_key)
            release_slot()

        try:
            snapshot = await rt.supabase.rpc_as_user(token, "negotiation_alignment_input", params)
        except BaseException:
            await release_all()
            raise

        wire_messages = [{"role": m.role, "content": m.content.strip()} for m in body.messages]
        context_items = _build_alignment_context(snapshot, include)

        async def event_stream() -> AsyncIterator[str]:
            streamed_any = False
            deadline = asyncio.get_running_loop().time() + _AI_JSON_BUDGET_SECONDS
            try:
                async with aclosing(
                    stream_align_brief(
                        rt.settings,
                        topic=snapshot["topic"],
                        brief=body.brief,
                        messages=wire_messages,
                        context=context_items,
                    )
                ) as events:
                    while True:
                        async with asyncio.timeout_at(deadline):
                            event = await anext(events, None)
                        if event is None:
                            break
                        kind = event.get("type")
                        if kind == "delta":
                            streamed_any = True
                            yield _sse_frame(event)
                        elif kind == "reset":
                            streamed_any = False
                            yield _sse_frame(event)
                        elif kind == "done":
                            async with asyncio.timeout_at(deadline):
                                latest = await rt.supabase.rpc_as_user(
                                    token, "negotiation_alignment_input", params
                                )
                            if latest != snapshot:
                                if streamed_any:
                                    yield _sse_frame({"type": "reset"})
                                yield _sse_frame({
                                    "type": "error",
                                    "code": "STALE_CONTEXT",
                                    "message": "想法或参考资料已变，请重新整理。",
                                })
                                return
                            payload = dict(event)
                            if not include:
                                payload["referenceContext"] = False
                            yield _sse_frame(payload)
                            return
            except SupabaseRpcError as exc:
                if streamed_any:
                    yield _sse_frame({"type": "reset"})
                yield _sse_frame({
                    "type": "error",
                    "code": exc.code,
                    "message": "想法或参考资料已变，请重新整理。",
                })
            except AlignmentOutputError:
                await record_audit_event(
                    rt.supabase,
                    actor_id=actor,
                    operation="privacy_firewall_block",
                    purpose="negotiation_align",
                    status="blocked",
                    scope_type="personal",
                    layer="firewall",
                    decision="block",
                    reason_code="alignment_output_invalid",
                    detail={"violations": ["ALIGNMENT_OUTPUT_INVALID"], "mode": "negotiation_align_stream"},
                )
                if streamed_any:
                    yield _sse_frame({"type": "reset"})
                yield _sse_frame({
                    "type": "error",
                    "code": "ALIGNMENT_OUTPUT_INVALID",
                    "message": "整理稿没有通过核对，原稿仍在，可自行调整或重试。",
                })
            except TimeoutError:
                if streamed_any:
                    yield _sse_frame({"type": "reset"})
                yield _sse_frame({
                    "type": "error",
                    "code": "AI_TIMEOUT",
                    "message": "生成超时，请重试。",
                })
            except Exception:
                if streamed_any:
                    yield _sse_frame({"type": "reset"})
                yield _sse_frame({
                    "type": "error",
                    "code": "ALIGNMENT_FAILED",
                    "message": "暂时没能整理好，原文仍在，可以自己修改或直接提交。",
                })
            finally:
                await release_all()

        return _ChatResponse(
            event_stream(),
            release=release_all,
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _generate_proposal(rt: AppRuntime, body: NegotiationRequest, actor: str) -> JSONResponse:
        params = {
            "actor": actor,
            "nid": str(body.negotiationId),
            "version": body.version,
            "request_id": str(body.requestId),
        }
        # Let the claim return its ownership proof even if the peer disconnects.
        with anyio.CancelScope(shield=True):
            async with asyncio.timeout(_AI_CLAIM_SECONDS):
                claim = await rt.supabase.rpc_as_admin(
                    "start_negotiation_generation", {
                        **params,
                        "expected_attempts": body.expectedAttempts,
                    },
                )
        if not isinstance(claim, dict):
            raise HTTPException(status_code=502, detail="无法读取协商生成状态。")
        if claim.get("existing"):
            return JSONResponse(content={"existing": True})

        committed = False
        try:
            await anyio.lowlevel.checkpoint()
            facts = claim.get("shared_facts") or []
            if not negotiation_context_allowed(claim.get("briefs"), body.revisionFeedback or ""):
                facts = []
            if facts:
                facts = await negotiation_facts(
                    rt.memory, rt.supabase, rt.settings, params, topic=claim.get("topic") or "",
                    recent=facts,
                )
            mediation = await rt.mediator_engine.generate_proposal(
                topic=claim.get("topic") or "",
                previous_proposal=claim.get("previous_proposal"),
                briefs=claim.get("briefs"),
                shared_facts=facts,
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
            committed = True
            if isinstance(saved, dict):
                saved = {
                    **saved,
                    "_agentMeta": {
                        "privacyAudit": {"passed": mediation.privacy_audit["passed"]},
                        "workflow": mediation.workflow_meta,
                    },
                }
            return JSONResponse(content=saved)
        except PermissionError as exc:
            await record_audit_event(
                rt.supabase,
                actor_id=actor,
                operation="privacy_firewall_block",
                purpose="negotiation",
                status="blocked",
                scope_type="shared",
                layer="firewall",
                decision="block",
                reason_code="negotiation_privacy_blocked",
                request_id=str(body.requestId),
                detail={"violations": ["PRIVACY_DISCLOSURE_BLOCKED"], "mode": "negotiation_proposal"},
            )
            raise HTTPException(
                status_code=422,
                detail={"code": "PRIVACY_DISCLOSURE_BLOCKED", "message": "建议未通过隐私检查。"},
            ) from exc
        except SupabaseRpcError:
            raise
        except Exception as exc:
            logger.warning("Negotiation generation failed (%s)", type(exc).__name__)
            raise HTTPException(
                status_code=502,
                detail={"code": "MODEL_UNAVAILABLE", "message": "生成建议失败，请稍后重试。"},
            ) from exc
        finally:
            if not committed:
                await _release_ai_lease(rt, "generation_action", {"action": "fail", **params})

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
        if isinstance(body, WishCardSendReq) and body.sourceMessageId is not None:
            data = await rt.supabase.rpc_as_user(
                token, "resolve_agent_draft",
                {
                    "p_message": payload.pop("sourceMessageId"),
                    "p_index": payload.pop("draftIndex"),
                    "p_action": "invitation" if body.kind == "invitation" else "wish_card",
                    "p_card": payload,
                },
            )
            return JSONResponse(content=data)
        data = await rt.supabase.rpc_as_user(
            token,
            "wish_card_action",
            {"action": body.action, "payload": payload},
        )
        return JSONResponse(content=data)

    @app.post("/v1/memory/sync")
    async def memory_sync(request: Request) -> dict[str, Any]:
        """Per-user incremental vector sync right after UI confirm/archive/forget actions."""
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token, fresh=True)
        sync_res = await rt.worker_orchestrator.sync_changes(user.user_id)
        return {"ok": True, "vectorBackend": rt.memory.vector_backend, **sync_res}

    @app.post("/v1/memory/recall")
    async def memory_recall(body: MemoryRecallRequest, request: Request) -> JSONResponse:
        """Fast read-only memory recall via authorized Supabase RPC + hybrid ranker (zero LLM calls).

        Hard isolation invariants:
        - Requires a freshly verified user JWT.
        - `relationshipId=None` strictly reads ONLY the caller's global personal memories.
        - When `relationshipId` is provided, verifies active membership via user-JWT RLS RPC
          before reading the authorized personal + shared ledger.
        - Never returns internal UUIDs, ledger `version`, or another user's private memories/chats.
        """
        rt: AppRuntime = request.app.state.runtime
        token = extract_bearer_token(request)
        user = await rt.supabase.verify_jwt(token, fresh=True)
        rel_id = str(body.relationshipId) if body.relationshipId is not None else None
        effective_scope = "personal" if rel_id is None else body.scope

        if rel_id is None and body.scope == "shared":
            return JSONResponse(
                content={
                    "memories": [],
                    "count": 0,
                    "scope": "shared",
                    "vectorBackend": rt.memory.vector_backend,
                },
                headers={"Cache-Control": "no-store"},
            )

        confirmed_rows: list[dict[str, Any]] = []
        raw_page_full = False
        if rel_id is not None:
            is_member = await rt.supabase.rpc_as_user(
                token, "verify_relationship_membership", {"p_relationship": rel_id}
            )
            if is_member is not True:
                raise HTTPException(
                    status_code=403,
                    detail={"code": "FORBIDDEN", "message": "你不是该关系空间的成员。"},
                )
            ledger = await rt.supabase.rpc_as_admin(
                "chat_recall_ledger",
                {"p_owner": user.user_id, "p_relationship": rel_id},
            )
            if isinstance(ledger, list):
                confirmed_rows = [row for row in ledger if isinstance(row, dict)]
            if effective_scope != "shared":
                chat_access_resp = await rt.supabase.rpc_as_user(
                    token, "chat_memory_access", {}
                )
                if isinstance(chat_access_resp, dict) and chat_access_resp.get("enabled") is True:
                    seen_ids = {
                        str(r.get("id")) for r in confirmed_rows if r.get("id")
                    }
                    raw_space_chat_rows: list[dict[str, Any]] = []
                    before_ts: str | None = None
                    before_id: str | None = None
                    for page_idx in range(2):
                        portraits_resp = await rt.supabase.rpc_as_user(
                            token,
                            "personal_portraits",
                            {
                                "p_archived": False,
                                "p_before": before_ts,
                                "p_id": before_id,
                                "p_detail": None,
                            },
                        )
                        if not isinstance(portraits_resp, dict) or portraits_resp.get("paused") is True:
                            break
                        page_rows = portraits_resp.get("memories") or []
                        if not isinstance(page_rows, list) or not page_rows:
                            break
                        for row in page_rows:
                            if not isinstance(row, dict):
                                continue
                            if (
                                row.get("confirmation_state") != "confirmed"
                                or row.get("lifecycle_state") != "active"
                                or row.get("context_tag") != "chat"
                            ):
                                continue
                            if not str(row.get("content") or "").strip():
                                continue
                            raw_space_chat_rows.append(row)
                        if len(page_rows) < 20:
                            break
                        if page_idx == 1:
                            raw_page_full = True
                        last_row = page_rows[-1]
                        before_ts = last_row.get("updated_at")
                        before_id = last_row.get("id")
                        if not before_ts or not before_id:
                            break

                    companion_space_ids: set[str] = set()
                    if any(
                        str(r.get("relationship_id") or "") != rel_id
                        for r in raw_space_chat_rows
                    ):
                        dir_resp = await rt.supabase.rpc_as_user(token, "space_directory", {})
                        raw_spaces = dir_resp.get("spaces") if isinstance(dir_resp, dict) else []
                        if isinstance(raw_spaces, list):
                            for sp in raw_spaces:
                                if isinstance(sp, dict) and sp.get("is_companion") is True and sp.get("id"):
                                    companion_space_ids.add(str(sp["id"]))

                    for row in raw_space_chat_rows:
                        row_rel = str(row.get("relationship_id") or "")
                        is_companion_global = row_rel in companion_space_ids
                        if row_rel != rel_id and not is_companion_global:
                            continue
                        row_id = str(row.get("id") or "")
                        if row_id and row_id in seen_ids:
                            continue
                        if row_id:
                            seen_ids.add(row_id)
                        confirmed_rows.append({
                            "id": row.get("id"),
                            "version": row.get("version"),
                            "owner_id": user.user_id,
                            "scope_type": "personal",
                            "relationship_id": row_rel or rel_id,
                            "companion_global": is_companion_global,
                            "kind": "inferred",
                            "field": "chat",
                            "memory_type": row.get("type") or "inferred",
                            "content": str(row.get("content") or "").strip(),
                            "updated_at": row.get("updated_at"),
                            "event_at": row.get("event_at"),
                            "memory_tier": row.get("memory_tier"),
                            "importance_category": row.get("importance_category"),
                        })
        else:
            # Solo personal scope: read only the user's confirmed global personal portraits,
            # preferences, and solo companion-space (is_companion=true) personal memories via user JWT.
            raw_portrait_rows: list[dict[str, Any]] = []
            before_ts = None
            before_id = None
            for page_idx in range(2):
                portraits_resp = await rt.supabase.rpc_as_user(
                    token,
                    "personal_portraits",
                    {
                        "p_archived": False,
                        "p_before": before_ts,
                        "p_id": before_id,
                        "p_detail": None,
                    },
                )
                if not isinstance(portraits_resp, dict) or portraits_resp.get("paused") is True:
                    return JSONResponse(
                        content={
                            "memories": [],
                            "count": 0,
                            "scope": "personal",
                            "vectorBackend": rt.memory.vector_backend,
                        },
                        headers={"Cache-Control": "no-store"},
                    )
                page_rows = portraits_resp.get("memories") or []
                if not isinstance(page_rows, list) or not page_rows:
                    break
                for row in page_rows:
                    if not isinstance(row, dict):
                        continue
                    if row.get("confirmation_state") != "confirmed" or row.get("lifecycle_state") != "active":
                        continue
                    if not str(row.get("content") or "").strip():
                        continue
                    raw_portrait_rows.append(row)
                if len(page_rows) < 20:
                    break
                if page_idx == 1:
                    raw_page_full = True
                last_row = page_rows[-1]
                before_ts = last_row.get("updated_at")
                before_id = last_row.get("id")
                if not before_ts or not before_id:
                    break

            companion_space_ids: set[str] = set()
            if any(row.get("relationship_id") is not None for row in raw_portrait_rows):
                dir_resp = await rt.supabase.rpc_as_user(token, "space_directory", {})
                raw_spaces = dir_resp.get("spaces") if isinstance(dir_resp, dict) else []
                if isinstance(raw_spaces, list):
                    for sp in raw_spaces:
                        if isinstance(sp, dict) and sp.get("is_companion") is True and sp.get("id"):
                            companion_space_ids.add(str(sp["id"]))

            scoped_portrait_rows = [
                row
                for row in raw_portrait_rows
                if row.get("relationship_id") is None
                or str(row.get("relationship_id")) in companion_space_ids
            ]

            chat_memory_enabled = False
            if any(row.get("context_tag") == "chat" for row in scoped_portrait_rows):
                chat_access_resp = await rt.supabase.rpc_as_user(
                    token, "chat_memory_access", {}
                )
                chat_memory_enabled = (
                    isinstance(chat_access_resp, dict)
                    and chat_access_resp.get("enabled") is True
                )

            for row in scoped_portrait_rows:
                is_chat = row.get("context_tag") == "chat"
                if is_chat and not chat_memory_enabled:
                    continue
                confirmed_rows.append({
                    "id": row.get("id"),
                    "version": row.get("version"),
                    "owner_id": user.user_id,
                    "scope_type": "personal",
                    "relationship_id": None,
                    "kind": "inferred",
                    "field": "chat" if is_chat else "inferred",
                    "memory_type": row.get("type") or "inferred",
                    "content": str(row.get("content") or "").strip(),
                    "updated_at": row.get("updated_at"),
                    "event_at": row.get("event_at"),
                    "memory_tier": row.get("memory_tier"),
                    "importance_category": row.get("importance_category"),
                })

            state_resp = await rt.supabase.rpc_as_user(
                token,
                "personal_memory_state",
                {"p_preferences": True, "p_count": False},
            )
            if isinstance(state_resp, dict):
                if state_resp.get("paused") is True:
                    return JSONResponse(
                        content={
                            "memories": [],
                            "count": 0,
                            "scope": "personal",
                            "vectorBackend": rt.memory.vector_backend,
                        },
                        headers={"Cache-Control": "no-store"},
                    )
                if state_resp.get("analysis_enabled") is not False:
                    for entry in state_resp.get("entries") or []:
                        if not isinstance(entry, dict) or entry.get("suppressed") is True:
                            continue
                        val = str(entry.get("value") or "").strip()
                        if not val:
                            continue
                        field_key = str(entry.get("field") or "preference")
                        prefix = _PREF_FIELD_LABELS.get(field_key)
                        labeled = f"{prefix}：{val}" if (prefix and not val.startswith(f"{prefix}：")) else val
                        confirmed_rows.append({
                            "id": entry.get("id"),
                            "version": entry.get("version"),
                            "owner_id": user.user_id,
                            "scope_type": "personal",
                            "relationship_id": None,
                            "kind": "preference",
                            "field": field_key,
                            "content": labeled,
                        })

        cleaned_aliases = tuple(
            a.strip() for a in body.aliases if isinstance(a, str) and a.strip()
        )[:4]
        traj: list[RecallStep] = []
        recall_kwargs: dict[str, Any] = dict(
            query=body.query.strip(),
            user_id=user.user_id,
            relationship_id=rel_id,
            confirmed_memories=confirmed_rows,
            top_k=body.topK,
            chat_lease=None,
            memory_scope=None if effective_scope == "all" else effective_scope,
            aliases=cleaned_aliases,
            trajectory=traj,
        )
        if isinstance(rt.memory, DualDomainMemoryService):
            recall_kwargs["force_older_expand"] = raw_page_full
            recall_kwargs["rerank_preferences"] = True
        recalled = await rt.memory.recall_for_chat(**recall_kwargs)
        calibrated = any(
            step.stage == "rerank" and step.detail.get("calibrated") is True
            for step in traj
        )
        min_thr = rt.settings.memory_rerank_min_score if calibrated else 0.25
        chat_held_back = calibrated and not rt.settings.memory_rerank_include_chat
        wants_pref = bool(_PREF_INTENT_RE.search(body.query))

        direct_memory_items: list[dict[str, Any]] = []
        matched_pref_items: list[dict[str, Any]] = []
        fallback_pref_items: list[dict[str, Any]] = []
        for item in recalled:
            is_pref = item.domain == "personal_preference"
            has_pref_overlap = False
            if is_pref:
                if calibrated:
                    if item.score < min_thr:
                        continue
                    has_pref_overlap = True
                else:
                    has_pref_overlap = (
                        item.score >= 0.25
                        or lexical_overlap_score(body.query, item.content) >= 0.25
                    )
                    if not wants_pref and not has_pref_overlap:
                        continue
            else:
                item_thr = 0.25 if (chat_held_back and item.can_draft) else min_thr
                if item.score < item_thr:
                    continue
            public_domain = "personal_chat" if item.can_draft else item.domain
            entry = {
                "domain": public_domain,
                "content": item.content,
                "score": round(item.score, 4),
                "updatedAt": (
                    item.updated_at.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M")
                    if item.updated_at is not None
                    else None
                ),
            }
            if not is_pref:
                direct_memory_items.append(entry)
            elif has_pref_overlap:
                matched_pref_items.append(entry)
            else:
                fallback_pref_items.append(entry)
        sanitized_items = (direct_memory_items + matched_pref_items + fallback_pref_items)[:body.topK]

        await record_audit_event(
            rt.supabase,
            actor_id=user.user_id,
            operation="memory_recall",
            purpose="memory_recall",
            status="ok",
            scope_type=effective_scope,
            relationship_id=rel_id,
            layer="retrieval",
            decision="allow",
            reason_code="recall_ok",
            detail={
                "scope": effective_scope,
                "count": len(sanitized_items),
                "vector_backend": rt.memory.vector_backend,
                "mode": "solo" if rel_id is None else "space",
            },
        )

        return JSONResponse(
            content={
                "memories": sanitized_items,
                "count": len(sanitized_items),
                "scope": effective_scope,
                "vectorBackend": rt.memory.vector_backend,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/internal/workers/run")
    async def internal_workers_run(body: WorkerRunRequest, request: Request) -> JSONResponse:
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
        return JSONResponse(
            content={
                "ok": True,
                "tasks": list(body.tasks),
                "dryRun": body.dryRun,
                "force": body.force,
                "results": summary,
            },
            headers={"Cache-Control": "no-store"},
        )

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
        data["scheduler"]["memoryWake"] = rt.worker_orchestrator.memory_wake.snapshot()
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
        if includePreview:
            await record_audit_event(
                rt.supabase,
                actor_id=None,
                operation="admin_preview_vectors",
                purpose="admin_preview",
                status="ok" if allow_preview else "denied",
                scope_type="admin",
                layer="admin",
                decision="allow" if allow_preview else "deny",
                reason_code="preview_enabled" if allow_preview else "preview_disabled",
                detail={
                    "mode": "vectors",
                    "scope": collection or "all",
                    "count": len(data.get("items") or []) if isinstance(data, dict) else 0,
                    "allow_preview": allow_preview,
                },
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
        if includePreview:
            await record_audit_event(
                rt.supabase,
                actor_id=None,
                operation="admin_preview_memories",
                purpose="admin_preview",
                status="ok" if allow_preview else "denied",
                scope_type="admin",
                layer="admin",
                decision="allow" if allow_preview else "deny",
                reason_code="preview_enabled" if allow_preview else "preview_disabled",
                detail={
                    "mode": "memories",
                    "scope": scopeType or "all",
                    "count": len(data.get("items") or []) if isinstance(data, dict) else 0,
                    "allow_preview": allow_preview,
                },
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
