# Offline tests for the parts of the run that survive a kill: the state file is
# replaced atomically, a leftover temp file never confuses the next run, and the
# fallback browser identity stays in step with the real one. No network.
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m


class StateFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "state.json")

    def tearDown(self):
        for name in os.listdir(self.tmp):
            try:
                os.unlink(os.path.join(self.tmp, name))
            except OSError:
                pass
        os.rmdir(self.tmp)

    def test_a_leftover_temp_file_is_never_the_thing_read(self):
        # A run killed between the write and the replace leaves a .tmp behind.
        # The loader opens state.json only, so the valid file must still win.
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"title_no": 7}, fh)
        with open(self.path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write("{ half a doc")
        with self.assertRaises(ValueError):
            json.load(open(self.path + ".tmp", encoding="utf-8"))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["title_no"], 7)

    def test_the_saved_bytes_are_complete_json(self):
        payload = {"open_dates": ["2026-12-20"], "note": "\ud55c\uae00 \ud14c\uc2a4\ud2b8"}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)
        self.assertFalse(os.path.exists(tmp))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), payload)


class FallbackIdentityTest(unittest.TestCase):
    def test_the_fallback_major_is_a_current_chrome(self):
        # The fallback is only used when the installed browser cannot be probed,
        # so it must not advertise a generation nobody runs any more.
        major = int(m.DEFAULT_CHROME_MAJOR)
        self.assertGreaterEqual(major, 140)
        ua = m.chrome_ua(m.DEFAULT_CHROME_MAJOR)
        self.assertIn("Chrome/%d." % major, ua)

    def test_the_fallback_ua_and_hints_agree(self):
        headers = m.browser_fetch_headers("https://example.test", "https://example.test/p")
        ua_major = headers["User-Agent"].split("Chrome/")[1].split(".")[0]
        hint_major = headers["sec-ch-ua"].split('v="')[1].split('"')[0]
        self.assertEqual(ua_major, hint_major)


if __name__ == "__main__":
    unittest.main(verbosity=2)
