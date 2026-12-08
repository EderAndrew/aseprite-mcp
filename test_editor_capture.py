"""Check the distinction between a shared, missing, and incomplete editor capture."""

import json
import os
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zlib import compress, crc32

from mcp.server.mcpserver.exceptions import ToolError

from server import get_editor_capture


def png_chunk(tag, contents):
    return pack(">I", len(contents)) + tag + contents + pack(">I", crc32(tag + contents))


def pixel_png():
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", compress(b"\x00\x00\x00\x00\xff"))
        + png_chunk(b"IEND", b"")
    )


class EditorCaptureTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.snapshot = Path(directory.name) / "editor.snapshot"
        environment = patch.dict(os.environ, {"ASEPRITE_EDITOR_CAPTURE": str(self.snapshot)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_returns_the_shared_state_even_if_it_has_unsaved_edits(self):
        metadata = {
            "document": "Lanterna-Arcana.aseprite",
            "width": 1,
            "height": 1,
            "frame": 2,
            "frame_count": 3,
            "duration_ms": 100,
            "layer": "Vidro ciano",
            "modified": True,
            "captured_at_utc": "2026-12-08T13:00:00Z",
        }
        png = pixel_png()
        header = json.dumps({"version": 1, **metadata}).encode()
        self.snapshot.write_bytes(header + b"\n" + png)
        info, preview = get_editor_capture()
        self.assertEqual(json.loads(info.text), metadata)
        self.assertEqual(preview.data, png)

    def test_explains_how_to_capture_in_the_editor_when_missing(self):
        with self.assertRaisesRegex(ToolError, "Capture Active Document"):
            get_editor_capture()

    def test_rejects_an_incomplete_snapshot(self):
        self.snapshot.write_bytes(b'{"version":1}')
        with self.assertRaisesRegex(ToolError, "Invalid editor capture"):
            get_editor_capture()
