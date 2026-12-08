"""Read the project-specific art profile from the authorized assets directory."""

import json
from pathlib import Path
import re


PROFILE = "aseprite-art-context.json"
MAX_PROFILE_BYTES = 64 * 1024
HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


class ArtContextError(Exception):
    """The project does not have a readable art profile."""


def read_art_context(root: Path) -> dict:
    try:
        profile = (root / PROFILE).resolve()
        if not profile.is_relative_to(root) or not profile.is_file():
            raise FileNotFoundError
        with profile.open("rb") as source:
            data = source.read(MAX_PROFILE_BYTES + 1)
    except FileNotFoundError as error:
        raise ArtContextError(f"Create {PROFILE} inside ASEPRITE_ASSETS_ROOT.") from error
    except (OSError, RuntimeError) as error:
        raise ArtContextError(f"Could not read {PROFILE}.") from error

    try:
        if len(data) > MAX_PROFILE_BYTES:
            raise ValueError("Profile exceeds 64 KiB.")
        context = json.loads(data)
        validate_art_context(context)
    except (ValueError, RecursionError) as error:
        raise ArtContextError(f"Invalid {PROFILE}: {error}") from error
    return context


def validate_art_context(context: object) -> None:
    if not isinstance(context, dict) or type(context.get("version")) is not int or context["version"] != 1:
        raise ValueError("Expected a version 1 profile.")
    if not isinstance(context.get("project"), str) or not context["project"].strip():
        raise ValueError("Provide the project name.")

    references = context.get("references")
    if not isinstance(references, list):
        raise ValueError("Provide a list of references.")
    for reference in references:
        if (
            not isinstance(reference, dict)
            or not isinstance(reference.get("path"), str)
            or not isinstance(reference.get("role"), str)
            or type(reference.get("frame")) is not int
            or reference["frame"] < 1
        ):
            raise ValueError("Each reference needs a path, role, and positive frame number.")

    style = context.get("style")
    if not isinstance(style, dict) or not isinstance(style.get("scope"), str):
        raise ValueError("Describe the scope of the style.")
    if any(type(style.get(key)) is not int or style[key] < 1 for key in ("canvas_width", "canvas_height")):
        raise ValueError("Canvas dimensions must be positive integers.")
    if type(style.get("transparent_background")) is not bool:
        raise ValueError("Specify whether the background is transparent.")

    palette = style.get("palette")
    if not isinstance(palette, dict) or not palette:
        raise ValueError("Provide at least one color group.")
    for colors in palette.values():
        if not isinstance(colors, list) or not colors or any(
            not isinstance(color, str) or HEX_COLOR.fullmatch(color) is None for color in colors
        ):
            raise ValueError("Palette groups must contain #RRGGBB colors.")
    rules = style.get("rules")
    if not isinstance(rules, list) or any(not isinstance(rule, str) for rule in rules):
        raise ValueError("Style rules must be a list of strings.")
