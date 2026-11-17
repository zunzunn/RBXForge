"""Phase 11A unit tests: Package Manifest and Serialization Engine.

Verifies package hierarchy serialization, SHA-256 integrity verification,
schema conformance checks, and import conflict resolution strategies.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from cli.package_manifest import (
    PackageInstance,
    PackageManifest,
    serialize_tree,
    compute_integrity_hash,
    verify_integrity_hash,
    validate_manifest,
    resolve_import_plan,
)


class TestPackageSerialization(unittest.TestCase):
    def test_package_instance_serialization(self):
        inst = PackageInstance(
            name="MainBuilding",
            class_name="Model",
            properties={"primary_part": "Roof"},
            children=[
                PackageInstance(name="Roof", class_name="Part", properties={"anchored": True}),
                PackageInstance(
                    name="Controller",
                    class_name="Script",
                    source="print('hello')",
                ),
            ],
        )
        d = inst.to_dict()
        self.assertEqual(d["name"], "MainBuilding")
        self.assertEqual(d["className"], "Model")
        self.assertEqual(len(d["children"]), 2)
        self.assertEqual(d["children"][1]["source"], "print('hello')")

        restored = PackageInstance.from_dict(d)
        self.assertEqual(restored.name, "MainBuilding")
        self.assertEqual(restored.children[1].source, "print('hello')")

    def test_serialize_tree_normalization(self):
        raw_tree = {
            "name": "Arena",
            "className": "Folder",
            "path": "Workspace/Arena",
            "parent": "Workspace",
            "properties": {
                "temp": True,
                "position": {"x": 1.123456, "y": 2.0, "z": 3.999999},
            },
            "children": [
                {
                    "name": "Floor",
                    "className": "Part",
                    "path": "Workspace/Arena/Floor",
                    "anchored": True,
                }
            ],
        }
        manifest = serialize_tree(raw_tree, name="ArenaPackage", description="Battle arena")
        self.assertEqual(manifest.name, "ArenaPackage")
        self.assertEqual(manifest.description, "Battle arena")
        self.assertEqual(len(manifest.root_instances), 1)

        root = manifest.root_instances[0]
        self.assertEqual(root.name, "Arena")
        # Transient properties must be filtered out
        self.assertNotIn("temp", root.properties)
        self.assertNotIn("path", root.properties)
        self.assertNotIn("parent", root.properties)
        # Position float rounding
        pos = root.properties["position"]
        self.assertEqual(pos["x"], 1.1235)

        child = root.children[0]
        self.assertEqual(child.name, "Floor")
        self.assertTrue(child.properties.get("anchored"))

    def test_script_source_extraction(self):
        script_node = {
            "name": "DoorHandler",
            "className": "Script",
            "source": "local TweenService = game:GetService('TweenService')",
        }
        manifest = serialize_tree([script_node], name="Scripts")
        self.assertEqual(len(manifest.root_instances), 1)
        root = manifest.root_instances[0]
        self.assertEqual(root.source, "local TweenService = game:GetService('TweenService')")


class TestPackageIntegrityHashing(unittest.TestCase):
    def test_hash_generation_and_verification(self):
        nodes = [{"name": "P1", "className": "Part", "properties": {"anchored": True}}]
        manifest = serialize_tree(nodes, name="SecurePackage")
        self.assertIsNotNone(manifest.integrity_hash)
        self.assertEqual(len(manifest.integrity_hash), 64)
        self.assertTrue(verify_integrity_hash(manifest))

    def test_tampered_payload_hash_rejection(self):
        nodes = [{"name": "P1", "className": "Part", "properties": {"anchored": True}}]
        manifest = serialize_tree(nodes, name="SecurePackage")
        self.assertTrue(verify_integrity_hash(manifest))

        # Tamper with an instance property
        manifest.root_instances[0].properties["anchored"] = False
        self.assertFalse(verify_integrity_hash(manifest))

    def test_deterministic_hashing(self):
        node_a = {"name": "TestPart", "className": "Part", "properties": {"b": 2, "a": 1}}
        node_b = {"name": "TestPart", "className": "Part", "properties": {"a": 1, "b": 2}}
        manifest_a = serialize_tree([node_a], name="DeterministicTest")
        manifest_b = serialize_tree([node_b], name="DeterministicTest")
        self.assertEqual(manifest_a.integrity_hash, manifest_b.integrity_hash)


class TestPackageValidation(unittest.TestCase):
    def test_valid_manifest_passes(self):
        nodes = [{"name": "SpawnLocation", "className": "SpawnLocation", "properties": {"neutral": True}}]
        manifest = serialize_tree(nodes, name="SpawnPack")
        res = validate_manifest(manifest)
        self.assertTrue(res["valid"])
        self.assertEqual(len(res["errors"]), 0)

    def test_missing_required_fields_rejected(self):
        # Empty dict
        res = validate_manifest({})
        self.assertFalse(res["valid"])
        self.assertTrue(any("name" in e for e in res["errors"]))
        self.assertTrue(any("version" in e for e in res["errors"]))

    def test_incompatible_major_version_rejected(self):
        manifest_data = {
            "name": "FuturePack",
            "version": "9.0.0",
            "roots": [{"name": "P1", "className": "Part"}],
        }
        res = validate_manifest(manifest_data)
        self.assertFalse(res["valid"])
        self.assertTrue(any("major version" in e for e in res["errors"]))

    def test_tampered_hash_fails_validation(self):
        nodes = [{"name": "P1", "className": "Part"}]
        manifest = serialize_tree(nodes, name="TamperTest")
        d = manifest.to_dict()
        d["integrity_hash"] = "0" * 64
        res = validate_manifest(d)
        self.assertFalse(res["valid"])
        self.assertTrue(any("Integrity hash mismatch" in e for e in res["errors"]))


class TestPackageConflictResolution(unittest.TestCase):
    def test_conflict_strategy_rename(self):
        nodes = [
            {"name": "Coin", "className": "Part"},
            {"name": "Gem", "className": "Part"},
        ]
        manifest = serialize_tree(nodes, name="Drops")
        plan = resolve_import_plan(
            manifest,
            target_container_path="Workspace/Items",
            existing_names=["Coin", "Coin_1"],
            conflict_strategy="rename",
        )
        self.assertEqual(plan["total_roots"], 2)
        actions = plan["actions"]
        # Coin should be renamed to Coin_2 since Coin and Coin_1 exist
        self.assertEqual(actions[0]["action"], "rename")
        self.assertEqual(actions[0]["target_name"], "Coin_2")
        self.assertEqual(actions[0]["target_path"], "Workspace/Items/Coin_2")

        # Gem has no collision
        self.assertEqual(actions[1]["action"], "create")
        self.assertEqual(actions[1]["target_name"], "Gem")

    def test_conflict_strategy_overwrite(self):
        nodes = [{"name": "Coin", "className": "Part"}]
        manifest = serialize_tree(nodes, name="Drops")
        plan = resolve_import_plan(
            manifest,
            target_container_path="Workspace/Items",
            existing_names=["Coin"],
            conflict_strategy="overwrite",
        )
        self.assertEqual(plan["overwritten_count"], 1)
        self.assertEqual(plan["actions"][0]["action"], "overwrite")
        self.assertEqual(plan["actions"][0]["target_name"], "Coin")

    def test_conflict_strategy_skip(self):
        nodes = [{"name": "Coin", "className": "Part"}]
        manifest = serialize_tree(nodes, name="Drops")
        plan = resolve_import_plan(
            manifest,
            target_container_path="Workspace/Items",
            existing_names=["Coin"],
            conflict_strategy="skip",
        )
        self.assertEqual(plan["skipped_count"], 1)
        self.assertEqual(plan["created_count"], 0)
        self.assertEqual(plan["actions"][0]["action"], "skip")

    def test_invalid_strategy_rejected(self):
        nodes = [{"name": "Coin", "className": "Part"}]
        manifest = serialize_tree(nodes, name="Drops")
        with self.assertRaises(ValueError):
            resolve_import_plan(
                manifest,
                target_container_path="Workspace/Items",
                conflict_strategy="invalid_mode",
            )


class TestExportPackageTool(unittest.TestCase):
    def test_export_package_registry_and_execution(self):
        from cli.rbxforge import default_registry, Tool

        registry = default_registry()
        tool = registry.get("export_package")
        self.assertIsNotNone(tool)
        self.assertIn("target_path", tool.input_schema["properties"])

        class MockRBX:
            def send_request(self, name, payload, timeout=10.0):
                return {
                    "ok": True,
                    "result": {
                        "tree": [
                            {"name": "Baseplate", "className": "Part", "properties": {"anchored": True}}
                        ]
                    },
                }

            def log(self, msg):
                pass

        res = tool.run(MockRBX(), {"target_path": "Workspace", "name": "BaseplatePack"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["roots_count"], 1)
        self.assertIsNotNone(res["integrity_hash"])


class TestImportPackageTool(unittest.TestCase):
    def test_import_package_registry_and_execution(self):
        from cli.rbxforge import default_registry

        registry = default_registry()
        tool = registry.get("import_package")
        self.assertIsNotNone(tool)

        class MockRBX:
            def __init__(self):
                self.requests = []

            def send_request(self, name, payload, timeout=10.0):
                self.requests.append((name, payload))
                return {
                    "ok": True,
                    "result": {"deployed_count": 1},
                }

            def log(self, msg):
                pass

        mock_rbx = MockRBX()
        valid_manifest = {
            "name": "TestPack",
            "version": "1.0.0",
            "roots": [{"name": "Crate", "className": "Part", "properties": {"anchored": True}}],
        }
        res = tool.run(mock_rbx, {"manifest": valid_manifest, "target_container_path": "Workspace/Props"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["deployed_count"], 1)
        self.assertEqual(len(mock_rbx.requests), 1)
        self.assertEqual(mock_rbx.requests[0][0], "import_package")
        self.assertEqual(mock_rbx.requests[0][1]["target_container_path"], "Workspace/Props")

    def test_import_package_invalid_manifest_rejection(self):
        from cli.rbxforge import default_registry

        tool = default_registry().get("import_package")

        class MockRBX:
            def send_request(self, name, payload, timeout=10.0):
                return {"ok": True}

            def log(self, msg):
                pass

        res = tool.run(MockRBX(), {"manifest": {"name": ""}})
        self.assertFalse(res)







if __name__ == "__main__":
    unittest.main()
