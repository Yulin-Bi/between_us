from app.rails.privacy_firewall import PrivacyFirewallRail, audit_private_disclosure


def test_allows_numbers_and_quotes_in_constructive_proposals() -> None:
    """Fixes the old privacy-filter.ts false-positive bug rejecting digits & quotes."""
    proposal = "建议双方每周三晚上留出 30 分钟散步，试试「先暂停再回应」的节奏。"
    res = audit_private_disclosure(
        proposal,
        private_sources=["我最近加班到凌晨两点真的很崩溃，感觉没人理解我"],
        block_attribution=True,
    )
    assert res.passed is True
    assert res.violations == []


def test_blocks_verbatim_quote_leak() -> None:
    """Fixes the old production bug where verbatim leak checks never executed."""
    private_raw = "我最近连续两周加班到凌晨两点真的很崩溃"
    leaked = f"为了缓解压力，考虑到最近连续两周加班到凌晨两点真的很崩溃，我们可以减少家务。"
    res = audit_private_disclosure(leaked, private_sources=[private_raw], block_attribution=True)
    assert res.passed is False
    assert "VERBATIM_QUOTE_LEAK" in res.violations


def test_blocks_private_attribution_and_uuid_and_metadata() -> None:
    leaked = "一方提到不想再搬家，参考 authorization_snapshot 10000000-0000-0000-0000-000000000001"
    res = audit_private_disclosure(leaked, private_sources=[], block_attribution=True)
    assert res.passed is False
    assert "PRIVATE_ATTRIBUTION_LEAK" in res.violations
    assert "INTERNAL_METADATA_LEAK" in res.violations
    assert "UUID_LEAK" in res.violations


def test_privacy_firewall_rail_is_openjiuwen_agent_rail() -> None:
    from openjiuwen.core.single_agent.rail import AgentRail

    rail = PrivacyFirewallRail(private_sources=["秘密原文内容测试长度超过十个字"], block_attribution=True)
    assert isinstance(rail, AgentRail)
    assert rail.priority == 95


def test_allows_neutral_mention_and_separates_length_error_from_privacy_warning() -> None:
    res = audit_private_disclosure("如果对方提到周末有空，可以先确认时间。", [], block_attribution=True)
    assert res.passed is True
    rail = PrivacyFirewallRail()
    assert "隐私" not in rail.fallback_for(["OUTPUT_TOO_LONG"])
    assert "隐私" in rail.fallback_for(["UUID_LEAK"])
