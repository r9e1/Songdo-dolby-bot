"""Golden-fixture tests for the schema drift canary. Offline only."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import megabox_songdo_dolby_alert as bot

GOLDEN_SCHEDULE_FIRST = {
    "movieList": [{"movieNo": "26000001", "movieNm": "Sample"}],
    "movieFormDeList": [{"playDe": "20261213", "formAt": "Y"}],
    "crtPlayTimeMap": {"playDe": "20261213"},
}
GOLDEN_SCHEDULE = {
    "movieFormList": [{
        "playSchdlNo": "2612134062001", "playDe": "20261213",
        "playStartTime": "1930", "playEndTime": "2200",
        "movieNm": "Sample", "theabExpoNm": "DOLBY",
        "restSeatCnt": 3, "totSeatCnt": 200}],
    "movieFormDeList": [{"playDe": "20261213", "formAt": "Y"}],
    "crtPlayTimeMap": {},
}
GOLDEN_SEATMAP = {
    "seatListSD01": [
        {"rowNm": "H", "seatNo": 12, "seatStatCd": "01"},
        {"rowNm": "H", "seatNo": "13", "seatStatCd": "02"}],
}


class GoldenFixtureTest(unittest.TestCase):
    def test_golden_schedule_first(self):
        self.assertEqual(
            bot.schema_issues_schedule(GOLDEN_SCHEDULE_FIRST, first=True), [])

    def test_golden_schedule(self):
        self.assertEqual(bot.schema_issues_schedule(GOLDEN_SCHEDULE), [])

    def test_golden_seatmap(self):
        self.assertEqual(bot.schema_issues_seatmap(GOLDEN_SEATMAP), [])

    def test_empty_lists_are_not_drift(self):
        self.assertEqual(bot.schema_issues_schedule({"movieFormList": []}), [])
        self.assertEqual(bot.schema_issues_seatmap({"seatListSD01": []}), [])


class DriftTest(unittest.TestCase):
    def test_missing_movie_form_list(self):
        issues = bot.schema_issues_schedule({"movieFormDeList": []})
        self.assertIn("movieFormList missing", issues)

    def test_renamed_seat_count_field(self):
        data = copy.deepcopy(GOLDEN_SCHEDULE)
        item = data["movieFormList"][0]
        item["restSeatCount"] = item.pop("restSeatCnt")
        issues = bot.schema_issues_schedule(data)
        self.assertTrue(any("restSeatCnt" in x for x in issues))

    def test_seat_count_type_change(self):
        data = copy.deepcopy(GOLDEN_SCHEDULE)
        data["movieFormList"][0]["restSeatCnt"] = {"count": 3}
        issues = bot.schema_issues_schedule(data)
        self.assertTrue(any("expected number" in x for x in issues))

    def test_first_answer_without_any_movie_list(self):
        issues = bot.schema_issues_schedule({"crtPlayTimeMap": {}}, first=True)
        self.assertTrue(issues)

    def test_seatmap_missing_list(self):
        self.assertEqual(bot.schema_issues_seatmap({}),
                         ["seatListSD01 missing"])

    def test_seatmap_field_drift(self):
        data = copy.deepcopy(GOLDEN_SEATMAP)
        del data["seatListSD01"][0]["seatStatCd"]
        issues = bot.schema_issues_seatmap(data)
        self.assertTrue(any("seatStatCd" in x for x in issues))


    def test_core_watch_fields(self):
        # Bolt: restSeatCnt, playSchdlNo (schedule), seatStatCd (seat map).
        for field in ("restSeatCnt", "playSchdlNo"):
            data = copy.deepcopy(GOLDEN_SCHEDULE)
            del data["movieFormList"][0][field]
            self.assertTrue(any(field in x
                                for x in bot.schema_issues_schedule(data)))
        data = copy.deepcopy(GOLDEN_SEATMAP)
        for seat in data["seatListSD01"]:
            del seat["seatStatCd"]
        self.assertTrue(any("seatStatCd" in x
                            for x in bot.schema_issues_seatmap(data)))

    def test_non_object_answers(self):
        self.assertTrue(bot.schema_issues_schedule([1, 2]))
        self.assertTrue(bot.schema_issues_seatmap("nope"))


class CanaryBehaviourTest(unittest.TestCase):
    def _client(self):
        client = bot.MegaboxClient.__new__(bot.MegaboxClient)
        client._schema_seen = set()
        client.on_schema_drift = None
        return client

    def test_reports_once_per_signature(self):
        client = self._client()
        calls = []
        client.on_schema_drift = lambda *a: calls.append(a)
        self.assertTrue(client._canary("schedule", ["movieFormList missing"]))
        self.assertFalse(client._canary("schedule", ["movieFormList missing"]))
        self.assertEqual(len(calls), 1)

    def test_no_issues_no_report(self):
        client = self._client()
        self.assertFalse(client._canary("schedule", []))

    def test_callback_failure_never_raises(self):
        client = self._client()
        def boom(*a):
            raise RuntimeError("boom")
        client.on_schema_drift = boom
        self.assertFalse(client._canary("seatmap", ["seatListSD01 missing"]))

    def test_watcher_alert_is_distinct_and_cooled_down(self):
        watcher = bot.Watcher.__new__(bot.Watcher)
        watcher.schema_alerted_at = {}
        watcher.last_notice_at = 0.0
        watcher.save_state = lambda: None
        sent = []
        original = bot.deliver_alert
        bot.deliver_alert = lambda text, on_sent=None, **kw: (
            sent.append(text), on_sent() if on_sent else None, "sent")[2]
        try:
            self.assertTrue(watcher.note_schema_drift(
                "schedule", ["movieFormList missing"], "sig1"))
            self.assertFalse(watcher.note_schema_drift(
                "schedule", ["movieFormList missing"], "sig1"))
        finally:
            bot.deliver_alert = original
        self.assertEqual(len(sent), 1)
        self.assertIn("[SCHEMA CANARY]", sent[0])
        self.assertIn("not a cancellation alert", sent[0])


if __name__ == "__main__":
    unittest.main()
