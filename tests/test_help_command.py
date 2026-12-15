# Offline tests for /help and the '/' command menu (setMyCommands).
# No network: telegram is faked, so nothing leaves the process.
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

PRIVATE = "8120429861"
CHANNEL = "-1005659762164"
DATE = "20261217"
LATER = "29991231"      # a last date that never arrives
OVER = "20000101"       # a last date long past


class FakeResponse(object):
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


class FakeTelegram(object):
    """Records every sendMessage and every setMyCommands call."""

    def __init__(self, set_commands_ok=True):
        self.calls = []
        self.set_commands = []
        self._ok = set_commands_ok

    def post(self, url, data=None, files=None, timeout=None):
        data = data or {}
        if url.endswith("/setMyCommands"):
            self.set_commands.append(data)
            if not self._ok:
                return FakeResponse({"ok": False, "description": "Bad Request: refused"})
            return FakeResponse({"ok": True, "result": True})
        self.calls.append({"url": url, "chat_id": str(data.get("chat_id") or ""),
                           "text": data.get("text") or ""})
        return FakeResponse({"ok": True, "description": ""})

    def chats(self):
        return [c["chat_id"] for c in self.calls if c["url"].endswith("/sendMessage")]

    def texts(self):
        return [c["text"] for c in self.calls if c["url"].endswith("/sendMessage")]


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "TELEGRAM_BOT_TOKEN": "123:test", "TELEGRAM_CHAT_ID": PRIVATE,
            "STATE_FILE": "",
            "SECOND_ENABLED": True, "SECOND_DATE": DATE, "SECOND_LAST_DATE": LATER,
            "SECOND_TIMES": "10:05,13:10,16:15,19:20",
            "PINNED_ENABLED": True, "PINNED_DATE": DATE, "PINNED_LAST_DATE": LATER,
            "PINNED_TIMES": "15:35",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def updates(self, chat_id, text):
        return [{"update_id": 9, "message": {
            "message_id": 1, "chat": {"id": chat_id, "type": "private"},
            "date": time.time(), "text": text}}]

    def channel_updates(self, chat_id, text, date=None):
        """A command typed in a channel arrives as a channel_post."""
        return [{"update_id": 11, "channel_post": {
            "message_id": 5,
            "chat": {"id": chat_id, "type": "channel",
                     "title": m._t("ZzJTVyCrkqj2S/W6Az6hTjjgf0bSPpaVkWHOQtBJbSycTK1Y960Ld2egCPJV9TPLYVzbRWaAO7JP2Y5Kdocv"), "username": "subject_cancel_alarm"},
            "sender_chat": {"id": chat_id, "type": "channel",
                            "title": m._t("ZzJTmTIfOWqnr2zK/XihY0Dy+SE4OS0VLAUe0s5cfz+puj9hk72PBoQU5Ow2ZtR1Mgp/iYduNvk+O9SUeV+z")},
            "date": time.time() if date is None else date, "text": text}}]

    def run_update(self, updates, tg=None):
        """One command pass over the given updates; also returns the get call."""
        tg = tg or FakeTelegram()
        body = FakeResponse({"ok": True, "result": updates})
        with mock.patch.object(m.requests, "get", return_value=body) as get, \
                mock.patch.object(m.requests, "post", side_effect=tg.post):
            answered = m.answer_telegram_commands(self.w)
        return answered, tg, get

    def run_command(self, text, chat_id=PRIVATE, tg=None):
        tg = tg or FakeTelegram()
        body = FakeResponse({"ok": True, "result": self.updates(chat_id, text)})
        with mock.patch.object(m.requests, "get", return_value=body), \
                mock.patch.object(m.requests, "post", side_effect=tg.post):
            answered = m.answer_telegram_commands(self.w)
        return answered, tg


class HelpTextTest(Base):
    def test_every_answered_command_is_listed(self):
        text = m.telegram_help_text(self.w)
        for word in ("/status", "/mode", "/ping", "/help", "/start", "/ack"):
            self.assertIn(word, text)

    def test_every_menu_entry_is_in_the_help(self):
        text = m.telegram_help_text(self.w)
        for entry in m.TELEGRAM_COMMANDS:
            self.assertIn("/" + entry["command"], text)

    def test_each_command_carries_a_korean_description(self):
        text = m.telegram_help_text(self.w)
        self.assertIn(m._t("ZzLqZg009amFNixq9yYhYby1AyC5RezChteaD4IbNWm8A+NRzKrfXOW9rbs="), text)          # /status
        self.assertIn("모드", text)            # /mode
        self.assertIn("명령어 목록", text)      # /help
        self.assertIn("긴급 알림", text)        # /ack

    def test_the_five_minute_reply_window_is_stated(self):
        self.assertIn("5분", m.telegram_help_text(self.w))

    def test_the_axis_count_matches_the_status_answer(self):
        self.assertIn(m._t("ZzL6w+7Y5HyF716UFhCvuY2WPhV9XFDaGPAfFT1B8wkOWToAstB8jwAi0QKnI0kArrI1+5GWAKDCjCvMvHK6unU="), m.telegram_help_text(self.w))
        self.assertIn("총 4곳", m.telegram_status_text(self.w))

    def test_a_finished_axis_leaves_the_help_count(self):
        m.CONFIG["SECOND_LAST_DATE"] = OVER
        self.assertIn(m._t("ZzIdwv+kEvAGU165KJzi125utre4T+v6b3XLfmAM2QxS0MjoYBVumsjk9bQpI8AInigy+iOCuB1MkT+6LDjZM4E="), m.telegram_help_text(self.w))

    def test_a_broken_axis_record_never_breaks_the_help(self):
        with mock.patch.object(m, "status_sources", side_effect=RuntimeError("boom")):
            text = m.telegram_help_text(self.w)
        self.assertIn("/status", text)
        self.assertNotIn(m._t("ZzJ85vF/ce0jU7XyjbPrslgJzB0jFA6GYWsB3yo2nqQ4fAJIAEGBRsY5q0lYkz0Qgw=="), text)

    def test_the_help_fits_one_telegram_message(self):
        self.assertLess(len(m.telegram_help_text(self.w)), 4096)


class HelpCommandTest(Base):
    def test_help_answers_the_asking_chat_only(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        answered, tg = self.run_command("/help", int(CHANNEL))
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertIn("사용 가능한 명령어", tg.texts()[0])

    def test_start_answers_with_the_same_help(self):
        answered, tg = self.run_command("/start")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.texts()[0], m.telegram_help_text(self.w))

    def test_a_bot_suffix_still_reaches_help(self):
        answered, tg = self.run_command(m._t("ZzJI1HlUDNfpBJJ1Bl1z7b0+Dgx15seHtZNYGK1yynTKrN5jLjvn6S2Ly2OgxGLhvAl4WViGPg=="))
        self.assertEqual(answered, 1)
        self.assertIn("/status", tg.texts()[0])

    def test_a_foreign_chat_gets_no_help(self):
        answered, tg = self.run_command("/help", -999999)
        self.assertEqual(answered, 0)
        self.assertEqual(tg.calls, [])


class MenuRegistrationTest(Base):
    def test_the_menu_lists_the_supported_commands(self):
        menu = m.telegram_commands_menu()
        self.assertEqual([c["command"] for c in menu],
                         ["status", "mode", "help", "ack"])
        for entry in menu:
            self.assertTrue(entry["description"])
            self.assertLessEqual(len(entry["description"]), 256)

    def test_registration_sends_set_my_commands_and_no_message(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertTrue(m.register_telegram_commands(self.w))
        self.assertEqual(len(tg.set_commands), 1)
        self.assertEqual(tg.calls, [])                      # no message sent
        sent = json.loads(tg.set_commands[0]["commands"])
        self.assertEqual(sent, m.telegram_commands_menu())

    def test_an_unchanged_menu_is_not_sent_again(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            m.register_telegram_commands(self.w)
            self.assertFalse(m.register_telegram_commands(self.w))
        self.assertEqual(len(tg.set_commands), 1)

    def test_a_changed_menu_is_registered_again(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            m.register_telegram_commands(self.w)
            self.w.tg_commands_sig = "another-menu"
            self.assertTrue(m.register_telegram_commands(self.w))
        self.assertEqual(len(tg.set_commands), 2)

    def test_a_week_later_the_menu_is_registered_again(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            m.register_telegram_commands(self.w, now=1000.0)
            stale = 1000.0 + m.TELEGRAM_COMMANDS_REFRESH_SEC + 1
            self.assertTrue(m.register_telegram_commands(self.w, now=stale))
        self.assertEqual(len(tg.set_commands), 2)

    def test_a_refused_registration_is_retried_next_run(self):
        tg = FakeTelegram(set_commands_ok=False)
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertFalse(m.register_telegram_commands(self.w))
        self.assertEqual(self.w.tg_commands_at, 0.0)
        self.assertEqual(self.w.tg_commands_sig, "")
        with mock.patch.object(m.requests, "post", side_effect=tg.post):
            self.assertFalse(m.register_telegram_commands(self.w))
        self.assertEqual(len(tg.set_commands), 2)

    def test_no_token_means_no_request(self):
        m.CONFIG["TELEGRAM_BOT_TOKEN"] = ""
        with mock.patch.object(m.requests, "post") as post:
            self.assertFalse(m.register_telegram_commands(self.w))
        self.assertFalse(post.called)

    def test_a_failed_registration_never_breaks_the_command_pass(self):
        tg = FakeTelegram()
        with mock.patch.object(m.requests, "post", side_effect=tg.post), \
                mock.patch.object(m, "register_telegram_commands",
                                  side_effect=RuntimeError("boom")):
            try:
                answered = m.answer_telegram_commands(self.w)
            except RuntimeError:
                self.fail("the command pass must swallow a menu failure")
        self.assertEqual(answered, 0)

    def test_the_command_pass_registers_the_menu_once(self):
        tg = FakeTelegram()
        answered, tg = self.run_command("/help", tg=tg)
        self.assertEqual(answered, 1)
        self.assertEqual(len(tg.set_commands), 1)
        answered, tg = self.run_command("/help", tg=tg)
        self.assertEqual(answered, 1)
        self.assertEqual(len(tg.set_commands), 1)            # unchanged menu

    def test_the_registration_survives_a_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            m.CONFIG["STATE_FILE"] = os.path.join(d, "state.json")
            w = m.Watcher(None)
            w.tg_commands_at = 1765000000.0
            w.tg_commands_sig = "abc123"
            w.save_state()
            again = m.Watcher(None)
            again.load_state()
            self.assertAlmostEqual(again.tg_commands_at, 1765000000.0)
            self.assertEqual(again.tg_commands_sig, "abc123")


class ChannelPostCommandTest(Base):
    """A command typed in the registered channel must be answered there."""

    def setUp(self):
        Base.setUp(self)
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)

    def run_channel(self, text, chat_id=CHANNEL, date=None, tg=None):
        return self.run_update(self.channel_updates(chat_id, text, date=date), tg=tg)

    def test_the_pass_asks_telegram_for_channel_posts(self):
        answered, tg, get = self.run_channel("/help")
        sent = json.loads(get.call_args[1]["params"]["allowed_updates"])
        self.assertIn("channel_post", sent)
        self.assertIn("message", sent)               # a private chat still works
        self.assertIn("callback_query", sent)        # the ACK button still works

    def test_help_in_the_channel_is_answered_in_the_channel(self):
        answered, tg, get = self.run_channel("/help")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertEqual(tg.texts()[0], m.telegram_help_text(self.w))

    def test_status_in_the_channel_is_answered_in_the_channel(self):
        answered, tg, get = self.run_channel("/status")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertEqual(tg.texts()[0], m.telegram_status_text(self.w))

    def test_mode_in_the_channel_is_answered_in_the_channel(self):
        answered, tg, get = self.run_channel("/mode")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertEqual(tg.texts()[0], m.TELEGRAM_MODE_TEXT)

    def test_ping_in_the_channel_is_answered(self):
        answered, tg, get = self.run_channel("/ping")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])

    def test_a_korean_word_in_the_channel_is_answered(self):
        answered, tg, get = self.run_channel("상태")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])

    def test_a_bot_suffix_in_the_channel_still_reaches_help(self):
        answered, tg, get = self.run_channel(m._t("ZzLdW40to8hynm3x5az2hNP3iobR/++uA7W48m/l+b7ra6c0XfiOI1ssWCxK3rWoAnJPo1LRwA=="))
        self.assertEqual(answered, 1)
        self.assertIn("사용 가능한 명령어", tg.texts()[0])

    def test_ack_in_the_channel_is_answered_in_the_channel(self):
        answered, tg, get = self.run_channel("/ack")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertIn("acknowledge", tg.texts()[0])

    def test_an_unregistered_channel_gets_nothing(self):
        answered, tg, get = self.run_channel("/help", chat_id=-1009999999999)
        self.assertEqual(answered, 0)
        self.assertEqual(tg.calls, [])

    def test_an_old_channel_post_is_not_answered(self):
        answered, tg, get = self.run_channel("/help", date=time.time() - 7200)
        self.assertEqual(answered, 0)
        self.assertEqual(tg.calls, [])

    def test_the_channel_post_is_confirmed_so_it_is_not_read_twice(self):
        self.w.tg_cmd_offset = 0
        self.run_channel("/help")
        self.assertEqual(self.w.tg_cmd_offset, 12)   # update_id 11 + 1

    def test_a_refused_channel_reply_never_breaks_the_pass(self):
        tg = FakeTelegram()
        tg.post = lambda url, data=None, files=None, timeout=None: FakeResponse(
            {"ok": False, "description": "Bad Request: not enough rights"})
        answered, tg, get = self.run_channel("/help", tg=tg)
        self.assertEqual(answered, 0)

    def test_a_channel_command_and_a_private_command_in_one_pass(self):
        answered, tg, get = self.run_update(
            self.channel_updates(CHANNEL, "/status") + self.updates(PRIVATE, "/help"))
        self.assertEqual(answered, 2)
        self.assertEqual(tg.chats(), [CHANNEL, PRIVATE])
        self.assertEqual(tg.texts()[0], m.telegram_status_text(self.w))
        self.assertEqual(tg.texts()[1], m.telegram_help_text(self.w))

    def test_a_channel_post_of_no_command_gets_no_reply(self):
        answered, tg, get = self.run_channel(m._t("ZzKszKAubPS/AWi/ckacQmhugJUy8UDUBnPme75QAjoZt+35+8EaHayBeO0nYQdWSSqazifHdrRL4MgQrgE/aA=="))
        self.assertEqual(answered, 0)
        self.assertEqual(tg.calls, [])


class CommandMessageTest(unittest.TestCase):
    def test_a_message_is_read(self):
        update = {"message": {"chat": {"id": 1}, "text": "/help"}}
        self.assertEqual(m.telegram_command_message(update)["text"], "/help")

    def test_a_channel_post_is_read(self):
        update = {"channel_post": {"chat": {"id": -100}, "text": "/status"}}
        msg = m.telegram_command_message(update)
        self.assertEqual(msg["text"], "/status")
        self.assertEqual(msg["chat"]["id"], -100)

    def test_a_message_wins_when_both_are_present(self):
        update = {"message": {"text": "a"}, "channel_post": {"text": "b"}}
        self.assertEqual(m.telegram_command_message(update)["text"], "a")

    def test_anything_else_is_no_message(self):
        for update in ({}, None, {"edited_message": {"text": "/help"}}, "x"):
            self.assertEqual(m.telegram_command_message(update), {})


if __name__ == "__main__":
    unittest.main()
