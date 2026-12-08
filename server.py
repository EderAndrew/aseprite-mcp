"""Serve Aseprite tools over the local MCP stdio transport."""

import hashlib
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent, ToolAnnotations

from art_context import ArtContextError, read_art_context
from aseprite import AsepriteError, run_lua
from editor_capture import EditorCaptureError, read_editor_capture


SCRIPT_FOLDER = Path(__file__).resolve().parent
mcp = MCPServer("aseprite-mcp")


@dataclass(frozen=True)
class ArtContext:
    version: int
    project: str
    references: list[dict[str, str | int]]
    style: dict[str, Any]


@dataclass(frozen=True)
class AsepriteInfo:
    aseprite_version: str
    lua_api_version: int


@dataclass(frozen=True)
class LayerInfo:
    name: str
    kind: str
    depth: int
    visible: bool
    cel_count: int


@dataclass(frozen=True)
class SpriteInfo:
    path: str
    width: int
    height: int
    color_mode: str
    frame_count: int
    palette_entries: int
    layers: list[LayerInfo]


@dataclass(frozen=True)
class FrameTiming:
    frame: int
    duration_ms: int


@dataclass(frozen=True)
class AnimationTag:
    name: str
    from_frame: int
    to_frame: int
    direction: str
    repeats: int


@dataclass(frozen=True)
class SpriteTimeline:
    path: str
    frame_count: int
    total_duration_ms: int
    frames: list[FrameTiming]
    tags: list[AnimationTag]


@dataclass(frozen=True)
class PixelRegion:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class PixelEdit:
    x: int
    y: int
    rgba: str


@dataclass(frozen=True)
class PixelPatchResult:
    source: str
    output: str
    frame: int
    layer: int
    changed_pixels: int


@dataclass(frozen=True)
class PixelPatchProposal:
    proposal_id: str
    source: str
    frame: int
    layer: int
    region: PixelRegion
    changed_pixels: int


@dataclass(frozen=True)
class PendingProposal:
    details: PixelPatchProposal
    directory: TemporaryDirectory
    source_path: Path
    source_digest: bytes

    @property
    def before(self) -> Path:
        return Path(self.directory.name) / "before.aseprite"

    @property
    def after(self) -> Path:
        return Path(self.directory.name) / "after.aseprite"


pending_proposals: dict[str, PendingProposal] = {}
proposal_lock = Lock()


def assets_root() -> Path:
    configured_root = os.environ.get("ASEPRITE_ASSETS_ROOT")
    if not configured_root:
        raise ToolError("Set ASEPRITE_ASSETS_ROOT to the authorized sprite directory.")

    root = Path(configured_root).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise ToolError("ASEPRITE_ASSETS_ROOT must be an existing absolute directory.")

    return root


def resolve_sprite_path(path: str, *, new_file: bool = False) -> tuple[Path, str]:
    root = assets_root()
    relative = Path(path)
    if relative.anchor or ".." in relative.parts or "\x00" in path:
        raise ToolError("Use a relative path inside ASEPRITE_ASSETS_ROOT without '..'.")
    if relative.suffix.lower() != ".aseprite":
        raise ToolError("Expected an .aseprite file.")

    # Check the resolved path as well, since a symlink can point outside the root.
    try:
        root = root.resolve(strict=True)
        requested = root / relative
        if new_file and requested.is_symlink():
            raise ToolError("The output must be a new file, not a symlink.")
        candidate = requested.resolve()
    except (OSError, RuntimeError) as error:
        raise ToolError("Could not resolve the sprite path.") from error
    if not candidate.is_relative_to(root):
        raise ToolError("The sprite path is outside ASEPRITE_ASSETS_ROOT.")
    if new_file:
        if candidate.exists():
            raise ToolError("The output already exists. Choose a new .aseprite filename.")
        if not candidate.parent.is_dir():
            raise ToolError("The output directory must already exist.")
    elif candidate.suffix.lower() != ".aseprite" or not candidate.is_file():
        raise ToolError("The sprite path must point to an existing .aseprite file.")
    return candidate, relative.as_posix()


@mcp.tool()
def aseprite_doctor() -> AsepriteInfo:
    """Run Lua in Aseprite and report the application and scripting API versions."""
    try:
        result = run_lua(SCRIPT_FOLDER / "doctor.lua", "ASEPRITE_MCP_DOCTOR ")
    except AsepriteError as error:
        raise ToolError(str(error)) from error
    return AsepriteInfo(**result)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_art_context() -> ArtContext:
    """Read the project's visual references, canvas settings, palette, and style rules.

    Use this before proposing a sprite or visual edit. Inspect the returned reference
    paths and frames with get_sprite_preview when their appearance matters.
    The profile describes its scope, such as small props.
    """
    try:
        root = assets_root().resolve(strict=True)
        context = read_art_context(root)
    except (ArtContextError, OSError, RuntimeError) as error:
        raise ToolError(str(error)) from error

    for reference in context["references"]:
        _, reference["path"] = resolve_sprite_path(reference["path"])
    return ArtContext(context["version"], context["project"], context["references"], context["style"])


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_sprite_info(path: str) -> SpriteInfo:
    """Read metadata from a saved .aseprite file relative to ASEPRITE_ASSETS_ROOT."""
    filename, relative_path = resolve_sprite_path(path)
    try:
        result = run_lua(SCRIPT_FOLDER / "sprite_info.lua", "ASEPRITE_MCP_SPRITE ", filename=str(filename))
    except AsepriteError as error:
        raise ToolError(str(error)) from error

    if "error" in result:
        raise ToolError(result["error"])
    layers = [LayerInfo(**layer) for layer in result.pop("layers")]
    return SpriteInfo(path=relative_path, layers=layers, **result)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_sprite_timeline(path: str) -> SpriteTimeline:
    """Inspect frame durations and animation tags in a saved .aseprite file.

    Use a path relative to ASEPRITE_ASSETS_ROOT. Frame numbers start at 1,
    and both tag endpoints are inclusive. Total duration counts each frame once.
    """
    filename, relative_path = resolve_sprite_path(path)
    try:
        result = run_lua(
            SCRIPT_FOLDER / "sprite_timeline.lua",
            "ASEPRITE_MCP_TIMELINE ",
            filename=str(filename),
        )
    except AsepriteError as error:
        raise ToolError(str(error)) from error

    if "error" in result:
        raise ToolError(result["error"])

    frames = [FrameTiming(**frame) for frame in result["frames"]]
    tags = [AnimationTag(**tag) for tag in result["tags"]]
    return SpriteTimeline(
        path=relative_path,
        frame_count=len(frames),
        total_duration_ms=sum(frame.duration_ms for frame in frames),
        frames=frames,
        tags=tags,
    )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_editor_capture() -> list[TextContent | Image]:
    """Show the latest capture explicitly shared by the Aseprite editor.

    The preview comes from the active frame in memory and can include unsaved edits.
    Check the capture timestamp and request a fresh capture when needed.
    """
    try:
        metadata, png = read_editor_capture()
    except EditorCaptureError as error:
        raise ToolError(str(error)) from error
    return [
        TextContent(type="text", text=json.dumps(metadata, ensure_ascii=False, indent=2)),
        Image(data=png, format="png"),
    ]


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_sprite_preview(path: str, frame: int = 1, scale: int = 1) -> Image:
    """Render visible layers of a saved .aseprite frame as a transparent PNG.

    Use a path relative to ASEPRITE_ASSETS_ROOT. Frames start at 1.
    Scale is an integer from 1 to 16, using nearest neighbor.
    The preview may be at most 2048 pixels on each side.
    """
    validate_preview(frame, scale)
    filename, _ = resolve_sprite_path(path)
    return render_preview(filename, frame, scale)


def validate_preview(frame: int, scale: int) -> None:
    if frame < 1:
        raise ToolError("Frame must be at least 1.")
    if not 1 <= scale <= 16:
        raise ToolError("Scale must be between 1 and 16.")


def render_preview(filename: Path, frame: int, scale: int) -> Image:
    try:
        with TemporaryDirectory(prefix="aseprite-preview-") as directory:
            output = Path(directory) / "preview.png"
            result = run_lua(
                SCRIPT_FOLDER / "sprite_preview.lua",
                "ASEPRITE_MCP_PREVIEW ",
                filename=str(filename),
                frame=str(frame),
                scale=str(scale),
                output=str(output),
            )
            if "error" in result:
                raise ToolError(result["error"])
            # The SDK serializes the image after this function returns.
            data = output.read_bytes()
    except AsepriteError as error:
        raise ToolError(str(error)) from error
    except OSError as error:
        raise ToolError("Could not read the temporary PNG preview.") from error

    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ToolError("Aseprite did not produce a valid PNG preview.")
    return Image(data=data, format="png")


@mcp.tool(annotations=ToolAnnotations(open_world_hint=False, destructive_hint=False))
def apply_pixel_patch(
    path: str,
    output: str,
    frame: int,
    layer: int,
    region: PixelRegion,
    pixels: list[PixelEdit],
) -> PixelPatchResult:
    """Edit one existing RGB cel and write a new .aseprite copy.

    Use paths relative to ASEPRITE_ASSETS_ROOT. Frames and layers are one-based.
    Count layers in get_sprite_info order, including groups. Use an unlocked,
    regular image layer with an unlinked cel and zero-based canvas coordinates.
    The region must be inside the canvas. Each edit must be inside both the
    region and existing cel and specify a color as #RRGGBBAA.
    """
    request = make_patch_request(frame, layer, region, pixels)
    source, relative_source = resolve_sprite_path(path)
    destination, relative_output = resolve_sprite_path(output, new_file=True)
    try:
        # Stage beside the destination so the final link is atomic and refuses overwrites.
        with TemporaryDirectory(prefix=".aseprite-patch-", dir=destination.parent) as directory:
            staged_sprite = Path(directory) / "sprite.aseprite"
            changed_pixels = render_patch(source, staged_sprite, request)
            os.link(staged_sprite, destination)
    except FileExistsError as error:
        raise ToolError("The output already exists. Choose a new .aseprite filename.") from error
    except OSError as error:
        raise ToolError(f"Could not write the edited .aseprite copy: {error.strerror}") from error

    return PixelPatchResult(relative_source, relative_output, frame, layer, changed_pixels)


def make_patch_request(frame: int, layer: int, region: PixelRegion, pixels: list[PixelEdit]) -> dict:
    if frame < 1 or layer < 1:
        raise ToolError("Frame and layer must be at least 1.")
    if min(region.x, region.y) < 0 or min(region.width, region.height) < 1:
        raise ToolError("The region must have a nonnegative origin and positive dimensions.")
    if not 1 <= len(pixels) <= 4096:
        raise ToolError("Supply between 1 and 4096 pixel edits.")

    edits = []
    positions = set()
    for pixel in pixels:
        if not (
            region.x <= pixel.x < region.x + region.width
            and region.y <= pixel.y < region.y + region.height
        ):
            raise ToolError("Every pixel edit must be inside the allowed region.")
        position = (pixel.x, pixel.y)
        if position in positions:
            raise ToolError("Each pixel position may appear only once.")
        positions.add(position)
        if not re.fullmatch(r"#[0-9A-Fa-f]{8}", pixel.rgba):
            raise ToolError("Pixel colors must use #RRGGBBAA.")
        edits.append({"x": pixel.x, "y": pixel.y, "rgba": list(bytes.fromhex(pixel.rgba[1:]))})

    return {
        "frame": frame,
        "layer": layer,
        "region": asdict(region),
        "pixels": edits,
    }


def render_patch(source: Path, destination: Path, request: dict) -> int:
    request_file = destination.with_name("request.json")
    request_file.write_text(json.dumps(request), encoding="utf-8")
    try:
        result = run_lua(
            SCRIPT_FOLDER / "pixel_patch.lua",
            "ASEPRITE_MCP_PATCH ",
            filename=str(source),
            request=str(request_file),
            output=str(destination),
        )
    except AsepriteError as error:
        raise ToolError(str(error)) from error
    if "error" in result:
        raise ToolError(result["error"])
    return result["changed_pixels"]


def sprite_digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as sprite:
        for chunk in iter(lambda: sprite.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def get_pending_proposal(proposal_id: str) -> PendingProposal:
    proposal = pending_proposals.get(proposal_id)
    if proposal is None:
        raise ToolError("This proposal is no longer pending. Create a new proposal if needed.")
    return proposal


@mcp.tool(annotations=ToolAnnotations(open_world_hint=False, destructive_hint=False))
def propose_pixel_patch(
    path: str,
    frame: int,
    layer: int,
    region: PixelRegion,
    pixels: list[PixelEdit],
) -> PixelPatchProposal:
    """Prepare a temporary pixel patch for review. Use the same scope rules as apply_pixel_patch.

    Call preview_pixel_patch with the returned ID and ask the artist to decide.
    A proposal lasts only while this MCP server process is running.
    """
    request = make_patch_request(frame, layer, region, pixels)
    source, relative_source = resolve_sprite_path(path)
    try:
        directory = TemporaryDirectory(prefix="aseprite-proposal-")
        try:
            staging = Path(directory.name)
            before = staging / "before.aseprite"
            # Render both versions from the same saved bytes, even if the artist edits later.
            shutil.copyfile(source, before)
            digest = sprite_digest(before)
            changed_pixels = render_patch(before, staging / "after.aseprite", request)
            details = PixelPatchProposal(uuid4().hex, relative_source, frame, layer, region, changed_pixels)
            with proposal_lock:
                pending_proposals[details.proposal_id] = PendingProposal(details, directory, source, digest)
        except BaseException:
            directory.cleanup()
            raise
    except OSError as error:
        raise ToolError(f"Could not stage the pixel patch proposal: {error.strerror}") from error
    return details


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def preview_pixel_patch(proposal_id: str, scale: int = 1) -> list[TextContent | Image]:
    """Show two labeled PNGs of the targeted frame, using the stored before and after versions."""
    with proposal_lock:
        proposal = get_pending_proposal(proposal_id)
        frame = proposal.details.frame
        validate_preview(frame, scale)
        return [
            TextContent(type="text", text="Before"),
            render_preview(proposal.before, frame, scale),
            TextContent(type="text", text="After"),
            render_preview(proposal.after, frame, scale),
        ]


@mcp.tool(annotations=ToolAnnotations(open_world_hint=False, destructive_hint=False))
def accept_pixel_patch(proposal_id: str, output: str) -> PixelPatchResult:
    """After the artist explicitly approves, save the proposal to a new relative .aseprite path."""
    with proposal_lock:
        proposal = get_pending_proposal(proposal_id)
        details = proposal.details
        destination, relative_output = resolve_sprite_path(output, new_file=True)
        try:
            with TemporaryDirectory(prefix=".aseprite-patch-", dir=destination.parent) as directory:
                staged_sprite = Path(directory) / "sprite.aseprite"
                shutil.copyfile(proposal.after, staged_sprite)
                try:
                    source, _ = resolve_sprite_path(details.source)
                    unchanged = (
                        source == proposal.source_path
                        and sprite_digest(source) == proposal.source_digest
                    )
                except (OSError, ToolError):
                    unchanged = False
                if not unchanged:
                    raise ToolError("The saved source changed or is unavailable. Create a new proposal.")
                os.link(staged_sprite, destination)
        except FileExistsError as error:
            raise ToolError("The output already exists. Choose a new .aseprite filename.") from error
        except OSError as error:
            raise ToolError(f"Could not save the pixel patch proposal: {error.strerror}") from error
        del pending_proposals[proposal_id]
        proposal.directory.cleanup()
    return PixelPatchResult(details.source, relative_output, details.frame, details.layer, details.changed_pixels)


@mcp.tool(annotations=ToolAnnotations(open_world_hint=False, destructive_hint=True))
def reject_pixel_patch(proposal_id: str) -> str:
    """After the artist rejects a proposal, discard its temporary files without saving a copy."""
    with proposal_lock:
        proposal = get_pending_proposal(proposal_id)
        proposal.directory.cleanup()
        del pending_proposals[proposal_id]
    return f"Proposal {proposal_id} rejected."


if __name__ == "__main__":
    mcp.run(transport="stdio")
