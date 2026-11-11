"""Phase 10B: Scene Profiler & Performance Diagnostics.

Provides pure Python, deterministic scene profiling and resource budgeting for
Roblox Studio projects: polygon budgets, draw call estimation, physics load,
lighting budgets, and automated optimization recommendations.
"""


class ProfileBudget:
    """Configurable resource thresholds for scene performance verification."""

    def __init__(
        self,
        max_instances=10000,
        max_parts=5000,
        max_triangles=100000,
        max_draw_calls=2000,
        max_unanchored_parts=300,
        max_lights=60,
        max_particle_emitters=40,
        max_scripts=200,
    ):
        self.max_instances = int(max_instances)
        self.max_parts = int(max_parts)
        self.max_triangles = int(max_triangles)
        self.max_draw_calls = int(max_draw_calls)
        self.max_unanchored_parts = int(max_unanchored_parts)
        self.max_lights = int(max_lights)
        self.max_particle_emitters = int(max_particle_emitters)
        self.max_scripts = int(max_scripts)

    def to_dict(self):
        return {
            "max_instances": self.max_instances,
            "max_parts": self.max_parts,
            "max_triangles": self.max_triangles,
            "max_draw_calls": self.max_draw_calls,
            "max_unanchored_parts": self.max_unanchored_parts,
            "max_lights": self.max_lights,
            "max_particle_emitters": self.max_particle_emitters,
            "max_scripts": self.max_scripts,
        }


class SceneMetrics:
    """Aggregated resource and performance diagnostics metrics for a scene."""

    def __init__(self):
        self.total_instances = 0
        self.part_count = 0
        self.mesh_part_count = 0
        self.model_count = 0
        self.folder_count = 0
        self.script_count = 0
        self.light_count = 0
        self.shadow_casting_lights = 0
        self.particle_emitter_count = 0
        self.unanchored_parts = 0
        self.collidable_parts = 0
        self.estimated_triangles = 0
        self.estimated_draw_calls = 0
        self.materials_used = {}
        self.budget_violations = []
        self.recommendations = []

    def to_dict(self):
        return {
            "total_instances": self.total_instances,
            "part_count": self.part_count,
            "mesh_part_count": self.mesh_part_count,
            "model_count": self.model_count,
            "folder_count": self.folder_count,
            "script_count": self.script_count,
            "light_count": self.light_count,
            "shadow_casting_lights": self.shadow_casting_lights,
            "particle_emitter_count": self.particle_emitter_count,
            "unanchored_parts": self.unanchored_parts,
            "collidable_parts": self.collidable_parts,
            "estimated_triangles": self.estimated_triangles,
            "estimated_draw_calls": self.estimated_draw_calls,
            "materials_used": dict(self.materials_used),
            "budget_violations": list(self.budget_violations),
            "recommendations": list(self.recommendations),
            "healthy": len(self.budget_violations) == 0,
        }
