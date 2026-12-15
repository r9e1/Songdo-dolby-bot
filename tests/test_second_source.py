# Offline tests for the second source (one dated slate, cancellations only).
# No network: the http call and telegram are faked.
import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

TIMES = ["10:05", "13:10", "16:15", "19:20"]


def answer(rows):
    """A schedule answer shaped like the source's: title > site > slate."""
    return {"statusCode": 0, "data": [{
        "siteNo": "0013", "scnYmd": "20261217", "movNo": "30001790", "movNm": "Sample",
        "scnScnList": rows}]}


def row(start, free, group="018", total=624, seq="1"):
    return {"scnsNo": group, "scnsNm": m._t("ZzIKUA1Tl9tpzzzUL16lyqC8n6d2M/yvzR4ZMa7CVd6OWWHMmx4="), "scnSseq": seq, "scnsrtTm": start,
            _t("ZzKJDeMr0euZzx25YJgMH52HZ60AHmRbrspWmXLwjK5NuzgYiRb4n1MNxQ=="): free, "stcnt": total}


class FakeResponse(object):
    def __init__(self, payload, status=200, content_type="application/json"):
        self.status_code = status
        self.headers = {"Content-Type": content_type}
        self._payload = payload
        self.text = "{" if payload is not None else "<html>blocked</html>"

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class ParseTest(unittest.TestCase):
    def test_reads_the_watched_group_and_slate_only(self):
        data = answer([
            row("10:05", 6), row("13:10", 6), row("16:15", 7), row("19:20", 6),
            row("10:05", 8, group="017"),      # another group
            row("22:30", 40),                 # another start time
        ])
        got = m.parse_second_sessions(data, TIMES, "018")
        self.assertEqual(sorted(got), TIMES)
        self.assertEqual(got["16:15"]["free"], 7)
        self.assertEqual(got["16:15"]["total"], 624)

    def test_sold_out_zero_is_a_value(self):
        data = answer([row("10:05", 0)])
        got = m.parse_second_sessions(data, TIMES, "018")
        self.assertEqual(got["10:05"]["free"], 0)

    def test_other_field_names_still_read(self):
        data = {"statusCode": 0, "data": [
            {"scnsNo": "018", "scnStartTm": "13:10", _t("ZzIaHG6NdnTLf4Ql6MFYsxGz1pEQIu0+zCIAIzI0tnaiDbdGGHNji0+/chAq4kNXfw=="): 9,
             _t("ZzIhqaZFsxW9xQ4yjXwPY1AuNiAYIovu0Bwjb6gHbJsS9zuuANFsaY9acD8="): 500}]}
        got = m.parse_second_sessions(data, TIMES, "018")
        self.assertEqual(got["13:10"]["free"], 9)
        self.assertEqual(got["13:10"]["total"], 500)

    def test_a_row_without_a_count_is_skipped(self):
        data = answer([{"scnsNo": "018", "scnsrtTm": "10:05"}])
        self.assertEqual(m.parse_second_sessions(data, TIMES, "018"), {})

    def test_time_forms(self):
        self.assertEqual(m.second_hhmm("10:05"), "10:05")
        self.assertEqual(m.second_hhmm("1005"), "10:05")
        self.assertEqual(m.second_hhmm("100500"), "10:05")
        self.assertEqual(m.second_hhmm(202612171005), "10:05")
        self.assertEqual(m.second_hhmm("900"), "09:00")
        self.assertEqual(m.second_hhmm(""), "")


class MinFreeTest(unittest.TestCase):
    """The floor below which a grown count is only the cells nobody takes."""

    CFG = {"SECOND_MIN_FREE": "10:05=7,13:10=7,16:15=8,19:20=7",
           "SECOND_MIN_FREE_DEFAULT": 7}

    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update(self.CFG)

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def test_each_time_carries_its_own_floor(self):
        self.assertEqual(m.second_min_free("10:05"), 7)
        self.assertEqual(m.second_min_free("16:15"), 8)
        self.assertEqual(m.second_min_free("19:20"), 7)

    def test_a_time_not_named_uses_the_default(self):
        self.assertEqual(m.second_min_free("22:30"), 7)

    def test_a_zero_default_leaves_no_floor(self):
        m.CONFIG["SECOND_MIN_FREE_DEFAULT"] = 0
        m.CONFIG["SECOND_MIN_FREE"] = ""
        self.assertEqual(m.second_min_free("22:30"), 0)

    def test_a_time_colon_or_digits_are_the_same_key(self):
        self.assertEqual(m.second_min_free("1615"), 8)


class FloorAlertTest(unittest.TestCase):
    """A session only alerts once its free count reaches its own floor."""

    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SECOND_ENABLED": True, "SECOND_DATE": "20261217",
            "SECOND_LAST_DATE": "20261217", "SECOND_TIMES": ",".join(TIMES),
            "SECOND_FRAME_NO": "018", "SECOND_MIN_GAP_SEC": 0, "SECOND_NOTIFY_NEW_DATE": False,
            "SECOND_MIN_FREE": "10:05=7,13:10=7,16:15=8,19:20=7",
            "SECOND_MIN_FREE_DEFAULT": 7, "SECOND_CELLMAP": False,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.sent = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _capture(self, text, reply_markup=None, chats=None):
        self.sent.append(text)
        return True

    def _read(self, free):
        """free: {'10:05': n, ...} - only the named sessions are watched here."""
        rows = [{"scnsNo": "018", "scnsNm": m._t("ZzKgzCO6LhOVFyJgVbfDgk6Lvid+9cfHhzMvUQHockmPhhf5Gqc="), "scnSseq": str(i + 1),
                 "scnsrtTm": t, "scnendTm": "0000", _t("ZzKJDeMr0euZzx25YJgMH52HZ60AHmRbrspWmXLwjK5NuzgYiRb4n1MNxQ=="): n, "stcnt": 624}
                for i, (t, n) in enumerate(sorted(free.items()))]
        payload = {"statusCode": 0, "data": [{"siteNo": "0013", "scnYmd": "20261217",
                                               "movNo": "30001790", "movNm": "듄: 파트 3",
                                               "scnScnList": rows}]}
        body = FakeResponse(payload)

        def get(url, params=None, headers=None, timeout=None):
            return body

        with mock.patch.object(m.requests, "get", side_effect=get), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._capture), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            return m.second_source_check(self.w)

    def test_the_corner_cell_coming_back_is_not_news(self):
        self._read({"10:05": 6, "13:10": 6, "16:15": 6, "19:20": 6})
        got = self._read({"10:05": 6, "13:10": 6, "16:15": 7, "19:20": 6})
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        # the count is still carried, so the next real one compares against 7
        self.assertEqual(self.w.second_source["prev"]["20261217|16:15"], 7)

    def test_the_six_wheelchair_cells_alone_never_alert(self):
        self._read({"10:05": 6, "13:10": 6, "16:15": 6, "19:20": 6})
        got = self._read({"10:05": 7, "13:10": 6, "16:15": 6, "19:20": 6})
        self.assertEqual(got, 1)          # 7 is the floor for 10:05: one real cell
        got = self._read({"10:05": 8, "13:10": 6, "16:15": 6, "19:20": 6})
        self.assertEqual(got, 1)

    def test_the_same_jump_on_16_15_needs_one_more(self):
        self._read({"10:05": 6, "13:10": 6, "16:15": 6, "19:20": 6})
        got = self._read({"10:05": 6, "13:10": 6, "16:15": 7, "19:20": 6})
        self.assertEqual(got, 0)
        got = self._read({"10:05": 6, "13:10": 6, "16:15": 8, "19:20": 6})
        self.assertEqual(got, 1)
        self.assertIn("여유 7 → 8", self.sent[0])

    def test_a_count_that_falls_back_below_the_floor_is_silent(self):
        self._read({"10:05": 6, "13:10": 6, "16:15": 6, "19:20": 6})
        self._read({"10:05": 6, "13:10": 6, "16:15": 9, "19:20": 6})
        self.assertEqual(len(self.sent), 1)
        got = self._read({"10:05": 6, "13:10": 6, "16:15": 7, "19:20": 6})
        self.assertEqual(got, 0)
        self.assertEqual(len(self.sent), 1)     # nothing new was said


class CheckTest(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SECOND_ENABLED": True,
            "SECOND_DATE": "20261217",
            "SECOND_LAST_DATE": "20261217",
            "SECOND_TIMES": ",".join(TIMES),
            "SECOND_MIN_GAP_SEC": 0, "SECOND_NOTIFY_NEW_DATE": False,
            "STATE_FILE": "",
            "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.watcher = m.Watcher(None)
        self.sent = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _read(self, rows):
        response = FakeResponse(answer(rows))
        with mock.patch.object(m.requests, "get", return_value=response), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            return m.second_source_check(self.watcher)

    def _capture(self, text, reply_markup=None, chats=None):
        self.sent.append(text)
        return True

    def test_first_read_only_stores_the_baseline(self):
        grown = self._read([row("10:05", 6), row("13:10", 6),
                            row("16:15", 7), row("19:20", 6)])
        self.assertEqual(grown, 0)
        self.assertEqual(self.sent, [])
        prev = self.watcher.second_source["prev"]
        self.assertEqual(prev["20261217|16:15"], 7)

    def test_a_grown_count_alerts_with_before_after_and_link(self):
        self._read([row("10:05", 6), row("13:10", 6), row("16:15", 7), row("19:20", 6)])
        grown = self._read([row("10:05", 6), row("13:10", 8),
                            row("16:15", 7), row("19:20", 6)])
        self.assertEqual(grown, 1)
        self.assertEqual(len(self.sent), 1)
        text = self.sent[0]
        self.assertIn(m._t("ZzIq+ZFUlHHAMIOLROSB9jia8p3tUcenxIgw+8BzfWLnoAJeKGrpkVjX3m3mrq7IwdSlpEpMVWGXB+a5onWzM1pO0DJtPM8atylFeko="), text)
        self.assertIn("12/17(목) 13:10", text)
        self.assertIn("📊 여유 8 / 전체 624", text)
        self.assertIn("여유 6 → 8", text)
        self.assertIn(m._t("ZzJBT1Qn1gStAqlyCvpm0+JR0PgsyVcG7ths5FyzMQ3Xl2v0FMxzBJNcLBaHIMJ8eoxvl4+gLlmtIi2lg0ZJ6ow="), text)     # the answer's own subject name
        self.assertIn(m.CONFIG["SECOND_LINK_URL"], text)
        # the new count is the next baseline
        self.assertEqual(self.watcher.second_source["prev"]["20261217|13:10"], 8)

    def test_a_shrunk_count_says_nothing(self):
        self._read([row("10:05", 6), row("13:10", 6), row("16:15", 7), row("19:20", 6)])
        grown = self._read([row("10:05", 6), row("13:10", 4),
                            row("16:15", 7), row("19:20", 6)])
        self.assertEqual(grown, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.watcher.second_source["prev"]["20261217|13:10"], 4)

    def test_the_check_stops_after_the_new_date_window(self):
        ready, _ = m.second_source_due(m.datetime(2026, 12, 18, 0, 5))
        self.assertTrue(ready)
        ready, why = m.second_source_due(m.datetime(2027, 1, 1, 0, 5))
        self.assertFalse(ready)
        self.assertIn("20261217", why)
        ready, _ = m.second_source_due(m.datetime(2026, 12, 17, 23, 59))
        self.assertTrue(ready)

    def test_a_blocked_answer_is_a_failure_not_an_alert(self):
        response = FakeResponse(None, status=403, content_type="text/html")
        with mock.patch.object(m.requests, "get", return_value=response), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture):
            with self.assertRaises(m.ApiError):
                m.second_source_check(self.watcher)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
