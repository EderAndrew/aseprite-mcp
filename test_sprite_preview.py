"""Check the preview tool's parameters and temporary file handling."""

import base64
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import get_sprite_preview


class SpritePreviewTests(unittest.TestCase):
    def test_rejects_invalid_frame_and_scale_before_opening_sprite(self) -> None:
        with patch("server.resolve_sprite_path") as resolve:
            for frame, scale in ((0, 1), (1, 0), (1, 17)):
                with self.subTest(frame=frame, scale=scale), self.assertRaises(ToolError):
                    get_sprite_preview("Magos.aseprite", frame, scale)
            resolve.assert_not_called()

    def test_returns_image_after_removing_temporary_file(self) -> None:
        filename = Path("/assets/Magos.aseprite")
        png = b"\x89PNG\r\n\x1a\n"

        def render(*args, **parameters):
            Path(parameters["output"]).write_bytes(png)
            return {"width": 512, "height": 512}

        with patch("server.resolve_sprite_path", return_value=(filename, filename.name)):
            with patch("server.run_lua", side_effect=render) as run_lua:
                preview = get_sprite_preview(filename.name, frame=2, scale=4)

        parameters = run_lua.call_args.kwargs
        self.assertEqual(parameters["filename"], str(filename))
        self.assertEqual(parameters["frame"], "2")
        self.assertEqual(parameters["scale"], "4")
        self.assertFalse(Path(parameters["output"]).exists())

        content = preview.to_image_content()
        self.assertEqual(content.mime_type, "image/png")
        self.assertEqual(base64.b64decode(content.data), png)

    def test_reports_frame_error_from_aseprite(self) -> None:
        filename = Path("/assets/Magos.aseprite")
        with patch("server.resolve_sprite_path", return_value=(filename, filename.name)):
            with patch("server.run_lua", return_value={"error": "Frame is out of range."}):
                with self.assertRaisesRegex(ToolError, "Frame is out of range"):
                    get_sprite_preview(filename.name, frame=2)
