# Offline tests for the second source's cell map: does it answer signed out,
# what the picture then shows, and the honest count-only alert when it does not.
# No network: requests.get is faked per url.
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
TIMES = ["10:05", "13:10", "16:15", "19:20"]


def schedule(free=6):
    """The schedule answer: four sessions of the watched group."""
    rows = [{"scnsNo": "018", "scnsNm": m._t("ZzJhEiWkXjwXDeIjACjIB5yCLlpg73Tn43TSpjS0ZYhF2Vc5eU4="), "scnSseq": str(i + 1),
             "scnsrtTm": t, "scnendTm": "0000", _t("ZzLn/fJFpdVo6ShTeTFWU22l6i4/eIUxrmkGNOh/fZpWAI8BZk+OVCxojA=="): free, "stcnt": 624}
            for i, t in enumerate(TIMES)]
    return {"statusCode": 0, "data": [{"siteNo": "0013", "scnYmd": DATE,
                                       "movNo": "30001790", "movNm": "듄: 파트 3",
                                       "scnScnList": rows}]}


def layout(free=(), disabled=()):
    """A group: rows G..L, 40 cells a row, sold except the named free ones."""
    items = [{"zone": "A", "cells": []}]
    for row in "GHIJKL":
        for no in range(1, 41):
            name = "{0}{1}".format(row, no)
            cell = {_t("ZzII49T8kL6xgwWS7M3p6CHYl1oCHAusrXAR5VJR1VUwUlKr2EnL+O32OQ=="): row, _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): no,
                    "movAtktNo": "" if name in free else "T123",
                    "stkndNm": "장애인석" if name in disabled else "일반석",
                    "stkndCd": "20" if name in disabled else "10"}
            items[0]["cells"].append(cell)
    return {"statusCode": 0, "data": {"items": items}}


class FakeResponse(object):
    def __init__(self, payload=None, status=200):
        self.status_code = status
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}
        self.text = "{" if payload is not None else "<html></html>"

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "SECOND_ENABLED": True, "SECOND_DATE": DATE, "SECOND_LAST_DATE": DATE,
            "SECOND_TIMES": ",".join(TIMES), "SECOND_FRAME_NO": "018",
            "SECOND_MIN_GAP_SEC": 0, "SECOND_NOTIFY_NEW_DATE": False, "SECOND_CELLMAP": True,
            "SECOND_GRID_IMAGE": True, "SECOND_CELL_PROBE_HOURS": 24,
            "STATE_FILE": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []
        self.w = m.Watcher(None)
        self.photos = []
        self.texts = []
        self.cell_calls = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def _photo(self, caption, photo, chats=None):
        self.photos.append((caption, photo))
        return True

    def _text(self, text, reply_markup=None, chats=None):
        self.texts.append(text)
        return True

    def _http(self, cells, free=6, cell_status=200, cell_payload=None):
        def get(url, params=None, headers=None, timeout=None):
            if _t("ZzKQBJPryCI9FfP8rV22NCwrcvr1R8EDLrtJWj9u4oUTsYUw5xSVOn89/iFpMJZiFAA=") in str(url):
                self.cell_calls.append(dict(params or {}))
                if cell_status != 200:
                    return FakeResponse(None, status=cell_status)
                return FakeResponse(cell_payload if cell_payload is not None
                                    else cells)
            return FakeResponse(schedule(free=free))
        return get

    def _read(self, get):
        with mock.patch.object(m.requests, "get", side_effect=get), \
                mock.patch.object(m, "telegram_send", side_effect=self._text), \
                mock.patch.object(m, "telegram_send_photo", side_effect=self._photo), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            return m.second_source_check(self.w)

    def _shown(self):
        return [c for c, _ in self.photos] + self.texts


class ParseTest(unittest.TestCase):
    def test_the_layout_is_read_with_sold_and_free_cells(self):
        entries, note = self._map(layout(free=["H20", "H21"]))
        self.assertEqual(note, "")
        self.assertEqual(len(entries), 240)
        free = [e for e in entries if e[_t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4=")] == "GERN_SELL"]
        self.assertEqual(sorted("{0}{1}".format(e["rowNm"], e[_t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA==")]) for e in free),
                         ["H20", "H21"])

    def test_a_sign_in_wall_is_reported_not_guessed(self):
        with mock.patch.object(m.requests, "get",
                               return_value=FakeResponse(None, status=401)):
            entries, note = m.second_cell_map({"seq": "2"})
        self.assertEqual(entries, [])
        self.assertIn("401", note)

    def test_a_refused_envelope_is_reported(self):
        body = {"statusCode": -1005, "statusMessage": "로그인이 필요합니다"}
        with mock.patch.object(m.requests, "get", return_value=FakeResponse(body)):
            entries, note = m.second_cell_map({"seq": "2"})
        self.assertEqual(entries, [])
        self.assertIn("-1005", note)

    def test_the_request_asks_the_area_the_cell_page_asks(self):
        with mock.patch.object(m.requests, "get",
                               return_value=FakeResponse(layout(free=["H20"]))) as get:
            m.second_cell_map({"seq": "4"})
        params = get.call_args[1]["params"]
        self.assertEqual(params[_t("ZzKDx37F252DaRsCayVXedo7tqX75SYxh02Vl6YT2Q3IjXfSemLMokx5jxo=")], "001")
        self.assertEqual(params["cusgdCd"], "01")
        self.assertNotIn("custNo", params)          # no personal value unless given

    def test_a_customer_number_comes_from_the_environment_only(self):
        with mock.patch.dict(os.environ, {m._t("ZzKk7dDcx9bkJg8NBP6UMpBqrVcr3GghwBvcrKixkdxx5YGD2WhWOA0BNBmW"): "12345678"}):
            with mock.patch.object(m.requests, "get",
                                   return_value=FakeResponse(layout(free=["H20"]))) as get:
                m.second_cell_map({"seq": "4"})
        self.assertEqual(get.call_args[1]["params"]["custNo"], "12345678")

    def test_the_request_carries_the_session(self):
        with mock.patch.object(m.requests, "get",
                               return_value=FakeResponse(layout(free=["H20"]))) as get:
            m.second_cell_map({"seq": "3"})
        params = get.call_args[1]["params"]
        self.assertEqual(params["scnSseq"], "3")
        self.assertEqual(params["scnsNo"], "018")
        self.assertEqual(params["siteNo"], "0013")
        self.assertEqual(params["coCd"], "A420")

    def _map(self, payload):
        with mock.patch.object(m.requests, "get", return_value=FakeResponse(payload)):
            return m.second_cell_map({"seq": "1"})


class ZoneTest(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({"SECOND_TARGET_ROWS": "GHIJKL", "SECOND_TOP_ROWS": "HIJ",
                         "SECOND_BAND": 6, "SECOND_TOP_BAND": 2})

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)

    def test_the_block_is_the_middle_of_each_row(self):
        entries = [{"rowNm": row, _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): no, _t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4="): "GERN_SELL"}
                   for row in "GHIJKL" for no in range(1, 41)]
        top, block, cells = m.second_cell_zones(entries)
        self.assertEqual(len(cells), 240)
        self.assertIn(("H", 20), block)          # the row's centre
        self.assertNotIn(("H", 5), block)        # the far side
        self.assertNotIn(("H", 35), block)
        self.assertIn(("H", 20), top)            # centre rows are the top tier
        self.assertNotIn(("G", 20), top)         # outer rows are not

    def test_rows_outside_the_configured_block_are_not_targets(self):
        entries = [{"rowNm": "A", _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): no, _t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4="): "GERN_SELL"}
                   for no in range(1, 41)]
        _, block, _ = m.second_cell_zones(entries)
        self.assertEqual(block, set())

    def test_a_wheelchair_space_is_not_offered_as_a_cell(self):
        entries = [{"rowNm": "H", _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): 20, _t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4="): "GERN_SELL",
                    "stkndNm": "장애인석"},
                   {"rowNm": "H", _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): 21, _t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4="): "GERN_SELL",
                    "stkndNm": "일반석"}]
        top, block, cells = m.second_cell_zones(entries)
        names, best = m.second_free_slots(entries, block, top)
        self.assertEqual(names, ["H21"])


class VerdictTest(Base):
    def test_an_unavailable_answer_is_remembered_not_asked_again(self):
        self._read(self._http(None, free=6, cell_status=401))
        first = len(self.cell_calls)
        self.assertGreaterEqual(first, 1)
        self.assertFalse(self.w.second_source["cellmap"]["ok"])
        self._read(self._http(None, free=6, cell_status=401))
        self.assertEqual(len(self.cell_calls), first)   # the verdict is kept

    def test_the_verdict_is_asked_again_after_the_probe_window(self):
        self._read(self._http(None, free=6, cell_status=401))
        self.w.second_source["cellmap"]["at"] = time.time() - 25 * 3600
        before = len(self.cell_calls)
        self._read(self._http(None, free=6, cell_status=401))
        self.assertGreater(len(self.cell_calls), before)

    def test_a_check_can_be_switched_off(self):
        m.CONFIG["SECOND_CELLMAP"] = False
        self._read(self._http(layout(free=["H20"]), free=6))
        self.assertEqual(self.cell_calls, [])


def real_layout(free=(), blocked=()):
    """A group in the site's own vocabulary: only status 00 with sale Y is free."""
    items = [{"zone": "A", "cells": []}]
    for row in "GHIJKL":
        for no in range(1, 41):
            name = "{0}{1}".format(row, no)
            if name in free:
                status, sale = "00", "Y"
            elif name in blocked:
                status, sale = "00", "N"
            else:
                status, sale = "01", "N"
            items[0]["cells"].append({
                _t("ZzII49T8kL6xgwWS7M3p6CHYl1oCHAusrXAR5VJR1VUwUlKr2EnL+O32OQ=="): row, _t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA=="): no, _t("ZzKDx37F252DaRsCayVXedo7tqX75SYxh02Vl6YT2Q3IjXfSemLMokx5jxo="): "001",
                _t("ZzKrmB1XQNPebJZkPmF9tX1FuxOJaOs3GFttwPB4NkQ3HdkbmE+eheAJljw="): status, "cellStusNm": "판매" if status == "01" else "",
                _t("ZzIu3RvFVRwxWcmyHmwGVganwrEIawTBSr+VACKaeUbqs0Flc+sfk7Cr2Ng="): sale, "stkndCd": "01", "stkndNm": "일반석",
                "movAtktNo": None})
    return {"statusCode": 0, "data": {"items": items}}


class RealStateTest(Base):
    """The run of 2026-12-15 showed the answer's own rule: 00/Y is free."""

    def test_only_status_00_with_sale_y_counts_as_free(self):
        body = real_layout(free=["H20", "H21", "G20"], blocked=["G21", "G22"])
        with mock.patch.object(m.requests, "get", return_value=FakeResponse(body)):
            entries, note = m.second_cell_map({"seq": "1"})
        self.assertEqual(note, "")
        free = sorted("{0}{1}".format(e["rowNm"], e[_t("ZzJcr2Cqv1rZDtDHUS3VjrRppKK7zcwS+baYrLucfNXA1G5ZvoVmdA==")])
                      for e in entries if e[_t("ZzI1nfSx8Fx2/4+jc939cAB+BIuzxCbOKzWOBf/gSDsuqxBoOXgfhOsHcE4=")] == "GERN_SELL")
        self.assertEqual(free, ["G20", "H20", "H21"])

    def test_a_grown_count_without_a_central_cell_is_not_sent(self):
        # 6 free, then one far corner cell opens: the count clears the floor
        # but nothing is free where the cells are wanted.
        self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4", "G5", "G6"]),
                              free=6))
        got = self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4",
                                                      "G5", "G6", "G40"]), free=7))
        self.assertEqual(got, 0)
        self.assertEqual(self.photos, [])
        self.assertEqual(self.texts, [])
        self.assertEqual(self.w.second_source["prev"]["20261217|10:05"], 7)

    def test_the_cells_decide_over_the_floor_when_the_map_is_readable(self):
        self.assertEqual(m.second_min_free("16:15"), 8)
        self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4", "G5", "G6"]),
                              free=6))
        got = self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4", "G5",
                                                      "G6", "H20"]), free=7))
        self.assertEqual(got, 4)
        self.assertIn("12/17(목) 16:15", [c for c, _ in self.photos][2])

    def test_a_central_free_cell_is_sent_with_its_picture(self):
        self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4", "G5", "G6"]),
                              free=6))
        got = self._read(self._http(real_layout(free=["G1", "G2", "G3", "G4",
                                                      "G5", "G6", "H20"]), free=7))
        # 16:15 is below its own floor of 8, but the group shows a free centre
        # cell, and the cells themselves decide while the map can be read.
        self.assertEqual(got, 4)
        self.assertEqual(len(self.photos), 4)
        caption = self.photos[0][0]
        self.assertIn("🆕 새로 열린 항목: H20", caption)
        self.assertIn("🏅 최우선(HIJ): H20", caption)


class AlertTest(Base):
    def test_the_cancellation_carries_the_group_picture(self):
        self._read(self._http(layout(), free=0))                 # sold out baseline
        free = ["H20", "H21", "G20", "J26", "G21", "G22",
                "H22", "J27", "K20", "K21"]
        got = self._read(self._http(layout(free=free), free=10))
        self.assertEqual(got, 4)
        self.assertEqual(len(self.photos), 4)      # every grown session, its own picture
        caption, png = self.photos[1]
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        from PIL import Image
        image = Image.open(io.BytesIO(png))
        self.assertGreater(image.width, 100)
        self.assertIn(m._t("ZzIyXS7pV9V++vBIc2lv/O9EqQccs9t8WhMp4fGNZWu4D7eKIPEQ0dgY5AjcM6Wyj+lWGXoiEOb94f09SCOWsbBUOQ5v8XsHbiY55h0="), caption)
        self.assertIn("12/17(목) 13:10", caption)
        self.assertIn(m._t("ZzJhZgViOBFXtV4+2liJnBVjULucG+lKlOnsv3wdOIIg7VXtHWJyFdoyYFXBS3Sjy2Mnj2W505klwFoGIZ4Um1X6ADghr9al6zo="), caption)
        self.assertIn("📊 여유 10 / 전체 624", caption)
        self.assertIn("여유 0 → 10", caption)
        self.assertIn("⭐ 중앙블록 GHIJKL · ★ HIJ 정중앙", caption)
        self.assertIn("🏅 최우선(HIJ): H20, H21, H22", caption)
        self.assertIn("🔗 연속: G20+G21, G21+G22, H20+H21", caption)
        self.assertIn("🆕 새로 열린 항목: G20, G21, G22, H20", caption)
        self.assertIn(m._t("ZzJf2q8hwC0U+QD+RKFPZttD8DDdrHVIb/Eig6f2EcXKrCErDYdETId4Q0MX").format(m.CONFIG["SECOND_LINK_URL"]), caption)
        self.assertEqual(self.texts, [])

    def test_a_blocked_cell_map_keeps_the_count_only_alert(self):
        self._read(self._http(None, free=6, cell_status=401))
        got = self._read(self._http(None, free=8, cell_status=401))
        self.assertEqual(got, 4)
        self.assertEqual(self.photos, [])
        caption = self.texts[0]
        self.assertIn("📊 여유 8 / 전체 624", caption)
        self.assertIn("여유 6 → 8", caption)
        self.assertIn("401", caption)          # why there is no cell list
        self.assertIn(m._t("ZzK+6tJfdFHFNecuqYyw8GHwkl0fK9SPRkW84GM3Q09XWhTBWxsnAnVwtyEvrQSTloJbW7odJY3O+lL5sOTDUA=="), caption)

    def test_a_map_that_disagrees_with_the_schedule_is_not_drawn(self):
        # The map says nothing is sold while the schedule says 6 free: the
        # sold-cell field is not understood, so no picture is drawn.
        self._read(self._http(layout(), free=6))
        self.assertFalse(self.w.second_source["cellmap"]["ok"])
        self.assertIn("does not match" if False else "says 6",
                      self.w.second_source["cellmap"]["note"])
        got = self._read(self._http(layout(), free=8))
        self.assertEqual(got, 4)
        self.assertEqual(self.photos, [])

    def test_a_failed_send_is_seen_again_on_the_next_read(self):
        self._read(self._http(layout(), free=0))
        ten = ["H20", "H21", "G20", "J26", "G21", "G22", "H22", "J27", "K20", "K21"]
        with mock.patch.object(m.requests, "get",
                               side_effect=self._http(layout(free=ten), free=10)), \
                mock.patch.object(m, "telegram_send_photo", return_value=False), \
                mock.patch.object(m, "telegram_send", return_value=False), \
                mock.patch.object(m, "second_source_due", return_value=(True, "")):
            got = m.second_source_check(self.w)
        self.assertEqual(got, 0)
        self.assertEqual(self.w.second_source["prev"]["20261217|10:05"], 0)
        got = self._read(self._http(layout(free=ten), free=10))
        self.assertEqual(got, 4)


if __name__ == "__main__":
    unittest.main()
