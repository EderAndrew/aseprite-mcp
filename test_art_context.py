"""Check profile validation and the authorized root boundary."""

from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import get_art_context


class ArtContextTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.outer = Path(directory.name)
        self.root = self.outer / "assets"
        self.root.mkdir()
        self.profile = self.root / "aseprite-art-context.json"
        environment = patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)
        self.context = {
            "version": 1,
            "project": "Arcanu",
            "references": [{"path": "Lanterna.aseprite", "frame": 1, "role": "Metal"}],
            "style": {
                "scope": "Objetos",
                "canvas_width": 32,
                "canvas_height": 32,
                "transparent_background": True,
                "palette": {"bronze": ["#99613B"]},
                "rules": ["Luz no alto à esquerda."],
            },
        }

    def write_profile(self):
        self.profile.write_text(json.dumps(self.context), encoding="utf-8")

    def test_returns_the_profile_and_relative_reference_paths(self):
        (self.root / "Lanterna.aseprite").touch()
        self.write_profile()
        self.assertEqual(asdict(get_art_context()), self.context)

    def test_rejects_invalid_palette(self):
        self.context["style"]["palette"]["bronze"] = ["brown"]
        self.write_profile()
        with self.assertRaisesRegex(ToolError, "#RRGGBB"):
            get_art_context()

    def test_rejects_reference_link_outside_assets(self):
        outside = self.outer / "outside.aseprite"
        outside.touch()
        (self.root / "Lanterna.aseprite").symlink_to(outside)
        self.write_profile()
        with self.assertRaisesRegex(ToolError, "outside ASEPRITE_ASSETS_ROOT"):
            get_art_context()

    def test_does_not_read_a_profile_symlink_outside_assets(self):
        outside = self.outer / self.profile.name
        outside.write_text(json.dumps(self.context), encoding="utf-8")
        self.profile.symlink_to(outside)
        with self.assertRaisesRegex(ToolError, "inside ASEPRITE_ASSETS_ROOT"):
            get_art_context()
