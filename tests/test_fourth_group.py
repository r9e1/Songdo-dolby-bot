# Offline tests for the fourth axis: the sweep's title at one more premium
# group, in the user's own chat only, with the group drawn for it.
# No network: the provider client and telegram are faked.
import copy
import io
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

DATE = "20261217"
ROWS = "ABCDEFGHIJKLM"          # 13 rows: the middle one is G
CELLS = 20


def session(start="1530", free=9, total=285, group=m._t("ZzJS44HdJ2qxCVbiDhcgCEGg35LEtrySLXnsY9NI3j+zuQwvL2sSo8i2NsQ6mw=="),
            subject=m._t("ZzJpSzykDfkTHyKjFz5Xqa23TrH2QNJvtZGrgKr43zm5DBEVvQsmoQtU9q8PShqJ7fXCqf8sljmmMbdAGg=="), play_de=DATE, schdl="2612170052001"):
    return {"playDe": play_de, "playStartTime": start, "playEndTime": "1815",
            "theabExpoNm": group, _t("ZzJTEPqw4nWFPGVWnWUCUYspB8xstM+35vCyOnW0+jxWCh/3EgRJ4cM="): subject, _t("ZzLJj0KXs8CTNqC2SGS23DAINvDbktrb3KGF4eFBe/36jDE5lEkHxcqCowEm"): free,
            _t("ZzIqRdIl9TSy1Gze1YGslxHruORvMT4vD+w0iff+QYfzyfFDYmMnluYXqaw="): total, "playSchdlNo": schdl}


def colours(png):
    """{colour: pixel count} of a rendered picture."""
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    raw = img.tobytes()
    counts = {}
    for i in range(0, len(raw), 3):
        px = (raw[i], raw[i + 1], raw[i + 2])
        counts[px] = counts.get(px, 0) + 1
    return counts


def group(free=()):
    out = []
    for row in ROWS:
        for no in range(1, CELLS + 1):
            name = "{0}{1}".format(row, no)
            out.append({"rowNm": row, _t("ZzKqKIr+l1fFMBGuDsK6Ye18wOSlcBBrbOG0K5zfDDFvPLjdJMbZBw=="): no,
                        _t("ZzKxC2GA/jm1Kx/5C8L/Y1oZF5T42pgl5O73HfgacGENeNkj2OE0zA6SAis="): "GERN_SELL" if name in free else "CELL_TAKEN"})
    return out


class FakeClient(object):
    def __init__(self, sessions, grid=None, dates=(DATE,), grid_error=None):
        self.sessions = list(sessions)
        self.grid = grid if grid is not None else []
        self.dates = list(dates)
        self.grid_error = grid_error
        self.calls = []

    def resolve_title_no(self, play_de):
        self.calls.append(("title", play_de))
        return "30001790"

    def schedule(self, play_de, title_no, first=False, branch=None):
        self.calls.append(("schedule", play_de, first, branch))
        if first:
            return [], list(self.dates), {}
        return [dict(x) for x in self.sessions if x["playDe"] == play_de], [], {}

    def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
        self.calls.append(("slots", schdl_no, branch))
        if self.grid_error:
            raise self.grid_error
        return list(self.grid)


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SW_ENABLED": True, "SW_TARGET_NO": "0052", "SW_LABEL": m._t("ZzIexKxlba5580vQLIhby83esX0PUXRjtMf5CkyJZJZhcz49zgGayAnvhh5hL19O"),
            "SW_GROUP_KEYWORD": m._t("ZzJJLVyx26hA1XX8PzyjLSExUOQ8Xh+88l4iS3K34uP65bP+hUWc"), "SW_TITLE_KEYWORD": m._t("ZzJuGSVm/+1wkdCQKUsua51sNjSifLhpN4n5XqNgLzk26cb4kHBSJC9nhWXJ9fQ="),
            "SW_MIN_GAP_SEC": 0, "SW_DATES_PER_RUN": 0, "SW_GRID_IMAGE": True,
            "SW_BLOCK_BAND": 6, "SW_TOP_BAND": 2, "SW_MID_ROWS": 2, "SW_TOP_ROWS": 1,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "1:x",
            "TELEGRAM_CHAT_ID": "8120429861,-1005659762164",
            "START_TIME_MIN": "1100", "START_TIME_MAX": "2359",
            "INCLUDE_AFTER_MIDNIGHT": True,
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.photos = []
        self.texts = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []

    def _photo(self, caption, photo, chats=None):
        self.photos.append((caption, photo))
        return True

    def _text(self, text, reply_markup=None, chats=None):
        self.texts.append(text)
        return True

    def _check(self, client):
        with mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo):
            return m.sw_check(self.w, client)

    def _shown(self):
        return [c for c, _ in self.photos] + self.texts


class ZoneTest(Base):
    def test_the_middle_rows_and_columns_are_the_block(self):
        entries = [{"rowNm": row, _t("ZzKqKIr+l1fFMBGuDsK6Ye18wOSlcBBrbOG0K5zfDDFvPLjdJMbZBw=="): no, _t("ZzKxC2GA/jm1Kx/5C8L/Y1oZF5T42pgl5O73HfgacGENeNkj2OE0zA6SAis="): "GERN_SELL"}
                   for row in ROWS for no in range(1, CELLS + 1)]
        top, block, cells, block_rows, top_rows = m.sw_zones(entries)
        self.assertEqual(block_rows, "EFGHI")
        self.assertEqual(top_rows, "FGH")
        self.assertIn(("G", 10), block)
        self.assertIn(("G", 10), top)
        self.assertNotIn(("A", 10), block)        # a front row is not the middle
        self.assertNotIn(("G", 20), block)        # the far edge of a row is not

    def test_the_top_tier_is_narrower_than_the_block(self):
        entries = [{"rowNm": row, _t("ZzKqKIr+l1fFMBGuDsK6Ye18wOSlcBBrbOG0K5zfDDFvPLjdJMbZBw=="): no, _t("ZzKxC2GA/jm1Kx/5C8L/Y1oZF5T42pgl5O73HfgacGENeNkj2OE0zA6SAis="): "GERN_SELL"}
                   for row in ROWS for no in range(1, CELLS + 1)]
        top, block, _cells, _br, _tr = m.sw_zones(entries)
        self.assertTrue(top.issubset(block))


class FindTest(Base):
    def test_only_the_watched_group_title_and_window_are_read(self):
        client = FakeClient([
            session(),                                  # the one watched
            session(group="MX4D"),                       # another group
            session(subject=m._t("ZzKUTpxsES7ttHi73qIzpIz9JunGsi8tL1E1iOfS1pYwgg+VNF5+cSgjt75WbZPs")),                  # another title
            session(start="0900"),                      # before the window
        ])
        found = m.sw_find_sessions(client, DATE, "30001790")
        self.assertEqual(sorted(found), ["15:30"])

    def test_a_late_show_is_inside_the_window(self):
        client = FakeClient([session(start="2430")])
        self.assertEqual(sorted(m.sw_find_sessions(client, DATE, "1")), ["24:30"])

    def test_the_branch_reaches_the_request(self):
        client = FakeClient([session()])
        m.sw_find_sessions(client, DATE, "30001790")
        self.assertEqual(client.calls[0][3], "0052")


class CheckTest(Base):
    def test_the_first_read_only_records_the_baseline(self):
        got = self._check(FakeClient([session(free=9)]))
        self.assertEqual(got, 0)
        self.assertEqual(self._shown(), [])
        self.assertEqual(self.w.fourth["prev"]["2612170052001"], 9)

    def test_a_cancelled_middle_cell_alerts_with_the_picture(self):
        self._check(FakeClient([session(free=9)]))
        client = FakeClient([session(free=11)], grid=group(free=["H10", "H11", "A9"]))
        got = self._check(client)
        self.assertEqual(got, 1)
        caption, png = self.photos[0]
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(caption.startswith(m._t("ZzJ00SvCTtl8xogbKJpjRaY2ZkRul32P2ijdVl8phZUsVRCneooRdE8+5Mc7mLsWVHQClOEnO8RbQYob3Jc36jwa/QCZthLC6tTQp85nZg==")))
        self.assertIn(m._t("ZzJnRkoQ+AAu6c2ti7YaG8SfkMbuL69A1c5LUJRUeS/rF3qt864Yvwwxd4c3IP8KyRfGg2mZJsVMdCgdHmIgevSy9B82Ahxxm0EeuTbja5n59Q=="), caption)
        self.assertIn("📊 여유 11 / 전체 285", caption)
        self.assertIn("여유 9 → 11", caption)
        self.assertIn("🏅 최우선(FGH): H10, H11", caption)
        self.assertIn("🔗 연속: H10+H11", caption)
        self.assertIn("🆕 새로 열린 항목: H10, H11", caption)
        self.assertNotIn("A9", caption)          # a front-row cell is not the middle

    def test_the_alert_goes_to_the_private_chat_only(self):
        seen = {}

        def photo(caption, blob, chats=None):
            seen["chats"] = chats
            return True

        self._check(FakeClient([session(free=9)]))
        with mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=photo):
            m.sw_check(self.w, FakeClient([session(free=12)], grid=group(free=["G10"])))
        self.assertEqual(seen["chats"], ["8120429861"])

    def test_a_growth_outside_the_middle_is_not_sent(self):
        self._check(FakeClient([session(free=9)]))
        got = self._check(FakeClient([session(free=10)], grid=group(free=["A1"])))
        self.assertEqual(got, 0)
        self.assertEqual(self._shown(), [])
        self.assertEqual(self.w.fourth["prev"]["2612170052001"], 10)

    def test_a_shrunk_count_is_recorded_silently(self):
        self._check(FakeClient([session(free=9)]))
        got = self._check(FakeClient([session(free=4)]))
        self.assertEqual(got, 0)
        self.assertEqual(self.w.fourth["prev"]["2612170052001"], 4)

    def test_an_unreadable_grid_still_names_the_count(self):
        self._check(FakeClient([session(free=9)]))
        got = self._check(FakeClient([session(free=11)],
                                     grid_error=m.GridUnavailable("empty")))
        self.assertEqual(got, 1)
        self.assertIn(m._t("ZzIXS8liciihFUjwmwjEOGw8lhvjDiT8WBvto8eF+LS7h0Ntf+cetCeszfg/IiDk/pHsO7hEdS6FmDyhk03VyVOwdFftXnVm+cigkYrloKVJgrRCOnpa"), self.texts[0])

    def test_the_shape_is_logged_once_and_kept(self):
        self._check(FakeClient([session(free=9)], grid=group()))
        shape = self.w.fourth["shape"]
        self.assertEqual(len(shape["rows"]), len(ROWS))
        self.assertEqual(shape["rows"]["G"], [1, CELLS])
        self.assertEqual(shape["cells"], len(ROWS) * CELLS)

    def test_every_open_date_is_read(self):
        dates = ("20261217", "20261218")
        client = FakeClient([session(), session(schdl="2612180052001", play_de="20261218")],
                            dates=dates)
        self._check(client)
        self.assertEqual(self.w.fourth["prev"]["2612170052001"], 9)
        self.assertEqual(self.w.fourth["prev"]["2612180052001"], 9)

    def test_a_disabled_check_does_nothing(self):
        m.CONFIG["SW_ENABLED"] = False
        client = FakeClient([session()])
        self.assertEqual(self._check(client), 0)
        self.assertEqual(client.calls, [])


class HotDateTest(Base):
    """The one date the user is waiting for arrives loudly, and nothing else does."""

    HOT = "20261222"

    def _spot(self, free=9):
        return FakeClient([session(free=free, play_de=self.HOT, schdl="2612220052001")],
                          dates=(self.HOT,))

    def test_the_date_helpers_read_the_configured_day(self):
        m.CONFIG["SW_HOT_DATE"] = self.HOT
        self.assertTrue(m.sw_hot_date(self.HOT))
        self.assertFalse(m.sw_hot_date(DATE))
        self.assertEqual(m.sw_short_date(self.HOT), "12/22")
        self.assertEqual(m.sw_short_date(""), "")

    def test_the_first_line_names_the_date_and_the_branch(self):
        m.CONFIG["SW_HOT_DATE"] = self.HOT
        self._check(self._spot())
        got = self._check(FakeClient([session(free=11, play_de=self.HOT,
                                            schdl="2612220052001")],
                                     grid=group(free=["H10", "H11"]),
                                     dates=(self.HOT,)))
        self.assertEqual(got, 1)
        caption = self.photos[0][0]
        self.assertEqual(caption.splitlines()[0], m._t("ZzLSyvwK7t5eF+7QlizHia4AdCMQIZl0YiiHKo1LcVnX05q8uBd61SHvhijW4ah1QhtT2fy+Rk7RWaQ42j+FynUY+y2LRM+ky4nx7mB4PGdt200ogL3MPnQ6tRGN"))
        self.assertIn(m._t("ZzIiluEjQwf5BAQh9PlBNSd7YjIgYWZHC8PBfXChxxakJKLTw2gDUZx+LE224g0kT4pqE22p8X6C3Ww/TbsNLnxQMK4aFm1Fl4NtSvA9WR3jxBpG4O0J/Kh8zBZuPoNpTb4O1gNNaAHya5rxvQ=="), caption)
        self.assertIn("📅 12/22(화)", caption)

    def test_another_date_keeps_the_quiet_title(self):
        m.CONFIG["SW_HOT_DATE"] = self.HOT
        self._check(FakeClient([session(free=9)]))
        self._check(FakeClient([session(free=11)], grid=group(free=["H10"])))
        caption = self.photos[0][0]
        self.assertTrue(caption.startswith(m._t("ZzKlgRIFERZMrDvUndVPTtupb2RgKAhNRPbziaMMPXptsQGO0duSfcd/2rAXETdW0RUI5Cn+I4Ewgon9Y0FHGnLMJnjbnhuQcYn3451IMQ==")))
        self.assertNotIn("이 날짜입니다", caption)

    def test_the_picture_names_the_date_and_paints_the_bar(self):
        m.CONFIG["SW_HOT_DATE"] = self.HOT
        heads = []
        real = m.render_grid

        def spy(*args, **kwargs):
            heads.append(kwargs)
            return real(*args, **kwargs)

        self._check(self._spot())
        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo):
            m.sw_check(self.w, FakeClient([session(free=12, play_de=self.HOT,
                                                  schdl="2612220052001")],
                                         grid=group(free=["H10", "H11"]),
                                         dates=(self.HOT,)))
        self.assertEqual(heads[0].get("axis"), m._t("ZzJgRPpGcjVHCyJIuzsTPwLrP66GFMDnyXGDtz8Y1Ea+0ANSZ/poaeeh0EOxWJxLJhiaGFKfEHxvuX8V5Hg="))
        self.assertEqual(heads[0].get("front"), m.SLOT_HOT_FRONT)
        counts = colours(self.photos[0][1])
        self.assertGreater(counts.get(m.SLOT_HOT_FRONT, 0), 0)   # the violet bar

    def test_another_date_paints_no_violet(self):
        m.CONFIG["SW_HOT_DATE"] = self.HOT
        self._check(FakeClient([session(free=9)]))
        self._check(FakeClient([session(free=11)], grid=group(free=["H10"])))
        counts = colours(self.photos[0][1])
        self.assertEqual(counts.get(m.SLOT_HOT_FRONT, 0), 0)
        self.assertGreater(counts.get(m.SLOT_FRONT, 0), 0)        # the usual bar

    def test_an_empty_setting_singles_no_day_out(self):
        m.CONFIG["SW_HOT_DATE"] = ""
        self.assertFalse(m.sw_hot_date(self.HOT))
        self.assertEqual(m.sw_picture_head(self.HOT),
                         (m.AXIS_ASCII[m._t("ZzJebKQ38tYqICPOP2bEnz/mdZuYmGHLsOP+rCkil3LzT1iFK8BQ")], None))


class StatusTest(Base):
    def test_status_counts_the_fourth_axis_and_names_its_subject(self):
        self.w.fourth = {"prev": {"2612170052001": 9},
                        "last_ok": time.time(),
                        "shape": {"cells": 285, "rows": {"A": [1, 20], "G": [1, 20],
                                                         "M": [1, 20]}}}
        text = m.telegram_status_text(self.w)
        self.assertIn("(총 4곳", text)
        self.assertIn(m._t("ZzK85gzy2DY3TXmsYXDIy1s/8QqXOAt1gpcmBiv7ZJ5sDNeXHVlQ8LtjSUJ4VbasYvx3t0wJmxzo/dIYk7F2D8H7Fdo2CuY2qR0v+AGJMOq+m8E="), text)
        self.assertIn(m._t("ZzIH+GPoH2wmst3TYt+zsFN33vdQiMED6AHETXk3WhNCks0Gm/ERvqsoqDTUdgk="), text)
        self.assertIn("최근 확인 1회차", text)

    def test_the_tag_is_the_configured_label(self):
        self.assertEqual(m.axis_tag(m._t("ZzIGxAAl+AqX0I9FsCDZoSDtjk4bro+FHTO3WYfsv6XyNDrRzLFN")), m._t("ZzL5vI+JcbLvlCFZtIjbaurRKHCAPYWBJ1qw4tK3BRfXXFlqn27lr2R5D7AnMxEqqSQ4"))
        self.assertEqual(m.axis_tag("main"), m._t("ZzLt3xF/DenHeNC418BXqq/9Bmm/KKFSkR3Shzc5tNMdE6YiG2qvQcfBmVlz557S8Gk="))
        self.assertEqual(m.AXIS_ASCII[m._t("ZzJC8r/6Gq17p5d9THaahXU7UeAjL+9bQFdyTGHC4ZITV+VIqtFy")], m._t("ZzJePtpopWJQRqZH7wRMcDcroAT5HuLib0jFD15K0TQmoDXG4JorWke2xPFhuvespZbT7vutaQ=="))


if __name__ == "__main__":
    unittest.main()