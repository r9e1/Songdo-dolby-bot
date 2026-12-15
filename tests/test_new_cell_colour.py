# Offline tests for the cell a cancellation just freed: it is painted in its
# own colour (a vivid red with a white ring) in all four groups' pictures, and
# the legend only carries the NEW key when the picture has one. No network.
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


def cell(row, no, free=True):
    return {"rowNm": row, _t("ZzJFhLtsBhfBHxfvcLboyUUUZjENq1n3+dcDXbUYEEUbQVb9H2odUA=="): no,
            _t("ZzLsuuHMam8JDJvxqCTJhjCK710IPH9sg5Izsy2PPt0FjlEStyY/rFwFyow="): "GERN_SELL" if free else "CELL_TAKEN"}


def group(rows="GHIJKLMN", cells=20, free=()):
    """A sold group with the named cells free."""
    return [cell(r, n, "{0}{1}".format(r, n) in free)
            for r in rows for n in range(1, cells + 1)]


def meta(start="1930"):
    return {"playSchdlNo": "2612171351001", "playDe": DATE, "playStartTime": start,
            "playEndTime": "2230", _t("ZzL7w5buNE+C7R5JGoBASadRytUZUQeewlJvxEvY7zoQms4aatfR6Tg="): "듄: 파트 3", "theabExpoNm": m._t("ZzKgc87NtzMILME0n/YwzCfKIjmFIYPco1dMTnEGRflavrDQHvPn"),
            _t("ZzIiahH9P4wI1VBMIzPuX3ONLH7/5UqWNYlRj4zrTy548toMYq41tFX83GBr"): 9, _t("ZzKRGxLEIN6ksp+/sKpA9625OxPJd0G9gCk5h6gRKMJbNhoSbmbqFOHpquA="): 200}


def pixels(png, band=None):
    """{colour: pixel count} of a picture.

    band="body" leaves the legend out (the cell cells only); band="legend"
    keeps only the legend strip, where the colour keys are drawn.
    """
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    if band == "body":
        img = img.crop((0, 0, img.width, img.height - 56))
    elif band == "legend":
        img = img.crop((0, img.height - 56, img.width, img.height))
    raw = img.tobytes()
    counts = {}
    for i in range(0, len(raw), 3):
        px = (raw[i], raw[i + 1], raw[i + 2])
        counts[px] = counts.get(px, 0) + 1
    return counts


class KeyTest(unittest.TestCase):
    def test_names_and_pairs_both_read(self):
        self.assertEqual(m.new_cell_keys(["S12", "h9", ("J", 4)]),
                         {("S", 12), ("H", 9), ("J", 4)})

    def test_unreadable_entries_are_dropped_not_guessed(self):
        self.assertEqual(m.new_cell_keys(["", "12", "S", None, "M0", ("", 3)]), set())

    def test_nothing_new_is_an_empty_set(self):
        self.assertEqual(m.new_cell_keys(None), set())
        self.assertEqual(m.new_cell_keys([]), set())


class RenderTest(unittest.TestCase):
    def _png(self, new=None, frees=("H10", "H11", "M12"), rows="FGHIJKLMN",
             s_cells=None):
        return m.render_grid(group(rows=rows, free=frees), meta(), set(), 0, 0,
                             {"G"}, 9, 16, s_cells=s_cells,
                             axis="TEST GROUP", new_cells=new)

    def test_the_new_cell_is_painted_in_the_new_colour(self):
        one = pixels(self._png(new=["H10"]), band="body")
        two = pixels(self._png(new=["H10", "H11"]), band="body")
        self.assertGreater(one.get(m.SLOT_NEW, 0), 0)
        # each new cell brings the same number of red pixels
        self.assertEqual(two.get(m.SLOT_NEW, 0), 2 * one.get(m.SLOT_NEW, 0))

    def test_no_new_cell_means_no_red_at_all(self):
        blank = pixels(self._png())
        self.assertEqual(blank.get(m.SLOT_NEW, 0), 0)

    def test_a_new_cell_takes_the_new_colour_over_the_tier_colour(self):
        # M12 is the gold row and slot 12 is inside its range: it is red
        # while it is new, and gold only once it is old news.
        fresh = pixels(self._png(new=["M12"], s_cells={("M", 12)}), band="body")
        stale = pixels(self._png(s_cells={("M", 12)}), band="body")
        self.assertGreater(fresh.get(m.SLOT_NEW, 0), 0)
        self.assertEqual(fresh.get(m.SLOT_TOP, 0), 0)
        self.assertGreater(stale.get(m.SLOT_TOP, 0), 0)

    def test_a_cell_that_is_not_free_is_never_called_new(self):
        # Listed as new but sold again a moment later: the picture says taken.
        counts = pixels(self._png(new=["H10"], frees=("H11",)), band="body")
        self.assertEqual(counts.get(m.SLOT_NEW, 0), 0)
        self.assertGreater(counts.get(m.SLOT_TAKEN, 0), 0)

    def test_nothing_new_keeps_the_old_picture_byte_for_byte(self):
        plain = m.render_grid(group(free=("H10",)), meta(), set(), 0, 0, {"G"}, 9, 16,
                              axis="TEST GROUP")
        empty = m.render_grid(group(free=("H10",)), meta(), set(), 0, 0, {"G"}, 9, 16,
                              axis="TEST GROUP", new_cells=[])
        self.assertEqual(plain, empty)

    def test_the_legend_names_the_new_colour_only_when_it_is_drawn(self):
        legend = pixels(self._png(new=["H10"]), band="legend")
        self.assertGreater(legend.get(m.SLOT_NEW, 0), 0)      # its swatch
        quiet = pixels(self._png(), band="legend")
        self.assertEqual(quiet.get(m.SLOT_NEW, 0), 0)
        # the other keys stay, so the legend is always readable
        self.assertGreater(quiet.get(m.SLOT_TOP, 0), 0)
        self.assertGreater(quiet.get(m.SLOT_TARGET, 0), 0)

    def test_the_red_cell_keeps_its_own_colour_and_not_the_open_one(self):
        counts = pixels(self._png(new=["F5"], frees=("F5", "H10")), band="body")
        self.assertGreater(counts.get(m.SLOT_NEW, 0), 0)
        self.assertGreater(counts.get(m.SLOT_OPEN, 0), 0)     # the quiet free ones

    def test_a_crowded_group_widens_rather_than_overlapping_the_stamp(self):
        narrow = m.render_grid(group(rows="AB", cells=4, free=("A1",)),
                               meta(), set(), 0, 0, set(), 0, 0, new_cells=["A1"])
        from PIL import Image
        self.assertGreater(Image.open(io.BytesIO(narrow)).width, 4 * 24 + 36)


class Base(unittest.TestCase):
    def setUp(self):
        self._cfg = copy.deepcopy(m.CONFIG)
        m.CONFIG.update({
            "GRID_IMAGE": True, "STATE_FILE": "",
            "TELEGRAM_BOT_TOKEN": "1:x", "TELEGRAM_CHAT_ID": "8120429861",
        })
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []

    def tearDown(self):
        m.CONFIG.clear()
        m.CONFIG.update(self._cfg)
        m.TELEGRAM_DEFERRED["active"] = False
        m.TELEGRAM_DEFERRED["queue"] = []


class MainAxisTest(Base):
    """The sweep's own axis: its alert hands the new slots to the picture."""

    def test_the_sweep_alert_draws_the_slots_it_calls_new(self):
        self.w = m.Watcher(None)
        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return b"png"

        slots = group(rows="FGHIJK", cells=16, free=("H13", "H14", "F2"))
        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send_photo", return_value=True), \
                mock.patch.object(m, "telegram_send", return_value=True):
            self.w.alert(meta(), [("H", 13), ("H", 14)], ["H13"], slots=slots)
        self.assertEqual(m.new_cell_keys(seen.get("new_cells")), {("H", 13)})

    def test_a_queued_alert_keeps_the_new_cells_for_its_retry_picture(self):
        self.w = m.Watcher(None)
        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return b"png"

        self.w.pending_alerts = [{
            "text": "(test)", "photo": True, "schdl_no": "2612171351001",
            "slot_names": [["H", 13]], "new_names": ["H13"],
            "label": "test", "meta": meta(), "urgent_s_slots": [],
            "slots": group(rows="FGHIJK", cells=16, free=("H13", "F2")),
        }]
        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send_photo", return_value=True):
            m.retry_pending_alerts(self.w)
        self.assertEqual(m.new_cell_keys(seen.get("new_cells")), {("H", 13)})


class FourthAxisTest(Base):
    """The fourth axis: its middle-block alert hands its new cells over too."""

    def test_the_fourth_picture_knows_which_cell_just_opened(self):
        m.CONFIG.update({"SW_ENABLED": True, "SW_TARGET_NO": "0052",
                         "SW_LABEL": m._t("ZzIlhBvf5z3XHJWv8aLFra1zCxL/GMz9vlTP/19SuZagSTV4bcvbVPGDDqSFMZ7H"), "SW_GROUP_KEYWORD": m._t("ZzISQV2lZwrxnuUC6Oe7RWGdkh3S8y4EqaMnrepGPyXySu4FcbrD"),
                         "SW_TITLE_KEYWORD": m._t("ZzKoJW2cP6g+4JrzhfJCaD5qMyfdmDLTskSBvidhSQ/S/79LCPEAw1dBm0cJBVs="), "SW_MIN_GAP_SEC": 0,
                         "SW_DATES_PER_RUN": 0, "SW_GRID_IMAGE": True,
                         "STATE_FILE": "", "TELEGRAM_CHAT_ID": "8120429861"})
        w = m.Watcher(None)

        class Client(object):
            def __init__(self, free, grid=None):
                self.free = free
                self.grid = grid

            def resolve_title_no(self, day):
                return "30001790"

            def schedule(self, day, title, first=False, branch=None):
                if first:
                    return [], [DATE], {}
                return [{"playDe": DATE, "playStartTime": "1530", "playEndTime": "1815",
                         "theabExpoNm": m._t("ZzI5TwbTqrI66z6YSDSijyFN0maYngh1SN91mOcHtLkCxqqrMHgKsA4bImqkeQ=="), _t("ZzL7w5buNE+C7R5JGoBASadRytUZUQeewlJvxEvY7zoQms4aatfR6Tg="): m._t("ZzJe2rGt43ufVeDn0oP30TX6Exzurj+GP07U/iL0YtaP4oj3tcZ5pxq3xdIA5ZkXoksUWhgsEWxrzp8J5A=="),
                         _t("ZzIiahH9P4wI1VBMIzPuX3ONLH7/5UqWNYlRj4zrTy548toMYq41tFX83GBr"): self.free, _t("ZzKRGxLEIN6ksp+/sKpA9625OxPJd0G9gCk5h6gRKMJbNhoSbmbqFOHpquA="): 275,
                         "playSchdlNo": "2612170052001"}], [], {}

            def slots(self, schdl, rest_hint=0, total_hint=0, branch=None):
                return list(self.grid or [])

        rows = "ABCDEFGHIJKLM"
        grid = [cell(r, n, "{0}{1}".format(r, n) in ("H10", "H11"))
                for r in rows for n in range(1, 21)]
        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return b"png"

        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send_photo", return_value=True), \
                mock.patch.object(m, "telegram_send", return_value=True):
            m.sw_check(w, Client(9))                                  # baseline
            m.sw_check(w, Client(11, grid))                           # two open
        self.assertEqual(m.new_cell_keys(seen.get("new_cells")),
                         {("H", 10), ("H", 11)})


class PinnedAxisTest(Base):
    """The pinned session: its alert hands its new cells over too."""

    def test_the_pinned_picture_knows_which_cell_just_opened(self):
        m.CONFIG.update({"PINNED_ENABLED": True, "PINNED_TARGET_NO": "1351",
                         "PINNED_DATE": DATE, "PINNED_LAST_DATE": DATE,
                         "PINNED_TIMES": "15:35", "PINNED_GROUP_KEYWORD": m._t("ZzJrhZhMSsYYQi/RmJtG0n4jMLt+f8y+Ii4KEQ/vuwG1B0EYaJUX"),
                         "PINNED_TITLE_KEYWORD": "듄", "PINNED_SLOT_DETAIL": True,
                         "PINNED_GRID_IMAGE": True, "PINNED_MIN_GAP_SEC": 0, "PINNED_NOTIFY_NEW_DATE": False,
                         "STATE_FILE": "", "TELEGRAM_CHAT_ID": "8120429861"})
        w = m.Watcher(None)

        class Client(object):
            def __init__(self, free):
                self.free = free

            def premium_schedule(self, play_de, first=False, branch=None):
                return ([{"playDe": DATE, "playStartTime": "1535",
                          "playEndTime": "1812", "theabExpoNm": m._t("ZzJGO3uJ86yeuWUVnIA3E5ZTfiYm8ZQfIcfPKRasI8inUatHbUBjbUjo8T4gmGbyG5sDasc5"),
                          _t("ZzL7w5buNE+C7R5JGoBASadRytUZUQeewlJvxEvY7zoQms4aatfR6Tg="): "듄: 파트 3", _t("ZzIiahH9P4wI1VBMIzPuX3ONLH7/5UqWNYlRj4zrTy548toMYq41tFX83GBr"): self.free,
                          _t("ZzKRGxLEIN6ksp+/sKpA9625OxPJd0G9gCk5h6gRKMJbNhoSbmbqFOHpquA="): 200, "playSchdlNo": "2612171351001"}], [], {})

            def slots(self, schdl, rest_hint=0, total_hint=0, branch=None):
                return group(free=("H10",) if self.free != 10 else ("H10", "M12"))

        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return b"png"

        with mock.patch.object(m, "render_grid", side_effect=spy), \
                mock.patch.object(m, "telegram_send_photo", return_value=True), \
                mock.patch.object(m, "telegram_send", return_value=True), \
                mock.patch.object(m, "pinned_due", return_value=(True, "")):
            m.pinned_check(w, Client(9))                              # baseline
            m.pinned_check(w, Client(10))                             # M12 opens
        self.assertEqual(m.new_cell_keys(seen.get("new_cells")),
                         {("H", 10), ("M", 12)})


if __name__ == "__main__":
    unittest.main()
