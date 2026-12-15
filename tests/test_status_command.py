# Offline tests for the /status answer: the registered axiss, the cells each
# one last reported, and an expired axis leaving the count.
# No network: no request is made by the report at all, and telegram is faked.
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
    def __init__(self):
        self.calls = []

    def post(self, url, data=None, files=None, timeout=None):
        self.calls.append({"url": url, "chat_id": str((data or {}).get("chat_id") or ""),
                           "text": (data or {}).get("text") or ""})
        return FakeResponse({"ok": True, "description": ""})

    def chats(self):
        return [c["chat_id"] for c in self.calls if c["url"].endswith("/sendMessage")]

    def texts(self):
        return [c["text"] for c in self.calls if c["url"].endswith("/sendMessage")]


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "TELEGRAM_BOT_TOKEN": "123:test", "TELEGRAM_CHAT_ID": "",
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


class TextTest(Base):
    def test_every_active_axis_is_counted_and_named(self):
        text = m.telegram_status_text(self.w)
        self.assertIn(m._t("ZzJTffRUIOm0AguFDu5hclL+JlsBGhwMt2HyPZ45uo/ur1pcukl7swdkNKfQomTAK9D3hYtu27IS1ImbdPqKia+z4FH3sOkfEkHTeJ4Bng=="), text)
        self.assertNotIn("종료", text)
        self.assertIn(m._t("ZzKcDsBlUsk6LM1HYUZtzYjRZh+d2eO6DmCkdnQ5+/3IDhtShBCueveDRxxQCEDpbhNKwFRgz/rZZExT+XwXnFer6Ifdyw=="), text)
        self.assertIn(m._t("ZzIAgCJINGuZSKc7iVOuSuuZzPITay0oFDgSKnrYB/oEBNNlfRhTTOqI5+VyRlXyn4cFbWnc8ikMb/vBqxKv"), text)
        self.assertIn(m._t("ZzI4lzVGo8Ap6znCKCuj5MBNYUeNdqtG3nxIigGU9qRJsAQ4am/fU8ZzG5grq2Uz+WYG5l3IcOwyE2aXPInkmchwcQqcURrYSYit7k7eycAwBn4="), text)

    def test_the_watch_of_the_sweep_is_stated_from_config(self):
        text = m.telegram_status_text(self.w)
        self.assertIn(m._t("ZzKSt3x+Kp8EFU2MwoXxmCG60wEj2t+Y7Eu83q/hvOcc8SUk7Cj4y9c3hQT6F40="), text)                 # TITLE_KEYWORD
        self.assertIn("11:00~23:59", text)
        self.assertIn("심야", text)                     # INCLUDE_AFTER_MIDNIGHT
        self.assertIn("F~K / 10~16", text)              # TARGET_ROWS / slots
        self.assertIn("HIJ 11~14", text)              # PRIORITY_ROWS / slots

    def test_the_date_scope_follows_the_sweep_setting(self):
        m.CONFIG["DATES_PER_CYCLE"] = 0
        self.assertIn("열린 날짜 전부", m.telegram_status_text(self.w))
        m.CONFIG["DATES_PER_CYCLE"] = 2
        self.assertIn("한 번에 2개 날짜", m.telegram_status_text(self.w))

    def test_the_second_slate_is_stated_with_its_times(self):
        text = m.telegram_status_text(self.w)
        self.assertIn("2026-12-17(목) 4회차 (10:05·13:10·16:15·19:20)", text)

    def test_the_pinned_session_states_its_block_and_best_row(self):
        text = m.telegram_status_text(self.w)
        self.assertIn("15:35", text)
        self.assertIn("중앙블록 GHIJKLMN", text)
        self.assertIn("★ M 11~15", text)

    def test_an_unknown_count_is_said_so_not_invented(self):
        text = m.telegram_status_text(self.w)
        self.assertEqual(text.count(m._t("ZzLjTCnCiuz12d9V7twQ64Rp5IfQzUHoiFlyf+RASVf7e/DmyJzc3QKbxDm9JLoJPdDsftya8aC7S7xUgiozrJNP2gch2CZIdDBuUHG2/7bp24Mo4YQT7J1Vn78=")), 3)

    def test_the_answer_says_it_comes_from_the_last_check(self):
        text = m.telegram_status_text(self.w)
        self.assertIn("5분 주기", text)
        self.assertIn("마지막 점검 값", text)


class SweepStateTest(Base):
    def test_the_last_sweep_is_shown_with_dates_sessions_and_cells(self):
        self.w.last_sweep = [("20261217", "1040", 12, 624),
                             ("20261217", "1350", 5, 624),
                             ("20261217", "1700", 2, 624),
                             ("20261217", "2000", 0, 624),
                             ("20261218", "1045", 30, 624)]
        self.w.last_sweep_at = time.mktime((2026, 12, 15, 13, 35, 0, 0, 0, -1))
        text = m.telegram_status_text(self.w)
        self.assertIn("12/17(목) 10:40 여유 12/624", text)
        self.assertIn("13:50 여유 5/624", text)
        self.assertIn("외 1회차", text)
        self.assertNotIn("20:00", text)                 # past the per-date cap
        self.assertIn("12/18(금) 10:45 여유 30/624", text)
        self.assertIn("마지막 점검 12/15 13:35", text)

    def test_more_dates_than_shown_are_counted(self):
        self.w.last_sweep = [("2026121{0}".format(d), "1040", 3, 624) for d in range(6, 9)]
        text = m.telegram_status_text(self.w)
        self.assertIn("… 외 1일", text)

    def test_an_older_state_file_still_reports_the_carried_counts(self):
        self.w.prev_rest = {"2612174062001": 6, "2612174062002": 2, "2612184062001": 9}
        text = m.telegram_status_text(self.w)
        self.assertIn("12/17(목) 2회차", text)
        self.assertIn("여유 6 · 2", text)
        self.assertIn("12/18(금) 1회차", text)


class ExtraCheckStateTest(Base):
    def test_the_second_source_cells_come_from_the_carried_baseline(self):
        self.w.second_source = {"prev": {"20261217|10:05": 6, "20261217|13:10": 8,
                                         "20261217|16:15": 7, "20261217|19:20": 6,
                                         "20261216|10:05": 99},
                                "last_ok": time.mktime((2026, 12, 15, 13, 35, 0, 0, 0, -1))}
        text = m.telegram_status_text(self.w)
        self.assertIn("10:05 6석", text)
        self.assertIn("19:20 6석", text)
        self.assertNotIn("99석", text)                  # another date is not ours
        self.assertIn("(12/15 13:35 기준)", text)

    def test_the_newest_read_wins_over_the_baseline(self):
        self.w.second_source = {
            "prev": {"20261217|10:05": 6},
            "last": {"date": DATE, "at": time.mktime((2026, 12, 15, 13, 40, 0, 0, 0, -1)),
                     "sessions": {"10:05": {"free": 6, "total": 624},
                                  "13:10": {"free": 2, "total": 624}}}}
        text = m.telegram_status_text(self.w)
        self.assertIn("10:05 6/624석", text)
        self.assertIn("13:10 2/624석", text)
        self.assertIn("(12/15 13:40 기준)", text)

    def test_a_blocked_cell_map_is_named_in_the_status(self):
        self.w.second_source = {"cellmap": {"ok": False, "at": time.time(),
                                           "note": "HTTP 401"}}
        text = m.telegram_status_text(self.w)
        self.assertIn(m._t("ZzJCbyqFVzVRW+G8RCAMtVba827xMxZ6XoZK4sIwcrG/qKhrB7wMerHu/LaBmdzMXkIyLRJt4Ib3ZCU6TN7qIOs="), text)

    def test_the_pinned_subject_comes_from_the_read(self):
        self.w.pinned = {"prev": {"20261217|15:35": 9},
                         "last": {"date": DATE, "at": time.time(),
                                  "sessions": {"15:35": {"free": 9, "total": 200,
                                                         "subject": "듄: 파트 3",
                                                         "group": m._t("ZzLHPnKmKJE5rRDBF298aRehSYrcLKiCFqK/MWBssM/YEMX0sxVjpdU0Tk+Anw==")}}}}
        text = m.telegram_status_text(self.w)
        self.assertIn("〈듄: 파트 3〉", text)
        self.assertIn("15:35 9/200석", text)


class ExpiredAxisTest(Base):
    def test_a_finished_axis_leaves_the_count_and_is_marked(self):
        m.CONFIG["SECOND_LAST_DATE"] = OVER
        m.CONFIG["PINNED_LAST_DATE"] = OVER
        text = m.telegram_status_text(self.w)
        self.assertIn(m._t("ZzIHPf5V/wZqBUW7BDFk0K6RTKTewpoT7+7mluhoOLv/HI+78JBPdbXRbj9SXsweXKQSPEv/ME8jfBWU3EVsPn3VOBOyk1f7379gnhvrLGyZKZJ/fCKPlUG/htI="), text)
        self.assertIn(m._t("ZzK1qwKZa86vTsMscGXpm7vaXYH53w8lZ2jokatQfZc67VmonukEG4M8kFOp/CGJ+SVcL3srXHEwkavyU8OZJQ=="), text)
        self.assertIn(m._t("ZzIOJeC+TS50zYdnlgmcXHnJcz48Bs7VvdboY7V2FFRfX8oGya4xQCj2YiMI6lSfSq2rVWJTOhYUTjrHtkdJbLbu84Y33skOS70Q46U9pBdGL8V3"), text)
        self.assertIn("만료", text)
        self.assertNotIn(m._t("ZzKj2QXqtpzTBuZWnRxEbQU/SWECfDWJg/toIHUc22gKh0a3sHJ9lQ=="), text)                # not numbered as watched
        self.assertNotIn(m._t("ZzK+eHql5DsFeB4sUJSGgOxG6/vlel6OjT28lq5SoCIV0onyVqHDYJTVe5OWTJKgPyT1J1YCJNYRXGk="), text)

    def test_one_finished_axis_leaves_the_other_counted(self):
        m.CONFIG["SECOND_LAST_DATE"] = OVER
        text = m.telegram_status_text(self.w)
        self.assertIn("(총 3곳 · 종료 1곳)", text)
        self.assertIn(m._t("ZzJEWkosWk6WC8MIrqsJRnzVEubLyRiVA/iId0lU6Z5jM4imQEEP+9BalQWb06rOx7DyahEVDIxJK4C1cG15WT8wkxxJvYlxhiGkle4fyCa+JS8="), text)

    def test_a_disabled_check_is_named_as_switched_off(self):
        m.CONFIG["PINNED_ENABLED"] = False
        text = m.telegram_status_text(self.w)
        self.assertIn("PINNED_ENABLED 설정이 꺼져 있음", text)
        self.assertIn("(총 3곳 · 종료 1곳)", text)

    def test_a_broken_due_check_never_breaks_the_answer(self):
        with mock.patch.object(m, "pinned_due", side_effect=RuntimeError("boom")):
            text = m.telegram_status_text(self.w)
        self.assertIn(m._t("ZzKrfsoIEKu92Dq052AzNsP9XJyl2CcunTVCwkU6OOGzGGpRv8DvpDBvasV0OdGz6Quge3uSIFtxkZwIHEQalb5vmKY="), text)


class CommandTest(Base):
    def setUp(self):
        Base.setUp(self)
        m.CONFIG["TELEGRAM_CHAT_ID"] = PRIVATE

    def _updates(self, chat_id, text):
        return [{"update_id": 9, "message": {
            "message_id": 1, "chat": {"id": chat_id, "type": "private"},
            "date": time.time(), "text": text}}]

    def _run(self, text, chat_id=PRIVATE):
        tg = FakeTelegram()
        body = FakeResponse({"ok": True, "result": self._updates(chat_id, text)})
        with mock.patch.object(m.requests, "get", return_value=body), \
                mock.patch.object(m.requests, "post", side_effect=tg.post):
            answered = m.answer_telegram_commands(self.w)
        return answered, tg

    def test_status_answers_with_the_axiss_in_the_asking_chat(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = "{0},{1}".format(PRIVATE, CHANNEL)
        answered, tg = self._run("/status", int(CHANNEL))
        self.assertEqual(answered, 1)
        self.assertEqual(tg.chats(), [CHANNEL])
        self.assertIn(m._t("ZzLgtTgMX8E3j9cjXLtJIVg3lDySK7nsxnsiiw7Yysr+UqLhiNrIKucD0pSvjKwoZ4u69p/XipKrp/3kMR4S"), tg.texts()[0])
        self.assertIn(m._t("ZzISuKW6MVopAXjT6nWUUQ1E5cJfGRkmHamYK0jdpHFTENwV9Zpm/xU6sHaIH+FmevmbpQmYn0bV7tuwbSBOSAwsmQ=="), tg.texts()[0])

    def test_a_command_suffix_still_reaches_status(self):
        answered, tg = self._run(m._t("ZzIanwXJAc7hPG2jDBWS0qk5TKnHMZ0Fjy5IoBB95QvbPPKF1N8Bb2e7Lcdq/qhFqdTMcQQqpIio"))
        self.assertEqual(answered, 1)
        self.assertIn(m._t("ZzKNdpB8Uj2WlVPdk/dDSlMDOAoKfBtBxa5H72C3r/jW7HICUdQo1BUkyccav08q8oUn2D7S/k/CudurSX+f"), tg.texts()[0])

    def test_mode_keeps_the_one_line_answer(self):
        answered, tg = self._run("/mode")
        self.assertEqual(answered, 1)
        self.assertEqual(tg.texts()[0], m.TELEGRAM_MODE_TEXT)

    def test_help_names_the_status_command(self):
        answered, tg = self._run("/help")
        self.assertEqual(answered, 1)
        self.assertIn("/status", tg.texts()[0])

    def test_a_foreign_chat_gets_no_axis_list(self):
        m.CONFIG["TELEGRAM_CHAT_ID"] = PRIVATE
        answered, tg = self._run("/status", -999999)
        self.assertEqual(answered, 0)
        # The '/' menu registration sends no message to anyone.
        self.assertEqual(tg.chats(), [])


class StateTest(Base):
    def test_the_sweep_record_and_the_reads_survive_a_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            m.CONFIG["STATE_FILE"] = os.path.join(d, "state.json")
            self.w.last_sweep = [("20261217", "1040", 12, 624)]
            self.w.last_sweep_at = 1765000000.0
            self.w.second_source = {"prev": {"20261217|10:05": 6},
                                    "last": {"date": DATE, "at": 1765000000.0,
                                             "sessions": {"10:05": {"free": 6, "total": 624}}}}
            self.w.pinned = {"prev": {"20261217|15:35": 9},
                             "last": {"date": DATE, "at": 1765000000.0,
                                      "sessions": {"15:35": {"free": 9, "total": 200,
                                                             "subject": "듄: 파트 3"}}}}
            self.w.save_state()
            with open(m.CONFIG["STATE_FILE"], "r", encoding="utf-8") as f:
                stored = json.load(f)
            self.assertEqual(stored["last_sweep"], [["20261217", "1040", 12, 624]])
            self.assertEqual(stored["second_source"]["last"]["sessions"]["10:05"]["free"], 6)
            self.assertEqual(stored["pinned"]["last"]["sessions"]["15:35"]["subject"], "듄: 파트 3")

            again = m.Watcher(None)
            again.load_state()
            self.assertEqual(again.last_sweep, [("20261217", "1040", 12, 624)])
            self.assertAlmostEqual(again.last_sweep_at, 1765000000.0)
            self.assertIn(m._t("ZzJCvqEj62yHV9Gcx60iZxR0PTRbtySi9o/DX9ey84L0xPdNUP9e7xXAOJUfn+ty2FcSs56bXu62+8R9BhOE"), m.telegram_status_text(again))

    def test_a_sweep_record_of_a_finished_day_is_dropped(self):
        self.w.last_sweep = [("20200101", "1040", 1, 624), ("20261217", "1040", 2, 624)]
        self.w.prune_state()
        self.assertEqual(self.w.last_sweep, [("20261217", "1040", 2, 624)])


class SecondReadRecordTest(Base):
    """The counts a check reads become the /status record, not only a baseline."""

    def setUp(self):
        Base.setUp(self)
        m.CONFIG["SECOND_MIN_GAP_SEC"] = 0
        m.CONFIG["SECOND_NOTIFY_NEW_DATE"] = False
        m.CONFIG["PINNED_NOTIFY_NEW_DATE"] = False

    def test_the_second_source_read_is_recorded_with_its_group(self):
        payload = {"statusCode": 0, "data": [{
            "siteNo": "0013", "scnYmd": DATE, "movNo": "30001790", "movNm": "Sample",
            "scnScnList": [{"scnsNo": "018", "scnsNm": m._t("ZzJ5Lq7PvZ6fTfTa4+Q5Dp+/YnKXba64ebudh6ckK9Coci2wQKU="), "scnSseq": "1",
                            "scnsrtTm": "10:05", _t("ZzLTUOoLIrVuRHyZgrUB8FavFowphPXu3O+524MENrhow70ONiUCZwjF3A=="): 6, "stcnt": 624}]}]}
        body = FakeResponse(payload)
        body.text = "{"
        with mock.patch.object(m.requests, "get", return_value=body), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            m.second_source_check(self.w)
        last = self.w.second_source["last"]
        self.assertEqual(last["sessions"]["10:05"]["free"], 6)
        self.assertEqual(last["sessions"]["10:05"]["total"], 624)
        self.assertEqual(last["sessions"]["10:05"]["frame"], m._t("ZzJ6e8JX8PGwORiy0Zuvw4TxjPvjE1DVUdKhM0YErl9EXh2ia0A="))
        self.assertIn("10:05 6/624석", m.telegram_status_text(self.w))

    def test_the_pinned_read_is_recorded_with_the_subject(self):
        class Client(object):
            def premium_schedule(self, play_de, first=False, branch=None):
                return ([{"playDe": DATE, "playStartTime": "1535",
                          "theabExpoNm": m._t("ZzKC3hK1Olrw8oE/AfJhAIKp/KpJjW2bTKd6s/gGzYUMRgv0eGj5tnd/FKeOSg=="), _t("ZzIW2oAy+onnlt83w0NpQu0y5SgAkuP2wD9H4jzK10OU6BPoPwnd9Rw="): "듄: 파트 3",
                          _t("ZzKcye8qDlNHX/ezFRpLEMDzYQwzn0+9uASofwTvCOIKBsUD7iPsAwOMjsct"): 9, _t("ZzIBT32jBycD29cPM8uLqZy+2n1ZDBtqFcQYtVj9DevrQDlaxbPFQYggXes="): 200,
                          "playSchdlNo": "2612171351001"}], [], {})

            def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
                return []

        with mock.patch.object(m, "pinned_due", return_value=(True, "")):
            m.pinned_check(self.w, Client())
        last = self.w.pinned["last"]
        self.assertEqual(last["sessions"]["15:35"]["subject"], "듄: 파트 3")
        self.assertIn("〈듄: 파트 3〉", m.telegram_status_text(self.w))


if __name__ == "__main__":
    unittest.main()
