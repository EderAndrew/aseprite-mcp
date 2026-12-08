"""Locate Aseprite and run bundled Lua scripts in batch mode."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


MAC_APP_BINARY = Path("Aseprite.app/Contents/MacOS/aseprite")


class AsepriteError(Exception):
    """An expected error that can be shown to the MCP client."""


def find_aseprite() -> Path:
    configured_path = os.environ.get("ASEPRITE_PATH")
    if configured_path:
        executable = Path(configured_path).expanduser()
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable.resolve()
        raise AsepriteError("ASEPRITE_PATH must point to the Aseprite executable.")

    executable_on_path = shutil.which("aseprite")
    if executable_on_path:
        return Path(executable_on_path).resolve()

    mac_app_folders = (
        Path("/Applications"),
        Path.home() / "Applications",
        Path.home() / "Library/Application Support/Steam/steamapps/common/Aseprite",
    )
    for folder in mac_app_folders:
        executable = folder / MAC_APP_BINARY
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable

    raise AsepriteError("Aseprite was not found. Set ASEPRITE_PATH to its executable.")


def run_lua(script: Path, result_prefix: str, **parameters: str) -> dict[str, Any]:
    executable = find_aseprite()

    arguments = [str(executable), "--batch"]
    for name, value in parameters.items():
        arguments.extend(("--script-param", f"{name}={value}"))
    arguments.extend(("--script", str(script)))

    try:
        # Steam's build expects to find steam_appid.txt next to the executable.
        process = subprocess.run(
            arguments,
            cwd=executable.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise AsepriteError("Aseprite did not finish the Lua script within 15 seconds.") from error
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout).strip()
        message = f"Aseprite exited with status {error.returncode}. {details}"
        raise AsepriteError(message.strip()) from error
    except OSError as error:
        raise AsepriteError(f"Could not launch Aseprite: {error}") from error

    # Match the script's response even when Aseprite logs to stdout.
    for line in reversed(process.stdout.splitlines()):
        if line.startswith(result_prefix):
            try:
                result = json.loads(line.removeprefix(result_prefix))
            except json.JSONDecodeError as error:
                raise AsepriteError("Aseprite returned invalid JSON.") from error
            if isinstance(result, dict):
                return result
            raise AsepriteError("Aseprite returned a result that was not a JSON object.")

    raise AsepriteError("Aseprite finished without returning a Lua result.")
