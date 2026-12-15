# Offline tests for telegram fan-out: one id behaves as before, several ids
# each get the message, and one target failing never blocks the others.
# No network: requests.get / requests.post are faked.
import copy
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m

PRIVATE = "8120429861"
CHANNEL = "-1005659762164"
PHOTO = b"\x89PNG\r\n\x1a\n"


class FakeResponse(object):
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


class FakeTelegram(object):
    """posts records every call; behavior maps a chat id to (ok, description)."""

    def __init__(self, behavior=None):
        self.behavior = dict(behavior or {})
        self.calls = []

    def post(self, url, data=None, files=None, timeout=None):
        chat = str((data or {}).get("chat_id") or "")
        self.calls.append({"url": url, "chat_id": chat, "data": data or {}, "files": files})
        ok, description = self.behavior.get(chat, (True, ""))
        return FakeResponse({"ok": ok, "description": description}, status=200 if ok else 400)

    def sent(self, api="sendMessage"):
        return [c for c in self.calls if c["url"].endswith("/" + api)]

    def chats(self, api="sendMessage"):
        return [c["chat_id"] for c in self.sent(api)]


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({"TELEGRAM_BOT_TOKEN": "123:test", "TELEGRAM_CHAT_ID": ""})
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)


class ChatIdListTest(Base):
    def test_one_id(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = PRIVATE
        self.assertEqual(m.telegram_chat_ids(), [PRIVATE])

    def test_several_ids_in_order_without_blanks_or_repeats(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = " {0} , {1} , {0} , ".format(PRIVATE, CHANNEL)
        self.assertEqual(m.telegram_chat_ids(), [PRIVATE, CHANNEL])

    def test_empty(self):
        self.assertEqual(m.telegram_chat_ids(), [])


class TextTest(Base):
    def test_one_id_is_one_send(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = PRIVATE
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("hello"))
        self.assertEqual(tg.chats(), [PRIVATE])
        self.assertEqual(tg.calls[0]["data"]["text"], "hello")

    def test_every_id_gets_the_message(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("hello"))
        self.assertEqual(tg.chats(), [PRIVATE, CHANNEL])

    def test_a_failure_does_not_stop_the_next_target(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram({PRIVATE: (False, "chat not found")})
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("hello"))
        self.assertEqual(tg.chats(), [PRIVATE, CHANNEL])

    def test_a_failure_on_the_last_target_still_keeps_the_delivery(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram({CHANNEL: (False, "bot is not a member")})
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("hello"))
        self.assertEqual(tg.chats(), [PRIVATE, CHANNEL])

    def test_all_targets_failing_is_a_failure(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        behavior = {PRIVATE: (False, "no"), CHANNEL: (False, "no")}
        tg = FakeTelegram(behavior)
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertFalse(m.telegram_send("hello"))
        self.assertEqual(tg.chats(), [PRIVATE, CHANNEL])

    def test_no_chat_id_sends_nothing(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertFalse(m.telegram_send("hello"))
        self.assertEqual(tg.calls, [])

    def test_reply_markup_goes_to_each_target(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram()
        markup = {"inline_keyboard": [[{"text": "ACK", "callback_data": "ack:1"}]]}
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("urgent", reply_markup=markup))
        for call in tg.sent():
            self.assertEqual(json.loads(call["data"]["reply_markup"]), markup)

    def test_explicit_chats_target_only_those(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send("only you", chats=[CHANNEL]))
        self.assertEqual(tg.chats(), [CHANNEL])


class PhotoTest(Base):
    def test_every_id_gets_the_picture(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send_photo("caption", PHOTO))
        self.assertEqual(tg.chats("sendPhoto"), [PRIVATE, CHANNEL])
        self.assertEqual(tg.sent("sendMessage"), [])

    def test_only_the_chat_that_missed_the_picture_gets_the_text(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram({CHANNEL: (False, "chat not found")})
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.telegram_send_photo("caption", PHOTO))
        self.assertEqual(tg.chats("sendPhoto"), [PRIVATE, CHANNEL])
        self.assertEqual(tg.chats("sendMessage"), [CHANNEL])

    def test_no_picture_anywhere_falls_back_to_text_everywhere(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        tg = FakeTelegram({PRIVATE: (False, "no"), CHANNEL: (False, "no")})
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            # telegram refused the text too here, so the alert counts as failed
            self.assertFalse(m.telegram_send_photo("caption", PHOTO))
        self.assertEqual(tg.chats("sendPhoto"), [PRIVATE, CHANNEL])
        self.assertEqual(tg.chats("sendMessage"), [PRIVATE, CHANNEL])


class CommandPassTest(Base):
    def _updates(self, chat_id, text="/mode"):
        return [{"update_id": 7, "message": {
            "message_id": 1, "chat": {"id": chat_id, "type": "group"},
            "date": time.time(), "text": text}}]

    def _run(self, chat_id, text="/mode"):
        watcher = m.Watcher(None)
        tg = FakeTelegram()
        get = FakeResponse({"ok": True, "result": self._updates(chat_id, text)})
        with mock.patch.object(m.requests, "get", return_value=get), \
                mock.patch.object(m.requests, "post", side_effect=tg.post):
            answered = m.answer_telegram_commands(watcher)
        return answered, tg

    def test_a_second_chat_is_answered_in_its_own_chat(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        answered, tg = self._run(int(CHANNEL))
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])

    def test_a_foreign_chat_is_not_answered(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        answered, tg = self._run(-999999)
        self.assertEqual(answered, 0)
        # The '/' menu registration is not a message to anyone; nothing is sent.
        self.assertEqual(tg.chats(), [])


if __name__ == "__main__":
    unittest.main()
