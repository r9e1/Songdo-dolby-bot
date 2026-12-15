# Offline tests for the split targeting: the sweep's own source alerts (and the
# second branch's) reach the user's private chat only, while the two extra
# watches still reach every chat the secret lists, and a command is answered
# where it was asked. No network: requests is faked.
import copy
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

PRIVATE = "8120429861"
CHANNEL = "-1005659762164"
META = {"playSchdlNo": "2612201561048", "playDe": "20261220",
        "playStartTime": "2125", "playEndTime": "2359",
        _t("ZzJMi+QaJ9bM8etMzpRxwOFvR+iUaPq6jeDqsZTkdfRVoQAoalAh/ww="): "M", "theabExpoNm": m._t("ZzJ7QTKZw2vUCZ3CFf0w0sapnt+lEEjbhWpgFb/za6ixw8yFwIfS"),
        _t("ZzJIyUhl8X7LkrXBtWbHeuGsBb6kRYz/BY/GFbbuLOYwLFOdaq15bY8Z204v"): 3, _t("ZzKlqLOVS+W9WfWKyQ2iua3a6Zvj1bWw4N0YmXnajT7ZtKPBhAb0CQ58bpM="): 100}
DATE = "20261217"


class FakeResponse(object):
    def __init__(self, payload=None):
        self.status_code = 200
        self._payload = payload if payload is not None else {"ok": True}
        self.headers = {"Content-Type": "application/json"}
        self.text = "{"

    def json(self):
        return self._payload


class FakeTelegram(object):
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, files=None, timeout=None):
        self.calls.append({"api": str(url).rsplit("/", 1)[-1],
                           "chat_id": str((data or {}).get("chat_id") or "")})
        return FakeResponse()

    def targets(self, api="sendMessage"):
        return [c["chat_id"] for c in self.calls if c["api"] == api]


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "TELEGRAM_BOT_TOKEN": "123:test",
            "TELEGRAM_CHAT_ID": "{0},{1}".format(PRIVATE, CHANNEL),
            "STATE_FILE": "", "GRID_IMAGE": False, "URGENT_ACK_ENABLED": False,
            "NOTIFY_NEW_DATE": True, "HEARTBEAT_HOURS": 0,
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.tg = FakeTelegram()

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []


class ChatListTest(Base):
    def test_only_the_positive_ids_are_private(self):
        self.assertEqual(m.private_chat_ids(), [PRIVATE])
        self.assertEqual(m.telegram_chat_ids(), [PRIVATE, CHANNEL])

    def test_a_second_private_chat_is_kept(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "111,{0},222".format(CHANNEL)
        self.assertEqual(m.private_chat_ids(), ["111", "222"])


class MainAlertTest(Base):
    def test_the_sweep_alert_never_reaches_the_channel(self):
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            self.w.alert(META, [("H", 12)], ["H12"])
        self.assertEqual(self.tg.targets("sendMessage"), [PRIVATE])

    def test_the_sweep_alert_picture_never_reaches_the_channel(self):
        m.CONFIG["GRID_IMAGE"] = True
        slots = [{"rowNm": "H", _t("ZzIdia8Zmxq/C+RDsDrbur1VNU4xt2yio7bNA0Ux+gCP5laB5SVqwA=="): 12, _t("ZzJptWzbv2mQk0u3BUMDXumGbeFQU6vPumW2PhHmJll/P4lpNlEtbsmCWA8="): "GERN_SELL"},
                 {"rowNm": "F", _t("ZzIdia8Zmxq/C+RDsDrbur1VNU4xt2yio7bNA0Ux+gCP5laB5SVqwA=="): 10, _t("ZzJptWzbv2mQk0u3BUMDXumGbeFQU6vPumW2PhHmJll/P4lpNlEtbsmCWA8="): "CELL_TAKEN"}]
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            self.w.alert(META, [("H", 12)], ["H12"], slots=slots)
        self.assertEqual(self.tg.targets("sendPhoto"), [PRIVATE])
        self.assertEqual(self.tg.targets("sendMessage"), [])

    def test_a_new_date_notice_goes_to_the_private_chat_only(self):
        self.w.pending_notice = {DATE}
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            self.w.notify_new_dates([DATE])
        self.assertEqual(set(self.tg.targets()), {PRIVATE})

    def test_a_scan_failure_self_alert_goes_to_the_private_chat_only(self):
        self.w.fail_streak = 99
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            self.w.note_scan_failure("site unreachable")
        self.assertEqual(set(self.tg.targets()), {PRIVATE})


class ExtraWatchTest(Base):
    def _second_growth(self):
        def schedule_answer(free):
            rows = [{"scnsNo": "018", "scnsNm": m._t("ZzJ+KF1/v5Yx+hqg4Wus221reLM+CVR1djhGnqtsEdEa1+akgRA="), "scnSseq": str(i + 1),
                     "scnsrtTm": t, "scnendTm": "0000", _t("ZzIwSahTlmJVJ4Vq/ajUBbqVLTbDqh5LZBRnzq0LlnVgSDHp/SIw1nQaPA=="): free,
                     "stcnt": 624} for i, t in enumerate(["10:05", "13:10", "16:15", "19:20"])]
            return {"statusCode": 0, "data": [{"siteNo": "0013", "scnYmd": DATE,
                                               "movNo": "30001790", "movNm": "듄: 파트 3",
                                               "scnScnList": rows}]}

        def get(url, params=None, headers=None, timeout=None):
            return FakeResponse(schedule_answer(free))

        m.CONFIG.update({"SECOND_MIN_GAP_SEC": 0, "SECOND_NOTIFY_NEW_DATE": False, "SECOND_CELLMAP": False,
                         "SECOND_MIN_FREE": "", "SECOND_MIN_FREE_DEFAULT": 0,
                         "SECOND_DUE": True})
        with mock.patch.object(m.requests, "get", side_effect=get), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            for free in (6, 9):
                m.second_source_check(self.w)

    def test_the_second_alert_reaches_every_chat(self):
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            self._second_growth()
        self.assertEqual(set(self.tg.targets()), {PRIVATE, CHANNEL})

    def test_the_pinned_alert_reaches_every_chat(self):
        class Client(object):
            def premium_schedule(self, play_de, first=False, branch=None):
                return ([{"playDe": DATE, "playStartTime": "1535", "playEndTime": "1812",
                          "theabExpoNm": m._t("ZzLiLhEnU3IMKnglZiexhe8UPl/MoQVstSkH4qygYv5fOvrYppDjjGhBzWvU2A=="), _t("ZzJMi+QaJ9bM8etMzpRxwOFvR+iUaPq6jeDqsZTkdfRVoQAoalAh/ww="): "듄: 파트 3",
                          _t("ZzJIyUhl8X7LkrXBtWbHeuGsBb6kRYz/BY/GFbbuLOYwLFOdaq15bY8Z204v"): rest, _t("ZzKlqLOVS+W9WfWKyQ2iua3a6Zvj1bWw4N0YmXnajT7ZtKPBhAb0CQ58bpM="): 378,
                          "playSchdlNo": "2612171351018"}], [], {})

            def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
                return [{"rowNm": "M", _t("ZzIdia8Zmxq/C+RDsDrbur1VNU4xt2yio7bNA0Ux+gCP5laB5SVqwA=="): 13, _t("ZzJptWzbv2mQk0u3BUMDXumGbeFQU6vPumW2PhHmJll/P4lpNlEtbsmCWA8="): "GERN_SELL"},
                        {"rowNm": "H", _t("ZzIdia8Zmxq/C+RDsDrbur1VNU4xt2yio7bNA0Ux+gCP5laB5SVqwA=="): 12, _t("ZzJptWzbv2mQk0u3BUMDXumGbeFQU6vPumW2PhHmJll/P4lpNlEtbsmCWA8="): "GERN_SELL"}]

        m.CONFIG.update({"PINNED_MIN_GAP_SEC": 0, "PINNED_NOTIFY_NEW_DATE": False, "PINNED_GRID_IMAGE": False})
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            rest = 9
            for free in (9, 11):
                rest = free
                m.pinned_check(self.w, Client())
        self.assertEqual(set(self.tg.targets()), {PRIVATE, CHANNEL})


class DeferredTest(Base):
    def test_a_queued_alert_keeps_its_own_targets(self):
        m.TELEGRAM_DEFERRED["active"] = True
        m.deliver_alert("main", chats=m.private_chat_ids())
        m.deliver_alert("extra")
        m.TELEGRAM_DEFERRED["active"] = False
        with mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            m.flush_deferred_alerts(None)
        self.assertEqual(self.tg.targets(), [PRIVATE, PRIVATE, CHANNEL])


class CommandTest(Base):
    def test_a_command_is_answered_where_it_was_asked(self):
        updates = [{"update_id": 3, "message": {
            "message_id": 1, "chat": {"id": int(CHANNEL), "type": "group"},
            "date": time.time(), "text": "/status"}}]
        body = FakeResponse({"ok": True, "result": updates})
        with mock.patch.object(m.requests, "get", return_value=body), \
                mock.patch.object(m.requests, "post", side_effect=self.tg.post):
            m.answer_telegram_commands(self.w)
        self.assertEqual(self.tg.targets(), [CHANNEL])


if __name__ == "__main__":
    unittest.main()
