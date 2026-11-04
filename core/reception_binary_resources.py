"""Explicit, local command preparation for the packaged binary worker.

This module never discovers Node, launches a process, changes an environment or
authorizes a message. Paths are private command data; metadata and errors carry
only fixed values. The caller still owns QProcess startup and its lifecycle.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
from types import MappingProxyType


RESOURCE_DIRECTORY = Path(__file__).resolve().parent
RESOURCE_NAMES = ("reception_binary_worker.cjs", "reception_binary_codec.cjs", "reception_binary_metadata.cjs")
MAX_RESOURCE_BYTES = 4 * 1024 * 1024
# Independently frozen checked-in bytes, also pinned by the worker for its
# sibling codec/metadata. No caller-supplied manifest is accepted by the API.
RESOURCE_SHA256 = MappingProxyType({
    "reception_binary_worker.cjs": "c95ccb94d05f600d1779e289338254839b860474e49983c25b28ca60306559e0",
    "reception_binary_codec.cjs": "ce297b8b88afcd25f351810ac43f962fb4125439d74ffb34904808e00bd2741a",
    "reception_binary_metadata.cjs": "59b0be3f5a3c4ed9403bd0fac54f4325cc63135e75fc55abc26cde8b16ab8a57",
})


@dataclass(frozen=True, repr=False)
class BinaryWorkerCommand:
    program: str
    arguments: tuple[str, ...]
    working_directory: str

    def __repr__(self):
        return "BinaryWorkerCommand(private=True, process_launched=False)"

    def metadata(self):
        return {"schema_version": 1, "source": "packaged_binary_worker_command",
            "status": "RESOURCES_VERIFIED", "node_path_explicit": True,
            "node_file_present": True, "resources_verified": True, "resource_count": 3,
            "process_launched": False, "uses_shell": False, "can_schedule": False,
            "official_id_verified": False}


def _node_path(value):
    # os.PathLike is supported without interpreting environment variables,
    # quotes, command text or shell expansions.
    try:
        text = os.fspath(value)
    except (TypeError, ValueError):
        raise ValueError("binary_worker_node_path_required") from None
    if (type(text) is not str or not text or text != text.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in text)):
        raise ValueError("binary_worker_node_path_invalid")
    try:
        path = Path(text)
        if not path.is_absolute():
            raise ValueError("binary_worker_node_path_invalid")
        path = path.resolve(strict=True)
        if not path.is_file():
            raise OSError
    except ValueError:
        raise ValueError("binary_worker_node_path_invalid") from None
    except (OSError, RuntimeError):
        raise ValueError("binary_worker_node_file_unavailable") from None
    return path


def _resources():
    if (set(RESOURCE_SHA256) != set(RESOURCE_NAMES)
            or any(type(digest) is not str or len(digest) != 64
                   or any(char not in "0123456789abcdef" for char in digest)
                   for digest in RESOURCE_SHA256.values())):
        raise ValueError("binary_worker_resource_manifest_unverified")
    try:
        directory = RESOURCE_DIRECTORY.resolve(strict=True)
        if not directory.is_dir():
            raise OSError
        paths = {}
        for name in RESOURCE_NAMES:
            path = (directory / name).resolve(strict=True)
            # A similarly named file outside the fixed package directory is
            # not a sibling resource, including an escaping symlink.
            if path.parent != directory or path.name != name or not path.is_file():
                raise ValueError("binary_worker_resource_unverified")
            with path.open("rb") as stream:
                raw = stream.read(MAX_RESOURCE_BYTES + 1)
            if len(raw) > MAX_RESOURCE_BYTES or hashlib.sha256(raw).hexdigest() != RESOURCE_SHA256[name]:
                raise ValueError("binary_worker_resource_unverified")
            paths[name] = path
    except ValueError:
        raise ValueError("binary_worker_resource_unverified") from None
    except (OSError, RuntimeError):
        raise ValueError("binary_worker_resources_unavailable") from None
    return directory, paths[RESOURCE_NAMES[0]]


def prepare_binary_worker_command(node_executable):
    """Validate local inputs now and return a command; never start Node.

    Resource verification describes these bytes at preparation time. The
    application must protect its installed resources and may prepare again
    immediately before launch. Node identity/version is not proven by a path.
    """
    node = _node_path(node_executable)
    directory, worker = _resources()
    return BinaryWorkerCommand(str(node), (str(worker),), str(directory))
