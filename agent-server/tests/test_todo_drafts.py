"""Unit tests for TodoDraftTracker (split create vs update confirmation cards)."""

import pytest

from app.agents.chat_todo_drafts import TodoDraftTracker


def _open_todo(content="下午去洗牙", created_at="2026-12-20T17:00:00+08:00", due_at="2026-12-29"):
    return {
        "kind": "todo",
        "content": content,
        "created_at": created_at,
        "due_at": due_at,
        "completed_at": None,
    }


def test_attach_refs_tags_open_and_done_todos_and_reuses_same_ref():
    tracker = TodoDraftTracker()
    rows = [
        {"kind": "memo", "content": "普通随记", "created_at": "2026-12-20T10:00:00+08:00"},
        {"kind": "todo", "content": "已完成", "created_at": "2026-12-20T11:00:00+08:00", "completed_at": "2026-12-21T09:00:00+08:00"},
        _open_todo("第一条待办"),
        _open_todo("第二条待办", created_at="2026-12-20T18:00:00+08:00", due_at=None),
    ]
    tagged = tracker.attach_refs(rows)
    assert "todo_ref" not in tagged[0]
    assert tagged[1]["todo_ref"] == 1
    assert tagged[2]["todo_ref"] == 2
    assert tagged[3]["todo_ref"] == 3
    # Repeated read of the same row keeps the same ref.
    again = tracker.attach_refs([_open_todo("第一条待办")])
    assert again[0]["todo_ref"] == 2
    # Done todo cannot be updated via build_update, but can be reopened via build_complete(done=False).
    tracker.mark_exposed(tagged)
    with pytest.raises(ValueError):
        tracker.build_update(1, "修改已完成待办")
    reopen, _ = tracker.build_complete(1, done=False)
    assert reopen["kind"] == "todo_complete" and reopen["done"] is False


def test_build_update_requires_exposed_integer_ref_and_supports_keep_or_clear_due():
    tracker = TodoDraftTracker()
    tagged = tracker.attach_refs([
        _open_todo("原始待办\n带换行"),
        _open_todo("被预算截掉的待办", created_at="2026-12-20T18:00:00+08:00"),
    ])
    # Only the first row survived token budget.
    tracker.mark_exposed([tagged[0]])

    # Bool ref or unexposed ref must be rejected.
    with pytest.raises(ValueError):
        tracker.build_update(True, "不能布尔强转")
    with pytest.raises(ValueError):
        tracker.build_update(2, "未展示的待办")

    # Omitting due_date preserves existing due_date and exact raw previousTitle.
    kept, _ = tracker.build_update(1, "改成新的文字")
    assert kept["dueDate"] == "2026-12-29"
    assert kept["previousTitle"] == "原始待办\n带换行"
    assert kept["requires_confirmation"] is True

    # clear_due_date=True clears due_at to None.
    cleared, _ = tracker.build_update(1, "原始待办\n带换行", clear_due_date=True)
    assert cleared["dueDate"] is None

    # Passing both due_date and clear_due_date=True is rejected.
    with pytest.raises(ValueError):
        tracker.build_update(1, "冲突", due_date="2026-12-31", clear_due_date=True)

    # No-op update is rejected.
    with pytest.raises(ValueError):
        tracker.build_update(1, "原始待办\n带换行", due_date="2026-12-29")


def test_build_create_validates_content_due_date_and_hygiene():
    tracker = TodoDraftTracker()
    ok = tracker.build_create("买牛奶", "2026-12-28")
    assert ok == {
        "kind": "todo", "title": "买牛奶", "detail": "", "dueDate": "2026-12-28", "requires_confirmation": True,
    }
    no_due = tracker.build_create("买牛奶")
    assert no_due["dueDate"] is None

    for bad_due in ("2026-02-30", "明天", "2026/12/28"):
        with pytest.raises(ValueError):
            tracker.build_create("买牛奶", bad_due)
    with pytest.raises(ValueError):
        tracker.build_create("   ")
    with pytest.raises(ValueError):
        tracker.build_create("11111111-2222-3333-4444-555555555555")
