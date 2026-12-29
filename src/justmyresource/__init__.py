"""JustMyResource - Resource discovery and resolution library."""

from importlib.metadata import version as _version

from justmyresource.core import ResourceRegistry, get_default_registry
from justmyresource.pack_utils import ZippedResourcePack
from justmyresource.types import (
    PackInfo,
    PrefixCollisionWarning,
    RegisteredPack,
    ResourceContent,
    ResourceInfo,
    ResourcePack,
)

__version__ = _version("justmyresource")

__all__ = [
    "PackInfo",
    "PrefixCollisionWarning",
    "RegisteredPack",
    "ResourceContent",
    "ResourceInfo",
    "ResourcePack",
    "ResourceRegistry",
    "ZippedResourcePack",
    "get_default_registry",
]
