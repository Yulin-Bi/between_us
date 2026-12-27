"""Tests for S3 credential firewall, ReDoS timeout fail-closed, chat memory B2 fix,
privacy firewall CREDENTIAL_LEAK, consolidation credential blocking, and business log sanitizer."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.consolidation import MemoryConsolidationService
from app.rails.credential_guard import (
    CredentialDetection,
    CredentialGuard,
    CredentialRule,
    FAIL_CLOSED_MASK,
    has_credentials,
    id_card_ok,
    luhn_ok,
    redact_credentials,
    scan_credentials,
)
from app.rails.log_sanitizer import SensitiveDataFilter, install_log_sanitizer, redact_exception_text
from app.rails.privacy_firewall import PrivacyFirewallRail, audit_private_disclosure


def _make_cn_id(prefix17: str) -> str:
    """Compute a mathematically valid ISO 7064 MOD 11-2 check digit for synthetic test IDs."""
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(c) * w for c, w in zip(prefix17, weights))
    return prefix17 + "10X98765432"[total % 11]


def _make_luhn(prefix15: str) -> str:
    """Compute a mathematically valid Luhn check digit for synthetic 16-digit card tests."""
    for d in "0123456789":
        cand = prefix15 + d
        if luhn_ok(cand):
            return cand
    raise AssertionError("No valid Luhn digit found")


VALID_ID_CARD = _make_cn_id("11010519900307123")
INVALID_ID_CARD_BAD_CHECK = VALID_ID_CARD[:-1] + ("0" if VALID_ID_CARD[-1] != "0" else "1")
INVALID_ID_CARD_BAD_DATE = _make_cn_id("11010519900230123")

VALID_CARD_16 = _make_luhn("622202020012345")
VALID_CARD_SPACED = f"{VALID_CARD_16[:4]} {VALID_CARD_16[4:8]} {VALID_CARD_16[8:12]} {VALID_CARD_16[12:]}"
VALID_CARD_HYPHEN = f"{VALID_CARD_16[:4]}-{VALID_CARD_16[4:8]}-{VALID_CARD_16[8:12]}-{VALID_CARD_16[12:]}"
INVALID_CARD_16 = VALID_CARD_16[:-1] + str((int(VALID_CARD_16[-1]) + 1) % 10)


@pytest.mark.parametrize(
    ("label", "sample", "expected_category"),
    [
        ("pem_full", "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END RSA PRIVATE KEY-----", "credential.private_key"),
        ("pem_header", "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabcdef", "credential.private_key"),
        ("aws", "key is " + "AKIA" + "IOSFODNN7EXAMPLE in config", "credential.aws_key"),
        ("aliyun", "aliyun " + "LTAI" + "5t9xYzAbCdEf12345678 key", "credential.aliyun_key"),
        ("tencent", "tencent " + "AKID" + "z8krbsJ5yKBZQpn74WFkmLPx3EXAMPLE", "credential.tencent_key"),
        ("openai_sk", "sk-" + "proj-1234567890abcdef1234567890", "credential.api_key"),
        ("deepseek_sk", "sk-" + "0123456789abcdef" + "0123456789abcdef", "credential.api_key"),
        ("github_pat", "ghp_" + "1234567890abcdefABCDEF1234567890abcd", "credential.github_pat"),
        ("google_key", "AIza" + "SyDaGmWKa4JsXZ-HjGw7ISLn_3namBGewQe", "credential.google_api_key"),
        ("slack_token", "xoxb-" + "1234567890-1234567890-abcdefghij", "credential.slack_token"),
        ("jwt", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", "credential.jwt"),
        ("db_uri_pg", "postgresql://admin:Sup3rSecr3t@db.internal:5432/prod", "credential.db_conn"),
        ("db_uri_redis", "redis://default:MyRedisPass99@127.0.0.1:6379/0", "credential.db_conn"),
        ("bearer_long", "Authorization: Bearer abcdef1234567890xyz", "credential.bearer"),
        ("bank_card_plain", f"我的储蓄卡号 {VALID_CARD_16}", "credential.bank_card"),
        ("bank_card_spaced", f"卡号 {VALID_CARD_SPACED}", "credential.bank_card"),
        ("bank_card_hyphen", f"卡号 {VALID_CARD_HYPHEN}", "credential.bank_card"),
        ("id_card_cn", f"证件号 {VALID_ID_CARD}", "credential.id_card_cn"),
        ("kv_password", "password=MySecretValue99", "credential.labeled"),
        ("kv_api_key", "api_key: my_synthetic_key_value", "credential.labeled"),
        ("kv_secret_fullwidth", "secret：xyz987654321", "credential.labeled"),
        ("kv_token_quoted", 'token="tok_abcdef123456"', "credential.labeled"),
        ("cn_spoken_pwd", "我家 Wi-Fi 密码是 Abc123456789，记一下。", "credential.spoken_cn"),
        ("cn_spoken_otp", "登录验证码为 654321", "credential.spoken_cn"),
        ("cn_spoken_passphrase", "门禁口令：998877", "credential.spoken_cn"),
        ("cn_spoken_mnemonic", "钱包助记词是 abandon", "credential.spoken_cn"),
        ("cn_spoken_privkey", "节点私钥=0xdeadbeef123456", "credential.spoken_cn"),
        ("cn_spoken_security_code", "卡片安全码是 892", "credential.spoken_cn"),
        ("cn_spoken_dynamic", "银行动态码：445566", "credential.spoken_cn"),
        ("cn_adjacent_code", "请记住我的验证码 123456", "credential.spoken_cn"),
        ("fullwidth_pin", "我的帐号的ＰＩＮ是 234555。", "credential.spoken_cn"),
    ],
)
def test_s3_strong_credentials_detected_without_retaining_plaintext(label, sample, expected_category):
    result = scan_credentials(sample)
    assert result.has_credential is True, f"Failed to detect {label}"
    assert expected_category in result.categories
    assert result.detections
    for det in result.detections:
        assert isinstance(det, CredentialDetection)
        assert not hasattr(det, "text")
        assert not hasattr(det, "value")
        assert det.end > det.start
        # Ensure serialized repr of detection contains no secret fragment
        assert "Sup3rSecr3t" not in repr(det)
        assert "Abc123456789" not in repr(det)
        assert "AKIAIOSFODNN7EXAMPLE" not in repr(det)


def test_luhn_and_cn_id_validators_reject_invalid_checksums_and_dates():
    assert luhn_ok(VALID_CARD_16) is True
    assert luhn_ok(VALID_CARD_SPACED) is True
    assert luhn_ok(VALID_CARD_HYPHEN) is True
    assert luhn_ok(INVALID_CARD_16) is False
    assert luhn_ok("123456789012345") is False  # only 15 digits

    assert id_card_ok(VALID_ID_CARD) is True
    assert id_card_ok(INVALID_ID_CARD_BAD_CHECK) is False
    assert id_card_ok(INVALID_ID_CARD_BAD_DATE) is False

    # Non-Luhn 16-digit order number and bad-checksum 18-digit string must pass cleanly
    assert has_credentials(f"物流订单号 {INVALID_CARD_16}") is False
    assert has_credentials(f"编号 {INVALID_ID_CARD_BAD_CHECK}") is False
    assert has_credentials(f"假日期 {INVALID_ID_CARD_BAD_DATE}") is False


@pytest.mark.parametrize(
    "everyday_text",
    [
        "物业师傅电话 13812345678，有问题可以打给他。",
        "备用联系电话 139-8765-4321",
        "公司报销邮箱是 finance@example.com，每月五号前提交。",
        "我家的车牌号是京A88888，新能源车是沪AD12345。",
        "本次报修工单号 G20261225，护照号 E12345678。",
        "联系人张先生，地址在北京市朝阳区建国路88号3单元。",
        "预约日期 2026-12-25，预算金额 ¥2980.00，大约 5000 元。",
        "我买了一个新密码箱，平时出差习惯带着它。",
        "家门口换了指纹密码锁，用起来方便多了。",
        "这个大模型的 token 真便宜，我平时喜欢用高性价比的模型。",
        "我最喜欢看周杰伦的《不能说的秘密》secret。",
        "最近新闻说 api key 定价调整了。",
        "Authorization: Bearer short123",  # < 12 chars
        "Wi-Fi 密码是什么来着？",  # question without actual secret value
    ],
)
def test_everyday_chinese_zero_false_positive_matrix(everyday_text):
    res = scan_credentials(everyday_text)
    assert res.has_credential is False, f"False positive on: {everyday_text!r} -> {res}"


def test_redos_timeout_and_capacity_overflow_fail_closed():
    # 1. Explicit non-positive timeout fails closed immediately
    res_zero = scan_credentials("普通日常文本", timeout_ms=0)
    assert res_zero.has_credential is True
    assert res_zero.fail_closed is True
    assert res_zero.reason == "timeout"

    # 2. Catastrophic backtracking pattern triggers bounded `regex` timeout fail-closed
    evil_rule = CredentialRule(
        rule_id="evil_redos_test",
        category="credential.test",
        pattern=r"((a|aa)+)+b",
    )
    guard = CredentialGuard(rules=(evil_rule,), timeout_ms=5.0)
    evil_input = "a" * 35 + "c"
    res_timeout = guard.scan(evil_input)
    assert res_timeout.has_credential is True
    assert res_timeout.fail_closed is True
    assert res_timeout.reason == "timeout"
    assert guard.redact(evil_input) == FAIL_CLOSED_MASK

    # 3. Hit capacity overflow fails closed
    simple_rule = CredentialRule(rule_id="digit", category="credential.test", pattern=r"\d")
    cap_guard = CredentialGuard(rules=(simple_rule,), timeout_ms=150.0, max_hits=3)
    res_cap = cap_guard.scan("1234567890")
    assert res_cap.has_credential is True
    assert res_cap.fail_closed is True
    assert res_cap.reason == "capacity_exceeded"


def test_b2_forget_memory_survives_credential_message_and_bare_password_words():
    existing_row = {
        "id": "mem-box-1",
        "version": 2,
        "owner_id": "me",
        "relationship_id": "space-1",
        "field": "chat",
        "scope_type": "personal",
        "content": "我出差习惯带银色密码箱",
    }

    # 1. Bare everyday compound noun "密码箱" does NOT disable any memory tools
    msg_box = "忘掉我之前说的密码箱习惯"
    turn_box = MemoryTurn.prepare(msg_box, 3, plan_access(msg_box), "me", "space-1", [existing_row])
    assert "forget_memory" in turn_box.available
    assert "remember" in turn_box.available
    turn_box.expose("mem-box-1")
    assert turn_box.propose("forget_memory", ref=1)["accepted"] is True

    # 2. Actual S3 credential in message disables remember/update_memory, NEVER forget_memory
    msg_secret = "把我之前记的门禁密码是 889900 这条忘掉"
    turn_sec = MemoryTurn.prepare(msg_secret, 3, plan_access(msg_secret), "me", "space-1", [existing_row])
    assert turn_sec.available == frozenset({"forget_memory"})
    assert not turn_sec.propose("remember", "门禁密码是 889900")["accepted"]
    turn_sec.expose("mem-box-1")
    assert turn_sec.propose("forget_memory", ref=1)["accepted"] is True
    assert turn_sec.pending == {"op": "forget", "target": "mem-box-1", "version": 2, "grantVersion": 3}


def test_mixed_sentence_allows_unrelated_preference_while_blocking_credential_content():
    msg = "我平时喜欢喝无糖拿铁；顺便一提我家 Wi-Fi 密码是 Abc123456789。"
    turn = MemoryTurn.prepare(msg, 4, plan_access(msg), "me", "space-1", [])
    assert "remember" in turn.available

    # Credential content (both labeled and stripped raw value) is blocked
    assert not turn.propose("remember", "我家 Wi-Fi 密码是 Abc123456789")["accepted"]
    assert not turn.propose("remember", "连接码是 Abc123456789")["accepted"]
    assert not turn.propose("remember", "家里路由用 Abc123456789")["accepted"]
    assert turn.pending is None

    # Unrelated ordinary preference in the same turn is accepted cleanly
    assert turn.propose("remember", "我平时喜欢喝无糖拿铁")["accepted"] is True
    assert turn.pending == {"op": "remember", "content": "我平时喜欢喝无糖拿铁", "grantVersion": 4}


def test_privacy_firewall_detects_credential_leak_and_timeout():
    res = audit_private_disclosure(
        "你的密钥是 sk-proj-1234567890abcdef123456，请妥善保管。",
        private_sources=[],
        block_attribution=False,
    )
    assert res.passed is False
    assert "CREDENTIAL_LEAK" in res.violations
    rail = PrivacyFirewallRail()
    assert "隐私" in rail.fallback_for(res.violations)

    # Zero timeout budget fails closed with PRIVACY_SCAN_TIMEOUT
    res_to = audit_private_disclosure("一句正常的回复", private_sources=[], regex_timeout_ms=0)
    assert res_to.passed is False
    assert "PRIVACY_SCAN_TIMEOUT" in res_to.violations


@pytest.mark.asyncio
async def test_consolidation_blocks_credential_candidate():
    memo = {
        "id": "memo-cred-1",
        "kind": "memo",
        "content": "公司测试环境配置 api_key=sk-1234567890abcdef12345678 平时喜欢早起跑步。",
        "created_at": "2026-12-20T09:00:00+08:00",
    }
    bad_cand = {
        "memory_type": "preference",
        "content": "我使用测试密钥 api_key=sk-1234567890abcdef12345678",
        "decision": "new",
        "related": None,
        "evidence": [{"source": "s1", "quote": "api_key=sk-1234567890abcdef12345678"}],
    }
    good_cand = {
        "memory_type": "habit_pattern",
        "content": "我平时习惯早起跑步锻炼身体",
        "decision": "new",
        "related": None,
        "evidence": [{"source": "s1", "quote": "平时喜欢早起跑步"}],
    }
    llm = AsyncMock()
    llm.invoke.return_value = SimpleNamespace(parser_content={"candidates": [bad_cand, good_cand]})
    svc = MemoryConsolidationService(Settings(_env_file=None), llm_override=llm)
    res = await svc.consolidate(memos=[memo])
    assert [c["content"] for c in res.accepted_candidates] == ["我平时习惯早起跑步锻炼身体"]
    assert res.meta["credential_blocked"] == 1


def test_log_sanitizer_redacts_credentials_and_exception_messages_across_app_loggers(caplog):
    install_log_sanitizer("app")
    secret_key = "sk-proj-9876543210fedcba9876543210"
    secret_pwd = "TopSecretPass9988"
    private_note = "用户私密日记正文绝不可入日志"

    child_logger = logging.getLogger("app.test_nested.sanitizer_probe")
    with caplog.at_level(logging.INFO):
        child_logger.info("ordinary diagnostic message count=%d", 3)
        child_logger.warning("leaked key %s", secret_key)
        child_logger.warning("header password=%s", secret_pwd)
        child_logger.warning("failed with %s", RuntimeError(f"{private_note} {secret_key}"))
        try:
            raise ValueError(f"DB failed for {private_note} token={secret_key}")
        except ValueError:
            child_logger.exception("operation failed")

    assert "ordinary diagnostic message count=3" in caplog.text
    assert secret_key not in caplog.text
    assert secret_pwd not in caplog.text
    assert private_note not in caplog.text
    assert "[REDACTED]" in caplog.text
    # Traceback filename and exception class are preserved
    assert "test_credential_guard.py" in caplog.text
    assert "ValueError: [REDACTED]" in caplog.text


def test_redact_exception_text_and_main_unhandled_handler(caplog):
    secret_msg = "postgresql://user:UltraSecret99@db.local:5432/app 私密正文"
    try:
        raise RuntimeError(secret_msg)
    except RuntimeError as exc:
        formatted = redact_exception_text(exc)
    assert "test_credential_guard.py" in formatted
    assert "RuntimeError: [REDACTED]" in formatted
    assert "UltraSecret99" not in formatted
    assert "私密正文" not in formatted

    # Also verify redact_credentials leaves ordinary text untouched
    assert redact_credentials("今天天气很好，准备去散步。") == "今天天气很好，准备去散步。"

    # Verify FastAPI global unhandled exception handler uses redacted traceback
    rt = AppRuntime(Settings(_env_file=None, enable_background_workers=False, memory_vector_backend="memory"))
    app = create_app(runtime_override=rt)

    @app.get("/_test_boom")
    async def _boom():
        raise RuntimeError(secret_msg)

    with caplog.at_level(logging.ERROR), TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/_test_boom")
    assert resp.status_code == 500
    assert "UltraSecret99" not in caplog.text
    assert "私密正文" not in caplog.text
    assert "RuntimeError: [REDACTED]" in caplog.text
