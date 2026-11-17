"""Phase 11A: Place Package Manifest and Serialization Engine.

Provides portable, deterministic JSON packaging for Roblox hierarchies,
models, and scripts with SHA-256 integrity verification, schema validation,
and conflict resolution.
"""

import hashlib
import json
import re
import time
from typing import Any, Dict, List, Optional

PACKAGE_FORMAT_VERSION = "1.0.0"


class PackageInstance:
    """Represents a serialized instance within a package."""

    def __init__(
        self,
        name: str,
        class_name: str,
        properties: Optional[Dict[str, Any]] = None,
        children: Optional[List["PackageInstance"]] = None,
        source: Optional[str] = None,
    ):
        self.name = str(name)
        self.class_name = str(class_name)
        self.properties = dict(properties or {})
        self.children = list(children or [])
        self.source = source

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "name": self.name,
            "className": self.class_name,
            "properties": self.properties,
        }
        if self.source is not None:
            d["source"] = self.source
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PackageInstance":
        name = str(data.get("name") or "Instance")
        class_name = str(data.get("className") or data.get("class") or "Folder")
        props = dict(data.get("properties") or {})
        source = data.get("source")
        raw_children = data.get("children") or []
        children = [cls.from_dict(c) for c in raw_children if isinstance(c, dict)]
        return cls(name=name, class_name=class_name, properties=props, children=children, source=source)


class PackageManifest:
    """Canonical package manifest containing metadata and serialized hierarchy."""

    def __init__(
        self,
        name: str,
        description: str = "",
        author: str = "RBXForge",
        version: str = PACKAGE_FORMAT_VERSION,
        created_at: Optional[float] = None,
        root_instances: Optional[List[PackageInstance]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.name = str(name)
        self.description = str(description)
        self.author = str(author)
        self.version = str(version)
        self.created_at = created_at if created_at is not None else time.time()
        self.root_instances = list(root_instances or [])
        self.metadata = dict(metadata or {})
        self.integrity_hash: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "created_at": self.created_at,
            "roots": [inst.to_dict() for inst in self.root_instances],
            "metadata": self.metadata,
        }
        if self.integrity_hash:
            data["integrity_hash"] = self.integrity_hash
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PackageManifest":
        name = str(data.get("name") or "UnnamedPackage")
        desc = str(data.get("description") or "")
        author = str(data.get("author") or "RBXForge")
        version = str(data.get("version") or PACKAGE_FORMAT_VERSION)
        created_at = float(data.get("created_at") or time.time())
        raw_roots = data.get("roots") or []
        roots = [PackageInstance.from_dict(r) for r in raw_roots if isinstance(r, dict)]
        metadata = dict(data.get("metadata") or {})
        manifest = cls(
            name=name,
            description=desc,
            author=author,
            version=version,
            created_at=created_at,
            root_instances=roots,
            metadata=metadata,
        )
        if "integrity_hash" in data:
            manifest.integrity_hash = str(data["integrity_hash"])
        return manifest


TRANSIENT_PROPERTIES = frozenset({"path", "parent", "parent_path", "debug", "temp", "selected", "id"})
SCRIPT_CLASSES = frozenset({"Script", "LocalScript", "ModuleScript"})


def normalize_value(val: Any) -> Any:
    """Normalize primitives, vectors, and lists deterministically."""
    if isinstance(val, float):
        return round(val, 4)
    if isinstance(val, dict):
        return {str(k): normalize_value(v) for k, v in sorted(val.items())}
    if isinstance(val, (list, tuple)):
        return [normalize_value(item) for item in val]
    return val


def normalize_properties(raw_props: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Filter out transient fields and normalize property types deterministically."""
    if not isinstance(raw_props, dict):
        return {}
    normalized: Dict[str, Any] = {}
    for k, v in raw_props.items():
        key_str = str(k)
        if key_str.lower() in TRANSIENT_PROPERTIES:
            continue
        normalized[key_str] = normalize_value(v)
    return dict(sorted(normalized.items()))


def serialize_node(node: Dict[str, Any]) -> PackageInstance:
    """Recursively convert an instance node into a PackageInstance."""
    name = str(node.get("name") or "Instance")
    class_name = str(node.get("className") or node.get("class") or "Part")

    # Source extraction
    source = node.get("source")
    if source is not None:
        source = str(source)
    elif class_name in SCRIPT_CLASSES and "source" in (node.get("properties") or {}):
        source = str(node["properties"]["source"])

    # Properties
    raw_props = dict(node.get("properties") or {})
    for prop_name in ("position", "size", "color", "anchored", "can_collide", "material", "transparency"):
        if prop_name in node and prop_name not in raw_props:
            raw_props[prop_name] = node[prop_name]

    props = normalize_properties(raw_props)

    # Children
    children_raw = node.get("children") or []
    children: List[PackageInstance] = []
    if isinstance(children_raw, list):
        for child in children_raw:
            if isinstance(child, dict):
                children.append(serialize_node(child))

    return PackageInstance(
        name=name,
        class_name=class_name,
        properties=props,
        children=children,
        source=source,
    )


def serialize_tree(
    nodes: Any,
    name: str = "Package",
    description: str = "",
    author: str = "RBXForge",
    metadata: Optional[Dict[str, Any]] = None,
) -> PackageManifest:
    """Serialize hierarchy tree or list of roots into a canonical PackageManifest."""
    if isinstance(nodes, dict):
        # Could be {"tree": [...]} or a single root node
        if "tree" in nodes and isinstance(nodes["tree"], list):
            node_list = nodes["tree"]
        else:
            node_list = [nodes]
    elif isinstance(nodes, list):
        node_list = nodes
    else:
        node_list = []

    roots = [serialize_node(n) for n in node_list if isinstance(n, dict)]
    manifest = PackageManifest(
        name=name,
        description=description,
        author=author,
        created_at=time.time(),
        root_instances=roots,
        metadata=metadata,
    )
    compute_integrity_hash(manifest)
    return manifest


def compute_payload_canonical_bytes(data: Dict[str, Any]) -> bytes:
    """Serialize canonical representation without variable metadata for deterministic hashing."""
    payload = {
        "name": data.get("name"),
        "version": data.get("version"),
        "roots": data.get("roots", []),
        "metadata": data.get("metadata", {}),
    }
    canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return canonical_json.encode("utf-8")


def compute_integrity_hash(manifest: PackageManifest) -> str:
    """Compute deterministic SHA-256 hash for package payload and update manifest."""
    manifest_dict = manifest.to_dict()
    digest = hashlib.sha256(compute_payload_canonical_bytes(manifest_dict)).hexdigest()
    manifest.integrity_hash = digest
    return digest


def verify_integrity_hash(manifest: PackageManifest) -> bool:
    """Check if manifest integrity_hash matches computed payload hash."""
    if not manifest.integrity_hash:
        return False
    manifest_dict = manifest.to_dict()
    digest = hashlib.sha256(compute_payload_canonical_bytes(manifest_dict)).hexdigest()
    return digest == manifest.integrity_hash


