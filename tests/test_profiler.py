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


if __name__ == "__main__":
    unittest.main()
