"""Check the timeline response and the read-only sprite path rules."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import AnimationTag, FrameTiming, get_sprite_timeline


class SpriteTimelineTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.sprite = root / "magos.aseprite"
        self.sprite.touch()
        settings = patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": str(root)})
        settings.start()
        self.addCleanup(settings.stop)

    def test_frames_and_tags_use_inclusive_ranges_and_milliseconds(self) -> None:
        payload = {
            "frames": [
                {"frame": 1, "duration_ms": 67},
                {"frame": 2, "duration_ms": 125},
                {"frame": 3, "duration_ms": 210},
            ],
            "tags": [
                {"name": "ação", "from_frame": 2, "to_frame": 3, "direction": "ping_pong", "repeats": 2},
            ],
        }
        with patch("server.run_lua", return_value=payload) as run_lua:
            timeline = get_sprite_timeline(self.sprite.name)

        self.assertEqual(timeline.path, self.sprite.name)
        self.assertEqual(timeline.frame_count, 3)
        self.assertEqual(timeline.total_duration_ms, 402)
        self.assertEqual(timeline.frames, [FrameTiming(1, 67), FrameTiming(2, 125), FrameTiming(3, 210)])
        self.assertEqual(timeline.tags, [AnimationTag("ação", 2, 3, "ping_pong", 2)])
        self.assertEqual(run_lua.call_args.args[0].name, "sprite_timeline.lua")
        self.assertEqual(run_lua.call_args.kwargs["filename"], str(self.sprite))

    def test_single_frame_with_no_tags(self) -> None:
        payload = {"frames": [{"frame": 1, "duration_ms": 100}], "tags": []}
        with patch("server.run_lua", return_value=payload):
            timeline = get_sprite_timeline(self.sprite.name)
        self.assertEqual(timeline.tags, [])
        self.assertEqual(timeline.total_duration_ms, 100)

    def test_rejects_invalid_path_before_running_lua(self) -> None:
        with patch("server.run_lua") as run_lua, self.assertRaises(ToolError):
            get_sprite_timeline("../outside.aseprite")
        run_lua.assert_not_called()

    def test_reports_lua_open_error(self) -> None:
        with patch("server.run_lua", return_value={"error": "Aseprite could not open the sprite."}):
            with self.assertRaisesRegex(ToolError, "could not open"):
                get_sprite_timeline(self.sprite.name)
