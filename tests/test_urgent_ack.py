# Offline tests for the urgent ack alert (S-class seats only).
# No network: every channel sender / requests call is faked.
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import megabox_songdo_dolby_alert as m

META = {"playSchdlNo": "2612201561048", "playDe": "20261220",
        "playStartTime": "2125", "playEndTime": "2359",
        "movieNm": "M", "theabExpoNm": "DOLBY",
        "restSeatCnt": 3, "totSeatCnt": 100}
NOW = 1797000000.0  # fixed epoch; showtime above is far in its future


class UrgentBase(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "URGENT_ACK_ENABLED": True,
            "URGENT_ACK_REPEAT_MINUTES": 5,
            "URGENT_ACK_MAX_SENDS": 3,
            "URGENT_ACK_TTL_MINUTES": 60,
            "PUSHOVER_ENABLED": False, "NTFY_ENABLED": False,
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "42",
            "STATE_FILE": "", "SEAT_MAP_IMAGE": False,
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.sent = []
        self._orig_send = m.telegram_send
        m.telegram_send = lambda text, reply_markup=None: (
            self.sent.append((text, reply_markup)) or True)
        self.w = m.Watcher(None)

    def tearDown(self):
        m.telegram_send = self._orig_send
        m.CONFIG.clear(); m.CONFIG.update(self._cfg)
        m.TELEGRAM_DEFERRED["active"] = False

    def start(self, seats=(("H", 12),), now=NOW, meta=None):
        return self.w.start_urgent_alert(meta or META, list(seats), now=now)


class TestTrigger(UrgentBase):
    def test_disabled_by_default_config(self):
        self.assertFalse(self._cfg["URGENT_ACK_ENABLED"])
        self.assertFalse(self._cfg["PUSHOVER_ENABLED"])
        self.assertFalse(self._cfg["NTFY_ENABLED"])
        self.assertEqual(self._cfg["PUSHOVER_APP_TOKEN"], "")
        self.assertEqual(self._cfg["NTFY_TOPIC"], "")

    def test_disabled_is_noop(self):
        m.CONFIG["URGENT_ACK_ENABLED"] = False
        self.assertIsNone(self.start())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 9999), 0)

    def test_first_send_with_ack_button(self):
        e = self.start()
        self.assertIsNotNone(e)
        self.assertEqual(e["send_count"], 1)
        self.assertEqual(len(self.sent), 1)
        text, markup = self.sent[0]
        self.assertIn("/ack " + e["id"], text)
        self.assertEqual(
            markup["inline_keyboard"][0][0]["callback_data"], "ack:" + e["id"])
        text.encode("ascii")  # urgent text stays ASCII on every channel

    def test_duplicate_and_acked_tombstone(self):
        e = self.start()
        self.assertIsNone(self.start(now=NOW + 60))
        self.assertEqual(self.w.ack_urgent_alerts(e["id"], now=NOW + 120), 1)
        self.assertIsNone(self.start(now=NOW + 180))  # tombstone until expiry
        self.assertEqual(len(self.sent), 1)

    def test_too_close_to_showtime_skipped(self):
        meta = dict(META)
        start_ts = self.w.starts_at(meta).timestamp()
        self.assertIsNone(self.start(now=start_ts - 60))  # inside close window


class TestRepeatAckExpiry(UrgentBase):
    def test_repeat_only_when_due_then_cap(self):
        e = self.start()
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 60), 0)
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 301), 1)
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 602), 1)
        self.assertEqual(e["send_count"], 3)  # cap = 3 incl. first
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 9999), 0)
        self.assertFalse(self.w.has_active_urgent(now=NOW + 9999))

    def test_ack_by_id_and_ack_all(self):
        e1 = self.start()
        e2 = self.start(seats=(("I", 13),), now=NOW + 10)
        self.assertEqual(self.w.ack_urgent_alerts("nope", now=NOW + 20), 0)
        self.assertEqual(self.w.ack_urgent_alerts(e1["id"], now=NOW + 20), 1)
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 400), 1)  # e2 only
        self.assertEqual(self.w.ack_urgent_alerts(None, now=NOW + 500), 1)
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 900), 0)

    def test_expiry_stops_repeats(self):
        self.start()
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 3601), 0)
        self.assertEqual(self.w.urgent_alerts, [])  # pruned past TTL

    def test_failed_round_does_not_burn_cap(self):
        m.telegram_send = lambda text, reply_markup=None: False
        e = self.start()
        self.assertEqual(e["send_count"], 0)
        m.telegram_send = lambda text, reply_markup=None: (
            self.sent.append((text, reply_markup)) or True)
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 30), 0)  # 60s retry gap
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 61), 1)
        self.assertEqual(e["send_count"], 1)

    def test_deferred_vpn_window_sends_nothing(self):
        m.TELEGRAM_DEFERRED["active"] = True
        e = self.start()
        self.assertEqual(self.sent, [])
        self.assertEqual(e["send_count"], 0)
        m.TELEGRAM_DEFERRED["active"] = False
        self.assertEqual(self.w.service_urgent_alerts(now=NOW + 1), 1)


class TestExternalChannels(UrgentBase):
    def _fake_post(self, calls, body=None, status=200):
        def post(url, data=None, headers=None, timeout=None):
            calls.append((url, data, headers))
            r = mock.Mock(status_code=status)
            r.json = lambda: body or {"status": 1, "receipt": "rcpt1"}
            return r
        return post

    def test_pushover_emergency_once_and_receipt_ack(self):
        m.CONFIG.update({"PUSHOVER_ENABLED": True,
                         "PUSHOVER_APP_TOKEN": "app", "PUSHOVER_USER_KEY": "usr"})
        calls = []
        with mock.patch.object(m.requests, "post", self._fake_post(calls)):
            e = self.start()
            self.w.service_urgent_alerts(now=NOW + 301)
        self.assertEqual(len(calls), 1)  # emergency repeats on device itself
        data = calls[0][1]
        self.assertEqual(data["priority"], 2)
        self.assertGreaterEqual(data["retry"], 30)
        self.assertLessEqual(data["expire"], 10800)
        self.assertEqual(e["pushover_receipt"], "rcpt1")
        # In-app ack stops telegram repeats.
        r = mock.Mock(status_code=200)
        r.json = lambda: {"status": 1, "acknowledged": 1}
        with mock.patch.object(m.requests, "get", lambda *a, **k: r):
            self.assertEqual(self.w.service_urgent_alerts(now=NOW + 900), 0)
        self.assertTrue(e["acked_at"])

    def test_ntfy_every_round(self):
        m.CONFIG.update({"NTFY_ENABLED": True, "NTFY_TOPIC": "topic-x"})
        calls = []
        with mock.patch.object(m.requests, "post",
                               self._fake_post(calls, body={}, status=200)):
            self.start()
            self.w.service_urgent_alerts(now=NOW + 301)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2]["Priority"], "urgent")
        self.assertTrue(calls[0][0].endswith("/topic-x"))

    def test_external_off_by_default_no_calls(self):
        calls = []
        with mock.patch.object(m.requests, "post", self._fake_post(calls)):
            self.start()
        self.assertEqual(calls, [])


class TestAlertIntegration(UrgentBase):
    def _alert(self, targets, new_seats, deliver):
        with mock.patch.object(m, "deliver_alert", deliver):
            return self.w.alert(META, targets, new_seats)

    def test_only_new_s_class_opens_episode(self):
        def ok(text, **kw):
            kw["on_sent"](); return "sent"
        # New priority-but-not-S seat (H11): no urgent episode.
        self._alert([("H", 11)], ["H11"], ok)
        self.assertEqual(self.w.urgent_alerts, [])
        # S seat present but not new: no urgent episode.
        self._alert([("H", 12), ("H", 11)], ["H11"], ok)
        self.assertEqual(self.w.urgent_alerts, [])
        # New S seat: episode opens after main alert delivery.
        self._alert([("H", 12)], ["H12"], ok)
        self.assertEqual(len(self.w.urgent_alerts), 1)

    def test_failed_main_alert_parks_urgent_info(self):
        def fail(text, **kw):
            kw["on_fail"](); return "failed"
        self._alert([("H", 12)], ["H12"], fail)
        self.assertEqual(self.w.urgent_alerts, [])
        self.assertEqual(self.w.pending_alerts[0]["urgent_s_seats"], [["H", 12]])
        # Pending retry success opens the episode then.
        self.assertEqual(m.retry_pending_alerts(self.w), (1, 0))
        self.assertEqual(len(self.w.urgent_alerts), 1)


class TestCommandPass(UrgentBase):
    def _updates(self, updates):
        r = mock.Mock(status_code=200)
        r.json = lambda: {"ok": True, "result": updates}
        return mock.patch.object(m.requests, "get", lambda *a, **k: r)

    def test_ack_command_and_wrong_chat_ignored(self):
        now = time.time()
        e = self.start(now=now)
        upd = [
            {"update_id": 1, "message": {"chat": {"id": 999}, "date": now,
                                         "text": "/ack"}},
            {"update_id": 2, "message": {"chat": {"id": 42}, "date": now,
                                         "text": "/ack " + e["id"]}},
        ]
        with self._updates(upd):
            m.answer_telegram_commands(self.w)
        self.assertTrue(e["acked_at"])
        self.assertEqual(self.w.tg_cmd_offset, 3)

    def test_ack_button_callback(self):
        e = self.start(now=time.time())
        upd = [{"update_id": 5, "callback_query": {
            "id": "cb1", "data": "ack:" + e["id"],
            "message": {"chat": {"id": 42}, "date": 1}}}]
        with self._updates(upd), \
                mock.patch.object(m, "_telegram_answer_callback",
                                  lambda cid, text: True):
            m.answer_telegram_commands(self.w)
        self.assertTrue(e["acked_at"])


class TestStateRoundtrip(UrgentBase):
    def test_episode_survives_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json")
            m.CONFIG["STATE_FILE"] = path
            e = self.start(now=time.time())
            self.w.save_state()
            w2 = m.Watcher(None)
            w2.load_state()
            self.assertEqual(len(w2.urgent_alerts), 1)
            self.assertEqual(w2.urgent_alerts[0]["id"], e["id"])
            self.assertEqual(w2.ack_urgent_alerts(e["id"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
