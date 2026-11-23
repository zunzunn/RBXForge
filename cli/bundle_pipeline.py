"""Asset Bundle Pipeline Engine for RBXForge (Phase 12A).

Provides multi-asset packaging, dependency graph resolution, content-addressable
deduplication, and portable bundle validation for Roblox place assets and models.
Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Set, Tuple


class BundleMetadata:
    """Metadata describing an asset bundle."""

    def __init__(
        self,
        name: str,
        version: str = "1.0.0",
        author: str = "RBXForge",
        description: str = "",
        tags: Optional[List[str]] = None,
        created_at: Optional[float] = None,
    ):
        self.name = str(name)
        self.version = str(version)
        self.author = str(author)
        self.description = str(description)
        self.tags = list(tags) if tags is not None else []
        self.created_at = float(created_at) if created_at is not None else time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "author": self.author,
            "description": self.description,
            "tags": list(self.tags),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BundleMetadata:
        return cls(
            name=data.get("name", "Bundle"),
            version=data.get("version", "1.0.0"),
            author=data.get("author", "RBXForge"),
            description=data.get("description", ""),
            tags=data.get("tags", []),
            created_at=data.get("created_at"),
        )


class BundleItem:
    """A discrete asset or instance within a bundle."""

    def __init__(
        self,
        item_id: str,
        name: str,
        class_name: str,
        properties: Optional[Dict[str, Any]] = None,
        dependencies: Optional[List[str]] = None,
        source: Optional[str] = None,
        content_hash: Optional[str] = None,
    ):
        self.item_id = str(item_id)
        self.name = str(name)
        self.class_name = str(class_name)
        self.properties = dict(properties) if properties is not None else {}
        self.dependencies = list(dependencies) if dependencies is not None else []
        self.source = source
        self.content_hash = content_hash or self.compute_hash()

    def compute_hash(self) -> str:
        """Computes a deterministic content hash for deduplication."""
        hasher = hashlib.sha256()
        hasher.update(self.name.encode("utf-8"))
        hasher.update(b":")
        hasher.update(self.class_name.encode("utf-8"))
        hasher.update(b":")
        props_str = json.dumps(self.properties, sort_keys=True, separators=(",", ":"))
        hasher.update(props_str.encode("utf-8"))
        if self.source:
            hasher.update(b":source:")
            hasher.update(self.source.encode("utf-8"))
        return hasher.hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "item_id": self.item_id,
            "name": self.name,
            "className": self.class_name,
            "properties": dict(self.properties),
            "dependencies": list(self.dependencies),
            "content_hash": self.content_hash,
        }
        if self.source is not None:
            d["source"] = self.source
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BundleItem:
        return cls(
            item_id=data.get("item_id", ""),
            name=data.get("name", "Item"),
            class_name=data.get("className", "Part"),
            properties=data.get("properties", {}),
            dependencies=data.get("dependencies", []),
            source=data.get("source"),
            content_hash=data.get("content_hash"),
        )


class AssetBundle:
    """Multi-asset bundle container with dependency resolution and deduplication."""

    def __init__(
        self,
        metadata: Optional[BundleMetadata] = None,
        items: Optional[List[BundleItem]] = None,
    ):
        self.metadata = metadata or BundleMetadata("DefaultBundle")
        self.items: Dict[str, BundleItem] = {}
        if items:
            for item in items:
                self.items[item.item_id] = item

    def add_item(
        self,
        name: str,
        class_name: str,
        properties: Optional[Dict[str, Any]] = None,
        dependencies: Optional[List[str]] = None,
        source: Optional[str] = None,
        item_id: Optional[str] = None,
    ) -> BundleItem:
        cid = item_id or f"item_{len(self.items) + 1}"
        item = BundleItem(
            item_id=cid,
            name=name,
            class_name=class_name,
            properties=properties,
            dependencies=dependencies,
            source=source,
        )
        self.items[cid] = item
        return item

    def get_unique_content_hashes(self) -> Set[str]:
        """Returns the set of unique content hashes in this bundle."""
        return {item.content_hash for item in self.items.values()}

    def deduplicate_items(self) -> int:
        """Deduplicates items sharing identical content hashes.

        Updates dependency references pointing to removed duplicates and
        returns the count of deduplicated items removed.
        """
        hash_to_primary: Dict[str, str] = {}
        remap: Dict[str, str] = {}
        removed_count = 0

        for item_id, item in list(self.items.items()):
            h = item.content_hash
            if h in hash_to_primary:
                primary_id = hash_to_primary[h]
                remap[item_id] = primary_id
                del self.items[item_id]
                removed_count += 1
            else:
                hash_to_primary[h] = item_id

        # Update dependency references across remaining items
        if remap:
            for item in self.items.values():
                new_deps = []
                for dep in item.dependencies:
                    target = remap.get(dep, dep)
                    if target != item.item_id and target not in new_deps:
                        new_deps.append(target)
                item.dependencies = new_deps

        return removed_count

    def build_dependency_graph(self) -> DependencyGraph:
        """Constructs a DependencyGraph from all items in this bundle."""
        graph = DependencyGraph()
        for item in self.items.values():
            graph.add_node(item.item_id, item.dependencies)
        return graph

    def resolve_deployment_order(self) -> List[str]:
        """Returns item IDs in safe dependency-first deployment order."""
        graph = self.build_dependency_graph()
        return graph.topological_sort()

    def resolve_safe_deployment_order(self) -> Tuple[List[str], List[Tuple[str, str]]]:
        """Returns deployment order, breaking any cycles gracefully."""
        graph = self.build_dependency_graph()
        severed = graph.break_cycles()
        order = graph.topological_sort()
        return order, severed

    def compute_bundle_hash(self) -> str:
        """Computes SHA-256 integrity hash across metadata and items."""
        hasher = hashlib.sha256()
        hasher.update(self.metadata.name.encode("utf-8"))
        hasher.update(b":")
        hasher.update(self.metadata.version.encode("utf-8"))
        hasher.update(b":")
        for item_id in sorted(self.items.keys()):
            item = self.items[item_id]
            hasher.update(item.compute_hash().encode("utf-8"))
            hasher.update(b";")
        return hasher.hexdigest()

    def validate(self) -> Tuple[bool, List[str]]:
        """Validates bundle structural integrity and returns (ok, errors)."""
        errors: List[str] = []
        if not self.metadata.name or not self.metadata.name.strip():
            errors.append("Bundle metadata name must be non-empty.")
        if not self.metadata.version or not self.metadata.version.strip():
            errors.append("Bundle metadata version must be non-empty.")

        # Check for missing dependency references
        for item_id, item in self.items.items():
            if not item.name or not item.name.strip():
                errors.append(f"Item '{item_id}' has an empty name.")
            for dep in item.dependencies:
                if dep not in self.items:
                    errors.append(f"Item '{item_id}' references unknown dependency '{dep}'.")

        return len(errors) == 0, errors

    def to_dict(self) -> Dict[str, Any]:
        """Serializes bundle to canonical dict with integrity digest."""
        return {
            "bundle_version": "1.0",
            "metadata": self.metadata.to_dict(),
            "items": [self.items[k].to_dict() for k in sorted(self.items.keys())],
            "item_count": len(self.items),
            "integrity_hash": self.compute_bundle_hash(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AssetBundle:
        """Reconstructs AssetBundle from dict with validation."""
        meta_data = data.get("metadata", {})
        metadata = BundleMetadata.from_dict(meta_data)
        items_data = data.get("items", [])
        items = [BundleItem.from_dict(it) for it in items_data]
        bundle = cls(metadata=metadata, items=items)
        return bundle

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    @classmethod
    def from_json(cls, json_str: str) -> AssetBundle:
        data = json.loads(json_str)
        return cls.from_dict(data)

    def export_file(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_json())

    @classmethod
    def from_file(cls, path: str) -> AssetBundle:
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_json(f.read())


class DependencyGraph:
    """Directed acyclic dependency graph with topological sorting and cycle detection."""

    def __init__(self):
        self.adj: Dict[str, Set[str]] = {}
        self.in_degree: Dict[str, int] = {}
        self.nodes: Set[str] = set()

    def add_node(self, node_id: str, dependencies: Optional[List[str]] = None) -> None:
        self.nodes.add(node_id)
        if node_id not in self.adj:
            self.adj[node_id] = set()
        if node_id not in self.in_degree:
            self.in_degree[node_id] = 0

        if dependencies:
            for dep in dependencies:
                self.nodes.add(dep)
                if dep not in self.adj:
                    self.adj[dep] = set()
                if dep not in self.in_degree:
                    self.in_degree[dep] = 0
                if node_id not in self.adj[dep]:
                    self.adj[dep].add(node_id)
                    self.in_degree[node_id] += 1

    def topological_sort(self) -> List[str]:
        """Performs deterministic Kahn's topological sort.

        Returns items in deployment order (dependencies first).
        If cycles exist, raises ValueError with cycle details.
        """
        in_degrees = dict(self.in_degree)
        ready = sorted([n for n in self.nodes if in_degrees.get(n, 0) == 0])
        order: List[str] = []

        while ready:
            curr = ready.pop(0)
            order.append(curr)
            for neighbor in sorted(self.adj.get(curr, [])):
                in_degrees[neighbor] -= 1
                if in_degrees[neighbor] == 0:
                    ready.append(neighbor)
            ready.sort()

        if len(order) < len(self.nodes):
            remaining = sorted(list(self.nodes - set(order)))
            raise ValueError(f"Cyclic dependency detected among nodes: {remaining}")

        return order

    def has_cycles(self) -> bool:
        try:
            self.topological_sort()
            return False
        except ValueError:
            return True

    def detect_cycles(self) -> List[List[str]]:
        """Finds directed cycles using depth-first search."""
        visited: Dict[str, int] = {}  # 0: unvisited, 1: visiting, 2: visited
        cycles: List[List[str]] = []
        path: List[str] = []

        def dfs(node: str):
            visited[node] = 1
            path.append(node)
            for neighbor in sorted(self.adj.get(node, [])):
                if visited.get(neighbor, 0) == 1:
                    idx = path.index(neighbor)
                    cycles.append(path[idx:] + [neighbor])
                elif visited.get(neighbor, 0) == 0:
                    dfs(neighbor)
            path.pop()
            visited[node] = 2

        for n in sorted(self.nodes):
            if visited.get(n, 0) == 0:
                dfs(n)

        return cycles

    def break_cycles(self) -> List[Tuple[str, str]]:
        """Identifies and breaks back-edges to eliminate cycles.

        Returns list of severed (dependency, dependent) tuples.
        """
        severed: List[Tuple[str, str]] = []
        cycles = self.detect_cycles()
        while cycles:
            cycle = cycles[0]
            # Sever the last edge in the first cycle: cycle[-2] -> cycle[-1]
            u, v = cycle[-2], cycle[-1]
            if v in self.adj.get(u, set()):
                self.adj[u].remove(v)
                self.in_degree[v] = max(0, self.in_degree.get(v, 1) - 1)
                severed.append((u, v))
            cycles = self.detect_cycles()
        return severed
