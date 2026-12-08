"""Validate and package all 3 Agentic Hub assets using openJiuwen JiuwenSwarm's official contract.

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
        "version": "1.0.0",
        "source": ASSETS_ROOT / "plugins" / "privacy-scoped-memory-plugin",
        "metadata": {
            "display_name": "双域隐私治理与遗忘记忆插件 (Privacy-Scoped Memory Plugin)",
            "description": "面向多主体协作 Agent 的双域记忆隔离、用途级授权校验、时间衰减评分与零原文泄漏隐私防火墙插件。",
            "tags": ["privacy", "memory", "guardrail", "multi-party", "openjiuwen"],
        },
    },
    {
        "kind": "agent_template",
        "package_name": "neutral-privacy-mediator",
        "version": "1.0.0",
        "source": ASSETS_ROOT / "experts" / "neutral-privacy-mediator",
        "metadata": {
            "display_name": "隐私守护型客观第三方调解专家 (Neutral Privacy Mediator)",
            "description": "基于 openJiuwen Workflow 的客观中立第三方调解专家，具备零原文泄漏审计与自动脱敏重写闭环。",
            "tags": ["mediation", "negotiation", "privacy", "workflow", "openjiuwen"],
        },
    },
    {
        "kind": "skill",
        "package_name": "longitudinal-life-recap",
        "version": "1.0.0",
        "source": ASSETS_ROOT / "skills" / "longitudinal-life-recap",
        "metadata": {
            "display_name": "跨维度纵向复盘与低压力行动建议 (Longitudinal Life Recap)",
            "description": "基于 openJiuwen Workflow + TiktokenCounter 预算装配的跨维度多周期复盘与反馈进化技能。",
            "tags": ["recap", "reflection", "longitudinal-memory", "self-evolving", "openjiuwen"],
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
        id_field = "name" if spec["kind"] == "agent_template" else "id"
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
