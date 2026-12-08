"""Check the review lifecycle and protect both source and destination files."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from server import (
    PixelEdit,
    PixelRegion,
    accept_pixel_patch,
    preview_pixel_patch,
    propose_pixel_patch,
    reject_pixel_patch,
)


class PixelPatchProposalTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source = self.root / "source.aseprite"
        self.source.write_bytes(b"original")
        self.destination = self.root / "copy.aseprite"
        settings = patch.dict(os.environ, {"ASEPRITE_ASSETS_ROOT": str(self.root)})
        settings.start()
        self.addCleanup(settings.stop)

    def propose(self) -> str:
        def render(*args, **parameters):
            self.assertEqual(Path(parameters["filename"]).read_bytes(), b"original")
            Path(parameters["output"]).write_bytes(b"edited")
            return {"changed_pixels": 1}

        with patch("server.run_lua", side_effect=render):
            proposal = propose_pixel_patch(
                self.source.name, 2, 1, PixelRegion(0, 0, 1, 1), [PixelEdit(0, 0, "#FFFFFFFF")]
            )
        self.addCleanup(self.discard_if_pending, proposal.proposal_id)
        self.assertEqual(proposal.changed_pixels, 1)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        return proposal.proposal_id

    def discard_if_pending(self, proposal_id: str) -> None:
        try:
            reject_pixel_patch(proposal_id)
        except ToolError:
            pass

    def test_preview_uses_the_snapshot_and_accept_blocks_a_changed_source(self) -> None:
        proposal_id = self.propose()
        self.source.write_bytes(b"artist update")

        def render(path, frame, scale):
            self.assertEqual((frame, scale), (2, 4))
            return path.read_bytes()

        with patch("server.render_preview", side_effect=render):
            before, before_image, after, after_image = preview_pixel_patch(proposal_id, scale=4)
        self.assertEqual((before.text, before_image), ("Before", b"original"))
        self.assertEqual((after.text, after_image), ("After", b"edited"))
        with self.assertRaisesRegex(ToolError, "source changed"):
            accept_pixel_patch(proposal_id, self.destination.name)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.source.read_bytes(), b"artist update")

    def test_accept_can_retry_with_a_new_filename_and_is_single_use(self) -> None:
        proposal_id = self.propose()
        with self.assertRaisesRegex(ToolError, "already exists"):
            accept_pixel_patch(proposal_id, self.source.name)
        result = accept_pixel_patch(proposal_id, self.destination.name)
        self.assertEqual(result.changed_pixels, 1)
        self.assertEqual(self.destination.read_bytes(), b"edited")
        self.assertEqual(self.source.read_bytes(), b"original")
        with self.assertRaisesRegex(ToolError, "no longer pending"):
            accept_pixel_patch(proposal_id, "second.aseprite")

    def test_reject_discards_both_versions(self) -> None:
        proposal_id = self.propose()
        with patch("server.render_preview", side_effect=lambda path, frame, scale: path):
            _, before, _, after = preview_pixel_patch(proposal_id)
        reject_pixel_patch(proposal_id)
        self.assertFalse(before.exists())
        self.assertFalse(after.exists())
        with self.assertRaisesRegex(ToolError, "no longer pending"):
            accept_pixel_patch(proposal_id, self.destination.name)
        self.assertFalse(self.destination.exists())
