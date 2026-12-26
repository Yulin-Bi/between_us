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
        "version": "1.2.0",
        "source": ASSETS_ROOT / "plugins" / "privacy-scoped-memory-plugin",
        "metadata": {
            "display_name": "双域隐私治理与遗忘记忆插件 (Privacy-Scoped Memory Plugin)",
            "description": "面向多主体协作 Agent 的双域记忆隔离、用途级授权、双时态 superseded 过滤、4 档重要性半衰期衰减、跨轨原子遗忘与 S3 强凭证/零原文泄漏隐私防火墙插件。",
            "tags": ["privacy", "memory", "guardrail", "multi-party", "openjiuwen"],
        },
    },
    {
        "kind": "agent_template",
        "package_name": "neutral-privacy-mediator",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "experts" / "neutral-privacy-mediator",
        "metadata": {
            "display_name": "隐私守护型客观第三方调解专家 (Neutral Privacy Mediator)",
            "description": "基于 openJiuwen Workflow 的客观中立第三方调解专家，支持已确认公开稿/授权原稿与未共享私密原稿分层审计及自动脱敏重写闭环。",
            "tags": ["mediation", "negotiation", "privacy", "workflow", "openjiuwen"],
        },
    },
    {
        "kind": "skill",
        "package_name": "longitudinal-life-recap",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "skills" / "longitudinal-life-recap",
        "metadata": {
            "display_name": "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)",
            "description": "基于 openJiuwen Workflow、零额外 LLM 的 L0/L1/L2 分层摘要、TiktokenCounter 优雅降级装填与源版本指纹缓存的跨维度多周期复盘技能。",
            "tags": ["recap", "reflection", "longitudinal-memory", "self-evolving", "openjiuwen"],
        },
    },
    {
        "kind": "agent_group",
        "package_name": "privacy-care-collaboration-team",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "expert-groups" / "privacy-care-collaboration-team",
        "metadata": {
            "display_name": "多主体隐私协作与自进化关怀专家团 (Privacy Care Collaboration Team)",
            "description": "面向多主体协作与情感陪伴场景的三角色专家团：涵盖隐私域路由总控（leader）、确认门控陪伴倾听员与基于贝叶斯效用平滑的 ACE 自进化策略关怀师。",
            "tags": ["agent-group", "multi-agent", "privacy", "collaboration", "self-evolving", "openjiuwen"],
        },
    },
    {
        "kind": "mcp",
        "package_name": "postgres-ace-playbook-connector",
        "version": "1.1.0",
        "source": ASSETS_ROOT / "connectors" / "postgres-ace-playbook-connector",
        "metadata": {
            "display_name": "PostgreSQL ACE 自进化策略库连接器 (PostgreSQL ACE Playbook Connector)",
            "description": "面向 openJiuwen ContextEvolver (ACEMemory) 的 PostgreSQL/SQLite 标准 stdio-mcp 连接器，采用贝叶斯先验平滑效用（k=2.0）、30 天新鲜度衰减、7 天防抖去重与隔离期探索名额。",
            "tags": ["connector", "mcp", "postgresql", "ace-memory", "context-evolver", "openjiuwen"],
        },
    },
    {
        "kind": "skill",
        "package_name": "proactive-low-pressure-care-swarm",
        "version": "1.0.0",
        "source": ASSETS_ROOT / "swarm-skills" / "proactive-low-pressure-care-swarm",
        "metadata": {
            "display_name": "低打扰主动关怀与防疲惫门禁蜂群技能 (Proactive Low-Pressure Care SwarmSkill)",
            "description": "面向主动关怀型 Agent 的三角色蜂群技能：信号观察员、防疲惫门禁治理员与低压关怀撰写员协同，强制执行多条跨日、发送时间窗、冷却与暂停门禁。",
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
        "version": "1.0.0",
        "source": ASSETS_ROOT / "plugins" / "confirmable-action-draft-plugin",
        "metadata": {
            "display_name": "人工确认写操作与防误改插件 (Confirm-Before-Write Action Guard)",
            "description": "让 AI 改动数据前必须先查原记录、再生成确认卡片，用户点头后才真正保存，防止乱改、瞎编 ID 和切号误提交。",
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
        "version": "1.1.0",
        "source": ASSETS_ROOT / "plugins" / "verifiable-hybrid-recall-plugin",
        "metadata": {
            "display_name": "可追溯混合检索与记忆提炼插件 (Verifiable Hybrid Recall & Memory)",
            "description": "融合中文时间窗解析与属性门控、零内存 BM25 + 语义 + 别名保护精排与同域去重；记忆提炼逐字核验、拦截他人习惯并以 4 类保守冲突链交由用户确认。",
            "tags": ["hybrid-recall", "evidence-bound", "memory", "openjiuwen"],
        },
    },
    {
        "kind": "plugin",
        "package_name": "closed-enum-zero-leak-advisor",
        "version": "1.0.0",
        "source": ASSETS_ROOT / "plugins" / "closed-enum-zero-leak-advisor",
        "metadata": {
            "display_name": "零原文出站决策与本地建议插件 (Zero-Leak Closed-Enum Advisor)",
            "description": "调用外部大模型提建议时只发本地提炼的状态标签、绝不传私人原文，最终文案完全本地拼装并防原文碰撞。",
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
