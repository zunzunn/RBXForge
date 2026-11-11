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


def estimate_instance_triangles(node):
    """Estimate polygon/triangle count for a given scene node."""
    if not isinstance(node, dict):
        return 0
    class_name = str(node.get("className") or node.get("class") or "").strip()
    if not class_name:
        return 0

    if class_name == "MeshPart":
        return int(node.get("triangle_count") or 1200)
    elif class_name in ("UnionOperation", "NegateOperation"):
        return int(node.get("triangle_count") or 1500)
    elif class_name == "WedgePart":
        return 10
    elif class_name == "CornerWedgePart":
        return 8
    elif class_name == "TrussPart":
        return 16
    elif class_name in ("Part", "SpawnLocation"):
        shape = str(node.get("shape") or "Block").strip().lower()
        if shape == "ball":
            return 96
        elif shape == "cylinder":
            return 120
        return 12
    return 0


def calculate_geometry_and_draw_calls(nodes, shadow_lights_count=0):
    """Estimate total triangles and GPU draw calls across scene instances."""
    total_triangles = 0
    opaque_batches = {}  # (material, cast_shadow) -> count
    transparent_parts = 0
    mesh_calls = 0

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        triangles = estimate_instance_triangles(node)
        total_triangles += triangles

        if class_name in ("Part", "SpawnLocation", "WedgePart", "CornerWedgePart", "TrussPart"):
            transparency = float(node.get("transparency", 0.0) or 0.0)
            material = str(node.get("material", "Plastic") or "Plastic")
            cast_shadow = bool(node.get("cast_shadow", True))
            if transparency > 0.0:
                transparent_parts += 1
            else:
                key = (material, cast_shadow)
                opaque_batches[key] = opaque_batches.get(key, 0) + 1
        elif class_name in ("MeshPart", "UnionOperation", "NegateOperation"):
            mesh_calls += 1

    # Base batching: Roblox batches up to ~250 opaque static parts of the same material
    opaque_draw_calls = 0
    for count in opaque_batches.values():
        opaque_draw_calls += (count + 249) // 250

    # Transparent parts usually require separate sorting or distinct calls
    transparent_draw_calls = transparent_parts

    # Shadow-casting lights generate additional shadow map render passes (~2 calls per light)
    shadow_passes = shadow_lights_count * 2

    estimated_calls = opaque_draw_calls + transparent_draw_calls + mesh_calls + shadow_passes
    return total_triangles, estimated_calls


def analyze_lighting_and_effects(nodes):
    """Tally lights, shadow casters, and GPU particle/effect emitters."""
    light_count = 0
    shadow_lights = 0
    particle_count = 0

    light_classes = {"PointLight", "SpotLight", "SurfaceLight"}
    effect_classes = {"ParticleEmitter", "Trail", "Beam", "Smoke", "Fire", "Sparkles"}

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name in light_classes:
            light_count += 1
            has_shadows = node.get("shadows")
            if has_shadows is None:
                has_shadows = node.get("cast_shadow", True)
            if bool(has_shadows):
                shadow_lights += 1
        elif class_name in effect_classes:
            particle_count += 1

    return light_count, shadow_lights, particle_count


def analyze_physics_load(nodes):
    """Assess physics engine simulation overhead by inspecting anchoring and collisions."""
    total_parts = 0
    unanchored_parts = 0
    collidable_parts = 0

    base_part_classes = {
        "Part", "MeshPart", "WedgePart", "CornerWedgePart", "TrussPart",
        "SpawnLocation", "UnionOperation", "NegateOperation",
    }

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name in base_part_classes:
            total_parts += 1
            anchored = bool(node.get("anchored", True))
            can_collide = bool(node.get("can_collide", node.get("cancollide", True)))
            if not anchored:
                unanchored_parts += 1
            if can_collide:
                collidable_parts += 1

    ratio = float(unanchored_parts) / float(max(1, total_parts))
    return total_parts, unanchored_parts, collidable_parts, ratio


def generate_recommendations(metrics, budget):
    """Generate prioritized, actionable performance optimization recommendations."""
    recommendations = []

    if metrics.unanchored_parts >= 50 or (budget.max_unanchored_parts and metrics.unanchored_parts > budget.max_unanchored_parts // 2):
        recommendations.append({
            "category": "physics",
            "message": "Anchor static decorative parts to reduce physics solver recalculations.",
            "impact": "high",
        })

    if metrics.shadow_casting_lights > max(15, budget.max_lights // 3):
        recommendations.append({
            "category": "lighting",
            "message": "Disable CastShadows on secondary point lights to reduce shadow map rendering passes.",
            "impact": "medium",
        })

    if metrics.particle_emitter_count > max(20, budget.max_particle_emitters // 2):
        recommendations.append({
            "category": "rendering",
            "message": "Consolidate particle emitters to preserve GPU fill-rate on mobile and low-end hardware.",
            "impact": "medium",
        })

    if metrics.estimated_draw_calls > max(800, budget.max_draw_calls // 2):
        recommendations.append({
            "category": "rendering",
            "message": "Group parts sharing materials and minimize unique transparency layers to improve engine batching.",
            "impact": "high",
        })

    if metrics.mesh_part_count > 300:
        recommendations.append({
            "category": "memory",
            "message": "Reuse identical MeshId assets across models to benefit from Roblox geometry instancing.",
            "impact": "medium",
        })

    if metrics.part_count > max(2500, budget.max_parts // 2):
        recommendations.append({
            "category": "geometry",
            "message": "Consider enabling StreamingEnabled or chunking models to bound active workspace memory.",
            "impact": "low",
        })

    return recommendations


def _flatten_nodes(scene_nodes):
    """Recursively flatten hierarchy trees into a list of node dictionaries."""
    flat = []
    if isinstance(scene_nodes, dict):
        stack = [scene_nodes]
    elif isinstance(scene_nodes, list):
        stack = list(scene_nodes)
    else:
        return flat

    while stack:
        current = stack.pop(0)
        if isinstance(current, dict):
            flat.append(current)
            children = current.get("children") or []
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict):
                        stack.append(child)
    return flat


def profile_scene(scene_nodes, budget=None):
    """Run full performance profiling and budget verification over a scene hierarchy.

    Accepts a flat node list or nested hierarchy tree. Returns a serializable
    metrics dictionary including geometry, draw calls, physics load, budget
    violations, and optimization recommendations.
    """
    if budget is None:
        budget = ProfileBudget()
    elif isinstance(budget, dict):
        budget = ProfileBudget(**budget)

    nodes = _flatten_nodes(scene_nodes)
    metrics = SceneMetrics()
    metrics.total_instances = len(nodes)

    base_part_classes = {
        "Part", "MeshPart", "WedgePart", "CornerWedgePart", "TrussPart",
        "SpawnLocation", "UnionOperation", "NegateOperation",
    }
    script_classes = {"Script", "LocalScript", "ModuleScript"}

    for node in nodes:
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name in base_part_classes:
            metrics.part_count += 1
            mat = str(node.get("material", "Plastic") or "Plastic")
            metrics.materials_used[mat] = metrics.materials_used.get(mat, 0) + 1
            if class_name == "MeshPart":
                metrics.mesh_part_count += 1
        elif class_name == "Model":
            metrics.model_count += 1
        elif class_name == "Folder":
            metrics.folder_count += 1
        elif class_name in script_classes:
            metrics.script_count += 1

    light_count, shadow_lights, particle_count = analyze_lighting_and_effects(nodes)
    metrics.light_count = light_count
    metrics.shadow_casting_lights = shadow_lights
    metrics.particle_emitter_count = particle_count

    _, unanchored, collidable, _ = analyze_physics_load(nodes)
    metrics.unanchored_parts = unanchored
    metrics.collidable_parts = collidable

    triangles, draw_calls = calculate_geometry_and_draw_calls(nodes, shadow_lights)
    metrics.estimated_triangles = triangles
    metrics.estimated_draw_calls = draw_calls

    # Budget threshold validations
    def _check_budget(metric_name, actual, limit):
        if actual > limit:
            metrics.budget_violations.append({
                "metric": metric_name,
                "actual": actual,
                "budget": limit,
                "severity": "error" if actual > (limit * 1.5) else "warning",
            })

    _check_budget("max_instances", metrics.total_instances, budget.max_instances)
    _check_budget("max_parts", metrics.part_count, budget.max_parts)
    _check_budget("max_triangles", metrics.estimated_triangles, budget.max_triangles)
    _check_budget("max_draw_calls", metrics.estimated_draw_calls, budget.max_draw_calls)
    _check_budget("max_unanchored_parts", metrics.unanchored_parts, budget.max_unanchored_parts)
    _check_budget("max_lights", metrics.light_count, budget.max_lights)
    _check_budget("max_particle_emitters", metrics.particle_emitter_count, budget.max_particle_emitters)
    _check_budget("max_scripts", metrics.script_count, budget.max_scripts)

    metrics.recommendations = generate_recommendations(metrics, budget)
    return metrics.to_dict()
