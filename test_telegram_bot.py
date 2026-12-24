import io
import unittest
import urllib.error
from unittest.mock import Mock, patch

import telegram_bot as bot


def message(text, chat_id=7, kind="private"):
    return {"message": {"chat": {"id": chat_id, "type": kind}, "text": text}}


class ParseTests(unittest.TestCase):
    def parse(self, *args, **kwargs):
        return bot.parse_update(message(*args, **kwargs), {"7"})

    def test_ignores_strangers_groups_and_other_updates(self):
        self.assertIsNone(self.parse("a cat", chat_id=8))
        self.assertIsNone(self.parse("a cat", kind="group"))
        self.assertIsNone(bot.parse_update({"edited_message": {}}, {"7"}))
        self.assertIsNone(bot.parse_update(message("a cat"), set()))

    def test_plain_text_is_a_portrait_post(self):
        self.assertEqual(self.parse(" reading a book "), ("7", "tall", "reading a book"))

    def test_shape_commands(self):
        self.assertEqual(self.parse("/tall on a beach"), ("7", "tall", "on a beach"))
        self.assertEqual(self.parse("/wide@my_bot hills"), ("7", "wide", "hills"))
        self.assertEqual(self.parse("/story sunset"), ("7", "story", "sunset"))
        self.assertEqual(self.parse("/square a cup"), ("7", "square", "a cup"))

    def test_help_for_empty_and_unknown_input(self):
        for text in ("/start", "/help", "/tall", "/nope x", ""):
            self.assertEqual(self.parse(text), ("7", "help", ""))

    def test_sexual_prompts_are_refused(self):
        for text in (
            "nude portrait", "/tall in a BIKINI", "sexy pose", "two bikinis",
            "without any clothes", "wearing no clothes", "big boobs",
        ):
            self.assertEqual(self.parse(text), ("7", "blocked", ""))
        for text in ("brave hiker, vibrant dress", "colourful clothes, pants, no hat"):
            self.assertEqual(self.parse(text)[1], "tall")


class GraphTests(unittest.TestCase):
    def test_links_are_valid_and_the_lora_is_used(self):
        graph = bot.build_graph("a cat", "my.safetensors", "tall", 5)
        for node in graph.values():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    self.assertIn(value[0], graph)
        self.assertEqual(graph["lora"]["inputs"]["lora_name"], "my.safetensors")
        self.assertEqual(graph["cache"]["inputs"]["model"], ["lora", 0])
        self.assertEqual(graph["latent"]["inputs"]["height"], 1280)
        self.assertTrue(graph["text"]["inputs"]["prompt"].startswith("a cat. "))

    def test_sizes_are_multiples_of_32(self):
        for width, height in bot.SIZES.values():
            self.assertEqual((width % 32, height % 32), (0, 0))


class TelegramTests(unittest.TestCase):
    def test_errors_do_not_leak_the_token(self):
        error = urllib.error.HTTPError("https://x/botTOKEN/m", 400, "bad", {}, io.BytesIO(b"why"))
        with (
            patch.dict("os.environ", TELEGRAM_BOT_TOKEN="TOKEN"),
            patch("urllib.request.urlopen", side_effect=error),
            self.assertRaises(RuntimeError) as caught,
        ):
            bot.telegram("sendMessage", {})
        self.assertNotIn("TOKEN", str(caught.exception))
        self.assertIn("400 why", str(caught.exception))


class GeneratorTests(unittest.TestCase):
    def run_generate(self, server, comfy):
        generator = bot.Generator()
        with (
            patch.dict("os.environ", LORA_NAME="my.safetensors"),
            patch("telegram_bot.subprocess.Popen", return_value=server) as popen,
            patch("telegram_bot.comfy", side_effect=comfy),
            patch("telegram_bot.telegram") as telegram,
        ):
            try:
                generator.generate.local("7", "a cat", "square")
            finally:
                self.popen, self.sent = popen, [call.args[0] for call in telegram.call_args_list]

    def test_sends_the_picture(self):
        server = Mock(**{"poll.return_value": None})
        history = b'{"id": {"outputs": {"save": {"images": [{"filename": "a.png"}]}}}}'
        self.run_generate(server, [b"{}", b'{"prompt_id": "id"}', history, b"png"])
        self.assertEqual(self.sent, ["sendPhoto"])
        server.kill.assert_not_called()

    def test_failed_start_is_reported_and_not_left_running(self):
        server = Mock(**{"poll.return_value": 1})
        with self.assertRaisesRegex(RuntimeError, "did not start"):
            self.run_generate(server, ConnectionRefusedError())
        self.assertEqual(self.sent, ["sendMessage"])
        server.kill.assert_called_once()

    def test_hung_comfyui_is_killed(self):
        server = Mock(**{"poll.return_value": None})
        with self.assertRaises(TimeoutError):
            self.run_generate(server, [b"{}", TimeoutError()])
        self.assertEqual(self.sent, ["sendMessage"])
        server.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
