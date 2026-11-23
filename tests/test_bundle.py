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


class TestBundleDeduplication(unittest.TestCase):
    """Phase 12A: Test content-addressable deduplication and reference remapping."""

    def test_deduplicate_identical_items(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("DedupeTest"))
        bundle.add_item("Tree", "Model", {"scale": 1.0}, item_id="tree_1")
        bundle.add_item("Tree", "Model", {"scale": 1.0}, item_id="tree_2")
        bundle.add_item("Tree", "Model", {"scale": 1.0}, item_id="tree_3")

        self.assertEqual(len(bundle.items), 3)
        removed = bundle.deduplicate_items()
        self.assertEqual(removed, 2)
        self.assertEqual(len(bundle.items), 1)
        self.assertIn("tree_1", bundle.items)

    def test_deduplication_remaps_dependencies(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("DepRemap"))
        bundle.add_item("Stone", "Part", {"material": "Slate"}, item_id="stone_1")
        bundle.add_item("Stone", "Part", {"material": "Slate"}, item_id="stone_2")
        # Structure depending on stone_2 should be remapped to stone_1
        bundle.add_item("Monument", "Model", {}, dependencies=["stone_2"], item_id="monument_1")

        removed = bundle.deduplicate_items()
        self.assertEqual(removed, 1)
        self.assertEqual(len(bundle.items), 2)
        self.assertIn("stone_1", bundle.items)
        self.assertNotIn("stone_2", bundle.items)
        self.assertEqual(bundle.items["monument_1"].dependencies, ["stone_1"])

    def test_distinct_items_preserved(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("DistinctTest"))
        bundle.add_item("House", "Model", {"color": "red"}, item_id="house_red")
        bundle.add_item("House", "Model", {"color": "blue"}, item_id="house_blue")

        removed = bundle.deduplicate_items()
        self.assertEqual(removed, 0)
        self.assertEqual(len(bundle.items), 2)


class TestDependencyGraphResolution(unittest.TestCase):
    """Phase 12A: Test topological dependency resolution and deployment ordering."""

    def test_linear_dependency_chain(self):
        graph = bp.DependencyGraph()
        graph.add_node("root")
        graph.add_node("stem", ["root"])
        graph.add_node("leaf", ["stem"])

        order = graph.topological_sort()
        self.assertEqual(order, ["root", "stem", "leaf"])

    def test_diamond_dependency_graph(self):
        # A depends on nothing; B and C depend on A; D depends on B and C
        graph = bp.DependencyGraph()
        graph.add_node("node_a")
        graph.add_node("node_b", ["node_a"])
        graph.add_node("node_c", ["node_a"])
        graph.add_node("node_d", ["node_b", "node_c"])

        order = graph.topological_sort()
        self.assertEqual(order[0], "node_a")
        self.assertIn(order[1], ("node_b", "node_c"))
        self.assertIn(order[2], ("node_b", "node_c"))
        self.assertEqual(order[3], "node_d")

    def test_bundle_resolve_deployment_order(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("OrderTest"))
        bundle.add_item("Roof", "Part", dependencies=["wall_1", "wall_2"], item_id="roof_1")
        bundle.add_item("Wall1", "Part", dependencies=["foundation_1"], item_id="wall_1")
        bundle.add_item("Wall2", "Part", dependencies=["foundation_1"], item_id="wall_2")
        bundle.add_item("Foundation", "Part", item_id="foundation_1")

        order = bundle.resolve_deployment_order()
        self.assertEqual(order[0], "foundation_1")
        self.assertEqual(order[-1], "roof_1")


class TestCyclicDependencyHandling(unittest.TestCase):
    """Phase 12A: Test cycle detection, cycle breaking, and safe deployment."""

    def test_direct_cycle_detected(self):
        graph = bp.DependencyGraph()
        graph.add_node("item_a", ["item_b"])
        graph.add_node("item_b", ["item_a"])

        self.assertTrue(graph.has_cycles())
        with self.assertRaises(ValueError):
            graph.topological_sort()

        cycles = graph.detect_cycles()
        self.assertTrue(len(cycles) > 0)

    def test_cycle_breaking_allows_ordering(self):
        graph = bp.DependencyGraph()
        graph.add_node("part_1", ["part_2"])
        graph.add_node("part_2", ["part_3"])
        graph.add_node("part_3", ["part_1"])

        self.assertTrue(graph.has_cycles())
        severed = graph.break_cycles()
        self.assertTrue(len(severed) > 0)
        self.assertFalse(graph.has_cycles())

        order = graph.topological_sort()
        self.assertEqual(len(order), 3)

    def test_bundle_safe_deployment_order(self):
        bundle = bp.AssetBundle(bp.BundleMetadata("CycleBundle"))
        bundle.add_item("PortalA", "Model", dependencies=["portal_b"], item_id="portal_a")
        bundle.add_item("PortalB", "Model", dependencies=["portal_a"], item_id="portal_b")

        order, severed = bundle.resolve_safe_deployment_order()
        self.assertEqual(len(order), 2)
        self.assertTrue(len(severed) >= 1)


if __name__ == "__main__":
    unittest.main()
