"""Validate the local chat's one-frame pixel art creation requests and results."""

from dataclasses import dataclass
import json
import re


MAX_ART_SIDE = 32
PALETTE_KEYS = "123456789ABCDEF"
COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "palette": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["palette", "rows"],
}


class CreationError(Exception):
    """The selected canvas or the generated pixel grid is invalid."""


@dataclass(frozen=True)
class CreationCanvas:
    width: int
    height: int

    @classmethod
    def from_message(cls, data: dict) -> "CreationCanvas":
        width, height = data.get("width"), data.get("height")
        if any(type(side) is not int or side < 1 or side > 65535 for side in (width, height)):
            raise CreationError("O canvas selecionado tem dimensões inválidas.")
        return cls(min(width, MAX_ART_SIDE), min(height, MAX_ART_SIDE))


def creation_prompt(question: str, canvas: CreationCanvas) -> str:
    return (
        "Gere uma imagem original em pixel art para um artista editar no Aseprite. "
        f"Área máxima de {canvas.width} colunas e {canvas.height} linhas. "
        "Use a maior parte da altura para o motivo. Retorne linhas de pixels, uma string por linha, "
        "com ponto para transparência e 1–9/A–F para as cores da paleta em ordem. "
        "Cada posição da string deve ser um único símbolo. As linhas começam na mesma coluna. "
        "Use até 15 cores no formato #RRGGBB e deixe o fundo transparente. "
        "Se for uma pessoa em pose-base, mostre o corpo inteiro, pernas e braços distintos, "
        "silhueta legível e sem cenário. "
        "Responda conforme o esquema JSON.\n\nPedido do artista:\n" + question
    )


def validate_creation(raw: str, canvas: CreationCanvas) -> dict:
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise CreationError("O Codex retornou uma grade inválida. Tente novamente.") from error
    if not isinstance(result, dict):
        raise CreationError("O Codex retornou uma grade inválida. Tente novamente.")

    palette = result.get("palette")
    if not isinstance(palette, list) or not 1 <= len(palette) <= len(PALETTE_KEYS) or any(
        not isinstance(color, str) or COLOR.fullmatch(color) is None for color in palette
    ):
        raise CreationError("A paleta retornada não é válida. Tente novamente.")

    rows = result.get("rows")
    symbols = set("." + PALETTE_KEYS[:len(palette)])
    if not isinstance(rows, list) or not 1 <= len(rows) <= canvas.height or any(
        not isinstance(row, str) or not 1 <= len(row) <= canvas.width or not set(row) <= symbols
        for row in rows
    ):
        raise CreationError("A grade retornada não cabe no canvas ou contém cores inválidas. Tente novamente.")

    occupied = [(x, y) for y, row in enumerate(rows) for x, symbol in enumerate(row) if symbol != "."]
    if not occupied:
        raise CreationError("O Codex retornou uma imagem vazia. Tente novamente.")
    left = min(x for x, _ in occupied)
    right = max(x for x, _ in occupied)
    top = min(y for _, y in occupied)
    bottom = max(y for _, y in occupied)
    return {
        "type": "creation",
        "width": right - left + 1,
        "height": bottom - top + 1,
        "palette": palette,
        "rows": [row.ljust(right + 1, ".")[left:right + 1] for row in rows[top:bottom + 1]],
    }
