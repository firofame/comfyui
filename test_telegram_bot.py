import io
import json
import unittest
import urllib.error
from unittest.mock import Mock, patch

import telegram_bot as bot


def message(text, chat_id=7, kind="private", **extra):
    return {"message": {"chat": {"id": chat_id, "type": kind}, "text": text, **extra}}


def tap(data, chat_id=7, **content):
    chat = {"id": chat_id, "type": "private"}
    return {"callback_query": {"id": "q", "data": data, "message": {"chat": chat, **content}}}


def picture(caption, size, seed, is_bot=True):
    buttons = bot.picture_buttons(size, seed)
    return {"caption": caption, "reply_markup": buttons, "from": {"is_bot": is_bot}}


class ParseTests(unittest.TestCase):
    def parse(self, *args, **kwargs):
        chat_id, order = bot.parse_update(message(*args, **kwargs), {"7"})
        self.assertEqual(chat_id, "7")
        return order

    def tap(self, *args, **kwargs):
        return bot.parse_update(tap(*args, **kwargs), {"7"})[1]

    def test_ignores_strangers_groups_and_other_updates(self):
        for update in (
            message("a cat", chat_id=8),
            message("a cat", kind="group"),
            tap("tall:new:photo", chat_id=8, caption="a cat"),
            {"callback_query": {"id": "q", "data": "x"}},
            {"edited_message": {}},
        ):
            self.assertIsNone(bot.parse_update(update, {"7"}))
        self.assertIsNone(bot.parse_update(message("a cat"), set()))

    def test_plain_text_is_a_portrait_post(self):
        self.assertEqual(self.parse(" reading a book "), bot.Order("reading a book", "tall"))

    def test_shape_commands(self):
        self.assertEqual(self.parse("/tall on a beach"), bot.Order("on a beach", "tall"))
        self.assertEqual(self.parse("/wide@my_bot hills"), bot.Order("hills", "wide"))
        self.assertEqual(self.parse("/story\nsunset"), bot.Order("sunset", "story"))

    def test_help_for_empty_and_unknown_input(self):
        for text in ("/start", "/help", "/tall", "/nope x", "/", ""):
            self.assertEqual(self.parse(text), bot.Order(reply="help"))

    def test_sexual_prompts_are_refused(self):
        for text in (
            "nude portrait", "/tall in a BIKINI", "sexy pose", "two bikinis",
            "without any clothes", "wearing no clothes", "big boobs",
        ):
            self.assertEqual(self.parse(text), bot.Order(reply="blocked"))
        for text in ("brave hiker, vibrant dress", "colourful clothes, pants, no hat"):
            self.assertEqual(self.parse(text).size, "tall")

    def test_replying_to_a_picture_changes_it(self):
        old = picture("a cat", "wide", 5)
        self.assertEqual(
            self.parse("at sunset", reply_to_message=old),
            bot.Order("a cat", "wide", 5, change="at sunset"),
        )
        self.assertEqual(
            self.parse("/story", reply_to_message=old), bot.Order("a cat", "story", 5)
        )
        self.assertEqual(self.parse("naked", reply_to_message=old).reply, "blocked")
        mine = picture("a cat", "wide", 5, is_bot=False)
        self.assertEqual(self.parse("a dog", reply_to_message=mine), bot.Order("a dog", "tall"))

    def test_replying_to_a_video_chooses_what_happens(self):
        old = picture(bot.join_action("a cat", "it naps"), "wide", 5)
        old |= {"video": {"file_id": "v"}, "reply_markup": bot.video_buttons("wide", 5)}
        self.assertEqual(
            self.parse("it jumps", reply_to_message=old),
            bot.Order("a cat", "wide", 5, "it jumps", "video"),
        )
        # A new shape alone keeps what happens.
        self.assertEqual(
            self.parse("/story", reply_to_message=old),
            bot.Order("a cat", "story", 5, "it naps", "video"),
        )

    def test_every_picture_button_works(self):
        markup = bot.picture_buttons("tall", 2**48 - 1)
        data = [key["callback_data"] for row in markup["inline_keyboard"] for key in row]
        self.assertTrue(all(len(item.encode()) <= 64 for item in data))
        orders = [self.tap(item, caption="a cat") for item in data]
        self.assertEqual(orders, [
            bot.Order("a cat", "tall"),
            bot.Order("a cat", "tall", 2**48 - 1, kind="file"),
            bot.Order("a cat", "tall", 2**48 - 1, kind="video"),
            bot.Order("a cat", "square", 2**48 - 1),
            bot.Order("a cat", "story", 2**48 - 1),
            bot.Order("a cat", "wide", 2**48 - 1),
        ])

    def test_surprise_buttons_make_random_scenes(self):
        names = [key["text"] for row in bot.KEYBOARD["keyboard"] for key in row]
        photo, video = (self.parse(name) for name in names)
        self.assertEqual((photo.kind, photo.size, photo.seed), ("photo", "tall", None))
        self.assertEqual((video.kind, video.size, video.seed), ("video", "story", None))
        self.assertGreater(len({self.parse(names[0]).prompt for _ in range(20)}), 10)
        self.assertIn("hijab", self.tap("idea:📖 Garden").prompt)

    def test_no_random_scene_is_blocked(self):
        lists = (*bot.FRAMINGS.values(), *(part for pair in bot.SETS for part in pair), bot.MOODS)
        for options in lists:
            self.assertIsNone(bot.BLOCKED.search(", ".join(options)))

    def test_buttons_that_cannot_work(self):
        self.assertEqual(self.tap("tall:5:photo").reply, "lost")
        self.assertEqual(self.tap("huge:5:photo", caption="a cat").reply, "lost")
        self.assertEqual(self.tap("tall:5:photo", caption="nude").reply, "blocked")

    def test_long_prompts_fit_a_caption(self):
        self.assertEqual(len(self.parse("a" * 3000).prompt), 1000)
        self.assertEqual(self.parse("🎨" * 3000).prompt, "🎨" * 500)
        caption = bot.join_action("a" * 1000, "b" * 1000)
        self.assertEqual(len(caption.encode("utf-16-le")), 2048)
        self.assertEqual(bot.split_action(caption)[0], "a" * 1000)


class GraphTests(unittest.TestCase):
    def assert_links_are_valid(self, graph):
        for node in graph.values():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    self.assertIn(value[0], graph)

    def test_a_video_starts_from_the_same_picture(self):
        picture = bot.build_graph("a cat", "my.safetensors", "story", 5)
        graph = bot.build_video_graph(picture, "it jumps", "story", 6)
        self.assert_links_are_valid(graph)
        self.assertEqual(graph["sample"], picture["sample"])
        self.assertEqual(graph["v_rgb"]["inputs"]["image"], ["decode", 0])
        self.assertEqual(graph["save"]["class_type"], "SaveVideo")
        self.assertEqual(graph["v_half"]["inputs"]["height"], 672)
        # Both passes also end on the picture, which keeps the face from drifting.
        for name in ("v_half_pinned", "v_full_pinned"):
            pinned = graph[name]["inputs"]
            self.assertEqual((pinned["image"], pinned["frame_idx"]), (["v_image", 0], -1))

    def test_links_are_valid_and_the_lora_is_used(self):
        graph = bot.build_graph("a cat", "my.safetensors", "tall", 5)
        self.assert_links_are_valid(graph)
        self.assertEqual(graph["lora"]["inputs"]["lora_name"], "my.safetensors")
        self.assertEqual(graph["cache"]["inputs"]["model"], ["lora", 0])
        self.assertEqual(graph["latent"]["inputs"]["height"], 1280)
        self.assertTrue(graph["text"]["inputs"]["prompt"].startswith("a cat. "))

    def test_sizes_are_multiples_of_32(self):
        for width, height in bot.SIZES.values():
            self.assertEqual((width % 32, height % 32), (0, 0))
        self.assertEqual(bot.VIDEO_SIZES.keys(), bot.SIZES.keys())
        for width, height in bot.VIDEO_SIZES.values():
            self.assertEqual((width % 64, height % 64), (0, 0))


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
    def run_generate(self, server, comfy, order=None):
        generator = bot.Generator()
        with (
            patch.dict("os.environ", LORA_NAME="my.safetensors", PROMPT_PREFIX="me, "),
            patch("telegram_bot.subprocess.Popen", return_value=server),
            patch("telegram_bot.comfy", side_effect=comfy) as self.comfy,
            patch("telegram_bot.telegram", return_value={}) as telegram,
        ):
            try:
                generator.generate.local("7", order or bot.Order("a cat", "square", 5), 9)
            finally:
                calls = [call.args for call in telegram.call_args_list]
                self.sent = [args for args in calls if args[0] != "editMessageText"]
                self.methods = [args[0] for args in self.sent]

    def answers(self, **outputs):
        history = {"id": {"outputs": outputs, "status": {}}}
        return [b'{"prompt_id": "id"}', json.dumps(history).encode()]

    def drawing(self):
        file = {"filename": "a.png", "subfolder": "", "type": "temp"}
        return [*self.answers(save={"images": [file]}), b"png"]

    def test_sends_the_picture(self):
        server = Mock(**{"poll.return_value": None})
        self.run_generate(server, [b"{}", *self.drawing()])
        self.assertEqual(self.methods, ["sendPhoto", "deleteMessage"])
        _, fields, file = self.sent[0]
        self.assertEqual((fields["caption"], file), ("a cat", ("photo", b"png")))
        self.assertIn("square:5:file", fields["reply_markup"])
        server.kill.assert_not_called()

    def test_full_size_is_a_file(self):
        server = Mock(**{"poll.return_value": None})
        order = bot.Order("a cat", "square", 5, kind="file")
        self.run_generate(server, [b"{}", *self.drawing()], order)
        method, fields, file = self.sent[0]
        self.assertEqual((method, file), ("sendDocument", ("document", b"png")))
        # So that a reply to the file can change the picture too.
        self.assertEqual(fields["caption"], "a cat")
        self.assertIn("square:5:file", fields["reply_markup"])

    def test_a_video_is_sent_with_its_motion(self):
        server = Mock(**{"poll.return_value": None})
        written = self.answers(show={"text": ["It waves."]})
        order = bot.Order("a cat", "story", 5, "waves", "video")
        self.run_generate(server, [b"{}", *written, *self.drawing()], order)
        method, fields, file = self.sent[0]
        self.assertEqual((method, file), ("sendVideo", ("video", b"png")))
        self.assertEqual((fields["caption"], fields["height"]), ("a cat\n\n🎬 waves", 1344))
        retake = json.loads(fields["reply_markup"])["inline_keyboard"][0][0]["callback_data"]
        update = tap(retake, caption=fields["caption"])
        self.assertEqual(bot.parse_update(update, {"7"})[1], order)
        graph = self.comfy.call_args_list[3].args[1]["prompt"]
        self.assertTrue(graph["v_text"]["inputs"]["text"].startswith("a cat. It waves. "))
        self.assertTrue(graph["text"]["inputs"]["prompt"].startswith("me, a cat. "))

    def test_a_change_rewrites_the_prompt(self):
        server = Mock(**{"poll.return_value": None})
        written = self.answers(show={"text": ['"a red\ncat"']})
        order = bot.Order("a cat", "square", 5, change="red")
        self.run_generate(server, [b"{}", *written, *self.drawing()], order)
        self.assertEqual(self.sent[0][1]["caption"], "a red cat")
        graph = self.comfy.call_args_list[3].args[1]["prompt"]
        self.assertTrue(graph["text"]["inputs"]["prompt"].startswith("me, a red cat"))

    def test_a_rewritten_prompt_is_checked_too(self):
        server = Mock(**{"poll.return_value": None})
        written = self.answers(show={"text": ["a nude cat"]})
        self.run_generate(server, [b"{}", *written], bot.Order("a cat", change="x"))
        self.assertEqual(self.methods, ["sendMessage", "deleteMessage"])
        self.assertEqual(self.sent[0][1]["text"], bot.REPLIES["blocked"])

    def assert_failure_can_be_retried(self, order):
        self.assertEqual(self.methods, ["sendMessage", "deleteMessage"])
        fields = self.sent[0][1]
        data = fields["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        update = tap(data, text=fields["text"])
        self.assertEqual(bot.parse_update(update, {"7"})[1], order)

    def test_failed_start_is_reported_and_not_left_running(self):
        server = Mock(**{"poll.return_value": 1})
        with self.assertRaisesRegex(RuntimeError, "did not start"):
            self.run_generate(server, ConnectionRefusedError())
        self.assert_failure_can_be_retried(bot.Order("a cat", "square", 5))
        server.kill.assert_called_once()

    def test_hung_comfyui_is_killed(self):
        server = Mock(**{"poll.return_value": None})
        order = bot.Order("a cat", "square", 5, change="red")
        with self.assertRaises(TimeoutError):
            self.run_generate(server, [b"{}", TimeoutError()], order)
        self.assert_failure_can_be_retried(bot.Order("a cat, red", "square", 5))
        server.kill.assert_called_once()

    def test_a_failed_video_keeps_what_happens(self):
        server = Mock(**{"poll.return_value": None})
        order = bot.Order("a cat", "square", 5, "waves", "video")
        with self.assertRaises(TimeoutError):
            self.run_generate(server, [b"{}", TimeoutError()], order)
        self.assert_failure_can_be_retried(order)


if __name__ == "__main__":
    unittest.main()
