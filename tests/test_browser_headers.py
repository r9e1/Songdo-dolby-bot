# Offline tests for the request identity: the user agent, the client hints and
# the fetch metadata are one coherent Chrome, on every path. No network.
import os
import re
import sys
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import grid_practice as m


def _ua_version(headers):
    found = re.search(r"Chrome/(\d+)", headers.get("User-Agent", ""))
    return found.group(1) if found else ""


def _hint_version(headers):
    found = re.search(r'"Chromium";v="(\d+)"', headers.get("sec-ch-ua", ""))
    return found.group(1) if found else ""


class BrowserFetchHeadersTest(unittest.TestCase):
    def setUp(self):
        self.headers = m.browser_fetch_headers("https://example.test",
                                               "https://example.test/page")

    def test_the_hints_are_all_there(self):
        for name in ("sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform"):
            self.assertIn(name, self.headers)

    def test_the_fetch_metadata_is_all_there(self):
        self.assertEqual(self.headers["Sec-Fetch-Dest"], "empty")
        self.assertEqual(self.headers["Sec-Fetch-Mode"], "cors")
        self.assertEqual(self.headers["Sec-Fetch-Site"], "same-origin")

    def test_the_hint_version_matches_the_user_agent(self):
        self.assertTrue(_ua_version(self.headers))
        self.assertEqual(_ua_version(self.headers), _hint_version(self.headers))

    def test_the_platform_comes_from_this_os(self):
        self.assertEqual(self.headers["sec-ch-ua-platform"],
                         m.os_ua_platform()[1])


class ClientHeadersTest(unittest.TestCase):
    def _client(self, impersonated=False):
        with mock.patch.object(m, "new_http_session",
                               return_value=(requests.Session(), impersonated)):
            return m.ProviderClient()

    def test_the_plain_path_sends_hints_and_fetch_metadata(self):
        headers = self._client(False)._default_headers()
        self.assertIn("sec-ch-ua", headers)
        self.assertIn("sec-ch-ua-mobile", headers)
        self.assertIn("sec-ch-ua-platform", headers)
        self.assertEqual(headers["Sec-Fetch-Dest"], "empty")
        self.assertEqual(headers["Sec-Fetch-Mode"], "cors")
        self.assertEqual(headers["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(_ua_version(headers), _hint_version(headers))

    def test_the_impersonated_path_keeps_the_platform_it_can_own(self):
        # curl_cffi sends the brand list itself; only the platform is replaced
        # (the profile names macOS while the host may be Linux).
        headers = self._client(True)._default_headers()
        self.assertEqual(headers["sec-ch-ua-platform"], m.os_ua_platform()[1])
        self.assertIn("Sec-Fetch-Dest", headers)

    def test_every_rotated_profile_is_consistent(self):
        for ua, hints in m.ua_profiles():
            self.assertTrue(_ua_version({"User-Agent": ua}))
            self.assertEqual(_ua_version({"User-Agent": ua}),
                             _hint_version(hints))


class FakeSession(object):
    def __init__(self):
        self.headers = {}
        self.calls = []
        self.status_code = 200

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self

    def close(self):
        pass

    def update(self, other):
        self.headers.update(other)


class WarmupTest(unittest.TestCase):
    def test_the_warm_up_get_says_it_is_a_page_load(self):
        session = FakeSession()
        with mock.patch.object(m, "new_http_session",
                               return_value=(session, False)):
            client = m.ProviderClient()
            client._warmup()
        headers = session.calls[0][1].get("headers") or {}
        self.assertEqual(headers.get("Sec-Fetch-Dest"), "document")
        self.assertEqual(headers.get("Sec-Fetch-Mode"), "navigate")

    def test_a_second_warm_up_in_the_same_session_is_same_origin(self):
        session = FakeSession()
        with mock.patch.object(m, "new_http_session",
                               return_value=(session, False)):
            client = m.ProviderClient()
            client._warmup()
            client._warmed = False          # as reset_session leaves it
            client._warmup()
        headers = session.calls[-1][1].get("headers") or {}
        self.assertEqual(headers.get("Sec-Fetch-Site"), "same-origin")


class SecondSourceHeadersTest(unittest.TestCase):
    def test_the_second_source_request_carries_the_same_identity(self):
        class Answer(object):
            status_code = 200
            headers = {"Content-Type": "application/json"}
            text = "{}"
            content = b"{}"

            def json(self):
                return {}

        with mock.patch.object(m.requests, "get", return_value=Answer()) as get:
            try:
                m.second_fetch_once()
            except Exception:
                pass
        headers = get.call_args[1]["headers"]
        self.assertEqual(headers["Sec-Fetch-Dest"], "empty")
        self.assertEqual(headers["Sec-Fetch-Mode"], "cors")
        self.assertIn("sec-ch-ua", headers)
        self.assertEqual(_ua_version(headers), _hint_version(headers))


if __name__ == "__main__":
    unittest.main()
