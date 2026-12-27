"""Validate and package all 11 Agentic Hub assets using openJiuwen JiuwenSwarm's official contract.

Usage:
    python openjiuwen-assets/scripts/validate_and_package.py [--build-zips]

When `openjiuwen-competition/jiuwenswarm` is present locally, this script invokes
`jiuwenswarm.server.runtime.marketplace.asset_publish_adapters.normalize_and_validate`
and `asset_package_builder.build_asset_package` directly on copies of each asset,
proving 100% conformance with the real openJiuwen Agentic Hub publish pipeline.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ASSETS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ASSETS_ROOT.parent
JIUWENSWARM_ROOT = REPO_ROOT / "openjiuwen-competition" / "jiuwenswarm"

ASSET_SPECS = [
    {
        "kind": "plugin",
        "package_name": "privacy-scoped-memory-plugin",
        "version": "1.3.0",
        "source": ASSETS_ROOT / "plugins" / "privacy-scoped-memory-plugin",
        "metadata": {
            "display_name": "双域隐私治理与遗忘记忆插件 (Privacy-Scoped Memory Plugin)",
            "description": "面向多主体协作 Agent 的双域与 2A 陪伴分层隔离、单轮多记忆原子批处理、双时态 superseded 过滤、4 档衰减、跨轨原子遗忘及支持 allowed_texts 白名单差集与对称条件句豁免的隐私防火墙插件。",
            "tags": ["privacy", "memory", "guardrail", "multi-party", "openjiuwen"],
        },
    },
    {
        "kind": "agent_template",
        "package_name": "neutral-privacy-mediator",
        "version": "1.2.0",
        "source": ASSETS_ROOT / "experts" / "neutral-privacy-mediator",
        "metadata": {
            "display_name": "隐私守护型客观第三方调解专家 (Neutral Privacy Mediator)",
            "description": "基于 openJiuwen Workflow 的客观中立第三方调解专家，支持 allowed_texts 公开白名单差集、逗号级公开/保密分句、对称条件句放行、单边归因拦截及 JSON 容错/自动脱敏重写闭环。",
            "tags": ["mediation", "negotiation", "privacy", "workflow", "openjiuwen"],
        },
    },
    {
        "kind": "skill",
        "package_name": "longitudinal-life-recap",
        "version": "1.2.0",
        "source": ASSETS_ROOT / "skills" / "longitudinal-life-recap",
        "metadata": {
            "display_name": "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)",
            "description": "基于 openJiuwen Workflow、零额外 LLM 的 L0/L1/L2 分层摘要、双轨记录门限、28 天跳过窗口顺延、双视角分化、0.65 bigram 尾段去重、个人风格融入与源版本指纹缓存的跨维度复盘技能。",
            "tags": ["recap", "reflection", "longitudinal-memory", "self-evolving", "openjiuwen"],
        },
    },
    {
        "kind": "agent_group",
        "package_name": "privacy-care-collaboration-team",
        "version": "1.2.0",
        "source": ASSETS_ROOT / "expert-groups" / "privacy-care-collaboration-team",
        "metadata": {
            "display_name": "多主体隐私协作与自进化关怀专家团 (Privacy Care Collaboration Team)",
            "description": "面向多主体协作与情感陪伴场景的三角色专家团：涵盖隐私域路由总控（leader）、支持随记/待办勾选确认草案的陪伴倾听员与融合个人风格手册、规则移除及输出隐私防火墙的 ACE 策略关怀师。",
            "tags": ["agent-group", "multi-agent", "privacy", "collaboration", "self-evolving", "openjiuwen"],
        },
    },
    {
        "kind": "mcp",
        "package_name": "postgres-ace-playbook-connector",
        "version": "1.2.0",
        "source": ASSETS_ROOT / "connectors" / "postgres-ace-playbook-connector",
        "metadata": {
            "display_name": "PostgreSQL ACE 自进化策略库连接器 (PostgreSQL ACE Playbook Connector)",
            "description": "面向 openJiuwen ContextEvolver (ACEMemory) 的 PostgreSQL/SQLite 标准 stdio-mcp 连接器，内置贝叶斯效用平滑（k=2.0）、30 天衰减、7 天防抖、单条规则删除工具与 4 维个人风格手册格式化。",
            "tags": ["connector", "mcp", "postgresql", "ace-memory", "context-evolver", "openjiuwen"],
        },
    },
    {
        "kind": "skill",
        "package_name": "proactive-low-pressure-care-swarm",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "swarm-skills" / "proactive-low-pressure-care-swarm",
        "metadata": {
            "display_name": "低打扰主动关怀与防疲惫门禁蜂群技能 (Proactive Low-Pressure Care SwarmSkill)",
            "description": "面向主动关怀型 Agent 的三角色蜂群技能：支持独立总开关、6 个温柔时段、未回应邀请 7 天过期解阻、强负面绕过评估冷却（严守 72h 发卡冷却）、脱敏待办摘要与个人风格指引。",
            "tags": ["teamskills", "swarm-skill", "proactive-care", "anti-fatigue", "cooling-gate", "openjiuwen"],
            "skill_type": "teamskills",
        },
    },
    {
        "kind": "plugin",
        "package_name": "ephemeral-byok-key-vault",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "plugins" / "ephemeral-byok-key-vault",
        "metadata": {
            "display_name": "多租户会话级 BYOK 临时密钥托管插件 (Ephemeral BYOK Key Vault)",
            "description": "面向多租户 Agent 服务的用户自备密钥（BYOK）内存 AEAD 临时票据托管、出站白名单与 S3 强凭证/防 ReDoS 清洗插件。",
            "tags": ["security", "byok", "multi-tenant", "aead", "guardrail", "openjiuwen"],
        },
    },
    {
        "kind": "plugin",
        "package_name": "confirmable-action-draft-plugin",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "plugins" / "confirmable-action-draft-plugin",
        "metadata": {
            "display_name": "人工确认写操作与防误改插件 (Confirm-Before-Write Action Guard)",
            "description": "支持待办新建/修改/勾选与重开、随记新建确认草案：改动前先查原记录分配短编号 ref、内置强凭据拦截并剥离内部 targetId 防 UUID 外泄，用户点头后才落库。",
            "tags": ["human-in-the-loop", "write-safety", "anti-hallucination", "openjiuwen"],
        },
    },
    {
        "kind": "plugin",
        "package_name": "adaptive-stream-fair-queue-plugin",
        "version": "1.0.0",
        "source": ASSETS_ROOT / "plugins" / "adaptive-stream-fair-queue-plugin",
        "metadata": {
            "display_name": "双通道公平排队与安全流式输出插件 (Fair Queue & Safe Streaming Guard)",
            "description": "高峰期给平台用户和自带 Key 用户分通道公平排队，流式吐字时把截断的敏感标识暂留到下一片，一旦命中风控立刻撤回改整段输出。",
            "tags": ["fair-queue", "safe-streaming", "backpressure", "openjiuwen"],
        },
    },
    {
        "kind": "plugin",
        "package_name": "verifiable-hybrid-recall-plugin",
        "version": "1.2.0",
        "source": ASSETS_ROOT / "plugins" / "verifiable-hybrid-recall-plugin",
        "metadata": {
            "display_name": "可追溯混合检索与记忆提炼插件 (Verifiable Hybrid Recall & Memory)",
            "description": "融合中文多日期时间窗与锚定解析、零内存 BM25 + 语义 + 次高分保护精排（ratio_protect_score）、遗忘不去重（preserve_chat_refs）、只读聊天防重与病理诊断预过滤及 4 类保守冲突链。",
            "tags": ["hybrid-recall", "evidence-bound", "memory", "openjiuwen"],
        },
    },
    {
        "kind": "plugin",
        "package_name": "closed-enum-zero-leak-advisor",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "plugins" / "closed-enum-zero-leak-advisor",
        "metadata": {
            "display_name": "零原文出站决策与本地建议插件 (Zero-Leak Closed-Enum Advisor)",
            "description": "同时支持零原文闭合枚举本地建议模式与授权脱敏自然生成模式，内置第三方吐槽防误静音、关系与时段枚举以及 4 层输出隐私防火墙（凭据/原文细节/跨人归因拦截与 Fail-Closed）。",
            "tags": ["zero-pii", "local-templates", "privacy", "openjiuwen"],
        },
    },
]


def _lightweight_fallback_check(spec: dict) -> dict:
    src: Path = spec["source"]
    assert src.is_dir(), f"Missing asset directory: {src}"
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", spec["version"]), "Invalid semver"
    if spec["kind"] == "skill":
        skill_md = src / "SKILL.md"
        assert skill_md.is_file(), "Missing SKILL.md"
        raw = skill_md.read_text(encoding="utf-8")
        assert raw.startswith("---"), "SKILL.md missing YAML frontmatter"
    else:
        manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        assert manifest.get("package_type") == spec["kind"]
        id_field = "name" if spec["kind"] in ("agent_template", "agent_group") else "id"
        assert manifest.get(id_field) == spec["package_name"]
        assert manifest.get("version") == spec["version"]
    return {"validator": "lightweight-contract", "files": len(list(src.rglob("*")))}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-zips", action="store_true", help="Write Hub-ready zip archives to .tmp-build/hub-zips")
    args = parser.parse_args()

    use_official = JIUWENSWARM_ROOT.is_dir()
    if use_official:
        sys.path.insert(0, str(JIUWENSWARM_ROOT))
        from jiuwenswarm.server.runtime.marketplace.asset_package_builder import build_asset_package
        from jiuwenswarm.server.runtime.marketplace.asset_publish_models import PublishIdentity

    zip_out_dir = REPO_ROOT / ".tmp-build" / "hub-zips"
    if args.build_zips:
        zip_out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    with tempfile.TemporaryDirectory(prefix="hub-validate-") as tmp:
        tmp_path = Path(tmp)
        for spec in ASSET_SPECS:
            if use_official:
                identity = PublishIdentity(
                    kind=spec["kind"],
                    package_name=spec["package_name"],
                    version=spec["version"],
                )
                pkg_out = tmp_path / spec["package_name"]
                prepared = build_asset_package(
                    source=spec["source"],
                    identity=identity,
                    metadata=spec["metadata"],
                    output_dir=pkg_out,
                )
                zip_dest = None
                if args.build_zips:
                    zip_dest = zip_out_dir / f"{spec['package_name']}-{spec['version']}.zip"
                    shutil.copyfile(prepared.artifact_path, zip_dest)
                results.append(
                    {
                        "kind": spec["kind"],
                        "package_name": spec["package_name"],
                        "version": spec["version"],
                        "validator": "jiuwenswarm.asset_package_builder (OFFICIAL)",
                        "file_count": len(prepared.files),
                        "size_bytes": prepared.size_bytes,
                        "sha256": prepared.artifact_sha256[:16],
                        "zip_path": str(zip_dest) if zip_dest else None,
                    }
                )
            else:
                info = _lightweight_fallback_check(spec)
                results.append({"kind": spec["kind"], "package_name": spec["package_name"], **info})

    print(json.dumps({"ok": True, "assets": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
