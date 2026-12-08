"""Read the latest local snapshot explicitly exported from the Aseprite editor."""

from datetime import datetime
import json
import os
from pathlib import Path
from struct import unpack_from
import sys
from typing import Any


CAPTURE_NAME = "mcp-editor-capture.snapshot"
MAX_HEADER = 8192
MAX_PNG = 20 * 1024 * 1024
MAX_SIDE = 2048
PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"


class EditorCaptureError(Exception):
    """The capture is missing, inaccessible, or invalid."""


def editor_capture_path() -> Path:
    configured = os.environ.get("ASEPRITE_EDITOR_CAPTURE")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            raise EditorCaptureError("ASEPRITE_EDITOR_CAPTURE must be an absolute file path.")
        return path
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Aseprite" / CAPTURE_NAME
    raise EditorCaptureError("Set ASEPRITE_EDITOR_CAPTURE to the absolute path of the editor capture.")


def read_editor_capture() -> tuple[dict[str, Any], bytes]:
    path = editor_capture_path()
    try:
        with path.open("rb") as capture:
            header = capture.readline(MAX_HEADER + 1)
            png = capture.read(MAX_PNG + 1)
    except FileNotFoundError as error:
        raise EditorCaptureError(
            "No editor capture yet. In Aseprite, use File > Scripts > MCP: Capture Active Document."
        ) from error
    except OSError as error:
        raise EditorCaptureError("Could not read the editor capture.") from error

    try:
        if len(header) > MAX_HEADER or not header.endswith(b"\n"):
            raise ValueError("Incomplete capture header.")
        metadata = json.loads(header)
        if not isinstance(metadata, dict) or metadata.get("version") != 1:
            raise ValueError("Unsupported capture format.")

        fields = {
            "document": str,
            "width": int,
            "height": int,
            "frame": int,
            "frame_count": int,
            "duration_ms": int,
            "layer": str,
            "modified": bool,
            "captured_at_utc": str,
        }
        if any(type(metadata.get(field)) is not expected for field, expected in fields.items()):
            raise ValueError("Invalid capture metadata.")
        if not (1 <= metadata["frame"] <= metadata["frame_count"] and metadata["duration_ms"] >= 0):
            raise ValueError("Invalid frame metadata.")
        datetime.strptime(metadata["captured_at_utc"], "%Y-%m-%dT%H:%M:%SZ")

        if not (33 <= len(png) <= MAX_PNG and png.startswith(PNG_HEADER)):
            raise ValueError("Invalid preview PNG.")
        if not png.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
            raise ValueError("Incomplete preview PNG.")
        size = unpack_from(">II", png, 16)
        if size != (metadata["width"], metadata["height"]) or not all(1 <= side <= MAX_SIDE for side in size):
            raise ValueError("Invalid preview dimensions.")
    except (ValueError, RecursionError) as error:
        raise EditorCaptureError("Invalid editor capture. Capture the document again in Aseprite.") from error

    return {field: metadata[field] for field in fields}, png
