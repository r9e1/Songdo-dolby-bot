# Offline tests for the picture that now goes with the pinned session: the
# same dark cell map the sweep draws, with the central block green and the
# preferred row gold. No network; the provider client is faked.
import copy
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

DATE = "20261217"
ROWS = "FGHIJKLMN"
CELLS = 20


def session(start="1535", rest=9, total=200, group=m._t("ZzIiUf/twXa8Nva+svULvP9MnsEHAuuToSBOVl6NKbC0pzo7fSuU8Wx3uXGPLubgXDPMCx3k"),
            subject="듄: 파트 3", end="1812"):
    return {"playDe": DATE, "playStartTime": start, "playEndTime": end,
            "theabExpoNm": group, _t("ZzIkRZ1vQts2yCHxL4QYP33GQ5hs7NFRh1rl+V5riDEp588p62Zg6wo="): subject, _t("ZzL9UIfM3qmRWNAOFJQkwONIK3LCiVuifh8/r7fODC8mxgj7qzbjacd46rBz"): rest,
            _t("ZzLb3ZZMYGUwI1Zt4veXtHXfNEQWlFSaMGahyX/VZrUdYJI8mMwaCPyVZCc="): total, "playSchdlNo": "2612171351001"}


def group(free=(), taken=()):
    """A full group: every cell on sale except the named ones."""
    out = []
    for row in ROWS:
        for no in range(1, CELLS + 1):
            name = "{0}{1}".format(row, no)
            if name in taken:
                state = "CELL_TAKEN"
            elif name in free or not free:
                state = "GERN_SELL"
            else:
                state = "CELL_TAKEN"
            out.append({"rowNm": row, _t("ZzLieR+mHsRrJCXrDZghKEP/3gN+SXoek82WWaOtVvqtsPMygFIb/Q=="): no, _t("ZzKeDyGYopsF1QfLM4OEEOeGojD65fhF2aTg/eTe21ZGFzqRQ9Ou7ls1WaQ="): state})
    return out


class FakeClient(object):
    def __init__(self, cells, free=9):
        self.cells = cells
        self.free = free
        self.grid_calls = 0

    def premium_schedule(self, play_de, first=False, branch=None):
        return ([session(rest=self.free)], [], {})

    def slots(self, schdl_no, rest_hint=0, total_hint=0, branch=None):
        self.grid_calls += 1
        return list(self.cells)


def colours(png):
    """{colour: pixel count} of a rendered picture, the legend left out."""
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


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "PINNED_ENABLED": True, "PINNED_TARGET_NO": "1351",
            "PINNED_DATE": DATE, "PINNED_LAST_DATE": DATE,
            "PINNED_TIMES": "15:35", "PINNED_GROUP_KEYWORD": m._t("ZzIQxZosVhq7UZaeleUum56XxUVPfbgBcymTFWRb9m7iQct4DEbQ"),
            "PINNED_TITLE_KEYWORD": "듄", "PINNED_SLOT_DETAIL": True,
            "PINNED_GRID_IMAGE": True, "PINNED_MIN_GAP_SEC": 0, "PINNED_NOTIFY_NEW_DATE": False,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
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
        self.photos.append((caption, photo))
        return True

    def _text(self, text, reply_markup=None, chats=None):
        self.texts.append(text)
        return True

    def _read(self, client):
        with mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            return m.pinned_check(self.w, client)


class PictureTest(Base):
    def test_the_alert_carries_a_cell_map_picture(self):
        self._read(FakeClient(group(), free=9))
        got = self._read(FakeClient(group(free=["M12", "M13", "H8"]), free=12))
        self.assertEqual(got, 1)
        self.assertEqual(len(self.photos), 1)
        caption, png = self.photos[0]
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        from PIL import Image
        image = Image.open(io.BytesIO(png))
        self.assertGreater(image.width, 100)
        self.assertGreater(image.height, 100)
        self.assertIn("📊 여유 12 / 전체 200", caption)
        self.assertIn("🕒", caption)
        self.assertIn("🏅 최우선(M): M12, M13", caption)
        self.assertIn("🔗 연속: M12+M13", caption)
        self.assertEqual(self.texts, [])        # a picture, not a plain message

    def test_the_best_row_is_gold_only_while_it_is_free(self):
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=["H14"]), free=10))      # block only
        block_only = colours(self.photos[0][1])
        self.assertEqual(block_only.get(m.SLOT_TOP, 0), 0)       # nothing gold
        # M12 is the cell that just opened, so it is the NEW colour, not gold
        self.assertGreater(block_only.get(m.SLOT_NEW, 0), 0)
        self._read(FakeClient(group(free=["H14", "M12"]), free=11))   # M opens
        m_new = colours(self.photos[1][1])
        self.assertGreater(m_new.get(m.SLOT_NEW, 0), 0)
        self.assertEqual(m_new.get(m.SLOT_TOP, 0), 0)     # red, not gold, on the first news
        self._read(FakeClient(group(free=["H14", "M12", "I13"]), free=12))   # another opens
        with_gold = colours(self.photos[2][1])
        self.assertGreater(with_gold.get(m.SLOT_TOP, 0), 0)      # M12 is no longer new

    def test_the_block_is_green_only_while_a_block_cell_is_free(self):
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=["H10"]), free=10))    # block row, not the best one
        block = colours(self.photos[0][1])
        # The cell that just opened carries the NEW colour, not the block green
        self.assertGreater(block.get(m.SLOT_NEW, 0), 0)
        self.assertEqual(block.get(m.SLOT_TARGET, 0), 0)
        # A read later H10 is old news and turns green, the cell that just
        # opened is red, and a free cell outside the block stays ordinary.
        self._read(FakeClient(group(free=["H10", "I12", "F5"]), free=12))
        later = colours(self.photos[1][1])
        self.assertGreater(later.get(m.SLOT_TARGET, 0), 0)   # H10, now old news
        self.assertGreater(later.get(m.SLOT_NEW, 0), 0)      # I12, just opened
        self.assertGreater(later.get(m.SLOT_OPEN, 0), 0)     # F5, outside the block

    def test_the_picture_is_skipped_when_switched_off(self):
        m.CONFIG["PINNED_GRID_IMAGE"] = False
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=["M12"]), free=10))
        self.assertEqual(self.photos, [])
        self.assertEqual(len(self.texts), 1)


class NewCellTest(Base):
    def test_only_cells_opened_since_the_last_alert_are_new(self):
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=["M12"]), free=10))
        self.assertIn("🆕 새로 열린 항목: M12", self.photos[0][0])
        self._read(FakeClient(group(free=["M12", "M13"]), free=11))
        self.assertIn("🆕 새로 열린 항목: M13", self.photos[1][0])
        self.assertNotIn("새로 열린 항목: M12", self.photos[1][0])


class RetryTest(Base):
    def test_a_refused_send_keeps_the_baseline_so_the_read_tries_again(self):
        self._read(FakeClient(group(), free=9))
        with mock.patch.object(m, "telegram_send_photo", return_value=False), \
                mock.patch.object(m, "telegram_send", return_value=False), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            got = m.pinned_check(self.w, FakeClient(group(free=["M12"]), free=10))
        self.assertEqual(got, 0)
        self.assertEqual(self.w.pinned["prev"]["20261217|15:35"], 9)
        # the next read sees the same growth and sends it
        got = self._read(FakeClient(group(free=["M12"]), free=10))
        self.assertEqual(got, 1)
        self.assertEqual(len(self.photos), 1)


class AxisMarkTest(Base):
    def test_the_picture_is_drawn_with_the_source_name(self):
        seen = {}
        real = m.render_grid

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return real(*args, **kwargs)

        self._read(FakeClient(group(), free=9))
        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            m.pinned_check(self.w, FakeClient(group(free=["H10"]), free=10))
        self.assertEqual(seen.get("axis"), m._t("ZzIOA16WcToDfmrlhKpzLXTgsVFUjjL50VVjgulQTCzoJt74FTRl4eJfdevO71hHXJKX"))

    def test_a_marked_picture_differs_from_an_unmarked_one(self):
        grid = group(free=["H10"])
        meta = m.pinned_meta(DATE, "15:35", session())
        plain = m.render_grid(grid, meta, set(), 0, 0, {"G"}, 9, 16)
        marked = m.render_grid(grid, meta, set(), 0, 0, {"G"}, 9, 16,
                               axis=m._t("ZzLyDa1Q9X3ZoOUp9kN1i2JckfpWvlicLf/6im0JdARJbaY3Rtup6gSAGNZsLVlCpPZd"))
        self.assertNotEqual(plain, marked)


class CaptionTest(Base):
    def test_the_caption_names_the_source_the_subject_and_the_group(self):
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=["M12"]), free=10))
        caption = self.photos[0][0]
        self.assertIn(m._t("ZzJj9TcASi/zsfklfl/8O6JuB3L330HYTkFZuhXpYhv3Z0ugcbY7MKtp3/rt/3TAyxWy0RegG1hIGVBWYS7dikMDRXTOG9kkCVsPPQthoOr2Iw=="), caption)
        self.assertIn("📅 12/17(목)  15:35~18:12", caption)
        self.assertIn(m._t("ZzKH6PWOIQeL4ns7Y1Fazg6Kuva9jLHMT7I6gExhTZjFVSQyX9pTA1B6MUbiypycLbmVhqkAAteD1uzu4uAQ2kO2rX3gAe8YGLFgnmxf2Jf0hD87BW2bddLyGPZlwNsL"), caption)
        self.assertIn("⭐ 중앙블록 GHIJKLMN / 9~16 · ★ M 11~15", caption)
        self.assertIn(m._t("ZzIj2Jm4Py1aJ7TYXQyQRL5qnx6xHvdEPUjy/EnBFCVIY4RXPnPnrMpTvEy3").format(m.CONFIG["PINNED_LINK_URL"]), caption)

    def test_a_caption_with_many_cells_stays_inside_the_telegram_limit(self):
        free = ["{0}{1}".format(r, n) for r in ROWS for n in range(9, 17)]
        self._read(FakeClient(group(), free=9))
        self._read(FakeClient(group(free=free), free=73))
        caption = self.photos[0][0]
        self.assertLessEqual(len(caption), 1024)


if __name__ == "__main__":
    unittest.main()
