"""Run scripted model decisions through real openJiuwen tools and wire formatting."""

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_context import PAGED_TOOL_TOKENS
from app.agents.chat_reads import AGREEMENTS, DRAFT, EMOTIONS, MEMOS, RECALL
from app.agents.chat_sources import public_traces
from app.agents.personal_assistant import PersonalAssistantEngine
from app.config import Settings


@pytest.fixture
def script(monkeypatch):
    requests = []
    reads = []
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_model="deepseek-flash",
                        llm_api_base="https://fixture.invalid/v1", llm_api_key="synthetic")
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})

    async def run(message, plan, *, empty=False, resume=None, ignore_stop=False, solo=False, pages=None):
        async def send(self, request):
            body = json.loads(request.content)
            i = len(requests)
            requests.append(body)
            if i < len(plan) and ("tools" in body or ignore_stop):
                name, args = plan[i]
                fn = {"name": name, "arguments": json.dumps(args)}
                delta = {"tool_calls": [{"index": 0, "id": f"call_{i}", "type": "function", "function": fn}]}
            else:
                delta = {"content": "这是本次核对后的结果。"}
            chunk = {"id": "test", "model": body["model"], "created": 10, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", **delta},
                                  "finish_reason": "tool_calls" if "tool_calls" in delta else "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        async def read(token, fn, args):
            assert token == "jwt" and args["p_request"] == "req" and args["p_token"] == "lease"
            reads.append(args)
            f = args.get("p_filters", {})
            page = f.get("page", 1)
            if pages:
                return dict(mode="list", page=page, has_more=page < len(pages), limit=args["p_limit"],
                            rows=pages[page - 1])
            rows = [] if empty else [{"kind": "memo", "content": f"纸鸢第{page}次", "title": "本轮小约定"}]
            if fn == "chat_read_sources":
                return rows
            assert fn == "chat_search_sources"
            return dict(mode="list", page=page, has_more=not empty and page == 1, limit=args["p_limit"], rows=rows)

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        engine = PersonalAssistantEngine(settings, SimpleNamespace(rpc_as_user=read), SimpleNamespace(vector_backend="test"))
        return await engine.run_turn(
            user_id="actor", access_token="jwt", request_id="req", lease_token="lease",
            relationship_id=None if solo else "scope", session_id=str(uuid4()), message=message,
            history=[], confirmed_memories=[], search_resume=resume,
        )

    return run, requests, reads


SEARCH = "只查备忘，找含“纸鸢”的备忘，每页2条。"


async def test_four_dense_pages_keep_each_match_and_its_late_correction(script):
    run, requests, reads = script
    note = "纸鸢计划本周六去西湖放风筝。" + "开会讨论停车路线和下雨之后如何安排。" * 25
    pages = [[dict(kind="memo", content=f"第{i}项" + note + f"更正：取消放风筝，改成在家练琴{page}。",
                   created_at="2026-12-14T12:34:00+08:00", due_at=None, completed_at=None,
                   id="禁止暴露的编号") for i in range(15)] for page in range(1, 5)]
    assert max(len(row["content"]) for group in pages for row in group) <= 520
    result = await run("只查备忘，找含“纸鸢”的备忘，每页15条。",
                       [(MEMOS, {"page": p}) for p in range(1, 5)], pages=pages)
    assert len(requests) == 5 and len(reads) == 4
    tool_texts = [m["content"] for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_texts) == 4
    for page, text in enumerate(tool_texts, start=1):
        assert text.count("纸鸢计划") == text.count(f"在家练琴{page}") == 15
        assert "禁止暴露的编号" not in text
    traces = public_traces(result)
    assert [t["page"] for t in traces] == [1, 2, 3, 4]
    assert all(t["truncated"] and t["outcome"] == "ok" for t in traces)
    assert 0 < result.context_stats["tool_tokens_estimate"] <= PAGED_TOOL_TOKENS


async def test_two_pages_keep_actual_constraints_and_private_source_labels(script):
    run, requests, reads = script
    answer = await run(SEARCH, [(MEMOS, {}), (MEMOS, dict(page=2, limit=15, kind="todo", q="夹带查询"))])
    assert len(requests) == 3 and len(reads) == 2
    first, second = reads
    assert first["p_tool"] == "personal_items_memo" and first["p_limit"] == 2
    assert first["p_filters"]["q"] == "纸鸢"
    assert second == {**first, "p_filters": {**first["p_filters"], "page": 2}}
    assert "纸鸢第2次" in requests[-1]["messages"][-1]["content"]
    traces = public_traces(answer)
    assert [t["page"] for t in traces] == [1, 2]
    assert [t["hasMore"] for t in traces] == [True, False]
    assert all(t["keyword"] and t["kind"] == "memo" for t in traces)
    assert "纸鸢" not in str(traces)
    prompt = requests[0]["messages"][0]["content"]
    assert all(t not in prompt for t in (DRAFT, RECALL, EMOTIONS, AGREEMENTS))
    assert "草案" not in prompt


@pytest.mark.parametrize(("message", "next_args", "empty"), [
    (SEARCH, {"page": 2}, True),
    (SEARCH, {"page": 4}, False),
    ("只查备忘，找含“纸鸢”的备忘，只看第1页", {"page": 2}, False),
    ("只查备忘，找含“纸鸢”的备忘，前2条", {"page": 2}, False),
])
async def test_out_of_range_or_unrequested_page_stops_without_duplicate_trace(script, message, next_args, empty):
    run, requests, reads = script
    answer = await run(message, [(MEMOS, {}), (MEMOS, next_args), (MEMOS, {})], empty=empty)
    assert len(reads) == len(answer.tool_calls) == len(answer.source_details) == 1
    assert len(requests) == 3 and "tools" not in requests[-1] and "tool_choice" not in requests[-1]
    assert answer.source_details[0]["outcome"] == ("empty" if empty else "ok")


async def test_invocations_at_the_action_limit_still_get_a_final_response(script):
    run, requests, reads = script
    answer = await run("帮我结合最近的情况想想怎么安排。", [
        (MEMOS, dict(q="第一件事")), (EMOTIONS, {}), (AGREEMENTS, {}), (MEMOS, dict(q="第二件事")),
        (MEMOS, dict(q="第五次")),
    ])
    assert len(reads) == len(answer.tool_calls) == 4
    assert [t["tool"] for t in answer.tool_calls] == [MEMOS, EMOTIONS, AGREEMENTS, MEMOS]
    assert len(requests) == 5 and "tools" not in requests[-1] and "tool_choice" not in requests[-1]
    assert requests[0]["tool_choice"] == "auto"


async def test_provider_returning_a_tool_during_answer_only_cannot_dispatch(script):
    run, requests, reads = script
    with pytest.raises(RuntimeError):
        await run("看看最近的安排", [(MEMOS, {"q": str(i)}) for i in range(5)], ignore_stop=True)
    assert len(reads) == 4 and len(requests) == 5 and "tools" not in requests[-1]


async def test_duplicate_search_is_skipped_but_other_sources_remain_available(script):
    run, requests, reads = script
    answer = await run("演出的票订好没？我们约在哪儿碰头？", [
        (MEMOS, dict(q="Ticket")), (MEMOS, dict(q=" ticket ", limit=10)), (AGREEMENTS, {}),
    ])
    assert len(reads) == 2
    assert [t["tool"] for t in answer.tool_calls] == [MEMOS, AGREEMENTS]
    assert requests[2]["tool_choice"] == "auto"


async def test_followup_next_page_does_not_read_even_more_pages(script):
    run, requests, reads = script
    resume = dict(tool=MEMOS, filters={"kind": "memo", "q": "纸鸢", "page": 2}, limit=1, has_more=True)
    answer = await run("下一页", [(MEMOS, {}), (MEMOS, {"page": 3})], resume=resume)
    assert len(reads) == len(answer.tool_calls) == 1 and reads[0]["p_filters"] == resume["filters"]
    assert answer.source_details[0]["page"] == 2 and "tools" not in requests[-1]


async def test_no_tools_prompt_does_not_advertise_hidden_actions(script):
    run, requests, reads = script
    answer = await run("请仅根据本条消息回答。", [])
    assert len(requests) == 1 and not reads and not answer.source_details
    assert "tools" not in requests[0]
    prompt = requests[0]["messages"][0]["content"]
    assert all(word not in prompt for word in ("草案", "长期记忆", "mode=", "page", "limit"))
