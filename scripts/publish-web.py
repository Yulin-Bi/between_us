#!/usr/bin/env python3
"""Publish an uploaded Vite build or switch back to a retained release on Linux."""

import argparse
import fcntl
import filecmp
import gzip
import json
import os
import re
import shutil
import sys
import tempfile
import zlib
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

try:
    import brotli
except ModuleNotFoundError:
    brotli = None  # gzip and Caddy's dynamic encoder remain available on a fresh host.

RELEASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
# Must match the hashed asset route in agent-server/Caddyfile.
HASHED_ASSET = re.compile(r"[^/]+-[A-Za-z0-9_-]{8}\.[A-Za-z0-9]+")
INTERNAL_NAMES = {".releases", ".current", ".immutable", ".deploy.lock"}
MANIFEST = Path(".vite/manifest.json")


class BuildIndex(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.has_module = False
        self.assets: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "script" and values.get("type") == "module":
            url = values.get("src")
            if url:
                self.has_module = True
        elif tag == "link" and values.get("rel") in {"stylesheet", "modulepreload"}:
            url = values.get("href")
        else:
            return
        if url:
            asset = urlsplit(url)
            if not asset.scheme and not asset.netloc:
                self.assets.add(asset.path.lstrip("/"))


def require_file(site: Path, relative: str) -> None:
    path = PurePosixPath(relative)
    if path.is_absolute() or ".." in path.parts or not (site / path).is_file():
        raise ValueError(f"Build file missing or invalid: {relative}")


def validate_build(site: Path, *, require_manifest: bool) -> None:
    index = BuildIndex()
    index.feed((site / "index.html").read_text(encoding="utf-8"))
    if not index.has_module or not index.assets:
        raise ValueError("index.html does not reference the Vite build")
    for asset in sorted(index.assets):
        require_file(site, asset)

    if require_manifest:
        entries = json.loads((site / MANIFEST).read_text(encoding="utf-8"))
        if not entries:
            raise ValueError("Empty Vite build manifest")
        for entry in entries.values():
            for asset in (entry["file"], *entry.get("css", []), *entry.get("assets", [])):
                require_file(site, asset)
            for imported in (*entry.get("imports", []), *entry.get("dynamicImports", [])):
                if imported not in entries:
                    raise ValueError(f"Missing Vite manifest entry: {imported}")
        (site / MANIFEST).unlink()
        try:
            (site / MANIFEST).parent.rmdir()
        except OSError:
            pass


def copy_build(source: Path, site: Path, *, bootstrap: bool) -> None:
    def ignore(directory: str, names: list[str]) -> list[str]:
        if bootstrap and Path(directory) == source:
            return [name for name in names if name in INTERNAL_NAMES]
        return []

    # Copy links as links so validation can reject them without following them.
    shutil.copytree(source, site, symlinks=True, ignore=ignore)
    for path in site.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected link in build: {path.relative_to(site)}")
    validate_build(site, require_manifest=not bootstrap)


def precompress(path: Path, staging: Path) -> None:
    """Generate variants from the verified immutable file, never trust uploaded sidecars."""
    if path.suffix not in {".js", ".css"} or path.stat().st_size < 1024:
        return
    source = path.read_bytes()
    for ext in ("gz", "br"):
        variant = path.with_name(f"{path.name}.{ext}")
        if ext == "br" and brotli is None:
            # Without a decoder we cannot verify an existing variant.
            variant.unlink(missing_ok=True)
            continue
        if variant.is_file():
            decode_errors = (OSError, EOFError, zlib.error) if ext == "gz" else (brotli.error,)
            try:
                decoded = gzip.decompress(variant.read_bytes()) if ext == "gz" else brotli.decompress(variant.read_bytes())
            except decode_errors:
                # An invalid cached variant is safe to replace using the original.
                decoded = None
            if decoded == source:
                continue
        encoded = (gzip.compress(source, compresslevel=9, mtime=0)
                   if ext == "gz" else brotli.compress(source, quality=9))
        if len(encoded) >= len(source):
            variant.unlink(missing_ok=True)
            continue
        temporary = staging / "variant"
        temporary.write_bytes(encoded)
        os.replace(temporary, variant)


def retain_hashed_assets(site: Path, shared: Path, staging: Path) -> None:
    assets_dir = site / "assets"
    if not assets_dir.is_dir():
        return
    shared.mkdir(parents=True, exist_ok=True)
    for path in assets_dir.iterdir():
        if not path.is_file() or not HASHED_ASSET.fullmatch(path.name):
            continue
        target = shared / path.name
        if target.exists():
            if not filecmp.cmp(path, target, shallow=False):
                raise ValueError(f"Hashed asset already exists with different content: {path.name}")
        else:
            temporary = staging / "asset"
            shutil.copyfile(path, temporary)
            os.replace(temporary, target)
        precompress(target, staging)


def activate(root: Path, release: Path, staging: Path) -> None:
    pointer = staging / "current"
    pointer.symlink_to(release.relative_to(root), target_is_directory=True)
    os.replace(pointer, root / ".current")


def deploy(root: Path, command: str, release_id: str, source: Path | None) -> None:
    if not RELEASE_ID.fullmatch(release_id):
        raise ValueError("Invalid release ID")
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        releases = root / ".releases"
        release = releases / release_id
        releases.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=releases) as directory:
            staging = Path(directory)
            if command == "rollback":
                validate_build(release, require_manifest=False)
                retain_hashed_assets(release, root / ".immutable/assets", staging)
            else:
                bootstrap = command == "bootstrap"
                if bootstrap and (root / ".current").is_symlink():
                    raise ValueError("Web releases are already initialized")
                if release.exists():
                    raise ValueError(f"Release ID already exists: {release_id}")
                build = root if bootstrap else source
                if build is None or (not bootstrap and (
                    build.is_relative_to(root) or root.is_relative_to(build)
                )):
                    raise ValueError("Upload the build to a directory outside the Web root")
                site = staging / "site"
                copy_build(build, site, bootstrap=bootstrap)
                retain_hashed_assets(site, root / ".immutable/assets", staging)
                site.rename(release)
            activate(root, release, staging)
    print(f"Active Web release: {release_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / "zhijian/web")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("bootstrap", "publish", "rollback"):
        subparser = commands.add_parser(command)
        subparser.add_argument("release_id")
        if command == "publish":
            subparser.add_argument("source", type=Path)
    args = parser.parse_args()
    source = getattr(args, "source", None)
    try:
        deploy(args.root.resolve(), args.command, args.release_id, source.resolve() if source else None)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Web release failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
