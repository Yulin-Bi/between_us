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
    digest = plain.messages[0][1]
    assert digest.index("初次会面") < digest.index("蓝湾西门") < digest.index("柳树桥")
    assert plain.messages[1][0] == "user"
    assert plain.messages[-1] == ("assistant", rows[-1]["content"])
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


def test_all_read_tools_share_one_budget_without_partial_rows(monkeypatch):
    monkeypatch.setattr(ctx, "estimate", len)
    budget = ctx.ToolBudget()
    row = {"content": "x" * 4000}
    assert budget.take("items", [row]) == {"items": [row]}
    assert budget.take("memories", [row, row]) == {"memories": [row], "truncated": True}
    assert budget.take("notes", [row]) == {"notes": [], "truncated": True}
    assert ctx.TOOL_TOKENS - 200 < budget.used <= ctx.TOOL_TOKENS
