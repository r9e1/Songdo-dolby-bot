"""Golden-fixture tests for the schema drift canary. Offline only."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grid_practice as bot
_t = bot._t

GOLDEN_SCHEDULE_FIRST = {
    _t("ZzJ32C/oFArMVf7VDMIawNkFPUd77OpSaa+k1f0+oifYuFPgLtevWNFZ5g=="): [{_t("ZzLL0aS5g75r8odSDHsKOE3BgK3otfK2cVs2En3RYjayzfHhzWS377U="): "26000001", _t("ZzKPOpznydf+KkvUOy4yr8tO0JeAGyPgQI2LnREToOfo6Pb9Kb+buRg="): "Sample"}],
    _t("ZzKFESHAjChmEANOoPJ6fcJTkTguZSon+/Rqo8bznNAJwgb5jz7kZ9CP73YWEqaIew=="): [{"playDe": "20261213", "formAt": "Y"}],
    "crtPlayTimeMap": {"playDe": "20261213"},
}
GOLDEN_SCHEDULE = {
    _t("ZzIU4Za49TqFuds+E8fiRxl1LBSAzK2kLFgz+X50YrLzQNGu+pKrVq/qNVIsOu0="): [{
        "playSchdlNo": "2612134062001", "playDe": "20261213",
        "playStartTime": "1930", "playEndTime": "2200",
        _t("ZzKPOpznydf+KkvUOy4yr8tO0JeAGyPgQI2LnREToOfo6Pb9Kb+buRg="): "Sample", "theabExpoNm": bot._t("ZzIVRANEdDmwZGHbSWrWEIWPrM6j/DiYQ+GHasFHh4HZUuY8GNnc"),
        _t("ZzIXSMQb5wEbl+qbbSFOHW/6c93fpXh36fuaihecN5e7+6m9y64SpbOsII+Y"): 3, _t("ZzKoLeYHhE6mNaX4lQW2L4l2I7sqd1c+KFKILlE7Y/EU73GW01UI8i3uVyI="): 200}],
    _t("ZzKFESHAjChmEANOoPJ6fcJTkTguZSon+/Rqo8bznNAJwgb5jz7kZ9CP73YWEqaIew=="): [{"playDe": "20261213", "formAt": "Y"}],
    "crtPlayTimeMap": {},
}
GOLDEN_SLOTMAP = {
    _t("ZzKH+DYmLZXyxl5aHNucloKEGPELQEtz68vt3qFQyQWXQQ8jgiF+/t4onBJ/oA=="): [
        {"rowNm": "H", _t("ZzL4qjECtkpVnjcgAK0t6y1Y2JyeX+0lKht5Knd4yWwKQEnwCwtOhA=="): 12, _t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw="): "01"},
        {"rowNm": "H", _t("ZzL4qjECtkpVnjcgAK0t6y1Y2JyeX+0lKht5Knd4yWwKQEnwCwtOhA=="): "13", _t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw="): "02"}],
}


class GoldenFixtureTest(unittest.TestCase):
    def test_golden_schedule_first(self):
        self.assertEqual(
            bot.schema_issues_schedule(GOLDEN_SCHEDULE_FIRST, first=True), [])

    def test_golden_schedule(self):
        self.assertEqual(bot.schema_issues_schedule(GOLDEN_SCHEDULE), [])

    def test_golden_grid(self):
        self.assertEqual(bot.schema_issues_grid(GOLDEN_SLOTMAP), [])

    def test_empty_lists_are_not_drift(self):
        self.assertEqual(bot.schema_issues_schedule({_t("ZzIU4Za49TqFuds+E8fiRxl1LBSAzK2kLFgz+X50YrLzQNGu+pKrVq/qNVIsOu0="): []}), [])
        self.assertEqual(bot.schema_issues_grid({_t("ZzKH+DYmLZXyxl5aHNucloKEGPELQEtz68vt3qFQyQWXQQ8jgiF+/t4onBJ/oA=="): []}), [])


class DriftTest(unittest.TestCase):
    def test_missing_title_form_list(self):
        issues = bot.schema_issues_schedule({_t("ZzKFESHAjChmEANOoPJ6fcJTkTguZSon+/Rqo8bznNAJwgb5jz7kZ9CP73YWEqaIew=="): []})
        self.assertIn("subjectFormList missing", issues)

    def test_renamed_slot_count_field(self):
        data = copy.deepcopy(GOLDEN_SCHEDULE)
        item = data[_t("ZzIU4Za49TqFuds+E8fiRxl1LBSAzK2kLFgz+X50YrLzQNGu+pKrVq/qNVIsOu0=")][0]
        item["restSlotCount"] = item.pop(_t("ZzIXSMQb5wEbl+qbbSFOHW/6c93fpXh36fuaihecN5e7+6m9y64SpbOsII+Y"))
        issues = bot.schema_issues_schedule(data)
        self.assertTrue(any(_t("ZzIXSMQb5wEbl+qbbSFOHW/6c93fpXh36fuaihecN5e7+6m9y64SpbOsII+Y") in x for x in issues))

    def test_slot_count_type_change(self):
        data = copy.deepcopy(GOLDEN_SCHEDULE)
        data[_t("ZzIU4Za49TqFuds+E8fiRxl1LBSAzK2kLFgz+X50YrLzQNGu+pKrVq/qNVIsOu0=")][0][_t("ZzIXSMQb5wEbl+qbbSFOHW/6c93fpXh36fuaihecN5e7+6m9y64SpbOsII+Y")] = {"count": 3}
        issues = bot.schema_issues_schedule(data)
        self.assertTrue(any("expected number" in x for x in issues))

    def test_first_answer_without_any_title_list(self):
        issues = bot.schema_issues_schedule({"crtPlayTimeMap": {}}, first=True)
        self.assertTrue(issues)

    def test_grid_missing_list(self):
        self.assertEqual(bot.schema_issues_grid({}),
                         ["cellListSD01 missing"])

    def test_grid_field_drift(self):
        data = copy.deepcopy(GOLDEN_SLOTMAP)
        del data[_t("ZzKH+DYmLZXyxl5aHNucloKEGPELQEtz68vt3qFQyQWXQQ8jgiF+/t4onBJ/oA==")][0][_t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw=")]
        issues = bot.schema_issues_grid(data)
        self.assertTrue(any(_t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw=") in x for x in issues))


    def test_core_watch_fields(self):
        # Core watch fields: restCellCnt, playSchdlNo (schedule), cellStatCd (grid).
        for field in (_t("ZzIXSMQb5wEbl+qbbSFOHW/6c93fpXh36fuaihecN5e7+6m9y64SpbOsII+Y"), "playSchdlNo"):
            data = copy.deepcopy(GOLDEN_SCHEDULE)
            del data[_t("ZzIU4Za49TqFuds+E8fiRxl1LBSAzK2kLFgz+X50YrLzQNGu+pKrVq/qNVIsOu0=")][0][field]
            self.assertTrue(any(field in x
                                for x in bot.schema_issues_schedule(data)))
        data = copy.deepcopy(GOLDEN_SLOTMAP)
        for slot in data[_t("ZzKH+DYmLZXyxl5aHNucloKEGPELQEtz68vt3qFQyQWXQQ8jgiF+/t4onBJ/oA==")]:
            del slot[_t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw=")]
        self.assertTrue(any(_t("ZzKoL/uxuY6V1oYB5MPLNiLj+MQAYCHJRsokkjOVW+1dIeCEI8ws1z6vwzw=") in x
                            for x in bot.schema_issues_grid(data)))

    def test_non_object_answers(self):
        self.assertTrue(bot.schema_issues_schedule([1, 2]))
        self.assertTrue(bot.schema_issues_grid("nope"))


class CanaryBehaviourTest(unittest.TestCase):
    def _client(self):
        client = bot.ProviderClient.__new__(bot.ProviderClient)
        client._schema_seen = set()
        client.on_schema_drift = None
        return client

    def test_reports_once_per_signature(self):
        client = self._client()
        calls = []
        client.on_schema_drift = lambda *a: calls.append(a)
        self.assertTrue(client._canary("schedule", ["subjectFormList missing"]))
        self.assertFalse(client._canary("schedule", ["subjectFormList missing"]))
        self.assertEqual(len(calls), 1)

    def test_no_issues_no_report(self):
        client = self._client()
        self.assertFalse(client._canary("schedule", []))

    def test_callback_failure_never_raises(self):
        client = self._client()
        def boom(*a):
            raise RuntimeError("boom")
        client.on_schema_drift = boom
        self.assertFalse(client._canary("grid", ["cellListSD01 missing"]))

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
                "schedule", ["subjectFormList missing"], "sig1"))
            self.assertFalse(watcher.note_schema_drift(
                "schedule", ["subjectFormList missing"], "sig1"))
        finally:
            bot.deliver_alert = original
        self.assertEqual(len(sent), 1)
        self.assertIn("[SCHEMA CANARY]", sent[0])
        self.assertIn("not a cancellation alert", sent[0])


if __name__ == "__main__":
    unittest.main()
