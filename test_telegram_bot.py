import io
import unittest
import urllib.error
from unittest.mock import patch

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

    def test_plain_text_is_a_square_picture(self):
        self.assertEqual(self.parse(" reading a book "), ("7", "square", "reading a book"))

    def test_shape_commands(self):
        self.assertEqual(self.parse("/tall on a beach"), ("7", "tall", "on a beach"))
        self.assertEqual(self.parse("/wide@my_bot hills"), ("7", "wide", "hills"))

    def test_help_for_empty_and_unknown_input(self):
        for text in ("/start", "/help", "/tall", "/nope x", ""):
            self.assertEqual(self.parse(text), ("7", "help", ""))

    def test_sexual_prompts_are_refused(self):
        for text in ("nude portrait", "/tall in a BIKINI", "sexy pose"):
            self.assertEqual(self.parse(text), ("7", "blocked", ""))
        self.assertEqual(self.parse("brave hiker, vibrant dress")[1], "square")


class GraphTests(unittest.TestCase):
    def test_links_are_valid_and_the_lora_is_used(self):
        graph = bot.build_graph("a cat", "my.safetensors", "tall", 5)
        for node in graph.values():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    self.assertIn(value[0], graph)
        self.assertEqual(graph["lora"]["inputs"]["lora_name"], "my.safetensors")
        self.assertEqual(graph["cache"]["inputs"]["model"], ["lora", 0])
        self.assertEqual(graph["latent"]["inputs"]["height"], 1216)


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


if __name__ == "__main__":
    unittest.main()
