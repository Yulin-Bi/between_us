"""Run with python3 -m unittest discover -s scripts/tests on the Linux publisher."""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == "posix", "the publisher uses flock")
class WebReleaseTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("publisher", Path(__file__).parents[1] / "publish-web.py")
        self.pub = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.pub)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "site"
        self.build = self.root.with_name("upload")
        assets = self.build / "assets"
        assets.mkdir(parents=True)
        self.name = "app-abCd9_81.js"
        self.js = assets / self.name
        self.source = b'console.log("hello");' * 200
        self.js.write_bytes(self.source)
        (assets / (self.name + ".gz")).write_bytes(b"untrusted")
        (assets / "small-1234abcd.css").write_bytes(b"body{}")
        (assets / "large-1234abcd.webp").write_bytes(self.source)
        (self.build / "index.html").write_text(f'<script type="module" src="/assets/{self.name}"></script>')
        manifest = self.build / self.pub.MANIFEST
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({"index": {"file": "assets/" + self.name}}))
        self.pub.deploy(self.root, "publish", "v1", self.build)
        self.assets = self.root / ".immutable/assets"
        self.gz = self.assets / (self.name + ".gz")
        self.br = self.assets / (self.name + ".br")

    def test_originals_reuse_repair_and_rollback(self):
        self.assertEqual((self.assets / self.name).read_bytes(), self.source)
        self.assertEqual(gzip.decompress(self.gz.read_bytes()), self.source)
        if self.pub.brotli:
            self.assertEqual(self.pub.brotli.decompress(self.br.read_bytes()), self.source)
        self.assertFalse((self.assets / "small-1234abcd.css.gz").exists())
        self.assertFalse((self.assets / "large-1234abcd.webp.gz").exists())
        inode = self.gz.stat().st_ino
        self.pub.deploy(self.root, "publish", "v2", self.build)
        self.assertEqual(self.gz.stat().st_ino, inode)
        self.gz.write_bytes(b"invalid")
        self.br.write_bytes(b"invalid")
        with patch.object(self.pub, "brotli", None):
            self.pub.deploy(self.root, "rollback", "v1", None)
        self.assertEqual(gzip.decompress(self.gz.read_bytes()), self.source)
        self.assertFalse(self.br.exists())
        self.assertEqual((self.root / ".current").resolve().name, "v1")

    def test_collision_preserves_active_entry_and_variants(self):
        self.js.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "different content"):
            self.pub.deploy(self.root, "publish", "v2", self.build)
        self.assertEqual((self.root / ".current").resolve().name, "v1")
        self.assertEqual(gzip.decompress(self.gz.read_bytes()), self.source)
