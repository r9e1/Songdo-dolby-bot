# Offline tests for the link link in every alert: it opens the branch the
# alert is about, never the provider's main page. No network.
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m
_t = m._t

META = {
    "playStartTime": "1930",
    "playEndTime": "2230",
    "playDe": "20261220",
    _t("ZzIVHNCkl+OTWRrLUmdIonWkfdBc/H/70hh57h6qlhTxUogwKCsNFcEI//+w"): 3,
    _t("ZzIqLYRQxA7yRqDwTGaJ1024QP4PkF/rVCD3Dokmvko2l8be7B/buVgv2tc="): 200,
    _t("ZzLgC4kL7DnIlQDX6xmt6FT6onS5PfL0y19ujdy4ihQ0KgnEIu1ySlg="): "SUBJECT",
    "theabExpoNm": "GROUP",
}


class BranchUrlTest(unittest.TestCase):
    def test_the_sweep_links_at_its_own_branch(self):
        url = m.branch_link_url()
        self.assertIn(_t("ZzJb8/9hBRrJ5X6bo/3iQmvE/456MtSn5NJAC0EJe7nALRr1EzFTXPo=") + str(m.CONFIG["TARGET_NO"]), url)
        self.assertTrue(url.startswith(m.CONFIG["TARGET_LINK_BASE"]))

    def test_another_branch_is_named_by_its_number(self):
        url = m.branch_link_url("0052")
        self.assertIn(_t("ZzI9ZfIfOBhd7k/fh/bHnD8QDmfaRxMAwVbQkLG60NhVn9SFL9F+fBGL40N+"), url)

    def test_an_empty_base_gives_no_link(self):
        # Nothing half-built: an alert without a usable link simply has no line.
        self.assertEqual(m.branch_link_url("4062", base=" "), "")

    def test_the_alerts_of_the_other_watches_link_at_their_branch(self):
        self.assertIn("siteNo=" + str(m.CONFIG["SECOND_SITE_NO"]),
                      m.CONFIG["SECOND_LINK_URL"])
        self.assertIn(_t("ZzJo8WIznVPALGj+ACnVaF8d3jQrhIIMJfgcekydzCWaaxV2aQ8VQwo=") + str(m.CONFIG["PINNED_TARGET_NO"]),
                      m.CONFIG["PINNED_LINK_URL"])

    def test_no_alert_config_points_at_a_bare_main_page(self):
        for key in ("SECOND_LINK_URL", "PINNED_LINK_URL"):
            value = str(m.CONFIG[key])
            self.assertTrue("?" in value, "{0} is a main page: {1}".format(key, value))


class SweepAlertLinkTest(unittest.TestCase):
    def setUp(self):
        self.watcher = m.Watcher(None)

    def test_a_slot_alert_carries_the_branch_link(self):
        text = self.watcher.build_message(dict(META, **{_t("ZzI4UcaW+hgjPMYWQkAQaxi6wnD7cPeqG4YU8g4aNMinK5IxYNC9133uoif5"): 150}),
                                          [("F", 10)], [])
        self.assertIn(_t("ZzKn1et8AiryGytuBcLURvUWj/OWRVtbWo2LlkLuOde7DBrFUmPJJTs=") + str(m.CONFIG["TARGET_NO"]), text)

    def test_the_link_is_the_last_line(self):
        text = self.watcher.build_message(dict(META, **{_t("ZzKGhSYmkFi8pSNy4NX6jJ/tIVmhRhZQRgQQMtauj+hnXRqBkT4uWBEskRNo"): 150}),
                                          [("F", 10)], [])
        self.assertIn(_t("ZzIV6d5wuXBts/MbszA/x/0foRRq1k3n1G7tg3v7N7eh0IcIaImsS/Q="), text.splitlines()[-1])

    def test_a_new_date_notice_carries_it_too(self):
        seen = {}

        def fake(text, **kwargs):
            seen["text"] = text
            if kwargs.get("on_sent"):
                kwargs["on_sent"]()
            return "sent"

        with mock.patch.object(m, "deliver_alert", side_effect=fake):
            self.watcher.notify_new_dates(["20261222"])
        self.assertIn(_t("ZzIZ68988QCl9Mhed43ojbZxIQsRcvQ2JrTf1u3uLB4o3kA2BavhkCE=") + str(m.CONFIG["TARGET_NO"]), seen.get("text", ""))

    def test_the_other_branch_caption_carries_its_own_link(self):
        detail = {"cells": set(), "slots": [], "best": [], "new": []}
        text = m.sw_caption(dict(META, theabExpoNm="GROUP"), 3, 5, detail)
        self.assertIn(_t("ZzJKoUV0aoe2wWj/n5JbFpz5uXtpDd9ygHSODgcozheA1mUKMaT14H4=") + str(m.CONFIG["SW_TARGET_NO"]), text)


if __name__ == "__main__":
    unittest.main()
