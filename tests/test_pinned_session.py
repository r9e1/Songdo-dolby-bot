# Offline tests for the extra session elsewhere (another branch, one date,
# one time): cancelled links only, with the free central-block slots named.
# No network: the provider client is faked.
import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

DATE = "20261217"


def session(start="1535", rest=9, total=200, group=m._t("ZzIH7dm3d1FRzuY9GPqXCjkPMy2k+Ap/ekFrvR2+5iWaT3ewxoHrJzlCv4fyKQ=="),
            subject="듄: 파트 3", play_de=DATE, schdl="2612171351001"):
    return {"playDe": play_de, "playStartTime": start, "theabExpoNm": group,
            _t("ZzIhpKey7F7HaoP3tyi0xkMSLaQdbSWPh5YyCjWPl2CAykpqyXpcvu4="): subject, _t("ZzJj4D4KZnHuE09WAod5yfCyhzsZwMCWjoOPj5G6Hto07J7SGcmBuCM7vq/s"): rest, _t("ZzL4TP/d6UGcKjFsYjb3+MsekeP46Ou4pqZOu3ycaOteipv1XeuYLn3Pk5E="): total,
            "playSchdlNo": schdl}


def slot(row, no, state="GERN_SELL"):
    return {"rowNm": row, _t("ZzJ1m9uqkYxr8LKBznIgyOI2C7Pny/9c8k/hwrIivyC7BMY3xo28cQ=="): no, _t("ZzIjP2AaLt+ZOOiB5IRbsMQUyRAn6pkzxtQdJdQsxErU25l0BVZMcGAgwNs="): state}


class FakeClient(object):
    def __init__(self, sessions, grid=None, grid_error=None):
        self.sessions = sessions
        self.grid = grid if grid is not None else []
        self.grid_error = grid_error
        self.schedule_calls = []
        self.grid_calls = []

    def premium_schedule(self, play_de, first=False, branch=None):
        self.schedule_calls.append({"play_de": play_de, "branch": branch})
        return list(self.sessions), [], {}

    def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
        self.grid_calls.append({"schdl": schdl_no, "branch": branch})
        if self.grid_error:
            raise self.grid_error
        return list(self.grid)


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "PINNED_ENABLED": True,
            "PINNED_TARGET_NO": "1351",
            "PINNED_DATE": DATE,
            "PINNED_LAST_DATE": DATE,
            "PINNED_TIMES": "15:35",
            "PINNED_GROUP_KEYWORD": m._t("ZzILkgGqjhs9kkIQ7wPxdYBCM0G2bkQX796NZWhqyDGKSVzheIUy"),
            "PINNED_TITLE_KEYWORD": "듄",
            "PINNED_SLOT_DETAIL": True,
            "PINNED_GRID_IMAGE": False,
            "PINNED_MIN_GAP_SEC": 0, "PINNED_NOTIFY_NEW_DATE": False,
            "STATE_FILE": "",
            "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.watcher = m.Watcher(None)
        self.sent = []
        self.photos = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _capture(self, text, reply_markup=None, chats=None):
        self.sent.append(text)
        return True

    def _capture_photo(self, caption, photo, chats=None):
        self.photos.append((caption, photo))
        return True

    def _check(self, client):
        with mock.patch.object(m, "telegram_send", side_effect=self._capture), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._capture_photo), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            return m.pinned_check(self.watcher, client)

    def _shown(self):
        """Every caption that went out, picture or text."""
        return [c for c, _ in self.photos] + self.sent


class FindTest(Base):
    def test_reads_only_the_pinned_group_title_and_time(self):
        client = FakeClient([
            session(),                                      # the one watched
            session(group="2D"),                             # another group
            session(subject=m._t("ZzJ1q5G1IEdl39n8OgXTy8nP6H3q2gCZykpfspYLkreY0WQzDuT5uSSLpQJLHPk=")),                       # another title
            session(start="1230"),                          # another time
            session(play_de="20261218"),                    # another day
        ])
        found = m.pinned_find_sessions(client, DATE)
        self.assertEqual(sorted(found), ["15:35"])
        self.assertEqual(found["15:35"]["free"], 9)
        self.assertEqual(found["15:35"]["schdl"], "2612171351001")
        self.assertEqual(client.schedule_calls[0]["branch"], "1351")

    def test_a_free_count_of_zero_is_a_value(self):
        found = m.pinned_find_sessions(FakeClient([session(rest=0)]), DATE)
        self.assertEqual(found["15:35"]["free"], 0)


class CheckTest(Base):
    def test_first_read_only_stores_the_baseline(self):
        got = self._check(FakeClient([session(rest=9)]))
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.watcher.pinned["prev"]["20261217|15:35"], 9)

    def test_a_grown_count_alerts_with_the_best_slots(self):
        self._check(FakeClient([session(rest=9)]))
        grid = [slot("M", 12), slot("M", 13), slot("H", 10), slot("H", 8),
                slot("L", 1), slot("C", 4), slot("M", 11, state="CELL_TAKEN")]
        got = self._check(FakeClient([session(rest=11)], grid=grid))
        self.assertEqual(got, 1)
        text = self._shown()[0]
        self.assertIn(m._t("ZzLEhSMIkbHyLDKIljpTys90+K9DKZC0UjxKvs9Euz7XNvcYgFUWrVEXrK6kPXVYepKKpwwdcU4E29m6RCbNPRNnzhv1gHGjYPpFiZV6hsGAnw=="), text)
        self.assertIn("12/17(목)  15:35", text)
        self.assertIn("듄: 파트 3", text)
        self.assertIn("📊 여유 11 / 전체 200", text)
        self.assertIn("🕒", text)
        self.assertIn("여유 9 → 11", text)
        self.assertIn("M12", text)
        self.assertIn("🏅 최우선(M)", text)          # the user's preferred row
        self.assertIn("⭐ 중앙블록 GHIJKLMN / 9~16 · ★ M 11~15", text)
        self.assertIn("· 그 외: H10", text)          # the rest of the block
        self.assertIn("🔗 연속: M12+M13", text)
        self.assertNotIn("C4", text)                 # outside the central block
        # A cell of a block row outside the central columns is not the
        # user's cell: H8 and L1 opened too, and neither is named.
        self.assertNotIn("H8", text)
        self.assertNotIn("L1", text)
        self.assertNotIn("M11", text)                # not on sale
        self.assertIn(m.CONFIG["PINNED_LINK_URL"], text)
        self.assertEqual(self.watcher.pinned["prev"]["20261217|15:35"], 11)

    def test_a_shrunk_count_says_nothing(self):
        self._check(FakeClient([session(rest=9)]))
        got = self._check(FakeClient([session(rest=6)]))
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.watcher.pinned["prev"]["20261217|15:35"], 6)

    def test_no_matching_session_is_a_failure(self):
        with self.assertRaises(m.ApiError):
            self._check(FakeClient([session(start="1230")]))
        self.assertEqual(self.sent, [])

    def test_an_unreadable_grid_still_alerts_on_the_count(self):
        self._check(FakeClient([session(rest=9)]))
        client = FakeClient([session(rest=12)], grid_error=m.GridUnavailable("empty grid"))
        got = self._check(client)
        self.assertEqual(got, 1)
        text = self._shown()[0]
        self.assertIn("📊 여유 12 / 전체 200", text)
        self.assertIn("여유 9 → 12", text)
        self.assertIn(m._t("ZzJ5tWq2xrX2FGeoEDsupGIsqCHPurIZ8x83dRsreABLLvQBLFDUmme0NPF5A7ZiwZJDZUIeglOGB+Z9"), text)

    def test_the_check_stops_after_the_new_date_window(self):
        # The slate day ends the cancellation watch, but new-date probing
        # continues for PINNED_NEW_DATE_UNTIL_DAYS past it.
        ready, _ = m.pinned_due(m.datetime(2026, 12, 18, 0, 5))
        self.assertTrue(ready)
        ready, why = m.pinned_due(m.datetime(2027, 1, 1, 0, 5))
        self.assertFalse(ready)
        self.assertIn(DATE, why)


class BranchPayloadTest(unittest.TestCase):
    def test_the_branch_override_reaches_the_request(self):
        cfg = copy.deepcopy(m.CONFIG)
        try:
            m.CONFIG["TARGET_NO"] = "4062"
            client = m.ProviderClient()
            self.assertEqual(client._schedule_payload("20261217", "")[_t("ZzLMFALBngpLujpqyraCumJmncuhEkWpAzyh5OOTmy8/4M+sdgee/v8=")], "4062")
            self.assertEqual(
                client._schedule_payload("20261217", "", branch="1351")[_t("ZzLMFALBngpLujpqyraCumJmncuhEkWpAzyh5OOTmy8/4M+sdgee/v8=")], "1351")
        finally:
            m.CONFIG.clear()
            m.CONFIG.update(cfg)


if __name__ == "__main__":
    unittest.main()
