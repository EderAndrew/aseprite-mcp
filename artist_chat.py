"""Local host for the Aseprite artist chat. The pilot inspects artwork read-only."""

import asyncio
from base64 import b64decode
from collections import deque
from dataclasses import dataclass
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
from shutil import which
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory
from zlib import compress, crc32

from mcp import Client, StdioServerParameters
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from sprite_creation import CreationCanvas, CreationError, OUTPUT_SCHEMA, creation_prompt, validate_creation


PORT = 49712
# Aseprite sends the local WebSocket URL as its Origin.
ALLOWED_ORIGINS = [None, f"ws://127.0.0.1:{PORT}"]
MAX_SIDE = 512
MAX_MESSAGE = MAX_SIDE * MAX_SIDE * 4 + 8192
MAX_QUESTION = 1200
ROOT = Path(__file__).resolve().parent
INSTRUCTIONS = (
    "Você é o assistente de animação do artista no Aseprite. Responda no idioma da "
    "pergunta em até 500 caracteres, com texto simples e sem Markdown. Use a legenda "
    "das imagens para distinguir o frame em memória dos vizinhos salvos. Separe a "
    "observação visual da sugestão. Se faltarem poses, diga o que falta para avaliar "
    "a transição. O artista decide se aceita um ajuste. Esta conversa só faz análise "
    "e sugestões de texto, então nunca diga que alterou, aprovou ou salvou uma arte."
)


class ChatError(Exception):
    """An issue the artist can correct before retrying."""


@dataclass(frozen=True)
class FrameCapture:
    source_path: str
    frame: int
    frame_count: int
    modified: bool
    width: int
    height: int
    rgba: bytes


def decode_question(message: str | bytes) -> tuple[str, FrameCapture | CreationCanvas | None]:
    if isinstance(message, bytes):
        separator = message.find(b"\n", 0, 8192)
        if separator < 0:
            raise ChatError("Captura incompleta. Envie a pergunta novamente.")
        header, rgba = message[:separator], message[separator + 1:]
    else:
        header, rgba = message, None
    try:
        data = json.loads(header)
    except (ValueError, RecursionError) as error:
        raise ChatError("Pergunta inválida.") from error
    if not isinstance(data, dict) or data.get("type") not in ("question", "create"):
        raise ChatError("Pergunta inválida.")
    question = data.get("question")
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= MAX_QUESTION:
        raise ChatError(f"Escreva uma pergunta de até {MAX_QUESTION} caracteres.")
    if data["type"] == "create":
        if rgba is not None:
            raise ChatError("A criação na camada vazia recebe apenas o pedido e o tamanho do canvas.")
        return question.strip(), CreationCanvas.from_message(data)
    if rgba is None:
        return question.strip(), None

    fields = ("width", "height", "frame", "frame_count")
    if any(type(data.get(key)) is not int for key in fields):
        raise ChatError("A captura tem dimensões ou número de frame inválidos.")
    width, height, frame, frame_count = (data[key] for key in fields)
    if not (1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE and 1 <= frame <= frame_count):
        raise ChatError("O frame precisa ter até 512 pixels por lado.")
    if len(rgba) != width * height * 4 or type(data.get("modified")) is not bool:
        raise ChatError("Os pixels da captura estão incompletos.")
    source = data.get("source_path")
    if not isinstance(source, str) or "\x00" in source:
        raise ChatError("O documento da captura é inválido.")
    return question.strip(), FrameCapture(source, frame, frame_count, data["modified"], width, height, rgba)


def rgba_to_png(frame: FrameCapture) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    stride = frame.width * 4
    rows = b"".join(
        b"\x00" + frame.rgba[offset:offset + stride]
        for offset in range(0, len(frame.rgba), stride)
    )
    header = pack(">IIBBBBB", frame.width, frame.height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compress(rows)) + chunk(b"IEND", b"")


async def read_saved_frames(capture: FrameCapture, assets: Path) -> tuple[dict | None, list[tuple[int, bytes]]]:
    source = Path(capture.source_path).expanduser()
    if not source.is_absolute() or source.suffix.lower() != ".aseprite":
        return None, []
    try:
        relative = source.resolve(strict=True).relative_to(assets).as_posix()
    except (OSError, RuntimeError, ValueError):
        return None, []

    mcp_server = StdioServerParameters(
        command=sys.executable, args=[str(ROOT / "server.py")],
        env={"ASEPRITE_ASSETS_ROOT": str(assets), "PYTHONDONTWRITEBYTECODE": "1",
             **({"ASEPRITE_PATH": os.environ["ASEPRITE_PATH"]} if "ASEPRITE_PATH" in os.environ else {})},
    )
    try:
        async with Client(mcp_server, mode="legacy") as client:
            result = await client.call_tool("get_sprite_timeline", {"path": relative})
            timeline = result.structured_content if not result.is_error else None
            if not timeline:
                return None, []
            count = timeline["frame_count"]
            if count != capture.frame_count or count < 2:
                return timeline, []

            neighboring_indices = dict.fromkeys(((capture.frame - 2) % count + 1, capture.frame % count + 1))
            previews = []
            for index in neighboring_indices:
                result = await client.call_tool("get_sprite_preview", {"path": relative, "frame": index})
                if not result.is_error and result.content[0].type == "image":
                    previews.append((index, b64decode(result.content[0].data)))
            return timeline, previews
    except (OSError, RuntimeError):
        raise ChatError("O Aseprite MCP não conseguiu ler os vizinhos salvos. Tente novamente.") from None


def ask_codex(command: str, directory: Path, prompt: str, images: list[Path], *, schema=None) -> str:
    answer_path = directory / "resposta.txt"
    arguments = [
        command, "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
        "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "hooks",
        "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
        "-o", str(answer_path),
    ]
    if schema is not None:
        schema_path = directory / "formato.json"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        arguments.extend(("--output-schema", str(schema_path)))
    arguments.extend(f"--image={image}" for image in images)
    arguments.append("-")
    try:
        result = subprocess.run(
            arguments, input=prompt, text=True, cwd=directory,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=100,
        )
    except subprocess.TimeoutExpired as error:
        raise ChatError("O Codex levou muito tempo. Envie a pergunta novamente.") from error
    except OSError as error:
        raise ChatError("Não consegui iniciar o Codex. Verifique a instalação do CLI.") from error
    if result.returncode != 0 or not answer_path.is_file():
        raise ChatError("O Codex não respondeu. Confira o login e a conexão no terminal.")
    answer = answer_path.read_text(encoding="utf-8").strip()
    if not answer:
        raise ChatError("O Codex retornou uma resposta vazia.")
    if schema is not None:
        return answer
    return answer if len(answer) <= 650 else answer[:647].rsplit(" ", 1)[0] + "…"


async def answer_question(command, assets, question, capture, history):
    with TemporaryDirectory(prefix="aseprite-chat-") as directory:
        temp = Path(directory)
        if isinstance(capture, CreationCanvas):
            prompt = creation_prompt(question, capture)
            draft = await asyncio.to_thread(ask_codex, command, temp, prompt, [], schema=OUTPUT_SCHEMA)
            return validate_creation(draft, capture)

        images = []
        context = {"pergunta": question, "histórico curto": list(history)}
        if capture is not None:
            active = temp / "01-frame-em-memoria.png"
            active.write_bytes(rgba_to_png(capture))
            images.append(active)
            context["captura atual"] = {
                "documento": Path(capture.source_path).name,
                "frame": capture.frame,
                "total de frames": capture.frame_count,
                "modificado no editor": capture.modified,
            }
            labels = [f"Imagem 1: frame {capture.frame} capturado em memória."]
            timeline, previews = await read_saved_frames(capture, assets)
            if timeline:
                context["timeline da versão salva"] = {key: value for key, value in timeline.items() if key != "path"}
            for index, png in previews:
                number = len(images) + 1
                neighbor = temp / f"{number:02}-frame-salvo-{index}.png"
                neighbor.write_bytes(png)
                images.append(neighbor)
                labels.append(f"Imagem {number}: frame {index} da versão salva.")
            context["legendas das imagens"] = labels
        prompt = INSTRUCTIONS + "\n\n" + json.dumps(context, ensure_ascii=False)
        return await asyncio.to_thread(ask_codex, command, temp, prompt, images)


async def connection_handler(connection: ServerConnection, token: str, answer, request_lock: asyncio.Lock):
    try:
        first = await asyncio.wait_for(connection.recv(), timeout=10)
        if not isinstance(first, str) or not hmac.compare_digest(first.encode("utf-8"), token.encode("utf-8")):
            await connection.close(1008, "Código local inválido.")
            return
        await connection.send(json.dumps({"type": "ready"}))
        history = deque(maxlen=3)
        async for message in connection:
            try:
                question, capture = decode_question(message)
                if request_lock.locked():
                    raise ChatError("O serviço já está respondendo a outra pergunta.")
                async with request_lock:
                    reply = await answer(question, capture, history)
                summary = reply
                if isinstance(reply, dict):
                    summary = f"Sprite de {reply['width']} × {reply['height']} px preparado para o editor."
                history.append({"artista": question, "assistente": summary})
                response = reply if isinstance(reply, dict) else {"type": "answer", "text": reply}
            except (ChatError, CreationError) as error:
                response = {"type": "error", "text": str(error)}
            except Exception:
                logging.exception("The artist chat request failed")
                response = {"type": "error", "text": "O serviço falhou. Confira o terminal e tente novamente."}
            await connection.send(json.dumps(response, ensure_ascii=False))
    except asyncio.TimeoutError:
        await connection.close(1008, "Envie o código local.")
    except ConnectionClosed:
        return


async def run_bridge(command: str, assets: Path):
    token = secrets.token_urlsafe(18)
    lock = asyncio.Lock()

    async def handler(connection):
        async def answer(question, capture, history):
            return await answer_question(command, assets, question, capture, history)
        await connection_handler(connection, token, answer, lock)

    async with serve(handler, "127.0.0.1", PORT, origins=ALLOWED_ORIGINS, max_size=MAX_MESSAGE, compression=None) as socket:
        print(f"Chat do Artista em 127.0.0.1:{PORT}", flush=True)
        print(f"Código para conectar o painel: {token}", flush=True)
        await socket.serve_forever()


def main():
    command = which("codex")
    if command is None:
        raise SystemExit("Instale o Codex CLI e verifique se codex está no PATH.")
    assets = os.environ.get("ASEPRITE_ASSETS_ROOT")
    if not assets or not Path(assets).expanduser().is_absolute() or not Path(assets).expanduser().is_dir():
        raise SystemExit("Defina ASEPRITE_ASSETS_ROOT com a pasta absoluta dos sprites.")
    try:
        asyncio.run(run_bridge(command, Path(assets).expanduser().resolve()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
