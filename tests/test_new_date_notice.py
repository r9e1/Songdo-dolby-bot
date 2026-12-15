# Offline tests for new-date notices on the two dated slates (the extra
# session and the second source). No network: clients are faked.
import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

DATE = "20261217"
NEXT = "20261218"


def session(start="1535", rest=9, group=m._t("ZzJfpg6Wv8yDOZ4Hvqd7IZdVhOG1DreNFjMTMEvuC9q8mT9dFmEQyPmHcA3Jxw=="), subject="듄: 파트 3",
            play_de=DATE):
    return {"playDe": play_de, "playStartTime": start, "theabExpoNm": group,
            _t("ZzJZQ9SZBkF9b+aRnm9FvXzcmenNqulXmNY3A0m+Ve7R/GSfDeyzEo4="): subject, _t("ZzJooB3r3UwLjRBoqz7CNKgaHOg/xyLoUvdo06CJpmNeFqencdb0hUD/UhG4"): rest, _t("ZzKLkWR1ZUNUgJ1ywVHr9Cq6qTNB3LgHHzwFuQ4rZ7qeMs+s538+TO85WvE="): 200,
            "playSchdlNo": "x"}


class PinnedClient(object):
    """Calendar lists NEXT; its schedule carries a session at a new time."""

    def __init__(self, open_dates, by_date):
        self.open_dates = open_dates
        self.by_date = by_date
        self.calls = []

    def premium_schedule(self, play_de, first=False, branch=None):
        self.calls.append(play_de)
        return list(self.by_date.get(play_de, [])), list(self.open_dates), {}


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "NOTIFY_NEW_DATE": True,
            "PINNED_ENABLED": True, "PINNED_TARGET_NO": "1351",
            "PINNED_DATE": DATE, "PINNED_LAST_DATE": DATE,
            "PINNED_TIMES": "15:35", "PINNED_GROUP_KEYWORD": m._t("ZzJez5SnIrewdKutxyHqiKtXCMd9a+4pQSCipFHdpQjhkioDCcL6"),
            "PINNED_TITLE_KEYWORD": "듄", "PINNED_NOTIFY_NEW_DATE": True,
            "PINNED_NEW_DATE_GAP_SEC": 0, "PINNED_MIN_GAP_SEC": 0,
            "PINNED_GRID_IMAGE": False,
            "SECOND_ENABLED": True, "SECOND_DATE": DATE,
            "SECOND_LAST_DATE": DATE, "SECOND_TIMES": "10:05",
            "SECOND_FRAME_NO": "018", "SECOND_NOTIFY_NEW_DATE": True,
            "SECOND_NEW_DATE_GAP_SEC": 0, "SECOND_MIN_GAP_SEC": 0,
            "SECOND_NEW_DATE_LOOKAHEAD_DAYS": 3, "SECOND_CELLMAP": False,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.sent = []
        self.ok = True

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _capture(self, text, reply_markup=None, chats=None):
        if self.ok:
            self.sent.append(text)
        return self.ok

    def _baseline(self):
        """A state that has already taken its baseline (a running watch)."""
        m._seed_new_date_baseline(m.pinned_state(self.w), [])
        m._seed_new_date_baseline(m.second_state(self.w), [])


class PinnedNewDateTest(Base):
    def _client(self):
        return PinnedClient(
            [DATE, NEXT],
            {DATE: [session()], NEXT: [session(start="1900", play_de=NEXT)]})

    def test_a_later_date_with_a_session_alerts_once(self):
        self._baseline()
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, self._client())
            again = m.pinned_new_date_probe(self.w, self._client())
        self.assertEqual(got, 1)
        self.assertEqual(again, 0)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("새 날짜가 열렸어요", self.sent[0])
        self.assertIn("12/18", self.sent[0])
        self.assertIn("19:00", self.sent[0])
        self.assertIn("듄: 파트 3", self.sent[0])
        self.assertEqual(self.w.pinned["notified_new_dates"], [NEXT])
        self.assertEqual(self.w.pinned["pending_new_dates"], [])
        self.assertEqual(
            self.w.pinned["new_date_sessions"][NEXT]["times"], ["19:00"])

    def test_a_date_without_the_title_stays_unknown(self):
        self._baseline()
        client = PinnedClient(
            [DATE, NEXT],
            {DATE: [session()],
             NEXT: [session(start="1900", subject=m._t("ZzK8NpXJM8rx+5PaiolgrgBukdWxv/7M0FNMYiRHAce1FNoZFRxCnekXsM4/I6RY"), play_de=NEXT)]})
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, client)
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.w.pinned["pending_new_dates"], [])

    def test_the_second_title_opens_too_and_status_names_it(self):
        self._baseline()
        client = PinnedClient(
            [DATE, NEXT],
            {DATE: [session()],
             NEXT: [session(start="2030", subject=m._t("ZzIPF5sQ2YhMb5Ctae9myHNs7qynzxJAsPn1dsrkKPnb8Wv++NPkUQHCwLGFiONhsB0mJA+uMGkrxia/cQ=="),
                            play_de=NEXT)]})
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, client)
        self.assertEqual(got, 1)
        self.assertIn("20:30", self.sent[0])
        self.assertIn(m._t("ZzIQ+qnm7/twUPaDCF6ptO7R0QrToVDzZzRAuXYpsbuKnLWYbSY7saBub1S5Mtw="), self.sent[0])
        text = "\n".join(m._status_pinned_lines(self.w))
        self.assertIn(m._t("ZzIlri8NWSuZuGXS6M0I48I7mSTSkxYriOM2ii8W9uuWy5yiRvLz6sSsdAc5G+uFwfmfRG6w8jj4LSgV1zYguUhq+5AqDxS0lA=="), text)
        self.assertIn("새로 열린 날짜:", text)
        self.assertIn("20:30", text)

    def test_fresh_state_records_a_later_date_without_a_notice(self):
        # state.json lost (first run / expired cache): the dates already on
        # sale are a baseline, so no notice goes out for them.
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, self._client())
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.w.pinned["notified_new_dates"], [NEXT])
        self.assertEqual(self.w.pinned["pending_new_dates"], [])
        self.assertTrue(self.w.pinned.get("new_date_baseline_at"))

    def test_a_date_opening_after_the_baseline_is_announced(self):
        open_later = PinnedClient([DATE], {DATE: [session()]})
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            first = m.pinned_new_date_probe(self.w, open_later)
            # The same watch again once the later date is on sale.
            second = m.pinned_new_date_probe(self.w, self._client())
        self.assertEqual((first, second), (0, 1))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("12/18", self.sent[0])

    def test_a_failed_send_stays_pending_and_retries(self):
        self._baseline()
        self.ok = False
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, self._client())
        self.assertEqual(got, 0)
        self.assertEqual(self.w.pinned["pending_new_dates"], [NEXT])
        self.ok = True
        with mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.pinned_new_date_probe(self.w, self._client())
        self.assertEqual(got, 1)
        self.assertEqual(self.w.pinned["pending_new_dates"], [])
        self.assertEqual(len(self.sent), 1)


class SecondNewDateTest(Base):
    def test_new_date_scope_is_one_title_here_and_both_at_the_pinned_watch(self):
        self.assertEqual(m._new_date_titles("SECOND_NEW_DATE_TITLES"), ["듄"])
        self.assertEqual(m._new_date_titles("PINNED_NEW_DATE_TITLES"),
                         [m._t("ZzIVphWsvPLiqe1Il4dTce/feuUTphG+2L+k7Q8AYw9e7FUd8odWQNVlWcEuxK0="), "듄"])

    def _payload(self, date):
        rows = []
        if date == NEXT:
            rows = [{"scnsNo": "018", "scnsNm": m._t("ZzJB/M5stJXXCUS5/0cN/31kxKpkDR1oBkJfs1OTvDyFrVA59bk="), "scnSseq": "1",
                     "scnsrtTm": "11:00", _t("ZzLxtYgxl9YvFzQ0tbflVwCQPnCegEjGVfI/4EF1B/vHgvGLWE3ZYM8R8g=="): 100, "stcnt": 624}]
        return {"statusCode": 0, "data": [{
            "siteNo": "0013", "scnYmd": date, "movNo": "30001790",
            "movNm": "듄: 파트 3", "scnScnList": rows}]}

    def test_a_later_date_with_a_session_alerts_once(self):
        asked = []

        def fetch(bypass=None, date=None):
            asked.append(date)
            return self._payload(date)

        self._baseline()
        with mock.patch.object(m, "second_fetch", side_effect=fetch), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.second_new_date_probe(self.w)
            again = m.second_new_date_probe(self.w)
        self.assertEqual(got, 1)
        self.assertEqual(again, 0)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("새 날짜가 열렸어요", self.sent[0])
        self.assertIn("12/18", self.sent[0])
        self.assertIn("11:00", self.sent[0])
        self.assertIn("듄: 파트 3", self.sent[0])
        self.assertEqual(self.w.second_source["notified_new_dates"], [NEXT])
        text = "\n".join(m._status_second_lines(self.w))
        self.assertIn("새 날짜 대상: 듄", text)
        self.assertNotIn(m._t("ZzLw+FARyyKpLPanOaghu7rq8fCzmF8knmaGXdiNnw7Ji19fvwBMfpyXTiFwcV0="), text)
        self.assertIn("새로 열린 날짜:", text)
        self.assertIn("11:00", text)
        # The announced date is not read again on the next probe.
        self.assertEqual(asked.count(NEXT), 1)

    def test_another_subject_is_never_announced(self):
        self._baseline()

        def fetch(bypass=None, date=None):
            payload = self._payload(NEXT)
            payload["data"][0]["movNm"] = m._t("ZzIOwlc45cPPfIJgF/xxpDx3PVP434nj6bFh5852XcPF6SlThnmzW8IOvQDZVrXS")
            return payload

        with mock.patch.object(m, "second_fetch", side_effect=fetch), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.second_new_date_probe(self.w)
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.w.second_source["pending_new_dates"], [])

    def test_fresh_state_is_a_baseline_here_too(self):
        def fetch(bypass=None, date=None):
            return self._payload(date)

        with mock.patch.object(m, "second_fetch", side_effect=fetch), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.second_new_date_probe(self.w)
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.w.second_source["notified_new_dates"], [NEXT])
        self.assertTrue(self.w.second_source.get("new_date_baseline_at"))

    def test_no_later_session_says_nothing(self):
        with mock.patch.object(m, "second_fetch",
                               side_effect=lambda bypass=None, date=None:
                               self._payload(DATE)), \
                mock.patch.object(m, "telegram_send", side_effect=self._capture):
            got = m.second_new_date_probe(self.w)
        self.assertEqual(got, 0)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
