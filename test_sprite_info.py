"""Check inspection path rules and the read-only tool contract."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import LayerInfo, get_sprite_info, resolve_sprite_path


class SpriteInfoTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        workspace = Path(directory.name).resolve()
        self.root = workspace / "assets"
        self.root.mkdir()
        self.sprite = self.root / "Magos.aseprite"
        self.sprite.touch()
        self.outside = workspace / "outside.aseprite"
        self.outside.touch()
        settings = patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": str(self.root)})
        settings.start()
        self.addCleanup(settings.stop)

    def test_accepts_saved_sprite_inside_root(self) -> None:
        filename, relative = resolve_sprite_path("Magos.aseprite")
        self.assertEqual(filename, self.sprite)
        self.assertEqual(relative, "Magos.aseprite")

    def test_rejects_paths_before_running_aseprite(self) -> None:
        (self.root / "link.aseprite").symlink_to(self.outside)
        rejected = (
            "../outside.aseprite",
            str(self.outside),
            "link.aseprite",
            "missing.aseprite",
            "Magos.png",
        )
        with patch("server.run_lua") as run_lua:
            for filename in rejected:
                with self.subTest(filename=filename), self.assertRaises(ToolError):
                    get_sprite_info(filename)
            run_lua.assert_not_called()

    def test_requires_configured_root(self) -> None:
        with patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": ""}):
            with self.assertRaisesRegex(ToolError, "Set ASEPRITE_ASSETS_ROOT"):
                resolve_sprite_path("Magos.aseprite")

    def test_returns_document_metadata_and_relative_path(self) -> None:
        payload = {
            "width": 128,
            "height": 128,
            "color_mode": "RGB",
            "frame_count": 1,
            "palette_entries": 32,
            "layers": [
                {"name": "Layer 1", "kind": "image", "depth": 0, "visible": True, "cel_count": 1}
            ],
        }
        with patch("server.run_lua", return_value=payload) as run_lua:
            result = get_sprite_info("Magos.aseprite")

        self.assertEqual(result.path, "Magos.aseprite")
        self.assertEqual((result.width, result.height), (128, 128))
        self.assertEqual(result.layers, [LayerInfo("Layer 1", "image", 0, True, 1)])
        self.assertEqual(run_lua.call_args.kwargs["filename"], str(self.sprite))


if __name__ == "__main__":
    unittest.main()
