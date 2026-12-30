"""Unit tests for upgraded account-scoped xiaozhi-mcp tools (offline mocked)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from zhijian_tools import (  # noqa: E402
    DISTRESS_MOODS,
    MOOD_VALUES,
    TOOL_DEFINITIONS,
    WISH_CARD_MOODS,
    ZhijianMCPToolset,
)

USER_ID = "10000000-0000-4000-8000-000000000001"
PEER_A = "10000000-0000-4000-8000-000000000002"
PEER_B = "10000000-0000-4000-8000-000000000003"
SOLO_SPACE = "20000000-0000-4000-8000-000000000000"
REL_A = "20000000-0000-4000-8000-000000000001"
REL_B = "20000000-0000-4000-8000-000000000002"
TODO_1 = "30000000-0000-4000-8000-000000000001"
TODO_2 = "30000000-0000-4000-8000-000000000002"


def _space_directory_response() -> dict[str, Any]:
    return {
        "spaces": [
            {"id": SOLO_SPACE, "name": "Mango 猫狗", "type": "custom", "is_companion": True},
            {"id": REL_A, "name": "小窝", "type": "couple", "is_companion": False},
            {"id": REL_B, "name": "302 合租", "type": "roommate", "is_companion": False},
        ],
        "cards": {
            SOLO_SPACE: {"members": 1, "open": 0, "received": 0, "alerts": 0},
            REL_A: {"members": 2, "open": 2, "received": 1, "alerts": 0},
            REL_B: {"members": 2, "open": 1, "received": 0, "alerts": 0},
        },
    }


def _member_profiles_response(rel_id: str) -> list[dict[str, Any]]:
    if rel_id == REL_A:
        return [
            {"user_id": USER_ID, "display_name": "我自己", "avatar": 1},
            {"user_id": PEER_A, "display_name": "小红", "avatar": 2},
        ]
    if rel_id == REL_B:
        return [
            {"user_id": USER_ID, "display_name": "我自己", "avatar": 1},
            {"user_id": PEER_B, "display_name": "阿明", "avatar": 3},
        ]
    return [{"user_id": USER_ID, "display_name": "我自己", "avatar": 1}]


def _make_toolset(handler) -> ZhijianMCPToolset:
    ts = ZhijianMCPToolset(
        supabase_url="https://db.test.invalid",
        supabase_publishable_key="anon-key",
        agent_server_url="https://api.test.invalid",
        email="tester@example.com",
        password="secret",
    )
    ts._access_token = "tok-1"
    ts._user_id = USER_ID
    ts._token_expires_at = 10**12
    ts._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ts


def test_tool_definitions_follow_standard_json_schema():
    names = [t["name"] for t in TOOL_DEFINITIONS]
    assert len(names) == 12
    for required_tool in (
        "zhijian_list_spaces",
        "zhijian_update_todo",
        "zhijian_get_shared_agreements",
        "zhijian_send_wish_card",
        "zhijian_search_memories",
        "zhijian_ask_mango",
    ):
        assert required_tool in names
    # Verify NO direct memory-write tool is exposed (writes stay strictly in zhijian_ask_mango)
    assert not any(
        n in names for n in ("zhijian_save_memory", "zhijian_remember", "zhijian_forget_memory", "zhijian_update_memory")
    )
    ask_mango_def = next(t for t in TOOL_DEFINITIONS if t["name"] == "zhijian_ask_mango")
    assert "原话透传" in ask_mango_def["description"]
    assert "别记住" in ask_mango_def["description"] and "忘掉" in ask_mango_def["description"]
    for tool in TOOL_DEFINITIONS:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
    todo_schema = next(t for t in TOOL_DEFINITIONS if t["name"] == "zhijian_get_todos_and_memos")["inputSchema"]["properties"]
    assert todo_schema["status"]["enum"] == ["open", "done", "overdue", "all"]
    assert todo_schema["date_field"]["enum"] == ["created", "due", "completed"]
    emotion_log = next(t for t in TOOL_DEFINITIONS if t["name"] == "zhijian_log_emotion")["inputSchema"]["properties"]
    assert emotion_log["mood"]["enum"] == list(MOOD_VALUES)
    card_schema = next(t for t in TOOL_DEFINITIONS if t["name"] == "zhijian_send_wish_card")["inputSchema"]["properties"]
    assert card_schema["mood"]["enum"] == list(WISH_CARD_MOODS)


@pytest.mark.asyncio
async def test_list_spaces_returns_partner_nicknames_without_leaking_uuids():
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_list_spaces", {})
        assert "S1" in out and "小窝" in out and "小红" in out
        assert "S2" in out and "302 合租" in out and "阿明" in out
        assert "Mango 猫狗" in out
        assert REL_A not in out and REL_B not in out and SOLO_SPACE not in out
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_send_wish_card_enforces_two_step_confirmation_and_unknown_person_prompt():
    sent_payloads: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/v1/wish-cards"):
            sent_payloads.append(body)
            return httpx.Response(200, json={"id": "card-1", "status": "sent"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        # Unknown person -> prompts to ask which space, never sends
        miss = await ts.call_tool(
            "zhijian_send_wish_card",
            {"space_name": "小李", "kind": "message", "content": "辛苦了"},
        )
        assert "没有看到叫「小李」" in miss and "小红" in miss and "阿明" in miss
        assert not sent_payloads

        # Step 1: preview by partner nickname ("小红") -> creates C1 without calling /v1/wish-cards
        preview = await ts.call_tool(
            "zhijian_send_wish_card",
            {"space_name": "小红", "kind": "message", "content": "今天辛苦啦", "mood": "肯定"},
        )
        assert "尚未发出" in preview and "C1" in preview and "小红" in preview and "小窝" in preview
        assert not sent_payloads

        # Step 2: confirm with C1 -> sends exactly once to REL_A with confirm=True
        done = await ts.call_tool("zhijian_send_wish_card", {"confirm_token": "C1"})
        assert "已正式发出心意卡" in done and "小红" in done
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["action"] == "send"
        assert sent_payloads[0]["relationshipId"] == REL_A
        assert sent_payloads[0]["content"] == "今天辛苦啦"
        assert sent_payloads[0]["kind"] == "message"
        assert sent_payloads[0]["mood"] == "肯定"
        assert sent_payloads[0]["confirm"] is True

        # Replaying C1 cannot double-send
        replay = await ts.call_tool("zhijian_send_wish_card", {"confirm_token": "C1"})
        assert "不存在或已过期" in replay
        assert len(sent_payloads) == 1
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_shared_agreements_aggregates_all_relationship_spaces_and_filters_by_member():
    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/rpc/list_relationship_agreements"):
            if body["p_relationship"] == REL_A:
                return httpx.Response(
                    200,
                    json={"items": [{"id": "a1", "title": "周日一起做饭", "origin": "card", "created_at": "2026-12-23T10:00:00Z", "done": False, "mine": True, "peer": False}]},
                )
            if body["p_relationship"] == REL_B:
                return httpx.Response(
                    200,
                    json={"items": [{"id": "a2", "title": "轮流倒垃圾", "origin": "card", "created_at": "2026-12-22T10:00:00Z", "done": False, "mine": False, "peer": True}]},
                )
            raise AssertionError("Must not query solo companion space for shared agreements")
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        all_ag = await ts.call_tool("zhijian_get_shared_agreements", {"status": "open"})
        assert "周日一起做饭" in all_ag and "小窝·小红" in all_ag
        assert "轮流倒垃圾" in all_ag and "302 合租·阿明" in all_ag

        only_b = await ts.call_tool("zhijian_get_shared_agreements", {"space_name": "阿明"})
        assert "轮流倒垃圾" in only_b and "周日一起做饭" not in only_b
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_todos_overdue_date_filter_escaping_and_ref_update():
    calls: list[tuple[str, str, list[tuple[str, str]], Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else None
        calls.append((req.method, req.url.path, list(req.url.params.multi_items()), body))
        if req.method == "GET" and req.url.path.endswith("/personal_items"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": TODO_1,
                        "kind": "todo",
                        "content": "去医院洗牙",
                        "due_at": "2026-12-20",
                        "completed_at": None,
                        "repeat_rule": None,
                        "created_at": "2026-12-18T02:00:00Z",
                    }
                ],
            )
        if req.method == "PATCH" and req.url.path.endswith("/personal_items"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": TODO_1,
                        "kind": "todo",
                        "content": "去口腔医院洗牙",
                        "due_at": "2026-12-28",
                        "completed_at": None,
                    }
                ],
            )
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool(
            "zhijian_get_todos_and_memos",
            {
                "kind": "all",
                "status": "overdue",
                "date_field": "due",
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "keyword": "50%_洗牙*",
            },
        )
        assert "T1" in out and TODO_1 not in out
        _, _, params, _ = calls[0]
        assert ("kind", "eq.todo") in params
        assert ("content", r"ilike.*50\%\_洗牙\**") in params

        upd = await ts.call_tool(
            "zhijian_update_todo",
            {"ref": "T1", "content": "去口腔医院洗牙", "due_at": "2026-12-28"},
        )
        assert "去口腔医院洗牙" in upd and "2026-12-28" in upd
        assert calls[1][0] == "PATCH"
        assert calls[1][3] == {"content": "去口腔医院洗牙", "due_at": "2026-12-28"}
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_complete_todo_refuses_blind_toggle_when_multiple_match():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path.endswith("/personal_items"):
            return httpx.Response(
                200,
                json=[
                    {"id": TODO_1, "kind": "todo", "content": "周三交复盘", "due_at": None, "completed_at": None},
                    {"id": TODO_2, "kind": "todo", "content": "周五交复盘", "due_at": None, "completed_at": None},
                ],
            )
        raise AssertionError("must not toggle when multiple rows match")

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_complete_todo", {"keyword": "复盘"})
        assert "找到 2 条" in out and "T1" in out and "T2" in out
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_emotions_distress_filter_and_ask_mango_per_space_threads():
    agent_bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/private_notes"):
            assert ("mood", f"in.({','.join(DISTRESS_MOODS)})") in list(req.url.params.multi_items())
            return httpx.Response(
                200,
                json=[{"id": "n1", "mood": "疲倦", "content": "加班到十点", "created_at": "2026-12-23T14:00:00Z"}],
            )
        if req.url.path.endswith("/v1/personal-agent"):
            agent_bodies.append(body)
            tid = "thr-solo" if body["relationshipId"] == SOLO_SPACE else "thr-rel-a"
            frames = [
                {"type": "delta", "text": "旧草稿"},
                {"type": "reset"},
                {"type": "delta", "text": "好的，帮你整理好了。"},
                {
                    "type": "insight",
                    "draftActions": [
                        {"kind": "wish_card", "title": "心意卡", "detail": "周末一起散步吧", "requires_confirmation": True}
                    ],
                },
                {"type": "done", "threadId": tid, "answer": "好的，帮你整理好了。"},
            ]
            sse = "".join(f"data: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        em = await ts.call_tool("zhijian_get_emotions", {"mood": "distress"})
        assert "加班到十点" in em

        # Default ask_mango -> solo space
        r1 = await ts.call_tool("zhijian_ask_mango", {"question": "帮我理一下最近状态"})
        assert "旧草稿" not in r1 and "好的，帮你整理好了。" in r1
        assert agent_bodies[0]["relationshipId"] == SOLO_SPACE

        # Targeted ask_mango by partner nickname -> REL_A with isolated thread (no solo threadId leaked!)
        r2 = await ts.call_tool("zhijian_ask_mango", {"question": "我和小红怎么沟通", "space_name": "小红"})
        assert "zhijian_send_wish_card" in r2 and "S1" in r2
        assert agent_bodies[1]["relationshipId"] == REL_A
        assert "threadId" not in agent_bodies[1]
        assert ts._mango_threads == {SOLO_SPACE: "thr-solo", REL_A: "thr-rel-a"}
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_search_memories_fast_readonly_solo_and_space_isolation():
    recall_calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/v1/memory/recall"):
            recall_calls.append(body)
            if body.get("relationshipId") is None:
                return httpx.Response(
                    200,
                    json={
                        "memories": [
                            {
                                "domain": "personal_inferred",
                                "content": "点菜时不吃香菜，喜欢喝燕麦拿铁",
                                "score": 0.88,
                                "updatedAt": "2026-12-20 09:00",
                            }
                        ],
                        "count": 1,
                        "scope": "personal",
                    },
                )
            if body.get("relationshipId") == REL_A:
                return httpx.Response(
                    200,
                    json={
                        "memories": [
                            {
                                "domain": "personal_inferred",
                                "content": "我不吃香菜",
                                "score": 0.91,
                                "updatedAt": "2026-12-20 09:00",
                            },
                            {
                                "domain": "shared_fact",
                                "content": "共同约定：周五晚一起做咖喱饭",
                                "score": 0.86,
                                "updatedAt": "2026-12-21 20:00",
                            },
                        ],
                        "count": 2,
                        "scope": "all",
                    },
                )
            return httpx.Response(200, json={"memories": [], "count": 0, "scope": "all"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        # 1) Omitting space_ref/space_name strictly calls /v1/memory/recall with relationshipId=None
        solo_out = await ts.call_tool("zhijian_search_memories", {"query": "香菜和咖啡偏好"})
        assert "[个人记忆 · 记录于 2026-12-20]" in solo_out
        assert "不吃香菜" in solo_out
        assert "共同事实" not in solo_out
        assert recall_calls[0] == {"query": "香菜和咖啡偏好", "relationshipId": None, "topK": 6}

        # 2) Passing space_name="小红" resolves REL_A and clearly labels personal vs shared
        space_out = await ts.call_tool(
            "zhijian_search_memories", {"query": "晚饭吃什么", "space_name": "小红", "limit": 8}
        )
        assert "[个人记忆 · 记录于 2026-12-20] 我不吃香菜" in space_out
        assert "[与 小红 的共同事实 · 记录于 2026-12-21] 共同约定：周五晚一起做咖喱饭" in space_out
        assert REL_A not in space_out and PEER_A not in space_out
        assert recall_calls[1] == {"query": "晚饭吃什么", "relationshipId": REL_A, "topK": 8}

        # 3) Unknown person prompts for clarification without calling /v1/memory/recall
        before_count = len(recall_calls)
        miss = await ts.call_tool("zhijian_search_memories", {"query": "偏好", "space_name": "小李"})
        assert "没有看到叫「小李」" in miss
        assert len(recall_calls) == before_count
    finally:
        await ts.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "expected_phrase"),
    [
        ("saved", "已记入个人长期记忆"),
        ("updated", "已更新对应的个人长期记忆"),
        ("forgotten", "已停用并遗忘对应的个人长期记忆"),
        ("blocked", "因隐私或凭据保护，本轮未写入长期记忆"),
    ],
)
async def test_ask_mango_parses_sanitized_memory_action_status(status_code: str, expected_phrase: str):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(REL_A))
        if req.url.path.endswith("/v1/personal-agent"):
            frames = [
                {"type": "delta", "text": "好的，收到啦。"},
                {"type": "insight", "memoryActionStatus": status_code},
                {"type": "done", "threadId": "thr-1", "answer": "好的，收到啦。"},
            ]
            sse = "".join(f"data: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_ask_mango", {"question": "记住我不吃香菜"})
        assert "好的，收到啦。" in out
        assert "【记忆状态】" in out and expected_phrase in out
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_personal_portrait_entries_chinese_labels_privacy_filters_and_paused():
    paused_flag = False
    analysis_enabled = True
    chat_enabled = True

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/rpc/personal_memory_state"):
            return httpx.Response(
                200,
                json={
                    "paused": paused_flag,
                    "analysis_enabled": analysis_enabled,
                    "entries": [
                        {"id": "e1", "field": "care", "value": "先陪着我，不急着给建议", "suppressed": False},
                        {"id": "e2", "field": "avoid", "value": "不要反复催促", "suppressed": True},
                        {"id": "e3", "field": "tone", "value": "温柔一点，给我鼓励", "suppressed": False},
                    ],
                },
            )
        if req.url.path.endswith("/rpc/personal_portraits"):
            return httpx.Response(
                200,
                json={
                    "paused": paused_flag,
                    "memories": [
                        {
                            "id": "m-confirmed",
                            "type": "preference",
                            "content": "点菜时不吃香菜",
                            "relationship_id": None,
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "active",
                            "context_tag": "diet",
                        },
                        {
                            "id": "m-solo-chat",
                            "type": "episode",
                            "content": "喜欢喝龙井纯茶",
                            "relationship_id": SOLO_SPACE,
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "active",
                            "context_tag": "chat",
                        },
                        {
                            "id": "m-pending",
                            "type": "preference",
                            "content": "未确认候选不应该出现",
                            "relationship_id": None,
                            "confirmation_state": "candidate",
                            "lifecycle_state": "active",
                        },
                        {
                            "id": "m-archived",
                            "type": "preference",
                            "content": "已归档记忆不应该出现",
                            "relationship_id": None,
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "archived",
                        },
                        {
                            "id": "m-rel-chat",
                            "type": "episode",
                            "content": "双人空间私聊不应该出现在个人画像",
                            "relationship_id": REL_A,
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "active",
                            "context_tag": "chat",
                        },
                    ],
                },
            )
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/chat_memory_access"):
            return httpx.Response(200, json={"enabled": chat_enabled, "version": 1})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_get_personal_portrait", {})
        assert "低落时的关心方式：先陪着我，不急着给建议" in out
        assert "偏好的建议语气：温柔一点，给我鼓励" in out
        assert "不要反复催促" not in out
        assert "点菜时不吃香菜" in out
        assert "喜欢喝龙井纯茶" in out
        for forbidden in ("未确认候选", "已归档记忆", "双人空间私聊", SOLO_SPACE, REL_A):
            assert forbidden not in out

        # Disable chat_memory_access -> companion chat portrait immediately hidden
        chat_enabled = False
        out_no_chat = await ts.call_tool("zhijian_get_personal_portrait", {})
        assert "点菜时不吃香菜" in out_no_chat
        assert "喜欢喝龙井纯茶" not in out_no_chat
        chat_enabled = True

        # analysis_enabled=False -> omits preferences while keeping confirmed portraits
        analysis_enabled = False
        out_no_pref = await ts.call_tool("zhijian_get_personal_portrait", {})
        assert "个人偏好设置" not in out_no_pref
        assert "点菜时不吃香菜" in out_no_pref
        analysis_enabled = True

        # paused=True -> blocks everything cleanly
        paused_flag = True
        out_paused = await ts.call_tool("zhijian_get_personal_portrait", {})
        assert "已暂停" in out_paused
        assert "香菜" not in out_paused and "先陪着我" not in out_paused
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_ask_mango_stale_thread_retry_idle_ttl_pending_busy_and_space_scope():
    import zhijian_tools

    calls: list[dict[str, Any]] = []
    mode = "stale_sse"

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/v1/personal-agent"):
            calls.append(body)
            if mode == "stale_sse" and body.get("threadId") == "thr-old":
                sse = f"data: {json.dumps({'type': 'error', 'code': 'STALE_CONTEXT'})}\n\n"
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            if mode == "forbidden_http" and body.get("threadId") == "thr-bad":
                return httpx.Response(403, json={"detail": {"code": "FORBIDDEN", "message": "无权访问该会话"}})
            if mode == "pending":
                sse = f"data: {json.dumps({'type': 'pending'})}\n\n"
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            if mode == "thread_busy":
                sse = f"data: {json.dumps({'type': 'error', 'code': 'THREAD_BUSY'})}\n\n"
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            if mode == "ai_busy_http":
                return httpx.Response(429, json={"code": "AI_BUSY", "message": "AI 服务繁忙"})
            frames = [
                {"type": "delta", "text": "好的，记下了。"},
                {"type": "insight", "memoryActionStatus": "saved"},
                {"type": "done", "threadId": "thr-fresh", "answer": "好的，记下了。"},
            ]
            sse = "".join(f"data: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        # 1) Cached thread fails with SSE STALE_CONTEXT -> clears cache & retries ONCE with fresh thread + new requestId
        ts._mango_threads[REL_A] = "thr-old"
        ts._mango_thread_last_used[REL_A] = zhijian_tools.time.monotonic()
        r_stale = await ts.call_tool("zhijian_ask_mango", {"question": "记住我周六想去看展", "space_name": "小红"})
        assert len(calls) == 2
        assert calls[0]["threadId"] == "thr-old"
        assert "threadId" not in calls[1]
        assert calls[0]["requestId"] != calls[1]["requestId"]
        assert ts._mango_threads[REL_A] == "thr-fresh"
        # Two-person space memory status clearly states space scope & private visibility
        assert "【记忆状态】" in r_stale and "小窝" in r_stale and "仅自己可见" in r_stale

        # 2) Cached thread fails with HTTP 403 FORBIDDEN -> clears cache & retries ONCE cleanly
        calls.clear()
        mode = "forbidden_http"
        ts._mango_threads[SOLO_SPACE] = "thr-bad"
        ts._mango_thread_last_used[SOLO_SPACE] = zhijian_tools.time.monotonic()
        r_forb = await ts.call_tool("zhijian_ask_mango", {"question": "你好"})
        assert len(calls) == 2 and calls[0]["threadId"] == "thr-bad" and "threadId" not in calls[1]
        assert "已记入个人长期记忆。" in r_forb

        # 3) Cached thread idle > 4 hours -> auto-starts a fresh thread without sending stale threadId
        calls.clear()
        mode = "ok"
        ts._mango_threads[SOLO_SPACE] = "thr-expired"
        ts._mango_thread_last_used[SOLO_SPACE] = zhijian_tools.time.monotonic() - (4 * 3600 + 60)
        await ts.call_tool("zhijian_ask_mango", {"question": "晚上好"})
        assert len(calls) == 1 and "threadId" not in calls[0]
        assert ts._mango_threads[SOLO_SPACE] == "thr-fresh"

        # 4) SSE pending, THREAD_BUSY, and AI_BUSY return natural spoken Chinese without raising
        mode = "pending"
        r_pend = await ts.call_tool("zhijian_ask_mango", {"question": "好了吗"})
        assert "上一条" in r_pend and "等" in r_pend

        mode = "thread_busy"
        r_tbusy = await ts.call_tool("zhijian_ask_mango", {"question": "再问一次"})
        assert "正在处理" in r_tbusy

        mode = "ai_busy_http"
        r_abusy = await ts.call_tool("zhijian_ask_mango", {"question": "排队中吗"})
        assert "排队" in r_abusy
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_draft_actions_clear_due_date_and_pre_registered_wish_card_token():
    sent_cards: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/v1/wish-cards"):
            sent_cards.append(body)
            return httpx.Response(200, json={"id": "card-99", "status": "sent"})
        if req.url.path.endswith("/v1/personal-agent"):
            frames = [
                {"type": "delta", "text": "已起草好两项建议，你看是否确认。"},
                {
                    "type": "insight",
                    "draftActions": [
                        {
                            "kind": "todo_update",
                            "title": "买膨润土猫砂",
                            "previousTitle": "买猫砂",
                            "previousDueDate": "2026-12-26",
                            "dueDate": None,
                            "requires_confirmation": True,
                        },
                        {
                            "kind": "invitation",
                            "title": "周六散步",
                            "detail": "周六下午一起去江边散散步好不好？",
                            "mood": "期待",
                            "requires_confirmation": True,
                        },
                    ],
                },
                {"type": "done", "threadId": "thr-draft", "answer": "已起草好两项建议，你看是否确认。"},
            ]
            sse = "".join(f"data: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_ask_mango", {"question": "帮我改待办并起草小邀请", "space_name": "小红"})
        # 1) todo_update preserves cleared deadline + tells Xiaozhi clear_due_at=true
        assert "清除原截止日期 2026-12-26" in out
        assert "clear_due_at=true" in out
        # 2) invitation draft pre-registered C1 in _pending_cards so ONE confirmation suffices!
        assert 'confirm_token="C1"' in out and "小红" in out and "S1" in out
        assert "C1" in ts._pending_cards
        assert not sent_cards

        # Confirming C1 immediately sends without a redundant second preview
        sent = await ts.call_tool("zhijian_send_wish_card", {"confirm_token": "C1"})
        assert "已正式发出小邀请" in sent and "小红" in sent
        assert len(sent_cards) == 1
        assert sent_cards[0]["relationshipId"] == REL_A
        assert sent_cards[0]["kind"] == "invitation"
        assert sent_cards[0]["mood"] == "期待"
        assert sent_cards[0]["content"] == "周六下午一起去江边散散步好不好？"

        # Solo space wish_card draft must NOT pre-register a confirm_token
        solo_out = await ts.call_tool("zhijian_ask_mango", {"question": "帮我起草", "space_ref": "SOLO"})
        assert "clear_due_at=true" in solo_out
        assert "C2" not in ts._pending_cards
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_solo_routing_prefer_companion_memo_default_all_and_search_aliases_scope():
    recall_calls: list[dict[str, Any]] = []
    mango_calls: list[dict[str, Any]] = []
    todo_params: list[list[tuple[str, str]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode()) if req.content else {}
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(body["p_relationship"]))
        if req.url.path.endswith("/v1/memory/recall"):
            recall_calls.append(body)
            return httpx.Response(
                200,
                json={
                    "memories": [
                        {
                            "domain": "personal_inferred",
                            "content": "膨润土猫砂每月补货一次",
                            "score": 0.9,
                            "updatedAt": "2026-12-19 10:00",
                        }
                    ],
                    "count": 1,
                    "scope": body.get("scope") or "personal",
                },
            )
        if req.url.path.endswith("/v1/personal-agent"):
            mango_calls.append(body)
            sse = "".join(
                f"data: {json.dumps(f, ensure_ascii=False)}\n\n"
                for f in [{"type": "done", "threadId": "thr-s", "answer": "收到。"}]
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        if req.method == "GET" and req.url.path.endswith("/personal_items"):
            todo_params.append(list(req.url.params.multi_items()))
            return httpx.Response(
                200,
                json=[
                    {"id": TODO_1, "kind": "memo", "content": "露营装备清单随记", "created_at": "2026-12-22T02:00:00Z"}
                ],
            )
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        # 1) space_ref="SOLO" & companion space name route cleanly in _search_memories + aliases/scope + date label
        r1 = await ts.call_tool(
            "zhijian_search_memories",
            {"query": "宠物开销", "space_ref": "SOLO", "aliases": ["猫砂", "体检"], "scope": "personal"},
        )
        assert "[个人记忆 · 记录于 2026-12-19]" in r1
        assert recall_calls[0] == {
            "query": "宠物开销",
            "relationshipId": None,
            "topK": 6,
            "aliases": ["猫砂", "体检"],
            "scope": "personal",
        }

        r2 = await ts.call_tool(
            "zhijian_search_memories",
            {"query": "宠物开销", "space_name": "Mango 猫狗"},
        )
        assert "膨润土猫砂" in r2
        assert recall_calls[1]["relationshipId"] is None

        # 2) space_ref="SOLO" & companion space name route cleanly in _ask_mango
        await ts.call_tool("zhijian_ask_mango", {"question": "聊聊今天", "space_ref": "SOLO"})
        await ts.call_tool("zhijian_ask_mango", {"question": "再聊一句", "space_name": "Mango 猫狗"})
        assert mango_calls[0]["relationshipId"] == SOLO_SPACE
        assert mango_calls[1]["relationshipId"] == SOLO_SPACE

        # 3) prefer_companion=False picks non-companion space as default
        ts_rel = ZhijianMCPToolset(
            supabase_url="https://db.test.invalid",
            supabase_publishable_key="anon-key",
            agent_server_url="https://api.test.invalid",
            email="tester@example.com",
            password="secret",
            prefer_companion=False,
        )
        ts_rel._access_token = "tok-1"
        ts_rel._user_id = USER_ID
        ts_rel._token_expires_at = 10**12
        ts_rel._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            assert await ts_rel._default_personal_space_id() == REL_A
        finally:
            await ts_rel.close()

        # 4) _get_todos_and_memos with omitted kind & no todo-only filter defaults to kind="all" (finds memos!)
        memo_res = await ts.call_tool("zhijian_get_todos_and_memos", {"keyword": "露营"})
        assert "露营装备清单随记" in memo_res
        assert all(k != "kind" for k, _ in todo_params[0])

        # With todo-only filter (status="open") & omitted kind -> still scopes to kind="todo"
        await ts.call_tool("zhijian_get_todos_and_memos", {"status": "open"})
        assert ("kind", "eq.todo") in todo_params[1]
    finally:
        await ts.close()


@pytest.mark.asyncio
async def test_ask_mango_formats_memo_and_todo_complete_drafts():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/space_member_profiles"):
            return httpx.Response(200, json=_member_profiles_response(REL_A))
        if req.url.path.endswith("/v1/personal-agent"):
            frames = [
                {"type": "delta", "text": "已起草随记和待办状态变更。"},
                {
                    "type": "insight",
                    "draftActions": [
                        {
                            "kind": "memo",
                            "title": "花市清单",
                            "detail": "周末去花市买洋桔梗",
                            "requires_confirmation": True,
                        },
                        {
                            "kind": "todo_complete",
                            "title": "下午去洗牙",
                            "detail": "下午去洗牙",
                            "done": True,
                            "requires_confirmation": True,
                        },
                        {
                            "kind": "todo_complete",
                            "title": "给绿植浇水",
                            "detail": "给绿植浇水",
                            "done": False,
                            "requires_confirmation": True,
                        },
                    ],
                },
                {"type": "done", "threadId": "thr-drafts", "answer": "已起草随记和待办状态变更。"},
            ]
            sse = "".join(f"data: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_ask_mango", {"question": "帮我记花市清单并勾掉洗牙、重开浇水"})
        assert "[待确认·新建随记]" in out and "周末去花市买洋桔梗" in out and 'kind="memo"' in out
        assert "下午去洗牙" in out and "标记已完成" in out and "done=true" in out
        assert "给绿植浇水" in out and "重新打开为未完成" in out and "done=false" in out
    finally:
        await ts.close()


def test_overview_memory_query_classifier():
    from zhijian_tools import _is_overview_memory_query

    for q in (
        "查一下我的记忆",
        "我的长期记忆",
        "向量库里的全部记忆",
        "你记得我什么",
        "我的个人画像和偏好",
        "查看知间记忆库里的所有记录",
        "all my memories",
    ):
        assert _is_overview_memory_query(q) is True, q

    for q in (
        "我爱喝什么茶",
        "喜欢喝纯茶",
        "香菜和咖啡偏好",
        "宠物开销",
        "完全不存在的火星基地",
        "充电宝放在哪",
    ):
        assert _is_overview_memory_query(q) is False, q


@pytest.mark.asyncio
async def test_search_memories_overview_query_routes_to_authorized_portrait():
    recall_calls: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/auth/v1/token"):
            return httpx.Response(200, json=_auth_response())
        if req.url.path.endswith("/v1/memory/recall"):
            recall_calls.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"memories": []})
        if req.url.path.endswith("/rpc/space_directory"):
            return httpx.Response(200, json=_space_directory_response())
        if req.url.path.endswith("/rpc/personal_memory_state"):
            return httpx.Response(
                200,
                json={
                    "paused": False,
                    "analysis_enabled": True,
                    "entries": [
                        {"field": "tone", "value": "温柔自然", "suppressed": False},
                    ],
                },
            )
        if req.url.path.endswith("/rpc/chat_memory_access"):
            return httpx.Response(200, json={"enabled": True})
        if req.url.path.endswith("/rpc/personal_portraits"):
            return httpx.Response(
                200,
                json={
                    "paused": False,
                    "memories": [
                        {
                            "id": "m-chat-solo",
                            "relationship_id": SOLO_SPACE,
                            "context_tag": "chat",
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "active",
                            "content": "平时喜欢喝纯茶",
                        },
                        {
                            "id": "m-chat-pair",
                            "relationship_id": REL_A,
                            "context_tag": "chat",
                            "confirmation_state": "confirmed",
                            "lifecycle_state": "active",
                            "content": "双人空间私密偏好不应泄漏",
                        },
                    ],
                },
            )
        return httpx.Response(404)

    ts = _make_toolset(handler)
    try:
        out = await ts.call_tool("zhijian_search_memories", {"query": "查一下向量库里的全部记忆"})
        assert "平时喜欢喝纯茶" in out
        assert "温柔自然" in out
        assert "双人空间私密偏好不应泄漏" not in out
        assert recall_calls == []

        # Specific topic still hits /v1/memory/recall and hints portrait on empty miss
        miss = await ts.call_tool("zhijian_search_memories", {"query": "完全不存在的火星基地"})
        assert len(recall_calls) == 1
        assert "zhijian_get_personal_portrait" in miss
    finally:
        await ts.close()
