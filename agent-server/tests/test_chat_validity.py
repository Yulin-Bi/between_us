"""Time qualification is advisory. Identity, consent and edit permissions remain separate."""

from datetime import date, datetime, timezone

import pytest

from app.agents.chat_validity import timing_leads, validate_timing, validity_hint
from app.memory.dual_domain import RecalledMemory


# Recorded just past midnight, Jan 1 in Beijing.
STAMP = datetime(2026, 12, 31, 17, tzinfo=timezone.utc)
TODAY = date(2027, 1, 1)


@pytest.mark.parametrize("text", [
    "接下来两个星期我负责接电话。",
    "请帮我记住，我从明天起三天临时在分店上班。",
    "在维修期间我会负责收件。",
    "我会先替班，直到她回来为止。",
    "截至2027年2月1日，我每天乘班车。",
    "请记下，下周我换到二楼办公。",
])
def test_preserve_complete_period_without_erasing_baseline(text):
    assert not validate_timing(text, text, "remember")
    assert validate_timing(text, text, "update_memory")
    assert not validate_timing(text, text, "forget")


def test_incomplete_quote_must_not_silently_drop_end():
    fragment = "我每天乘班车。"
    assert validate_timing(fragment + "只到月底。", fragment, "remember")
    assert validate_timing("在维修期间。" + fragment, fragment, "remember")
    assert validate_timing(fragment + "之后恢复原来的安排。", fragment, "remember")
    assert not validate_timing(fragment, fragment, "update_memory")


@pytest.mark.parametrize("text, span", [
    ("接下来两个星期我值班。", "2027-01-01 至 2027-01-14"),
    ("未来两周我值班。", "2027-01-01 至 2027-01-14"),
    ("从明天起三天我值班。", "2027-01-02 至 2027-01-04"),
    ("下个月我值班。", "2027-02-01 至 2027-02-28"),
    ("下周一至下周五我值班。", "2027-01-04 至 2027-01-08"),
    ("2026-12-26至2027-01-05我值班。", "2026-12-26 至 2027-01-05"),
    ("我值班到月末。", "截至 2027-01-31"),
    ("截至2027年1月3日，我值班。", "截至 2027-01-03"),
])
def test_relative_periods_anchored_to_original_record(text, span):
    assert span in validity_hint(text, STAMP, TODAY)


@pytest.mark.parametrize("stamp, text, expected", [
    ("2026-12-22", "从12月30号开始到1月4号我支援。", "2026-12-30 至 2027-01-04"),
    ("2026-12-22", "我支援到下个月10号。", "截至 2027-01-10"),
    ("2026-12-22", "我支援只到1月10号。", "截至 2027-01-10"),
    ("2026-12-22", "截至1月10日，我负责支援。", "不明确"),
    ("2026-12-22", "我支援到下月初。", "不明确"),
    ("2026-12-22", "从下周一开始，为期两周我负责支援。", "2026-12-28 至 2027-01-10"),
    ("2026-12-22", "从明天起我支援两个星期。", "2026-12-23 至 2027-01-05"),
    ("2026-12-31", "今明两天我支援。", "2026-12-31 至 2027-01-01"),
    ("2028-01-31", "接下来一个月我负责支援。", "2028-01-31 至 2028-02-29"),
    ("2028-02-28", "我支援到月底。", "截至 2028-02-29"),
    ("2028-02-28", "未来三天我负责支援。", "2028-02-28 至 2028-03-01"),
])
def test_date_rollovers_and_ambiguous_limits(stamp, text, expected):
    created = datetime.fromisoformat(stamp + "T10:00:00+08:00")
    assert expected in validity_hint(text, created, created.date())
    assert validate_timing(text, text, "update")


def test_start_expiry_restoration_and_unresolved_dates():
    text = "我下周去分店。"
    assert "尚未开始" in validity_hint(text, STAMP, TODAY)
    assert "期满" in validity_hint(text, STAMP, date(2027, 1, 10))
    assert "已过期" in validity_hint(text, STAMP, date(2027, 1, 11))
    assert "不明确" in validity_hint(text, None, TODAY)
    assert "不明确" in validity_hint("截至2027年2月30日我在分店。", STAMP, TODAY)
    assert "恢复" in validity_hint("支援已经取消，我恢复原来的排班。", STAMP, TODAY)
    event = "她回来之前，先由我负责值班。"
    hint = validity_hint(event, STAMP, date(2028, 1, 11))
    assert "条件" in hint and "恢复" in hint and "过期" not in hint
    assert not validity_hint("从这周起我每天下午锻炼。", STAMP, TODAY)
    assert not validity_hint("如果临时加班，我一般自己带饭。", STAMP, TODAY)


def row(key, content, **fields):
    return dict(id=key, content=content, owner_id="me", relationship_id="space", field="chat",
                scope_type="personal", updated_at=STAMP, version=1) | fields


def test_only_related_authorized_chat_rows_are_supplemental_read_only_evidence():
    original = row("a", "主管早上开门，我每晚关门。")
    related = row("b", "主管在外地轮岗，她回来之前，早上那班我接手。")
    msg = "主管还在外地，今天得我去开门吗？"
    primary = RecalledMemory("a", "personal_inferred", original["content"], 0.45)
    rows = [original, related, row("c", "主管在外地期间，请不要告诉别人他的去向。"),
            row("d", "我负责收件到月底。"), row("e", related["content"], field="profile")]
    hidden = RecalledMemory("b", "personal_inferred", related["content"], 0.0)
    extra = timing_leads(msg, rows + [related], [primary, hidden], TODAY)
    assert [item.mem_id for item in extra] == ["b"]
    assert extra[0].content == related["content"] and extra[0].evidence_limit
    assert not timing_leads(msg, rows, [primary, *extra], TODAY)
    assert not timing_leads("主管平时几点开门？", rows, [primary], TODAY)
    for edit in (dict(owner_id="other"), dict(relationship_id="elsewhere")):
        assert not timing_leads(msg, [original, related | edit], [primary], TODAY)
