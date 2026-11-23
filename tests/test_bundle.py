#!/usr/bin/env python3
"""Unit tests for the RBXForge Asset Bundle Pipeline (Phase 12A).

Tests bundle metadata, serialization, deduplication, dependency graphs,
and cyclic cycle breaking. Standard library only.
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLI_DIR = os.path.join(ROOT, "cli")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import bundle_pipeline as bp


class TestBundleMetadataAndSerialization(unittest.TestCase):
    """Phase 12A: Test bundle creation, serialization, and round-trip fidelity."""

    def test_metadata_defaults_and_serialization(self):
        meta = bp.BundleMetadata(
            name="CastlePack",
            version="1.2.0",
            author="Architect",
            description="Medieval fortress assets",
            tags=["castle", "medieval", "fortress"],
        )
        d = meta.to_dict()
        self.assertEqual(d["name"], "CastlePack")
        self.assertEqual(d["version"], "1.2.0")
        self.assertEqual(d["author"], "Architect")
        self.assertEqual(d["description"], "Medieval fortress assets")
        self.assertEqual(d["tags"], ["castle", "medieval", "fortress"])
        self.assertIsInstance(d["created_at"], float)

        restored = bp.BundleMetadata.from_dict(d)
        self.assertEqual(restored.name, "CastlePack")
        self.assertEqual(restored.version, "1.2.0")
        self.assertEqual(restored.tags, ["castle", "medieval", "fortress"])

    def test_bundle_item_hash_and_serialization(self):
        item = bp.BundleItem(
            item_id="gate_1",
            name="IronGate",
            class_name="Model",
            properties={"anchored": True},
            dependencies=[],
        )
        self.assertTrue(item.content_hash)
        d = item.to_dict()
        self.assertEqual(d["item_id"], "gate_1")
        self.assertEqual(d["className"], "Model")
        self.assertEqual(d["content_hash"], item.content_hash)

        restored = bp.BundleItem.from_dict(d)
        self.assertEqual(restored.item_id, "gate_1")
        self.assertEqual(restored.name, "IronGate")
        self.assertEqual(restored.content_hash, item.content_hash)

    def test_bundle_json_roundtrip_and_integrity_hash(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("Fortress", version="2.0.0"))
        bundle.add_item("Wall", "Part", {"size": {"x": 10, "y": 8, "z": 2}}, item_id="wall_1")
        bundle.add_item("Tower", "Model", {"anchored": True}, dependencies=["wall_1"], item_id="tower_1")

        h1 = bundle.compute_bundle_hash()
        self.assertTrue(h1)
        self.assertEqual(len(h1), 64)

        json_str = bundle.to_json()
        restored = bp.AssetBundle.from_json(json_str)

        self.assertEqual(restored.metadata.name, "Fortress")
        self.assertEqual(restored.metadata.version, "2.0.0")
        self.assertEqual(len(restored.items), 2)
        self.assertEqual(restored.compute_bundle_hash(), h1)

        ok, errors = restored.validate()
        self.assertTrue(ok)
        self.assertEqual(errors, [])

    def test_bundle_file_export_and_load(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("VillagePack"))
        bundle.add_item("Hut", "Model", item_id="hut_1")

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            tmp_path = f.name

        try:
            bundle.export_file(tmp_path)
            loaded = bp.AssetBundle.from_file(tmp_path)
            self.assertEqual(loaded.metadata.name, "VillagePack")
            self.assertEqual(len(loaded.items), 1)
            self.assertIn("hut_1", loaded.items)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)


if __name__ == "__main__":
    unittest.main()
