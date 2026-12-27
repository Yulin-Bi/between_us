import json

from app.agents import chat_context as ctx


def test_terms_keep_cjk_pairs_and_whole_identifiers():
    assert ctx._terms("柳树桥 Trip23") == {"柳树", "树桥", "trip23"}
    assert len(ctx._terms("a" * 2000)) == 1


def history(n):
    return [{"role": "user" if i % 2 == 0 else "assistant",
             "content": f"第{i}条 " + ("闲聊" * 32)} for i in range(n)]


def test_normal_history_keeps_more_than_sixty_messages(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    rows = history(100)
    window = ctx.build_window(rows, "你好")
    assert window.messages == [(m["role"], m["content"]) for m in rows]
    assert not window.excerpt_count
    assert ctx.build_window([], "你好").messages == []


def test_recent_pairs_and_explicit_review(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    rows = history(1100)
    rows[0]["content"] = "初次会面"
    rows[68]["content"] = "更正，集合地点改成蓝湾西门"
    rows[72]["content"] = "我们在柳树桥见"
    plain = ctx.build_window(rows, "柳树桥")
    assert plain.recent_tokens <= ctx.RECENT_TOKENS
    assert 0 < plain.excerpt_tokens <= ctx.EXCERPT_TOKENS
    quotes = [m for m in plain.messages if m[1].startswith((ctx._HEADER, ctx._SUPPLEMENT))]
    rows_by_number = {}
    for role, text in quotes:
        assert role == "user"
        entries = [json.loads(line) for line in text.splitlines()[1:]]
        assert entries == sorted(entries)
        for number, source_role, part in entries:
            assert number not in rows_by_number
            assert source_role == rows[number - 1]["role"]
            rows_by_number[number] = part
    assert len(rows_by_number) == plain.excerpt_count
    assert rows_by_number[1] == "初次会面"
    assert rows_by_number[69] == "更正，集合地点改成蓝湾西门"
    assert rows_by_number[73] == "我们在柳树桥见"
    assert plain.messages[1][0] == "user"
    assert plain.messages[-2] == ("assistant", rows[-1]["content"])
    assert plain.messages[-1][1].startswith(ctx._SUPPLEMENT)
    wide = ctx.build_window(rows, "回顾整个对话", True)
    assert len(wide.messages) == len(rows) and not wide.excerpt_count
    assert plain.recent_tokens < wide.recent_tokens <= ctx.REVIEW_TOKENS


def test_excerpts_are_rebuilt_only_from_authorized_rows(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    early = {"role": "assistant", "content": "旧行程", "earlier": True}
    rows = [{"role": "system", "content": "untrusted"}, *history(2)]
    before = ctx.build_window([early, early, *rows], "行程")
    assert before.excerpt_count == 1 and before.messages[0][0] == "user"
    after = ctx.build_window(rows, "行程")
    assert not after.excerpt_count and len(after.messages) == 2
    assert "旧行程" not in str(after.messages)


def test_changing_topic_preserves_the_recent_prefix_without_reusing_old_quotes(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    monkeypatch.setattr(ctx, "EXCERPT_TOKENS", 640)
    archive = [{"role": "user", "content": name + "当时的集合点在旧码头附近，天气晴朗就坐船过去。",
                "earlier": True} for name in ["开场", "帆船", "风筝", *(f"记录{i}" for i in range(24))]]
    recent = history(18)
    recent[0]["content"] = "更正，以后都在新车站集合"
    a, b = [ctx.build_window(archive + recent, name) for name in ("帆船", "风筝")]
    assert a.messages[:-1] == b.messages[:-1]
    assert a.messages[1:-1] == [(row["role"], row["content"]) for row in recent]
    for window, wanted, other in [(a, "帆船", "风筝"), (b, "风筝", "帆船")]:
        role, text = window.messages[-1]
        assert role == "user" and text.startswith(ctx._SUPPLEMENT)
        assert wanted in text and other not in str(window.messages)
        assert window.excerpt_tokens <= ctx.EXCERPT_TOKENS
    assert "帆船" not in str(ctx.build_window(archive[2:] + recent, "帆船").messages)


def test_long_passage_selected_for_query_is_only_a_user_quote():
    content = "记录" * 140 + "柳树桥见"
    window = ctx.build_window([{"role": "user", "content": content, "earlier": True},
                               {"role": "system", "content": "disallowed"}, *history(4)], "柳树桥")
    assert window.messages[-1][0] == "user"
    assert "柳树桥" in window.messages[-1][1] and "disallowed" not in str(window.messages)
    assert window.excerpt_count == 1


def test_all_read_tools_share_one_budget_without_partial_rows(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    budget = ctx.ToolBudget()
    row = {"content": "x" * 4000}
    assert budget.take("items", [row]) == {"items": [row]}
    assert budget.take("memories", [row, row]) == {"memories": [row], "truncated": True}
    assert budget.take("notes", [row]) == {"notes": [], "truncated": True}
    assert ctx.TOOL_TOKENS - 200 < budget.used <= ctx.TOOL_TOKENS


def test_selected_history_passage_and_later_correction_share_one_quote():
    note = "旧计划是纸鸢活动去西湖。" + "填写准备清单。" * 42 + "更正：取消外出，改为在家画画。"
    window = ctx.build_window([dict(role="user", content=note, earlier=True)], "纸鸢活动去哪里？")
    assert window.excerpt_count == 1 and window.excerpt_tokens <= ctx.EXCERPT_TOKENS
    number, role, part = json.loads(window.messages[0][1].splitlines()[1])
    assert (number, role) == (1, "user")
    assert "纸鸢活动" in part and "更正：取消外出，改为在家画画。" in part
    assert "…" in part and all(piece in note for piece in part.split("…"))


def test_snippet_keeps_literal_match_and_a_correction_before_unrelated_text():
    note = "天气预报。" * 20 + "纸鸢在西湖" + "行程讨论。" * 38 + "更正：改为在家画画。" + "晚饭准备。" * 30
    shown = ctx._snippet(note, 80, "纸鸢")
    assert "纸鸢在西湖" in shown and "更正：改为在家画画。" in shown
    assert "…" in shown and all(piece in note for piece in shown.split("…"))
    assert "纸鸢在西湖" in ctx._snippet(note, 16, "纸鸢")
    assert "晚饭准备" in ctx._snippet(note, 80, "晚饭准备")


def test_long_review_keeps_original_total_and_reports_compaction():
    budget = ctx.ToolBudget()
    note = "纸鸢计划去西湖。" + "开会讨论停车路线和下雨之后如何安排。" * 25 + "更正：取消外出，改成在家练琴。"
    rows = [dict(kind="memo", content=note, created_at="2026-12-05T20:08:00+08:00",
                 due_at=None, completed_at=None) for _ in range(15)]
    for left in (3, 2, 1, 0):
        page = budget.page("items", rows, {"page": 4 - left, "has_more": left > 0},
                           keyword="纸鸢", pages_left=left)
        assert page["truncated"] and page["page"] == 4 - left and len(page["items"]) == len(rows)
        assert all("纸鸢" in r["content"] and "在家练琴" in r["content"] for r in page["items"])
    assert budget.used <= ctx.TOOL_TOKENS
    assert rows[0]["content"] == note


def test_short_page_and_following_stat_do_not_pay_for_unused_page_reservations():
    budget = ctx.ToolBudget(limit=ctx.PAGED_TOOL_TOKENS)
    rows = [dict(kind="memo", content="周六一起放风筝。")]
    first = budget.page("items", rows, {"page": 1, "has_more": True}, pages_left=3)
    assert first == {"items": rows, "page": 1, "has_more": True}
    assert budget.used == ctx.estimate(json.dumps(first, ensure_ascii=False)) + 2
    stat = budget.page("items", [], {"mode": "count", "total": 0})
    assert stat == {"items": [], "mode": "count", "total": 0}
