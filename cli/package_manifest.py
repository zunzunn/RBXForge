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
