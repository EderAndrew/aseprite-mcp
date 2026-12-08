"""Check patch validation and exclusive creation of the output sprite."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import PixelEdit, PixelRegion, apply_pixel_patch


class PixelPatchTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "source.aseprite").write_bytes(b"original")
        self.destination = self.root / "copy.aseprite"
        settings = patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": str(self.root)})
        settings.start()
        self.addCleanup(settings.stop)
        self.region = PixelRegion(x=2, y=3, width=1, height=1)
        self.edit = PixelEdit(x=2, y=3, rgba="#4B4A4AFF")

    def test_rejects_outside_and_duplicate_pixels_before_running_aseprite(self) -> None:
        outside = PixelEdit(x=3, y=3, rgba="#4B4A4AFF")
        with patch("server.run_lua") as run_lua:
            for pixels, message in (([outside], "inside the allowed region"),
                                    ([self.edit, self.edit], "only once")):
                with self.subTest(pixels=pixels), self.assertRaisesRegex(ToolError, message):
                    apply_pixel_patch("source.aseprite", "copy.aseprite", 1, 1, self.region, pixels)
            run_lua.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_creates_a_copy_and_preserves_the_source(self) -> None:
        def render(*args, **parameters):
            Path(parameters["output"]).write_bytes(b"edited")
            return {"changed_pixels": 1}

        with patch("server.run_lua", side_effect=render):
            result = apply_pixel_patch("source.aseprite", "copy.aseprite", 1, 1, self.region, [self.edit])

        self.assertEqual(result.changed_pixels, 1)
        self.assertEqual(self.destination.read_bytes(), b"edited")
        self.assertEqual((self.root / "source.aseprite").read_bytes(), b"original")

    def test_preserves_a_destination_created_while_aseprite_runs(self) -> None:
        def render(*args, **parameters):
            Path(parameters["output"]).write_bytes(b"edited")
            self.destination.write_bytes(b"other writer")
            return {"changed_pixels": 1}

        with patch("server.run_lua", side_effect=render), self.assertRaisesRegex(ToolError, "already exists"):
            apply_pixel_patch("source.aseprite", "copy.aseprite", 1, 1, self.region, [self.edit])
        self.assertEqual(self.destination.read_bytes(), b"other writer")
        self.assertEqual(list(self.root.glob(".aseprite-patch-*")), [])
