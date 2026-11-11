#!/usr/bin/env python3
"""Phase 10B tests: Scene Profiler & Performance Diagnostics.

Unit tests for cli/scene_profiler.py: instance aggregation, polygon budgets,
draw call batching, physics solver load, lighting analysis, and recommendations.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import cli.scene_profiler as profiler


class TestGeometryAndTriangleEstimation(unittest.TestCase):
    """Verify geometry triangle counting and draw call estimation."""

    def test_triangle_estimation_for_part_shapes(self):
        block = {"className": "Part", "shape": "Block"}
        ball = {"className": "Part", "shape": "Ball"}
        cylinder = {"className": "Part", "shape": "Cylinder"}
        wedge = {"className": "WedgePart"}
        corner = {"className": "CornerWedgePart"}
        mesh = {"className": "MeshPart", "triangle_count": 2400}
        default_mesh = {"className": "MeshPart"}

        self.assertEqual(profiler.estimate_instance_triangles(block), 12)
        self.assertEqual(profiler.estimate_instance_triangles(ball), 96)
        self.assertEqual(profiler.estimate_instance_triangles(cylinder), 120)
        self.assertEqual(profiler.estimate_instance_triangles(wedge), 10)
        self.assertEqual(profiler.estimate_instance_triangles(corner), 8)
        self.assertEqual(profiler.estimate_instance_triangles(mesh), 2400)
        self.assertEqual(profiler.estimate_instance_triangles(default_mesh), 1200)

    def test_draw_call_batching_opaque_parts(self):
        # 500 plastic parts with identical shadow casting -> 2 batches
        parts = [
            {"className": "Part", "material": "Plastic", "transparency": 0.0, "cast_shadow": True}
            for _ in range(500)
        ]
        tris, calls = profiler.calculate_geometry_and_draw_calls(parts, shadow_lights_count=0)
        self.assertEqual(tris, 500 * 12)
        self.assertEqual(calls, 2)  # ceil(500 / 250) = 2

    def test_transparent_parts_and_mesh_parts_draw_calls(self):
        parts = [
            {"className": "Part", "material": "SmoothPlastic", "transparency": 0.5},
            {"className": "Part", "material": "SmoothPlastic", "transparency": 0.5},
            {"className": "MeshPart"},
        ]
        tris, calls = profiler.calculate_geometry_and_draw_calls(parts, shadow_lights_count=1)
        # 2 transparent parts = 2 calls; 1 mesh part = 1 call; 1 shadow light * 2 = 2 calls. Total = 5
        self.assertEqual(calls, 5)


class TestLightingAndPhysicsBudgets(unittest.TestCase):
    """Verify lighting, particle effect, and physics budget calculations."""

    def test_lighting_and_effect_tally(self):
        nodes = [
            {"className": "PointLight", "shadows": True},
            {"className": "SpotLight", "shadows": False},
            {"className": "SurfaceLight", "shadows": True},
            {"className": "ParticleEmitter"},
            {"className": "Beam"},
        ]
        lights, shadow_lights, effects = profiler.analyze_lighting_and_effects(nodes)
        self.assertEqual(lights, 3)
        self.assertEqual(shadow_lights, 2)
        self.assertEqual(effects, 2)

    def test_physics_anchoring_and_collisions(self):
        nodes = [
            {"className": "Part", "anchored": True, "can_collide": True},
            {"className": "Part", "anchored": False, "can_collide": True},
            {"className": "Part", "anchored": False, "can_collide": False},
        ]
        total, unanchored, collidable, ratio = profiler.analyze_physics_load(nodes)
        self.assertEqual(total, 3)
        self.assertEqual(unanchored, 2)
        self.assertEqual(collidable, 2)
        self.assertAlmostEqual(ratio, 2.0 / 3.0)

    def test_budget_violations_flagged(self):
        scene = [
            {"className": "Part", "anchored": False} for _ in range(50)
        ]
        budget = profiler.ProfileBudget(max_unanchored_parts=20)
        report = profiler.profile_scene(scene, budget=budget)
        self.assertFalse(report["healthy"])
        violations = report["budget_violations"]
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["metric"], "max_unanchored_parts")
        self.assertEqual(violations[0]["actual"], 50)
        self.assertEqual(violations[0]["severity"], "error")


class TestRecommendationsAndFullScene(unittest.TestCase):
    """Verify end-to-end scene profiling, nested node flattening, and recommendations."""

    def test_nested_hierarchy_flattening_and_metrics(self):
        scene = {
            "className": "Model",
            "name": "House",
            "children": [
                {
                    "className": "Part",
                    "name": "Wall",
                    "anchored": True,
                    "material": "Wood",
                    "children": [
                        {
                            "className": "PointLight",
                            "name": "Lamp",
                            "shadows": True,
                        }
                    ],
                },
                {
                    "className": "Part",
                    "name": "Roof",
                    "anchored": False,
                    "material": "WoodPlanks",
                },
            ],
        }
        report = profiler.profile_scene(scene)
        self.assertEqual(report["total_instances"], 4)
        self.assertEqual(report["model_count"], 1)
        self.assertEqual(report["part_count"], 2)
        self.assertEqual(report["light_count"], 1)
        self.assertEqual(report["shadow_casting_lights"], 1)
        self.assertEqual(report["unanchored_parts"], 1)
        self.assertTrue(report["healthy"])

    def test_recommendations_generation(self):
        # Trigger physics and lighting recommendations
        parts = [{"className": "Part", "anchored": False} for _ in range(60)]
        lights = [{"className": "PointLight", "shadows": True} for _ in range(25)]
        report = profiler.profile_scene(parts + lights)

        categories = [r["category"] for r in report["recommendations"]]
        self.assertIn("physics", categories)
        self.assertIn("lighting", categories)


if __name__ == "__main__":
    unittest.main()
