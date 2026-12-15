# The rule all four axiss share, checked axis by axis:
#   ① a free cell in the block the user wants must really exist, and
#   ② it must be a cell that was not free at that session's last read,
#      ③ that cell is painted red (#FF3B5C) with the NEW legend, and
#      ④ the caption carries "🆕 새로 열린 항목".
# A grown free count alone is not news: a corner cell, a cell of a block row
# outside the central columns, or the same middle cell still sitting there
# never sends a message. No network: every client is faked.
import copy
import io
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

DATE = "20261217"


def cell(row, no, free=True):
    return {"rowNm": row, _t("ZzIZKNeiPDjaGxhWOnrHF3TEf4Du5C12OnRxljXUersGaT55Ko866A=="): no,
            _t("ZzIRyttyE2TlZpbucDnZ7Vv5bVKuGLuEkMSAUExabmM4mVBYC89BnWWkIAU="): "GERN_SELL" if free else "CELL_TAKEN"}


def colours(png):
    """{colour: pixel count} of a rendered picture."""
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    width, height = img.size
    img = img.crop((0, 0, width, height - 56))     # the legend lives at the bottom
    raw = img.tobytes()
    counts = {}
    for i in range(0, len(raw), 3):
        pixel = (raw[i], raw[i + 1], raw[i + 2])
        counts[pixel] = counts.get(pixel, 0) + 1
    return counts


def full_group(rows, free=(), cells=20):
    """Every cell of these rows, free only where named."""
    return [cell(r, n, "{0}{1}".format(r, n) in free)
            for r in rows for n in range(1, cells + 1)]


# ----------------------------------------------------------------------
# the pinned session's axis - the one the report was about
# ----------------------------------------------------------------------

def pinned_session(rest, total=200, start="1535", group=m._t("ZzJSL4MvlBJ2r3eW99geZH7L821hilfaNLSX+2I8z81g86GDEBvXOrEZsB3CYj5Dsr69caf9"),
                   subject="듄: 파트 3", schdl="2612171351001"):
    return {"playDe": DATE, "playStartTime": start, "playEndTime": "1812",
            "theabExpoNm": group, _t("ZzLVOnznH3QjwK1qoniAd5DwUpU1Cd95BxCvpaPqUHKEBdOOH8VlYEw="): subject, _t("ZzLpnRyHUGaR3JT0pHr08bsqFpvV8O3pJyUDTKchoCSA0CPkQn/SHgrx2h01"): rest,
            _t("ZzIDCGIU3XyExWDI++2fZOVbG6MQ65n06p9t0dVaRHLwm5i70jG0xApVcs4="): total, "playSchdlNo": schdl}


class PinnedClient(object):
    def __init__(self, rest, grid=None):
        self.rest = rest
        self.grid = grid or []

    def premium_schedule(self, play_de, first=False, branch=None):
        return ([pinned_session(self.rest)], [], {})

    def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
        return list(self.grid)


class PinnedBase(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "PINNED_ENABLED": True, "PINNED_TARGET_NO": "1351",
            "PINNED_DATE": DATE, "PINNED_LAST_DATE": DATE,
            "PINNED_TIMES": "15:35", "PINNED_GROUP_KEYWORD": m._t("ZzIZqNVOR7n78mWubp/NDV1956u2Tbaf6o9lPzOdtzFbYtnjPD/F"),
            "PINNED_TITLE_KEYWORD": "듄", "PINNED_SLOT_DETAIL": True,
            "PINNED_GRID_IMAGE": True, "PINNED_MIN_GAP_SEC": 0, "PINNED_NOTIFY_NEW_DATE": False,
            "PINNED_BLOCK_ROWS": "GHIJKLMN", "PINNED_BLOCK_SLOT_MIN": 9,
            "PINNED_BLOCK_SLOT_MAX": 16, "PINNED_BEST_ROWS": "M",
            "PINNED_BEST_SLOT_MIN": 11, "PINNED_BEST_SLOT_MAX": 15,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_CHAT_ID": "8120429861",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.photos = []
        self.texts = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _photo(self, caption, photo, chats=None):
        self.photos.append(caption)
        return True

    def _text(self, text, reply_markup=None, chats=None):
        self.texts.append(text)
        return True

    def _read(self, client):
        with mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            return m.pinned_check(self.w, client)

    def _shown(self):
        return self.photos + self.texts


class PinnedFalseAlarmTest(PinnedBase):
    def test_a_growth_on_side_cells_only_sends_nothing(self):
        """The reported message: 여유 21 -> 22 with L1, L24, M6 free only."""
        self._read(PinnedClient(21))
        grid = full_group("GHIJKLMN", free=("L1", "L24", "M6"))
        got = self._read(PinnedClient(22, grid))
        self.assertEqual(got, 0)
        self.assertEqual(self._shown(), [])
        # the count is still carried, so the next real cancellation compares
        # against 22 instead of firing the same growth again
        self.assertEqual(self.w.pinned["prev"]["{0}|15:35".format(DATE)], 22)

    def test_a_first_comparison_with_no_memory_still_needs_the_block(self):
        # No remembered cells: every free block cell counts as news, but a
        # read whose free cells lie outside the block is never news.
        self._read(PinnedClient(21))
        grid = full_group("GHIJKLMN", free=("L1", "M6"))
        got = self._read(PinnedClient(22, grid))
        self.assertEqual(got, 0)
        self.assertEqual(self._shown(), [])

    def test_the_same_central_cell_is_never_sent_twice(self):
        self._read(PinnedClient(9))
        got = self._read(PinnedClient(10, full_group("GHIJKLMN", free=("M12",))))
        self.assertEqual(got, 1)
        self.assertIn("🆕 새로 열린 항목: M12", self._shown()[0])
        # the count grows again, but M12 is still the only block cell free
        got = self._read(PinnedClient(11, full_group("GHIJKLMN", free=("M12", "L1"))))
        self.assertEqual(got, 0)
        self.assertEqual(len(self._shown()), 1)

    def test_a_new_central_cell_after_an_alert_is_sent_alone(self):
        self._read(PinnedClient(9))
        self._read(PinnedClient(10, full_group("GHIJKLMN", free=("M12",))))
        got = self._read(PinnedClient(11, full_group("GHIJKLMN", free=("M12", "M13"))))
        self.assertEqual(got, 1)
        caption = self._shown()[1]
        self.assertIn("🆕 새로 열린 항목: M13", caption)
        self.assertNotIn("새로 열린 항목: M12", caption)

    def test_the_cell_memory_survives_a_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            m.CONFIG["STATE_FILE"] = os.path.join(d, "state.json")
            self._read(PinnedClient(9))
            self._read(PinnedClient(10, full_group("GHIJKLMN", free=("M12",))))
            self.w.save_state()                 # the run's own write
            with open(m.CONFIG["STATE_FILE"], "r", encoding="utf-8") as f:
                stored = json.load(f)
        self.assertEqual(stored["pinned"]["cells"]["{0}|15:35".format(DATE)], ["M12"])


# ----------------------------------------------------------------------
# the fourth axis (the sweep title at another branch)
# ----------------------------------------------------------------------

class FourthClient(object):
    def __init__(self, free, grid=None):
        self.free = free
        self.grid = grid or []

    def resolve_title_no(self, day):
        return "30001790"

    def schedule(self, day, title, first=False, branch=None):
        if first:
            return [], [DATE], {}
        return [{"playDe": DATE, "playStartTime": "1530", "playEndTime": "1815",
                 "theabExpoNm": m._t("ZzLXZHAGo2/zhjbuBpCZPzBvHIUWeLDuc0PCr2Bma/5r28aTviXYpa30I9jy9Q=="), _t("ZzLVOnznH3QjwK1qoniAd5DwUpU1Cd95BxCvpaPqUHKEBdOOH8VlYEw="): m._t("ZzIn62Y6Cw31YFSEfQGzFQpxepMi7BtkfUtIR1ckmHb5Awxc3oV79wTLQA1vo9ZqZG/6KR/LV79AEhhqTQ=="),
                 _t("ZzLpnRyHUGaR3JT0pHr08bsqFpvV8O3pJyUDTKchoCSA0CPkQn/SHgrx2h01"): self.free, _t("ZzIDCGIU3XyExWDI++2fZOVbG6MQ65n06p9t0dVaRHLwm5i70jG0xApVcs4="): 275,
                 "playSchdlNo": "2612170052001"}], [], {}

    def slots(self, schdl, rest_hint=0, total_hint=0, branch=None):
        return list(self.grid)


class FourthAxisTest(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SW_ENABLED": True, "SW_TARGET_NO": "0052", "SW_LABEL": m._t("ZzLsn/NBxz/LfwOmR99F3InIvUXhjymrjSkAWzXbGieDVZ3ucvMc9jF9hy9IK0Ti"),
            "SW_GROUP_KEYWORD": m._t("ZzIAj1DlBAi2xJeciyyujzl+v3Ab7xse2lzQgCDvr2xVXRg9vv+5"), "SW_TITLE_KEYWORD": m._t("ZzLILWEHliUrK59ZCPB4su/TSUKfHno4rxQa8ADl7x+RZJA3jySMPyN4lz56+NM="),
            "SW_MIN_GAP_SEC": 0, "SW_DATES_PER_RUN": 0, "SW_GRID_IMAGE": True,
            "STATE_FILE": "", "TELEGRAM_CHAT_ID": "8120429861",
            "TELEGRAM_BOT_TOKEN": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.shown = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _show(self, text, *_args, **_kwargs):
        self.shown.append(text)
        return True

    def _read(self, client):
        with mock.patch.object(m, "telegram_send", side_effect=self._show), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._show), \
                mock.patch.object(m, "sw_due", return_value=(True, "")):
            return m.sw_check(self.w, client)

    def test_a_middle_cell_still_free_is_not_sent_again(self):
        middle = ("H10", "H11")
        grid = full_group("ABCDEFGHIJKLM", free=middle)
        self.assertEqual(self._read(FourthClient(9, grid)), 0)
        got = self._read(FourthClient(11, grid))
        self.assertEqual(got, 1)                       # first sight of them
        self.assertIn("🆕 새로 열린 항목", self.shown[0])
        got = self._read(FourthClient(12, full_group("ABCDEFGHIJKLM",
                                                   free=("H10", "H11", "A4"))))
        self.assertEqual(got, 0)                       # nothing new in the middle
        self.assertEqual(len(self.shown), 1)

    def test_a_growth_outside_the_middle_is_not_sent(self):
        self._read(FourthClient(9, full_group("ABCDEFGHIJKLM")))
        got = self._read(FourthClient(10, full_group("ABCDEFGHIJKLM", free=("A4",))))
        self.assertEqual(got, 0)
        self.assertEqual(self.shown, [])


# ----------------------------------------------------------------------
# the second source, when its cell map answers
# ----------------------------------------------------------------------

class SecondTest(unittest.TestCase):
    TIMES = ("10:05", "13:10", "16:15", "19:20")

    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SECOND_ENABLED": True, "SECOND_DATE": DATE,
            "SECOND_LAST_DATE": DATE, "SECOND_TIMES": ",".join(self.TIMES),
            "SECOND_FRAME_NO": "018", "SECOND_MIN_GAP_SEC": 0, "SECOND_NOTIFY_NEW_DATE": False,
            "SECOND_CELLMAP": True, "SECOND_MIN_FREE": "10:05=7,13:10=7,16:15=8,19:20=7",
            "SECOND_MIN_FREE_DEFAULT": 7, "SECOND_GRID_IMAGE": True,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.shown = []
        self.photos = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _show(self, text, photo=None, chats=None, **kwargs):
        if photo is not None:
            self.photos.append((text, photo))
        else:
            self.shown.append(text)
        return True

    def _payload(self, free):
        rows = [{"scnsNo": "018", "scnsNm": m._t("ZzKP5KaYylHDnqqxwKAD3B6O6p5MtDD2Trj0rQRcb7yBHbRrM2g="), "scnSseq": "1",
                 "scnsrtTm": "10:05", "scnendTm": "0000",
                 _t("ZzJG3mZndD1lQd9BAWbP827d2kcPk64HgZ7i2Jkzt38EHmw0WgRJoxdXUQ=="): free, "stcnt": 624}]
        return {"statusCode": 0, "data": [{"siteNo": "0013", "scnYmd": DATE,
                                           "movNo": "30001790", "movNm": "듄: 파트 3",
                                           "scnScnList": rows}]}

    def _read(self, free, entries):
        m.CONFIG["SECOND_TIMES"] = "10:05"
        body = type("R", (), {"status_code": 200, "headers": {},
                              "json": staticmethod(lambda: self._payload(free)),
                              "text": "{"})()
        with mock.patch.object(m.requests, "get", return_value=body), \
                mock.patch.object(m, "second_cellmap_verdict", return_value=(True, "")), \
                mock.patch.object(m, "second_cell_map", return_value=(entries, "")), \
                mock.patch.object(m, "telegram_send", side_effect=self._show), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._show), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            return m.second_source_check(self.w)

    def test_a_central_cell_still_free_is_not_sent_again(self):
        group_rows = "GHIJKL"
        grid = full_group(group_rows, free=("H12",))
        self.assertEqual(self._read(7, grid), 0)          # baseline
        got = self._read(9, grid)
        self.assertEqual(got, 1)
        first = (self.photos + [(t, None) for t in self.shown])[0][0]
        self.assertIn("🆕 새로 열린 항목", first)
        got = self._read(10, full_group(group_rows, free=("H12", "A3")))
        self.assertEqual(got, 0)                          # nothing new in the block
        self.assertEqual(len(self.photos) + len(self.shown), 1)

    def test_the_picture_paints_the_cell_that_just_opened(self):
        group_rows = "GHIJKL"
        self._read(7, full_group(group_rows, free=("H12",)))
        self._read(9, full_group(group_rows, free=("H12",)))        # H12 is news
        got = self._read(10, full_group(group_rows, free=("H12", "G14")))
        self.assertEqual(got, 1)
        caption, png = self.photos[-1]
        self.assertIn("🆕 새로 열린 항목: G14", caption)
        self.assertNotIn("새로 열린 항목: H12", caption)
        counts = colours(png)
        self.assertGreater(counts.get(m.SLOT_NEW, 0), 0)


# ----------------------------------------------------------------------
# the sweep's own axis
# ----------------------------------------------------------------------

class SweepTest(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "GRID_IMAGE": True, "STATE_FILE": "", "REALERT_MINUTES": 45,
            "TELEGRAM_BOT_TOKEN": "1:x", "TELEGRAM_CHAT_ID": "8120429861",
            "ALERT_ON_FIRST_SCAN": "all",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.shown = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []

    def _show(self, text, photo=None, chats=None, **kwargs):
        self.shown.append(text)
        return True

    def _client(self, grid):
        class Client(object):
            def slots(inner, schdl_no, rest_hint=0, total_hint=0):
                return list(grid)
        return Client()

    def _sweep(self, rest, grid):
        item = {"playSchdlNo": "2612171351001", "playDe": DATE,
                "playStartTime": "1350", "playEndTime": "1600",
                _t("ZzLVOnznH3QjwK1qoniAd5DwUpU1Cd95BxCvpaPqUHKEBdOOH8VlYEw="): m._t("ZzJokH3XFzXC7Vkd5x1rSQLNAiUxWsya/I5AQEEgPgPg7uO1U2fediOexTSq2Ecx5wOjJpZ2j8r9NJ8paQ=="), "theabExpoNm": m._t("ZzI88NkeJYMxsDuJVVPpvZ3+0AliZJnWjoeUuRif1xy/Sp2UyJ4GDxR5l1H11A=="),
                _t("ZzLpnRyHUGaR3JT0pHr08bsqFpvV8O3pJyUDTKchoCSA0CPkQn/SHgrx2h01"): rest, _t("ZzIDCGIU3XyExWDI++2fZOVbG6MQ65n06p9t0dVaRHLwm5i70jG0xApVcs4="): 624}
        w = m.Watcher(self._client(grid))
        with mock.patch.object(m, "telegram_send", side_effect=self._show), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._show):
            return w, w.handle_session(item, is_first_sweep=False)

    def test_the_same_target_slot_is_not_sent_twice(self):
        grid = full_group("FGHIJK", free=("H13",), cells=16)
        w, _ = self._sweep(5, grid)
        self.assertEqual(len(self.shown), 1)
        self.assertIn("🆕 새로 열린 항목: H13", self.shown[0])
        # the count grows, the same target slot is still the only one free
        with mock.patch.object(m, "telegram_send", side_effect=self._show), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._show):
            w.c = self._client(grid)
            w.handle_session({"playSchdlNo": "2612171351001", "playDe": DATE,
                              "playStartTime": "1350", "playEndTime": "1600",
                              _t("ZzLVOnznH3QjwK1qoniAd5DwUpU1Cd95BxCvpaPqUHKEBdOOH8VlYEw="): m._t("ZzL7boaaXygoqTYyGqJ+wsv4Viu+XpiS/r5BjodJt6HPCYkFd10tynNRmcLhdp/BXeT6LSQ+BpLwYjxbKQ=="),
                              "theabExpoNm": m._t("ZzILqFZoBF+yL9AYY9004kFZjxs8k6YKwfzC+iTqhV6zqWcr3/DnYlREVoLbrg=="),
                              _t("ZzLpnRyHUGaR3JT0pHr08bsqFpvV8O3pJyUDTKchoCSA0CPkQn/SHgrx2h01"): 6, _t("ZzIDCGIU3XyExWDI++2fZOVbG6MQ65n06p9t0dVaRHLwm5i70jG0xApVcs4="): 624},
                             is_first_sweep=False)
        self.assertEqual(len(self.shown), 1)

    def test_a_freed_cell_outside_the_block_is_not_sent(self):
        w, _ = self._sweep(5, full_group("FGHIJK", free=("A3", "F2"), cells=16))
        self.assertEqual(self.shown, [])


if __name__ == "__main__":
    unittest.main()
