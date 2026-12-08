"""Check capture framing and the local chat's authorization boundary."""

import asyncio
import json
import unittest
from zlib import decompress

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from artist_chat import ALLOWED_ORIGINS, ChatError, connection_handler, decode_question, rgba_to_png
from sprite_creation import CreationCanvas, CreationError, validate_creation


def message_with_frame(pixels):
    header = json.dumps({
        "type": "question", "question": "Veja a transição.", "width": 1, "height": 1,
        "frame": 2, "frame_count": 3, "modified": True, "source_path": "/test/pose.aseprite",
    }).encode()
    return header + b"\n" + pixels


class CaptureTests(unittest.TestCase):
    def test_text_only_request_has_no_capture(self):
        self.assertEqual(decode_question('{"type":"question","question":"Oi"}'), ("Oi", None))

    def test_incomplete_image_is_rejected(self):
        with self.assertRaisesRegex(ChatError, "pixels"):
            decode_question(message_with_frame(b"\xff"))

    def test_png_retains_rgba_including_transparency(self):
        _, capture = decode_question(message_with_frame(b"\x41\xa2\xff\x40"))
        png = rgba_to_png(capture)
        length = int.from_bytes(png[33:37], "big")
        self.assertEqual(png[37:41], b"IDAT")
        self.assertEqual(decompress(png[41:41 + length]), b"\x00\x41\xa2\xff\x40")


class ArtistChatConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_authenticated_connections_can_ask_and_history_is_per_panel(self):
        received = []

        async def answer(question, capture, history):
            received.append((question, capture, tuple(history)))
            return "Observe o cajado."

        lock = asyncio.Lock()

        async def handler(connection):
            await connection_handler(connection, "demo-token", answer, lock)

        async with serve(handler, "127.0.0.1", 0, origins=ALLOWED_ORIGINS) as service:
            port = service.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}"
            with self.assertRaises(InvalidStatus):
                async with connect(url, origin="https://example.com"):
                    self.fail("A foreign Origin must not connect.")
            async with connect(url, origin=ALLOWED_ORIGINS[1]) as unauthenticated:
                await unauthenticated.send("wrong-token")
                with self.assertRaises(ConnectionClosed):
                    await unauthenticated.recv()
            self.assertEqual(received, [])

            async with connect(url, origin=ALLOWED_ORIGINS[1]) as client:
                await client.send("demo-token")
                self.assertEqual(json.loads(await client.recv())["type"], "ready")
                await client.send(message_with_frame(b"\x00\x00\x00\xff"))
                self.assertEqual(json.loads(await client.recv())["text"], "Observe o cajado.")
                await client.send('{"type":"question","question":"E a capa?"}')
                self.assertEqual(json.loads(await client.recv())["type"], "answer")

        self.assertTrue(received[0][1].modified)
        self.assertIsNone(received[1][1])
        self.assertEqual(received[1][2][0]["artista"], "Veja a transição.")


class CreationTests(unittest.TestCase):
    def test_creation_request_limits_the_generated_grid_to_the_canvas(self):
        question, canvas = decode_question(
            '{"type":"create","question":"Crie um guerreiro","width":40,"height":24}'
        )
        self.assertEqual(question, "Crie um guerreiro")
        self.assertEqual(canvas, CreationCanvas(32, 24))

    def test_grid_is_cropped_and_rectangular_before_delivery(self):
        draft = json.dumps({
            "description": "Um teste", "palette": ["#663322"], "rows": [".", ".11", ".1"],
        })
        result = validate_creation(draft, CreationCanvas(8, 8))
        self.assertEqual((result["width"], result["height"]), (2, 2))
        self.assertEqual(result["rows"], ["11", "1."])

    def test_grid_rejects_undefined_palette_symbols_and_empty_art(self):
        for rows in ([".F"], [".."]):
            with self.subTest(rows=rows), self.assertRaises(CreationError):
                validate_creation(
                    json.dumps({"palette": ["#663322"], "rows": rows}), CreationCanvas(8, 8)
                )
