"""Alert text: titles and ranges come from CONFIG, never typed twice."""

import unittest

import grid_practice as bot
_t = bot._t


META = {
    "playStartTime": "1930",
    "playEndTime": "2230",
    "playDe": "20261220",
    _t("ZzLAOPDojYcTPtxe0vIRveYDUIpUIT87BMIlMJx1+qZO6SI6F06K07xuiqy+"): 3,
    _t("ZzI3ZAeI7hZeUi3l8nFWrsHEYF6hTPO9ttugo4W8YGD2TNs8dDArhS2MygQ="): 200,
    _t("ZzKdm1FadpZUFg4WA0SQpu+UFBTPayApHvPYistTsZUg/60413IT7F0="): "SUBJECT",
    "theabExpoNm": "GROUP",
}


class RowRangeLabelTest(unittest.TestCase):
    def setUp(self):
        self.watcher = bot.Watcher(None)

    def test_contiguous_rows_are_collapsed(self):
        self.assertEqual(self.watcher.row_range_label("FGHIJK", 10, 16),
                         "F~K / 10~16")
        self.assertEqual(self.watcher.row_range_label("HIJ", 11, 14),
                         "H~J / 11~14")
        self.assertEqual(self.watcher.row_range_label("H", 11, 14),
                         "H / 11~14")

    def test_irregular_rows_are_listed(self):
        self.assertEqual(self.watcher.row_range_label("HJ", 10, 16),
                         "H,J / 10~16")

    def test_missing_rows_keep_the_numbers(self):
        self.assertEqual(self.watcher.row_range_label("", 10, 16), "10~16")


class BuildMessageTest(unittest.TestCase):
    def setUp(self):
        self.watcher = bot.Watcher(None)

    def test_target_range_follows_config(self):
        text = self.watcher.build_message(dict(META, **{_t("ZzJcy+QLa+gklccxBLa85Y1FR+vnQhWowo/d6yPI0nuY/i4cMkRQ4XZQ+ga2"): 150}),
                                          [("F", 10)], [])
        self.assertIn(self.watcher.row_range_label(
            bot.CONFIG["TARGET_ROWS"], bot.CONFIG["TARGET_SLOT_MIN"],
            bot.CONFIG["TARGET_SLOT_MAX"]), text)

    def test_priority_range_follows_config(self):
        # A single top-tier slot: the "already covered" hint names the
        # priority block, taken from CONFIG rather than a typed string.
        text = self.watcher.build_message(META, [("H", 13)], ["H13"])
        self.assertIn(self.watcher.row_range_label(
            bot.CONFIG["PRIORITY_ROWS"], bot.CONFIG["PRIORITY_SLOT_MIN"],
            bot.CONFIG["PRIORITY_SLOT_MAX"]), text)

    def test_title_names_the_axis_first(self):
        text = self.watcher.build_message(dict(META, **{_t("ZzKY3YsSPonLmmrV7ru/wfJPOwlTgwC2ad/Hn/gwOyFN/75Mf8aiS46DCu54"): 150}),
                                          [("F", 10)], [])
        self.assertEqual(text.splitlines()[0], bot._t("ZzLR9mArjpiu8mdW6YZzByD3LTpHrSd479rTVEgFCRYV0i8J3bgMOeBx4okmLNSe/6aESBL9YjDO5OdXtGv2hB04xsBytdrtE+x0esDTog=="))

    def test_the_axis_tag_comes_from_config(self):
        self.assertEqual(bot.axis_tag("main"), bot._t("ZzI29X/qT87wkJ2n4NXs2ynm2C695AdrXS9pl4Nhg1b9uKhPrcN/SJsd3NT/KjdHsoM="))
        self.assertEqual(bot.axis_tag("second"), "[" + bot.CONFIG["SECOND_LABEL"] + "] ")
        self.assertEqual(bot.axis_tag("pinned"), "[" + bot.CONFIG["PINNED_LABEL"] + "] ")

    def test_every_kind_of_title_carries_the_axis(self):
        # A scarce session (few cells left) and a bulk release both keep the
        # axis at the head of the first line.
        scarce = self.watcher.build_message(dict(META, **{_t("ZzIMZBTtXM9B7DjYrjVTSQOSoUhuuflrjoIQ+K2R5dqwEisxWJCNSZ1k5rVr"): 10}), [("F", 10)], ["F10"])
        self.assertTrue(scarce.startswith(bot._t("ZzKSCxFHY8JOWBgytcShHZs7bgW0/eQobZgFAONzjkjTEQD7Kw566XePraINszSPgEwfAu2FBsE=")), scarce.splitlines()[0])
        bulk = self.watcher.build_message(dict(META, **{_t("ZzIN1vwY7UR0hHiwac4Kp43Tsvc6qJwM1KNJRuFhdBSsJnb1Nu5JlMNbs9D5"): 150}), [("F", 10)],
                                          ["F10", "F11", "F12", "F13"])
        self.assertTrue(bulk.startswith(bot._t("ZzLMuEgzr39GqsBopRgGevFguZ+W4xVu4ekg4BdJ9VK5K1m/aYMlYIc6XHNBikMrK6doGtqUf2E=")), bulk.splitlines()[0])
        plain = self.watcher.build_message(dict(META, **{_t("ZzJolWPeNaXxf0Iw4wkaNQvK4r74izCRdaK05U0fpMlJRx5O9lEiws2VG40N"): 150}), [("F", 10)], [])
        self.assertTrue(plain.startswith(bot._t("ZzL/0jd/vun2vlSTD4HbETrxQF2KO6Y2nZVNqg+2xDL28OF1w5KqoEqDIpDu8ICrmI2r3kvrhSE=")), plain.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
