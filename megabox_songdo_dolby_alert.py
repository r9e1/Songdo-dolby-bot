#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Seat monitor for one auditorium of a cinema chain
================================================================

- No login: only two public schedule / seat-map endpoints are used.
- Two-stage polling keeps the load on the server low.
    stage 1: showtime list (remaining seat count) every 45-75 s, random  <- light
    stage 2: seat map only when the remaining count has grown           <- heavy
- When a target seat appears it sends one Telegram message (no repeats).

See README.md for usage.

Run:
    python megabox_songdo_dolby_alert.py --test     telegram connection test only
    python megabox_songdo_dolby_alert.py --once     one sweep, then exit
    python megabox_songdo_dolby_alert.py            continuous watch (Ctrl+C to stop)

GitHub Actions notes
    - The telegram token / chat_id are never stored in the repo. Actions Secrets
      provide them as TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID.
    - Memory between runs (alerted seats, previous remaining counts) lives in
      state.json, which the workflow restores with actions/cache.
    - In --once mode a sweep that ends on a server error exits with code 2.
"""

import argparse
import base64
import csv
import hashlib
import html
import io
import json
import os
import platform
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta

try:
    import requests
except ImportError:
    sys.stderr.write("requests is not installed. Run:  pip install requests\n")
    sys.exit(1)


# ======================================================================
# 1) CONFIG  (edit here, or override it with a .env file)
# ======================================================================

CONFIG = {
    # ---------- telegram ----------
    # Never write values here. Only the env vars TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
    # (GitHub Actions Secrets) or a local .env file fill them in.
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_CHAT_ID": "",

    # ---------- cinema / movie ----------
    "BRCH_NO": "4062",            # branch (cinema) number
    "BRCH_NAME": "branch",        # display name, not used by the logic
    "THEAB_KIND_CD": "DBC",       # auditorium type code for DOLBY CINEMA
    "THEAB_NAME_KEYWORD": "DOLBY",  # only showtimes whose auditorium name has this
    "MOVIE_KEYWORD": "둠스데이",     # movie title keyword, used to resolve the movie code
    "MOVIE_NO": "",               # empty = resolve automatically; may be set directly

    # ---------- showtime start filter ----------
    "START_TIME_MIN": "1100",     # only showtimes starting at or after 11:00
    "START_TIME_MAX": "2359",     # up to 23:59
    "INCLUDE_AFTER_MIDNIGHT": True,   # True = also watch late shows after midnight (24:30)
    "BOOKING_CLOSE_MINUTES": 20,      # ignore a showtime that starts inside this window (min)
    "SOFT_DEADLINE_SEC": 120,         # stop a sweep this long after it started, finish next run

    # ---------- target seats ----------
    # Seat names as shown on screen (e.g. H14 -> row H, number 14)
    "TARGET_ROWS": "FGHIJK",      # rows to watch
    "TARGET_SEAT_MIN": 10,        # first seat number to watch
    "TARGET_SEAT_MAX": 16,        # last seat number to watch
    "PRIORITY_ROWS": "HIJ",       # ★ highest priority (dead centre) rows
    "PRIORITY_SEAT_MIN": 11,      # ★ first priority seat number
    "PRIORITY_SEAT_MAX": 14,      # ★ last priority seat number
    "S_CLASS_ROWS": "HIJ",        # 🏅 S class (the very centre of the house)
    "S_CLASS_SEAT_MIN": 12,
    "S_CLASS_SEAT_MAX": 14,
    "EXCLUDE_SEAT_CLASS": ["DISABLED_CLS"],   # excluded classes (accessible seats etc.)

    # ---------- polling / server protection ----------
    "POLL_MIN_SEC": 45,           # stage 1 minimum interval (sec)
    "POLL_MAX_SEC": 75,           # stage 1 maximum interval (sec)
    "DATES_PER_CYCLE": 2,         # dates per sweep (0 = all open dates; more requests)
    "MIN_API_GAP_SEC": 2.5,       # minimum gap between API calls (sec)
    "API_GAP_JITTER": 0.6,        # random extra wait on top of the gap (0.6 = up to +60%)
    "API_GAP_EXTRA_MIN": 0.2,     # human-like extra delay between calls (sec)
    "API_GAP_EXTRA_MAX": 0.6,     #   ... up to this
    "DEEP_SCAN_MINUTES": 25,      # full seat-map scan of every showtime (min), unchanged or not
    "ALERT_ON_FIRST_SCAN": "priority",  # first sweep alert: all / priority / none
    "DATES_REFRESH_MINUTES": 10,  # how often to look for newly opened dates (min)
    "SCHEDULE_CACHE_SEC": 20,     # reuse an identical schedule answer inside one run
    "TELEGRAM_CHECK_HOURS": 6,    # getMe at most this often (cached in state.json)
    "MOVIE_NO_TTL_HOURS": 24,     # a stored movie code older than this is re-resolved
    "HTTP_TIMEOUT_SEC": 15,       # request timeout
    "LATENCY_WARN_SEC": 4,        # a 200 that takes longer than this is a slow node
    "LATENCY_LIMIT": 5,           # this many slow answers in a row -> blacklist the node
    "BACKOFF_BASE_SEC": 60,       # first backoff on 403/429/5xx (sec)
    "BACKOFF_MAX_SEC": 900,       # maximum backoff (sec)

    # ---------- alerts ----------
    "REALERT_MINUTES": 45,        # the same seat is not alerted again inside this window (min)
    "PENDING_ALERTS_MAX": 10,     # undelivered alerts kept for the next run to retry
    "PENDING_ALERT_TTL_MIN": 15,  # ... and dropped once they are this old (min)
    "NOTIFY_NEW_DATE": True,      # send one short notice when a new play date opens
    "HEARTBEAT_HOURS": 12,        # quiet proof-of-life message when nothing was sent for this long
    "SEAT_MAP_IMAGE": True,       # draw the seat map and send it with the alert (sendPhoto)
    "FAIL_ALERT_AFTER": 3,        # consecutive blocked/unknown sweeps before the self-alert
    "FAIL_ALERT_COOLDOWN_HOURS": 6,   # do not repeat that self-alert inside this window
    "SCHEMA_CANARY_ENABLED": True,    # warn when the api answer shape drifts
    "SCHEMA_ALERT_COOLDOWN_HOURS": 6, # one drift alert per signature in this window

    # ---------- urgent ack alert (S-class seats only, off by default) ----------
    # When enabled, a newly appeared S-class seat also opens an urgent
    # episode: a short telegram message with an ACK button (or reply
    # "/ack <id>", or "/ack" for all) repeats until it is acknowledged,
    # the send cap is hit, or it expires - whichever comes first. The
    # normal seat alert above is unchanged and always goes out first.
    # Repeats are serviced at the start of a run (after the ack pass) and
    # after the deferred-alert flush, so the effective repeat cadence in
    # --once mode is the scheduler cadence, not this interval alone.
    "URGENT_ACK_ENABLED": False,      # master switch; False = feature fully off
    "URGENT_ACK_REPEAT_MINUTES": 5,   # minimum gap between urgent repeats (min)
    "URGENT_ACK_MAX_SENDS": 6,        # total urgent sends per episode, first included
    "URGENT_ACK_TTL_MINUTES": 60,     # episode expiry; also capped at showtime start
    # Optional external urgent channels. Names only: values come from env
    # vars / Actions Secrets, never from this file. Both default to off.
    # Pushover emergency priority (2) repeats on the device until the user
    # acknowledges it in the Pushover app, so it is sent once per episode
    # (retried on later repeats only if that first send failed) and its
    # receipt is polled so an in-app ack also stops the telegram repeats.
    "PUSHOVER_ENABLED": False,
    "PUSHOVER_APP_TOKEN": "",         # env / secret only
    "PUSHOVER_USER_KEY": "",          # env / secret only
    "PUSHOVER_PRIORITY": 2,           # 2 = emergency (ack required), 1 = high
    "PUSHOVER_RETRY_SEC": 60,         # emergency repeat gap on device (>= 30)
    "PUSHOVER_EXPIRE_SEC": 1800,      # emergency repeat window on device (<= 10800)
    # ntfy has no native ack, so it is re-sent on every urgent repeat and
    # stops on the same telegram ack / cap / expiry as the telegram repeats.
    "NTFY_ENABLED": False,
    "NTFY_SERVER": "https://ntfy.sh",
    "NTFY_TOPIC": "",                 # env / secret only (the topic is the secret)
    "NTFY_TOKEN": "",                 # optional bearer token, env / secret only

    # ---------- misc ----------
    "LOG_FILE": "",                    # "" = no file logging
    "STATE_FILE": "state.json",        # state carried between runs
    "STATE_KEEP_DAYS": 3,               # drop state entries older than this (days)
    "HC_PING_URL": "",                 # dead man's switch url; also read from $HC_PING_URL

    # ---------- transport ----------
    # A Chrome TLS fingerprint on top of plain requests. curl_cffi is used when it
    # imports; otherwise the script falls back to requests without any change.
    # Off by default: over the free VPN tunnel curl_cffi's own resolver timed out
    # (curl error 28) where plain requests answers in about a second. Set it to
    # "chrome124" only when a direct connection works and the TLS handshake is blocked.
    "TLS_IMPERSONATE": "chrome",

    # ---------- VPN fallback (when the site blocks overseas/cloud IPs) ----------
    # No VPN while a direct connection works; a free VPN Gate tunnel only when blocked.
    "VPN_ENABLED": True,               # False = never try the fallback
    "VPN_FORCE": False,                # True = use the VPN even if direct access works
    "VPN_HOSTS": "www.megabox.co.kr",  # hosts sent through the tunnel (their IPs only)
    "VPN_PREFLIGHT_TIMEOUT_SEC": 5,    # direct-connection probe timeout (sec)
    "VPN_CONNECT_WAIT_SEC": 12,        # connect wait per VPN server (sec)
    "VPN_CONNECT_FAST_WAIT_SEC": 7,    # shorter wait while the pool still has many left (sec)
    "VPN_MAX_SERVERS": 60,             # servers tried in order, fastest first (cap of the KR pool)
    "VPN_PROBE_TIMEOUT_SEC": 0.9,      # TCP connect probe per candidate before openvpn
    "VPN_PROBE_WORKERS": 24,           # parallel TCP probes (a wide pool must not cost time)
    "VPN_BLACKLIST_HOURS": 3,          # skip a failed server IP for this long
    "VPN_LIST_TIMEOUT_SEC": 20,        # per list source timeout (sec)
    "VPN_MIRRORS": "",                 # extra VPN list urls (comma separated)
    "VPN_DEADLINE_SEC": 240,           # VPN setup budget (sec), inside the 8 min job limit
}

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

BASE_URL = "https://www.megabox.co.kr"
API_SCHEDULE = "/on/oh/ohb/SimpleBooking/selectBokdList.do"
API_SEATMAP = "/on/oh/ohz/PcntSeatChoi/selectSeatList.do"

# Dead man's switch: one GET after a sweep that really finished (see hc_ping).
# Set HC_PING_URL as a secret/env var; empty (the default) disables it.
HC_PING_URL = os.environ.get("HC_PING_URL", "").strip()

# ----------------------------------------------------------------------
# one identity, naming the OS this script really runs on
# ----------------------------------------------------------------------
# A bot filter scores the User-Agent (and the Chrome client hints) against the
# stack the request really comes from: a Linux kernel behind a macOS UA is a
# mismatch even when the TLS handshake itself is Chrome's. So the UA platform
# token and sec-ch-ua-platform are taken from the running OS - GitHub Actions
# runners are Linux, the home PC is Windows - and nothing else about the
# browser (family, version) is invented.
RUN_OS = platform.system() or "Linux"

# UA platform token and the sec-ch-ua-platform value each OS sends.
OS_UA_PLATFORM = {
    "Linux": ("X11; Linux x86_64", '"Linux"'),
    "Windows": ("Windows NT 10.0; Win64; x64", '"Windows"'),
    "Darwin": ("Macintosh; Intel Mac OS X 10_15_7", '"macOS"'),
}

# Chrome version used when curl_cffi is absent (plain path only).
DEFAULT_CHROME_MAJOR = "131"

_CHROME_MAJOR_CACHE = {}


def os_ua_platform(os_name=None):
    """(ua platform token, sec-ch-ua-platform) of the running OS."""
    name = str(os_name or RUN_OS or "").strip()
    hit = OS_UA_PLATFORM.get(name)
    if hit:
        return hit
    # Anything else is a unix-like kernel whose first packet looks like Linux
    # (TTL 64), so the Linux token is the closer match than a Windows one.
    return OS_UA_PLATFORM["Linux"]


def _profile_chrome_version(profile):
    """Chrome major version inside a curl_cffi profile name ('chrome154' -> '154')."""
    name = str(profile or "").strip() or "chrome"
    try:
        from curl_cffi.requests import impersonate as _impersonate
        name = _impersonate.resolve_latest_browser_type(name)
    except Exception:
        pass
    m = re.search(r"(\d{2,3})", str(name or ""))
    return m.group(1) if m else ""


def chrome_major(profile=None):
    """Chrome major version the transport actually copies ('chrome' -> '154').

    curl_cffi names every profile after the Chrome build it imitates and sends
    the matching client hints itself, so the User-Agent we put on top has to
    carry the same number: chrome154 -> Chrome/154.0.0.0.
    """
    name = str(CONFIG.get("TLS_IMPERSONATE") if profile is None else profile).strip()
    if name not in _CHROME_MAJOR_CACHE:
        _CHROME_MAJOR_CACHE[name] = _profile_chrome_version(name)
    return _CHROME_MAJOR_CACHE[name] or DEFAULT_CHROME_MAJOR


def chrome_ua(version="", os_name=None):
    """Chrome user agent for this OS at the given major version."""
    token = os_ua_platform(os_name)[0]
    return ("Mozilla/5.0 ({0}) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/{1}.0.0.0 Safari/537.36").format(token, version or chrome_major())


def chrome_hints(version="", os_name=None):
    """Client hints a Chrome of this version sends, with this OS in the platform.

    The brand list is the one the impersonation sends for the same version.
    """
    ver = version or chrome_major()
    return {
        "sec-ch-ua": ('"Chromium";v="{0}", "Google Chrome";v="{0}", '
                      '"Not A(Brand";v="99"').format(ver),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": os_ua_platform(os_name)[1],
    }


def ua_profiles():
    """Rotatable (user agent, client hints) pairs, every one of this OS.

    Rotated on a block/failure: the same header set on every request is an
    easy thing for a WAF to remember. Only the Chrome version changes, so
    the OS and the browser family never contradict each other.
    """
    ver = chrome_major()
    versions = [ver]
    if str(ver).isdigit():
        versions += [str(max(1, int(ver) - n)) for n in (1, 2)]
    return [(chrome_ua(v), chrome_hints(v)) for v in versions]


# One identity per session (a UA that changes mid-session is itself a signal).
USER_AGENT = chrome_ua()

WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]

# GitHub Actions runners are on UTC. Show dates/times are always compared in KST.
if not os.environ.get("TZ"):
    os.environ["TZ"] = "Asia/Seoul"
if hasattr(time, "tzset"):
    try:
        time.tzset()
    except Exception:
        pass


# ======================================================================
# 2) shared utilities
# ======================================================================

def load_env_file(path):
    """Read a KEY=VALUE .env file and override CONFIG."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip().strip('"').strip("'")
            if key in CONFIG:
                if isinstance(CONFIG[key], bool):
                    CONFIG[key] = val.lower() in ("1", "true", "y", "yes", "on")
                elif isinstance(CONFIG[key], int):
                    try:
                        CONFIG[key] = int(val)
                    except ValueError:
                        pass
                elif isinstance(CONFIG[key], list):
                    CONFIG[key] = [x.strip() for x in val.split(",") if x.strip()]
                else:
                    CONFIG[key] = val
            else:
                CONFIG[key] = val


def _coerce(key, raw):
    """Cast an env var string to the same type as the CONFIG default."""
    cur = CONFIG.get(key)
    if isinstance(cur, bool):
        return str(raw).strip().lower() in ("1", "true", "y", "yes", "on")
    if isinstance(cur, int):
        try:
            return int(str(raw).strip())
        except ValueError:
            return cur
    if isinstance(cur, list):
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    return str(raw).strip()


def apply_env_overrides():
    """Override CONFIG from env vars (they win over .env). Secrets path."""
    for key in list(CONFIG.keys()):
        raw = os.environ.get(key)
        if raw is not None and str(raw).strip() != "":
            CONFIG[key] = _coerce(key, raw)


def safe_print(msg):
    """Print without dying on console encodings such as cp949."""
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(msg.encode(enc, "replace").decode(enc, "replace"), flush=True)


def log(msg, tag="INFO"):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[{0}] [{1}] {2}".format(stamp, tag, msg)
    safe_print(line)
    log_file = CONFIG.get("LOG_FILE")
    if log_file:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), log_file),
                      "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def fmt_de(play_de):
    """20261218 -> 12/18(Fri-style weekday label)"""
    try:
        d = datetime.strptime(play_de, "%Y%m%d")
        return "{0}/{1}({2})".format(d.month, d.day, WEEKDAY_KR[d.weekday()])
    except Exception:
        return play_de


def fmt_hhmm(t):
    """'2125' / '21:25' -> the caller assembles '21:25 / 24:05'"""
    t = str(t or "").strip()
    if len(t) == 4 and t.isdigit():
        return t[:2] + ":" + t[2:]
    return t


def hhmm_to_minutes(t):
    """'2125' -> 1285  (24:30 style values convert to minutes as-is)"""
    t = str(t or "").replace(":", "").strip()
    if len(t) < 4 or not t[:4].isdigit():
        return None
    return int(t[:2]) * 60 + int(t[2:4])


def _retry_after_seconds(value):
    """Retry-After header (seconds or HTTP date) -> seconds, 0 when absent."""
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = datetime.strptime(raw, "%a, %d %b %Y %H:%M:%S %Z")
        return max(0.0, (when - datetime.utcnow()).total_seconds())
    except Exception:
        return 0.0


def show_date_of(schdl_no):
    """playSchdlNo starts with YYMMDD (2603041561048 -> 260304)."""
    digits = re.sub(r"\D", "", str(schdl_no or ""))
    return digits[:6] if len(digits) >= 6 else ""


# ----------------------------------------------------------------------
# schema drift canary: required fields/types of the public json answers
# (selectMovieList.do -> schedulePage.do -> selectSeatList.do). Core watch
# fields: restSeatCnt and playSchdlNo (schedule), seatStatCd (seat map).
# Pure checks only - they never raise and never block the sweep; a drift
# is reported through MegaboxClient._canary / Watcher.note_schema_drift
# with a [SCHEMA CANARY] prefix, apart from cancellation alerts.
# ----------------------------------------------------------------------

def _schema_type(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null" if value is None else type(value).__name__


def _schema_is_number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    return isinstance(value, str) and value.strip().lstrip("-").isdigit()


def _schema_check_items(issues, label, items, fields):
    """fields: {name: kind} with kind in number/string/present."""
    seen_bad = set()
    for item in items:
        if not isinstance(item, dict):
            key = label + "[]"
            if key not in seen_bad:
                issues.append("{0} item is {1}, expected object".format(
                    label, _schema_type(item)))
                seen_bad.add(key)
            continue
        for name, kind in fields.items():
            if name in seen_bad:
                continue
            if name not in item or item.get(name) in (None, ""):
                issues.append("{0}[].{1} missing".format(label, name))
                seen_bad.add(name)
            elif kind == "number" and not _schema_is_number(item.get(name)):
                issues.append("{0}[].{1} is {2}, expected number".format(
                    label, name, _schema_type(item.get(name))))
                seen_bad.add(name)
            elif kind == "string" and not isinstance(item.get(name), str):
                issues.append("{0}[].{1} is {2}, expected string".format(
                    label, name, _schema_type(item.get(name))))
                seen_bad.add(name)


def schema_issues_schedule(data, first=False):
    """Drift in a schedule answer ([] = shape matches the golden fixture)."""
    if not isinstance(data, dict):
        return ["schedule answer is {0}, expected object".format(_schema_type(data))]
    issues = []
    forms = data.get("movieFormList")
    if first:
        movies = data.get("movieList")
        if movies is None and forms is None:
            issues.append("movieList and movieFormList both missing")
        elif movies is not None and not isinstance(movies, list):
            issues.append("movieList is {0}, expected list".format(_schema_type(movies)))
        elif isinstance(movies, list):
            _schema_check_items(issues, "movieList", movies,
                                {"movieNm": "present"})
    if forms is not None and not isinstance(forms, list):
        issues.append("movieFormList is {0}, expected list".format(_schema_type(forms)))
    elif isinstance(forms, list):
        _schema_check_items(issues, "movieFormList", forms, {
            "playSchdlNo": "present", "playDe": "present",
            "playStartTime": "present", "restSeatCnt": "number",
            "totSeatCnt": "number"})
    elif not first:
        issues.append("movieFormList missing")
    dates = data.get("movieFormDeList")
    if dates is not None:
        if not isinstance(dates, list):
            issues.append("movieFormDeList is {0}, expected list".format(
                _schema_type(dates)))
        else:
            _schema_check_items(issues, "movieFormDeList", dates,
                                {"playDe": "present", "formAt": "present"})
    clock = data.get("crtPlayTimeMap")
    if clock is not None and not isinstance(clock, dict):
        issues.append("crtPlayTimeMap is {0}, expected object".format(
            _schema_type(clock)))
    return issues


def schema_issues_seatmap(data):
    """Drift in a seat-map answer ([] = shape matches the golden fixture)."""
    if not isinstance(data, dict):
        return ["seatmap answer is {0}, expected object".format(_schema_type(data))]
    seats = data.get("seatListSD01")
    if seats is None:
        return ["seatListSD01 missing"]
    if not isinstance(seats, list):
        return ["seatListSD01 is {0}, expected list".format(_schema_type(seats))]
    issues = []
    _schema_check_items(issues, "seatListSD01", seats, {
        "rowNm": "present", "seatNo": "number", "seatStatCd": "present"})
    return issues


# ======================================================================
# 3) cinema client
# ======================================================================

class ApiError(Exception):
    """A request failed: network error, block, rate limit or a broken payload."""


class Blocked(ApiError):
    """The site answered with a block / rate limit / challenge page."""


class NotModified(Exception):
    """304: the answer is unchanged, the previous one still holds."""


class SeatMapUnavailable(ApiError):
    """The seat map came back empty/partial: retry later, never treat as 'no seat'."""


def new_http_session(prefer_plain=False):
    """Return (session, impersonated).

    curl_cffi gives the TLS handshake of a real Chrome, which a WAF can tell apart
    from a plain python handshake. Inside the vpn tunnel libcurl's own resolver has
    timed out where requests answers in a second, so the caller drops it for good
    after one slow/failed answer (prefer_plain).
    """
    profile = str(CONFIG.get("TLS_IMPERSONATE") or "").strip()
    if profile and not prefer_plain:
        try:
            from curl_cffi import requests as cffi_requests
            session = cffi_requests.Session(impersonate=profile)
            log("tls: curl_cffi impersonate={0}".format(profile))
            return session, True
        except Exception as e:
            log("tls: curl_cffi unavailable ({0}) -> plain requests".format(e), "WARN")
    return requests.Session(), False


class MegaboxClient(object):
    def __init__(self):
        self.tls_disabled = False
        self.s, self.impersonated = new_http_session()
        # One user agent for the whole session: changing it per request is itself
        # a bot signal. A new session picks a new one.
        self.session_ua, self.session_hints = random.choice(ua_profiles())
        self.s.headers.update(self._default_headers())
        self._last_call = 0.0
        self._warmed = False
        self.cooldown_until = 0.0
        self.cooldown_is_block = False
        self.fail_count = 0
        self.retry_after = 0.0
        self.ua_index = 0
        self.slow_calls = 0
        self.vpn = None
        self.http_cache = {}      # request key -> {"etag": ..., "last_modified": ...}
        self._schedule_cache = {}  # (play_de, movie_no, first) -> (epoch, raw answer)
        self._schema_seen = set()  # drift signatures already reported this run
        self.on_schema_drift = None  # Watcher.note_schema_drift, when wired

    def _canary(self, kind, issues):
        """Report schema drift once per signature; never breaks the sweep."""
        try:
            if not issues or not CONFIG.get("SCHEMA_CANARY_ENABLED", True):
                return False
            signature = kind + ":" + "|".join(sorted(issues))
            if signature in self._schema_seen:
                return False
            self._schema_seen.add(signature)
            log("[SCHEMA CANARY] {0} answer shape drift: {1}".format(
                kind, "; ".join(issues)), "WARN")
            if self.on_schema_drift:
                self.on_schema_drift(kind, list(issues), signature)
            return True
        except Exception as e:
            log("schema canary failed (ignored): {0}".format(e), "WARN")
            return False

    def _default_headers(self):
        """Headers matching the transport actually in use.

        Both paths name the OS this script runs on. Plain requests gets a
        full identity (UA plus the Chrome client hints of that same version).
        The curl_cffi path keeps the profile's TLS/h2 and brand list, and only
        the UA platform token and sec-ch-ua-platform are replaced: the profile
        itself names macOS (chrome154), while a GitHub runner is Linux, and a
        UA that disagrees with the TCP stack is exactly the mismatch a WAF
        scores. Only the platform is touched, so a Chrome UA never lands on a
        Safari/Firefox identity.
        """
        headers = {
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
            "Referer": BASE_URL + "/on/oh/ohb/SimpleBooking/simpleBookingPage.do",
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/json; charset=UTF-8",
        }
        if self.impersonated:
            headers["User-Agent"] = chrome_ua()
            headers["sec-ch-ua-platform"] = os_ua_platform()[1]
        else:
            headers["User-Agent"] = self.session_ua
            headers.update(self.session_hints)
        log("session identity: os={0} ua={1} platform={2}".format(
            RUN_OS, headers["User-Agent"],
            headers.get("sec-ch-ua-platform", "-")), "DEBUG")
        return headers

    # ---- internals ----
    def _pace(self):
        gap = float(CONFIG["MIN_API_GAP_SEC"])
        jitter = float(CONFIG.get("API_GAP_JITTER") or 0)
        if jitter > 0:
            gap *= 1.0 + random.uniform(0.0, jitter)
        try:
            lo = float(CONFIG.get("API_GAP_EXTRA_MIN") or 0)
            hi = float(CONFIG.get("API_GAP_EXTRA_MAX") or 0)
        except (TypeError, ValueError):
            lo = hi = 0
        extra = random.uniform(min(lo, hi), max(lo, hi)) if hi > 0 else 0
        # The human-like extra is part of the gap measured from the last
        # call start, not an extra sleep after it: a call that already
        # took longer than gap+extra must not pay the extra again. The
        # minimum spacing itself is unchanged (block avoidance).
        wait = self._last_call + gap + extra - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def _warmup(self):
        """Get session cookies and a normal page flow before any API call.

        The booking iframe is the page that issues these requests, so opening it
        (and the booking page around it) once per run looks like a visitor who
        arrived through the site instead of a bare API client.
        """
        if self._warmed:
            return
        # One page is enough to collect cookies and look like a visitor;
        # the second page is only a fallback when the first one fails.
        # (Every reset_session re-warms, and a VPN run resets per server,
        # so the second GET was paid again and again.)
        for path in ("/on/oh/ohb/SimpleBooking/simpleBookingPage.do", "/booking"):
            try:
                self._pace()
                timeout = 8 if self.impersonated else CONFIG["HTTP_TIMEOUT_SEC"]
                r = self.s.get(BASE_URL + path, timeout=timeout)
                if getattr(r, "status_code", 200) < 400:
                    break
                log("session warm-up HTTP {0} on {1} (trying fallback)".format(
                    r.status_code, path), "WARN")
            except Exception as e:
                if self.impersonated:
                    # libcurl inside the tunnel is the usual suspect: switch the whole
                    # run to plain requests instead of failing again on every call.
                    self.tls_disabled = True
                    log("session warm-up failed with curl_cffi ({0}) -> plain requests".format(e),
                        "WARN")
                    self.reset_session()
                    continue
                log("session warm-up failed on {0} (continuing): {1}".format(path, e), "WARN")
        self._warmed = True

    def log_clock_offset(self, date_header):
        """One line: how far the server clock is from local utc."""
        raw = str(date_header or "").strip()
        if not raw or getattr(self, "_clock_logged", False):
            return
        self._clock_logged = True
        try:
            from email.utils import parsedate_to_datetime
            server_at = parsedate_to_datetime(raw)
            if server_at.tzinfo is None:
                return
            delta = (server_at - datetime.now(server_at.tzinfo)).total_seconds()
            log("server clock offset: {0:+.0f}s vs local".format(delta), "DEBUG")
        except Exception:
            pass

    def _note_latency(self, seconds):
        """A 200 that keeps arriving slowly means a slow tunnel, not a busy site."""
        try:
            warn = float(CONFIG.get("LATENCY_WARN_SEC") or 0)
            limit = max(1, int(CONFIG.get("LATENCY_LIMIT") or 5))
        except (TypeError, ValueError):
            return
        if warn <= 0:
            return
        if seconds >= warn:
            self.slow_calls += 1
            log("slow answer {0:.1f}s (consecutive {1})".format(seconds, self.slow_calls), "WARN")
        else:
            self.slow_calls = 0
            return
        if self.slow_calls >= limit and self.vpn is not None:
            why = "{0} answers slower than {1:.0f}s (last {2:.1f}s)".format(limit, warn, seconds)
            self.slow_calls = 0
            self.vpn.penalize_slow(why)

    def rotate_user_agent(self):
        """A block means this session is burned: start a new one with a new ua."""
        self.reset_session()
        log("session renewed after a block (ua changed)", "DEBUG")

    def _conditional_headers(self, cache_key):
        item = (self.http_cache or {}).get(cache_key) or {}
        headers = {}
        if item.get("etag"):
            headers["If-None-Match"] = item["etag"]
        elif item.get("last_modified"):
            headers["If-Modified-Since"] = item["last_modified"]
        return headers

    def _post(self, path, payload, cache_key=None):
        """One request with a 1-2-4 s ladder for transient trouble.

        A block is never retried here: it is reported to the sweep, which backs
        off and counts it. A curl_cffi session that cannot reach the tunnel is
        dropped for the rest of the run and plain requests takes over.
        """
        for wait in (1, 2, 4):
            try:
                return self._post_once(path, payload, cache_key)
            except (NotModified, Blocked):
                raise
            except ApiError as e:
                msg = str(e)
                if cache_key and ("HTTP 412" in msg or "HTTP 400" in msg):
                    self.http_cache.pop(cache_key, None)
                    cache_key = None
                    continue           # ask again without the condition
                if self.impersonated and ("network error" in msg or "HTTP 5" in msg):
                    self.tls_disabled = True
                    log("tls: curl_cffi failed inside the tunnel ({0}) -> "
                        "plain requests for this run".format(msg), "WARN")
                    self.reset_session()
                    continue
                if "network error" in msg or "server error" in msg or "JSON decode" in msg:
                    log("transient error ({0}) -> retry in {1}s".format(msg, wait), "WARN")
                    time.sleep(wait)
                    continue
                raise
        return self._post_once(path, payload, cache_key)

    def _post_once(self, path, payload, cache_key=None):
        self._warmup()
        self._pace()
        url = BASE_URL + path
        extra = self._conditional_headers(cache_key) if cache_key else {}
        t0 = time.time()
        try:
            r = self.s.post(url, data=json.dumps(payload), headers=extra or None,
                            timeout=CONFIG["HTTP_TIMEOUT_SEC"])
        except Exception as e:
            # A half-dead keep-alive connection is common on these endpoints:
            # drop the session so the next attempt opens a fresh TLS connection.
            self.reset_session()
            raise ApiError("network error: {0}".format(e))

        if r.status_code == 304:
            raise NotModified()
        if r.status_code in (403, 429, 510, 511):
            self.retry_after = _retry_after_seconds(r.headers.get("Retry-After"))
            raise Blocked("HTTP {0} (blocked or rate limited)".format(r.status_code))
        if r.status_code >= 500:
            self.retry_after = _retry_after_seconds(r.headers.get("Retry-After"))
            raise ApiError("HTTP {0} (server error)".format(r.status_code))
        if r.status_code != 200:
            raise ApiError("HTTP {0}".format(r.status_code))
        self.log_clock_offset(r.headers.get("Date"))
        self._note_latency(time.time() - t0)
        if cache_key:
            etag = r.headers.get("ETag")
            last_mod = r.headers.get("Last-Modified")
            if etag or last_mod:
                self.http_cache[cache_key] = {"etag": etag or "",
                                              "last_modified": last_mod or ""}
            else:
                self.http_cache.pop(cache_key, None)

        # The site sometimes answers with a UTF-8 BOM; plain r.json() fails on that.
        try:
            data = json.loads(r.content.decode("utf-8-sig", "replace"))
        except ValueError:
            body = r.content.decode("utf-8", "replace")[:400].lower()
            if any(k in body for k in ("captcha", "blocked", "접속이 차단", "비정상")):
                raise Blocked("challenge page instead of json")
            raise ApiError("JSON decode failed (response may be HTML or a block page)")

        # A response with none of the payload keys is an error answer (block page,
        # wrong parameters), whatever the status code was.
        known = ("movieFormList", "movieFormDeList", "movieList", "seatListSD01",
                 "crtPlayTimeMap")
        if isinstance(data, dict) and not any(k in data for k in known):
            raise ApiError("API error response: {0}".format(data.get("msg") or data.get("statCd")))
        return data

    def reset_session(self):
        """Throw the cookies away so the next call starts a clean session.

        Headers are rebuilt, never copied from the old session: copying
        carried a stale User-Agent / client hints / Cookie into a session
        whose TLS fingerprint may have changed, which is a bot signal.
        While a VPN route pin is active, plain requests is forced:
        VPN_ROUTE_PIN patches socket.getaddrinfo, which libcurl (curl_cffi)
        does not use, so an impersonated session could resolve the site
        host outside the tunnel and bypass the split route entirely.
        """
        try:
            self.s.close()
        except Exception:
            pass
        pinned = bool(globals().get("VPN_ROUTE_PIN"))
        self.s, self.impersonated = new_http_session(
            prefer_plain=self.tls_disabled or pinned)
        self.session_ua, self.session_hints = random.choice(ua_profiles())
        self.s.headers.update(self._default_headers())
        self._schedule_cache.clear()
        self._warmed = False

    def ok(self):
        return time.time() >= self.cooldown_until

    def backoff(self, why, block=None):
        """Wait longer after a failure, and remember why.

        ``block`` separates a real block (403/429/challenge, or the server
        sent Retry-After) from an internal failure such as an unresolved
        movie code. Only a block is worth carrying into the next run: a
        failure that was ours must not silence the next sweep.
        """
        self.fail_count += 1
        wait = min(CONFIG["BACKOFF_MAX_SEC"],
                   CONFIG["BACKOFF_BASE_SEC"] * (2 ** min(self.fail_count - 1, 4)))
        wait += random.uniform(0, 15)
        server_wait = 0.0
        if self.retry_after:
            # The server told us how long to stay away; respect it, but
            # cap it so one huge Retry-After cannot silence the monitor
            # for longer than the configured maximum backoff.
            server_wait = min(self.retry_after, float(CONFIG["BACKOFF_MAX_SEC"]))
            wait = max(wait, server_wait)
            self.retry_after = 0.0
        if block is None:
            block = bool(server_wait)
        self.ua_index = 0
        self.slow_calls = 0
        # Keep self.vpn and the http_cache object identity: main() wires
        # client.vpn to the bypass and client.http_cache to watcher.http_cache.
        # Rebinding either here would silently detach slow-node blacklisting
        # and ETag state persistence. Clear in place instead.
        if self.http_cache:
            self.http_cache.clear()
        self.cooldown_until = time.time() + wait
        self.cooldown_is_block = bool(block)
        log("{0} -> retry in {1:.0f}s (consecutive failures {2})".format(why, wait, self.fail_count), "WARN")

    def success(self):
        if self.fail_count:
            log("server responses back to normal (backoff cleared)", "INFO")
        self.fail_count = 0
        self.cooldown_until = 0.0
        self.cooldown_is_block = False

    # ---- stage 1: showtimes + remaining seats ----
    def _schedule_payload(self, play_de, movie_no, first=False):
        """Payload of the booking page schedule call.

        The DBC keys narrow the answer to the Dolby auditorium(s) of the branch,
        the same way the booking page sends them; ``first`` asks for the date
        list together with the showtimes.
        """
        kind = str(CONFIG["THEAB_KIND_CD"] or "").upper()
        return {
            "playDe": play_de,
            "movieNo1": str(movie_no or ""),
            "brchNoListCnt": "1",
            "brchNo1": CONFIG["BRCH_NO"],
            "areaCd1": kind,
            "theabKindCd1": kind,
            "spclbYn1": "Y",
            "brchSpcl": kind,
            "first": "Y" if first else "N",
        }

    def _schedule_data(self, play_de, movie_no, first=False):
        """Raw schedule answer, reused for SCHEDULE_CACHE_SEC inside one run.

        verify_access, resolve_movie_no, refresh_dates and a sweep ask the
        same question back to back inside one run, so an identical answer
        is reused for a few seconds instead of paid again (seat counts are
        seconds old at most, and any session/IP change clears the cache).
        The whole answer is cached, never a parsed slice: a first=Y call
        fills the branch movie list (movieList) and the open dates but no
        movieFormList, and resolve_movie_no has to see movieList.
        """
        key = (str(play_de), str(movie_no or ""), bool(first))
        ttl = float(CONFIG.get("SCHEDULE_CACHE_SEC") or 0)
        if ttl > 0:
            hit = self._schedule_cache.get(key)
            if hit and (time.time() - hit[0]) < ttl:
                return hit[1]
        data = self._post(API_SCHEDULE, self._schedule_payload(play_de, movie_no, first))
        if not isinstance(data, dict):
            # Not the object this api returns: an api/parser change, not an
            # empty schedule. Never cache or parse it as "no showtimes".
            self._canary("schedule", schema_issues_schedule(data, first))
            raise ApiError("schedule payload changed (not a json object)")
        self._canary("schedule", schema_issues_schedule(data, first))
        if ttl > 0:
            self._schedule_cache[key] = (time.time(), data)
        return data

    def schedule(self, play_de, movie_no, first=False):
        """(showtimes, open dates, server clock map) of one date."""
        data = self._schedule_data(play_de, movie_no, first)
        forms = data.get("movieFormList")
        if not first and forms is None:
            # The answer came back without the expected list: an api/parser change,
            # not a hall without showtimes. Never let that read as "sold out".
            raise ApiError("schedule payload changed (no movieFormList)")
        open_dates = [x.get("playDe") for x in (data.get("movieFormDeList") or [])
                      if x.get("formAt") == "Y" and x.get("playDe")]
        server_time = data.get("crtPlayTimeMap") or {}
        return list(forms or []), list(open_dates), dict(server_time)

    def dolby_schedule(self, play_de, first=False):
        """Schedule of the Dolby auditorium(s) alone: no movie filter needed."""
        return self.schedule(play_de, "", first)

    def verify_access(self):
        """HTTP-level proof the site answers us (not just TCP 443 open).

        A WAF can accept the TCP connection and still answer 403 / a
        challenge page, so probe_tcp alone must never count as success.
        Raises Blocked on a block/challenge, ApiError on other failures.
        """
        today = datetime.now().strftime("%Y%m%d")
        self.schedule(today, "", first=True)
        return True

    # ---- stage 2: seat map ----
    def seats(self, play_schdl_no, rest_hint=0, total_hint=0):
        """Seat map of one showtime.

        An empty (or clearly partial) map while seats are still on sale is a
        broken answer, not a hall without seats: raise SeatMapUnavailable so the
        caller retries instead of forgetting the seats it already knew about.
        """
        payload = {"playSchdlNo": play_schdl_no, "brchNo": CONFIG["BRCH_NO"]}
        try:
            data = self._post(API_SEATMAP, payload, cache_key="seat:" + str(play_schdl_no))
        except NotModified:
            # Same seat map as last time: nothing to parse, nothing to alert.
            log("seat map not modified (304) for {0}".format(play_schdl_no), "DEBUG")
            return None
        self._canary("seatmap", schema_issues_seatmap(data))
        seats = data.get("seatListSD01") or []
        try:
            rest = int(rest_hint or 0)
        except (TypeError, ValueError):
            rest = 0
        try:
            total = int(total_hint or 0)
        except (TypeError, ValueError):
            total = 0
        log("seat map: {0} entries for a {1}-seat hall (remaining {2})".format(
            len(seats), total or "?", rest), "INFO")
        if rest > 0 and not seats:
            raise SeatMapUnavailable("empty seat map ({0} seat(s) still on sale)".format(rest))
        if total > 0 and 0 < len(seats) < max(10, total * 0.05):
            raise SeatMapUnavailable(
                "partial seat map ({0} entries for a {1}-seat hall)".format(len(seats), total))
        return seats

    # ---- resolve the movie code ----
    @staticmethod
    def _find_movie_no(data, keyword):
        """First movie code whose title contains the keyword (movieList / showtimes)."""
        for key in ("movieList", "movieFormList"):
            for m in (data.get(key) or []):
                name = html.unescape(str(m.get("movieNm") or m.get("rpstMovieNm") or ""))
                if keyword and keyword in name:
                    no = m.get("movieNo") or m.get("rpstMovieNo")
                    if no:
                        log("movie code: {0} ({1})".format(name, no))
                        return str(no)
        return ""

    def resolve_movie_no(self, play_de):
        """Find the movie code by keyword; never let this stop the watch."""
        if CONFIG["MOVIE_NO"]:
            return str(CONFIG["MOVIE_NO"])
        keyword = CONFIG["MOVIE_KEYWORD"]

        # 1) the movie list of the branch for today (as before). The raw
        #    answer is read, not schedule()'s parsed tuple: with first=Y the
        #    server fills the branch movie list as movieList and returns no
        #    movieFormList, so the parsed form of that answer is always
        #    empty. It is the same request verify_access has just made, so
        #    the schedule cache hands it over rather than paying a second
        #    call.
        open_dates = []
        try:
            data = self._schedule_data(play_de, "", first=True)
            open_dates = [str(x.get("playDe")) for x in (data.get("movieFormDeList") or [])
                          if x.get("formAt") == "Y" and x.get("playDe")]
            no = self._find_movie_no(data, keyword)
            if no:
                return no
        except ApiError as e:
            log("movie list read failed: {0}".format(e), "WARN")

        # 2) the Dolby auditorium schedule of the branch, movie filter off:
        #    still lists our movie's showtimes (and their movieNo) when the
        #    movie list above does not carry it any more. The dates the
        #    server just reported as bookable go first: a movie that plays
        #    only after the next few days is found there and nowhere else.
        candidates = []
        for de in open_dates + [(datetime.now() + timedelta(days=d)).strftime("%Y%m%d")
                                for d in (0, 1, 2, 3)]:
            if de and de not in candidates:
                candidates.append(de)
        for de in candidates[:6]:
            try:
                items, _, _ = self.schedule(de, "", first=False)
            except ApiError as e:
                log("Dolby calendar read failed ({0}): {1}".format(fmt_de(de), e), "WARN")
                continue
            for item in items:
                name = html.unescape(str(item.get("movieNm") or item.get("rpstMovieNm") or ""))
                if keyword and keyword in name:
                    no = item.get("movieNo") or item.get("rpstMovieNo")
                    if no:
                        log("movie code from the Dolby schedule: {0} ({1})".format(name, no))
                        return str(no)
        raise ApiError("movie '{0}' not found in the cinema schedule.".format(keyword))


# ======================================================================
# 4) telegram
# ======================================================================

def gh_annotate(msg, level="error"):
    """Print a warning/error annotation on the Actions page (no-op locally)."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        safe_print("::{0}::{1}".format(level, msg.replace("\n", " ")))


def gh_summary(markdown):
    """Append one line to the Actions job summary."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n")
    except Exception:
        pass


def telegram_check_cached(watcher):
    """telegram_check at most once per TELEGRAM_CHECK_HOURS (state.json).

    A --once run every few minutes does not need a getMe every time:
    the token does not change between runs, and a real send failure is
    still logged by telegram_send itself. Only a successful check is
    cached, so a broken token is re-checked (and re-annotated) each run.
    """
    try:
        hours = float(CONFIG.get("TELEGRAM_CHECK_HOURS") or 0)
    except (TypeError, ValueError):
        hours = 0
    checked_at = float(getattr(watcher, "telegram_checked_at", 0) or 0)
    if hours > 0 and checked_at and getattr(watcher, "telegram_ok", False) \
            and (time.time() - checked_at) < hours * 3600:
        log("telegram bot check skipped (verified {0:.0f} min ago)".format(
            (time.time() - checked_at) / 60.0), "DEBUG")
        return True
    ok = telegram_check()
    watcher.telegram_checked_at = time.time()
    watcher.telegram_ok = bool(ok)
    return ok


def telegram_check():
    """Check the bot token is alive. The token value itself is never printed."""
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        log("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are empty -> cannot send alerts.", "ERROR")
        gh_annotate("Telegram secrets (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) are empty.")
        return False
    try:
        r = requests.get("https://api.telegram.org/bot{0}/getMe".format(token), timeout=15)
        j = r.json()
        if j.get("ok"):
            bot = j.get("result") or {}
            log("telegram bot OK: @{0} ({1}) / chat_id {2}".format(
                bot.get("username"), bot.get("first_name"), chat_id))
            return True
        log("telegram bot check failed: HTTP {0} {1} / token {2} chars (expected 46)".format(
            r.status_code, j.get("description"), len(token)), "ERROR")
        gh_annotate("Telegram bot token rejected ({0}). Check the secret TELEGRAM_BOT_TOKEN."
                    .format(j.get("description")))
        return False
    except Exception as e:
        log("telegram bot check exception: {0}".format(e), "WARN")
        return False


def telegram_send(text, reply_markup=None):
    token = CONFIG.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not chat_id:
        log("telegram token/chat_id not set -> alert not sent.\n"
            "        (text)\n" + text, "ERROR")
        gh_annotate("Telegram secrets are empty, so the alert was not sent.")
        return False
    url = "https://api.telegram.org/bot{0}/sendMessage".format(token)
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    for attempt in (1, 2):
        try:
            r = requests.post(url, data=payload, timeout=15)
            j = r.json()
            if j.get("ok"):
                return True
            if r.status_code == 429:
                wait = _telegram_retry_after(j)
                if wait and attempt == 1:
                    log("telegram 429: waiting {0}s as asked".format(wait), "WARN")
                    time.sleep(wait)
                    continue
            log("telegram send failed: {0}".format(j.get("description")), "ERROR")
            gh_annotate("telegram send failed: {0}".format(j.get("description")))
            return False
        except Exception as e:
            log("telegram send exception({0}/2): {1}".format(attempt, e), "WARN")
            time.sleep(3)
    return False


SEAT_BG = (17, 20, 24)
SEAT_SOLD = (43, 47, 54)
SEAT_OPEN = (63, 85, 102)
SEAT_TARGET = (53, 240, 107)
SEAT_SCLASS = (255, 195, 0)
SEAT_SCREEN = (30, 39, 51)
TEXT_DIM = (140, 150, 160)
TEXT_BRIGHT = (235, 240, 245)


def _seat_font(size):
    try:
        from PIL import ImageFont
        return ImageFont.load_default(size=size)
    except Exception:
        from PIL import ImageFont
        return ImageFont.load_default()


def render_seat_map(seats, meta, s_rows, s_lo, s_hi, t_rows, t_lo, t_hi):
    """Dark seat map PNG (bytes) of one showtime, or None when Pillow is missing.

    Colours: sold = dark grey, open = dim steel, target zone = bright green,
    S class = gold. Labels stay ASCII so the picture renders on any runner font.
    """
    try:
        from PIL import Image, ImageDraw
    except Exception as e:  # Pillow missing: the alert goes out as text
        log("seat map image skipped ({0})".format(e), "WARN")
        return None

    cells = {}
    rows = []
    max_no = 0
    for x in seats or []:
        row = str(x.get("rowNm") or "").strip().upper()
        try:
            no = int(x.get("seatNo"))
        except (TypeError, ValueError):
            continue
        if not row or no <= 0:
            continue
        if row not in rows:
            rows.append(row)
        max_no = max(max_no, no)
        cells[(row, no)] = x
    if not rows or not max_no:
        return None
    rows.sort()

    cell, gap, pad = 9, 3, 14
    scale = 2
    pitch = (cell + gap) * scale
    left = pad + 22                      # room for the row letter
    width = left + max_no * pitch + pad
    screen_h = 40
    top = pad + screen_h + 22            # screen bar + seat numbers
    height = top + len(rows) * pitch + 56

    img = Image.new("RGB", (width, height), SEAT_BG)
    d = ImageDraw.Draw(img)
    small = _seat_font(11)

    # screen
    d.rounded_rectangle([left, pad, width - pad, pad + screen_h - 8], radius=6, fill=SEAT_SCREEN)
    d.text(((left + width - pad) / 2, pad + screen_h / 2 - 12), "SCREEN",
           font=_seat_font(13), fill=TEXT_DIM, anchor="mm")

    # seat numbers along the top, every 5th
    for no in range(1, max_no + 1):
        if no % 5 and no != max_no:
            continue
        d.text((left + (no - 1) * pitch + cell * scale / 2, top - 14), str(no),
               font=small, fill=TEXT_DIM, anchor="mm")

    for ri, row in enumerate(rows):
        y = top + ri * pitch
        d.text((left - 8, y + cell * scale / 2), row, font=small, fill=TEXT_DIM, anchor="rm")
        in_s_row = row in s_rows
        in_t_row = row in t_rows
        for no in range(1, max_no + 1):
            x = left + (no - 1) * pitch
            box = [x, y, x + cell * scale, y + cell * scale]
            seat = cells.get((row, no))
            if seat is None:
                d.rounded_rectangle(box, radius=2, fill=SEAT_BG)
                continue
            available = seat.get("seatStatCd") == "GERN_SELL"
            if not available:
                fill = SEAT_SOLD
            elif in_s_row and s_lo <= no <= s_hi:
                fill = SEAT_SCLASS
            elif in_t_row and t_lo <= no <= t_hi:
                fill = SEAT_TARGET
            else:
                fill = SEAT_OPEN
            d.rounded_rectangle(box, radius=2, fill=fill)

    # legend
    ly = height - 34
    items = (("S", SEAT_SCLASS), ("Target", SEAT_TARGET), ("Open", SEAT_OPEN), ("Sold", SEAT_SOLD))
    lx = left
    for label, color in items:
        d.rounded_rectangle([lx, ly, lx + 12, ly + 12], radius=2, fill=color)
        d.text((lx + 17, ly + 6), label, font=small, fill=TEXT_DIM, anchor="lm")
        lx += 22 + len(label) * 7
    # ASCII only: the runner may carry no Korean font for the picture
    play_de = str(meta.get("playDe") or "")
    date_txt = "{0}/{1}".format(play_de[4:6], play_de[6:8]) if len(play_de) == 8 else play_de
    d.text((width - pad, ly + 6), "{0}  {1}".format(
        fmt_hhmm(meta.get("playStartTime")), date_txt),
        font=small, fill=TEXT_BRIGHT, anchor="rm")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _telegram_retry_after(payload):
    """Seconds telegram asked us to wait (parameters.retry_after)."""
    params = (payload or {}).get("parameters") or {}
    try:
        return max(1.0, float(params.get("retry_after") or 0))
    except (TypeError, ValueError):
        return 0.0


def telegram_send_photo(caption, photo):
    """sendPhoto with the summary as caption; falls back to text on any error."""
    token = CONFIG.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not chat_id or not photo:
        return False
    url = "https://api.telegram.org/bot{0}/sendPhoto".format(token)
    text = caption if len(caption) <= 1024 else caption[:1000].rstrip() + "\n…"
    try:
        r = requests.post(url, timeout=25,
                          data={"chat_id": chat_id, "caption": text},
                          files={"photo": ("seatmap.png", photo, "image/png")})
        body = r.json()
        if body.get("ok"):
            return True
        if r.status_code == 429:
            wait = _telegram_retry_after(body)
            if wait:
                log("telegram 429 on sendPhoto: waiting {0}s".format(wait), "WARN")
                time.sleep(wait)
                body = requests.post(url, timeout=25,
                                     data={"chat_id": chat_id, "caption": text},
                                     files={"photo": ("seatmap.png", photo, "image/png")}).json()
                if body.get("ok"):
                    return True
        log("telegram sendPhoto failed: {0} (sending text only)".format(
            body.get("description")), "WARN")
    except Exception as e:
        log("telegram sendPhoto exception: {0} (sending text only)".format(e), "WARN")
    return telegram_send(caption)


def deliver_alert(text, schdl_no="", before=None, photo=None,
                  on_sent=None, on_fail=None, alerted_at_before=None):
    """Send now, or hold while the VPN tunnel is up and send after it ends.

    Returns "sent", "queued" or "failed". Callers must not consume
    cooldowns / notice timestamps for a "queued" alert: on_sent runs only
    once the message is really delivered (immediately, or from
    flush_deferred_alerts), on_fail runs if delivery ultimately fails.
    """
    if TELEGRAM_DEFERRED["active"]:
        TELEGRAM_DEFERRED["queue"].append({
            "text": text,
            "schdl_no": str(schdl_no or ""),
            "before": set(before or ()),
            "photo": photo,
            "on_sent": on_sent,
            "on_fail": on_fail,
            "alerted_at_before": dict(alerted_at_before or {}),
        })
        return "queued"
    ok = telegram_send_photo(text, photo) if photo else telegram_send(text)
    if ok:
        if on_sent:
            on_sent()
        return "sent"
    if on_fail:
        on_fail()
    return "failed"


# ----------------------------------------------------------------------
# urgent ack alert channels (S-class seats only; see CONFIG URGENT_ACK_*)
# ----------------------------------------------------------------------
# Episode state lives on the Watcher (persisted in state.json); the
# functions here only deliver one urgent message on one channel. Nothing
# here runs while the VPN tunnel is up: secrets for telegram / Pushover /
# ntfy must only ever travel over the normal route, the same rule the
# deferred telegram queue already follows. Exception text is never logged
# for these channels, because a requests error can embed the request URL
# (and with it a token or topic); only the exception type is logged.

def urgent_ack_enabled():
    return bool(CONFIG.get("URGENT_ACK_ENABLED"))


def _urgent_int(key, default, lo, hi):
    try:
        return max(lo, min(hi, int(CONFIG.get(key))))
    except (TypeError, ValueError):
        return default


def urgent_text(entry):
    return ("[URGENT] S-class seat open: {0}\n"
            "Reply /ack {1} (or tap ACK) to stop repeats. "
            "Send {2}/{3}.").format(
        entry.get("label") or entry.get("schdl_no") or "",
        entry.get("id") or "",
        int(entry.get("send_count") or 0) + 1,
        _urgent_int("URGENT_ACK_MAX_SENDS", 6, 1, 20))


def telegram_send_urgent(entry):
    """One urgent telegram message with an ACK inline button."""
    if TELEGRAM_DEFERRED["active"]:
        return False
    if not str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip() \
            or not str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip():
        return False    # no telegram configured; other channels may still work
    markup = {"inline_keyboard": [[
        {"text": "ACK", "callback_data": "ack:" + str(entry.get("id") or "")}]]}
    return telegram_send(urgent_text(entry), reply_markup=markup)


def pushover_send_urgent(entry):
    """One Pushover message; returns the emergency receipt or "".

    Emergency priority (2) is acknowledged inside the Pushover app and
    repeats on the device by itself, so the caller sends this once per
    episode and later polls the receipt (pushover_receipt_acked).
    """
    if TELEGRAM_DEFERRED["active"] or not CONFIG.get("PUSHOVER_ENABLED"):
        return ""
    app_token = str(CONFIG.get("PUSHOVER_APP_TOKEN") or "").strip()
    user_key = str(CONFIG.get("PUSHOVER_USER_KEY") or "").strip()
    if not app_token or not user_key:
        log("pushover enabled but PUSHOVER_APP_TOKEN / PUSHOVER_USER_KEY "
            "are empty -> urgent channel skipped", "WARN")
        return ""
    priority = _urgent_int("PUSHOVER_PRIORITY", 2, -2, 2)
    data = {
        "token": app_token,
        "user": user_key,
        "title": "S-class seat open",
        "message": urgent_text(entry),
        "priority": priority,
    }
    if priority == 2:
        retry = _urgent_int("PUSHOVER_RETRY_SEC", 60, 30, 10800)
        expire = _urgent_int("PUSHOVER_EXPIRE_SEC", 1800, retry, 10800)
        # Never nag past the episode expiry the telegram repeats honour.
        left = int(float(entry.get("expires_at") or 0) - time.time())
        if left > 0:
            expire = max(retry, min(expire, left))
        data["retry"] = retry
        data["expire"] = expire
    try:
        r = requests.post("https://api.pushover.net/1/messages.json",
                          data=data, timeout=15)
        body = r.json()
        if body.get("status") == 1:
            return str(body.get("receipt") or "") or "sent"
        log("pushover urgent send refused: HTTP {0}".format(r.status_code), "WARN")
    except Exception as e:
        log("pushover urgent send failed: {0}".format(type(e).__name__), "WARN")
    return ""


def pushover_receipt_acked(receipt):
    """True when the Pushover emergency message was acked in the app."""
    receipt = str(receipt or "").strip()
    app_token = str(CONFIG.get("PUSHOVER_APP_TOKEN") or "").strip()
    if not receipt or receipt == "sent" or not app_token \
            or TELEGRAM_DEFERRED["active"]:
        return False
    try:
        r = requests.get(
            "https://api.pushover.net/1/receipts/{0}.json".format(receipt),
            params={"token": app_token}, timeout=15)
        body = r.json()
        return body.get("status") == 1 and int(body.get("acknowledged") or 0) == 1
    except Exception as e:
        log("pushover receipt check failed: {0}".format(type(e).__name__), "WARN")
        return False


def ntfy_send_urgent(entry):
    """One ntfy message at urgent priority (no native ack; see CONFIG)."""
    if TELEGRAM_DEFERRED["active"] or not CONFIG.get("NTFY_ENABLED"):
        return False
    topic = str(CONFIG.get("NTFY_TOPIC") or "").strip().strip("/")
    if not topic:
        log("ntfy enabled but NTFY_TOPIC is empty -> urgent channel skipped",
            "WARN")
        return False
    server = str(CONFIG.get("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    headers = {"Title": "S-class seat open", "Priority": "urgent",
               "Tags": "rotating_light"}
    token = str(CONFIG.get("NTFY_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        r = requests.post("{0}/{1}".format(server, topic),
                          data=urgent_text(entry).encode("utf-8"),
                          headers=headers, timeout=15)
        if 200 <= int(r.status_code) < 300:
            return True
        log("ntfy urgent send refused: HTTP {0}".format(r.status_code), "WARN")
    except Exception as e:
        log("ntfy urgent send failed: {0}".format(type(e).__name__), "WARN")
    return False


def _telegram_answer_callback(callback_id, text):
    """answerCallbackQuery so the ACK button stops spinning. Best effort."""
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token or not callback_id:
        return False
    try:
        r = requests.post(
            "https://api.telegram.org/bot{0}/answerCallbackQuery".format(token),
            data={"callback_query_id": callback_id, "text": text}, timeout=15)
        return bool(r.json().get("ok"))
    except Exception as e:
        log("telegram callback answer failed: {0}".format(type(e).__name__), "WARN")
        return False


# ----------------------------------------------------------------------
# read-only commands while only this cloud copy is running (normal mode)
# ----------------------------------------------------------------------
# The home PC is off and the cloud sweep runs every few minutes, so a single
# getUpdates (timeout 0) per run gives "is it alive, which mode is it in"
# an answer without the PC. Nothing here touches the watch: no setting is
# changed, no seat is booked, and every failure stays inside this pass.
#
# The PC bot reads the same bot token with a long poll. While the PC runs
# it collects commands first, so this pass sees only what nobody claimed;
# it answers the few commands below and confirms the rest unread.

# Commands answered here: /mode, /status, /ping (or the Korean name of the
# mode) -> mode line, /help -> help, /ack [id] -> stop urgent repeats.
# The ACK inline button on an urgent message arrives as a callback_query
# and is handled the same way. Nothing else is answered.
TELEGRAM_COMMAND_REPLIES = {
    "/mode": "status",
    "mode": "status",
    "현재모드": "status",
    "/status": "status",
    "status": "status",
    "/ping": "status",
    "ping": "status",
    "핑": "status",
    "/help": "help",
    "help": "help",
    "/start": "help",
}

TELEGRAM_COMMAND_MAX_AGE_SEC = 3600   # a command older than this is not answered
TELEGRAM_COMMAND_MAX_REPLIES = 3      # replies per run at most

TELEGRAM_MODE_TEXT = "\U0001F422 현재 [일반 모드] 가동 중 (PC 오프라인 · GitHub 5분 백업 감시)"
TELEGRAM_HELP_TEXT = (
    "\U0001F422 [일반 모드] (PC 오프라인 · GitHub 5분 주기)\n"
    "사용 가능: /mode, 현재모드, /status, /help\n"
    "(KTX/SRT 및 실시간 제어는 PC 켜짐 시 \U0001F680 부스트 모드에서 작동)")


def telegram_command_word(text):
    """First word of a message, without the @bot suffix, lower case."""
    words = str(text or "").strip().split()
    if not words:
        return ""
    return words[0].split("@")[0].lower()


def answer_telegram_commands(watcher):
    """One getUpdates pass: reply to the mode / help / ack commands.

    Returns the number of replies sent. Every failure is logged and
    swallowed: a command pass must never change the sweep, the VPN setup
    or the exit code.
    """
    try:
        token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
        chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip()
        if not token or not chat_id:
            return 0
        try:
            offset = int(getattr(watcher, "tg_cmd_offset", 0) or 0)
        except (TypeError, ValueError):
            offset = 0
        r = requests.get(
            "https://api.telegram.org/bot{0}/getUpdates".format(token),
            params={"offset": offset, "timeout": 0, "limit": 20,
                    "allowed_updates": json.dumps(["message", "callback_query"])},
            timeout=15)
        body = r.json()
        if not body.get("ok"):
            log("telegram getUpdates refused: {0}".format(body.get("description")), "WARN")
            return 0
        updates = body.get("result") or []
        if not updates:
            log("telegram commands: nothing new", "DEBUG")
            return 0

        newest = 0
        for update in updates:
            try:
                newest = max(newest, int(update.get("update_id") or 0))
            except (TypeError, ValueError):
                pass

        sent = 0
        fresh_after = time.time() - TELEGRAM_COMMAND_MAX_AGE_SEC
        for update in updates:
            try:
                # ACK button tap. Processed even past the reply cap: an ack
                # must never be dropped because status replies filled it.
                callback = update.get("callback_query") or {}
                if callback:
                    msg = callback.get("message") or {}
                    chat = msg.get("chat") or {}
                    if str(chat.get("id") or "") != chat_id:
                        continue    # not this chat: read and dropped
                    data = str(callback.get("data") or "")
                    if not data.startswith("ack:"):
                        continue
                    # No message-age check here: the tap itself is fresh,
                    # and the episode expiry already bounds stale buttons.
                    acked = watcher.ack_urgent_alerts(data[4:].strip() or None)
                    _telegram_answer_callback(
                        callback.get("id"),
                        "Acknowledged." if acked else "No active urgent alert.")
                    if acked and sent < TELEGRAM_COMMAND_MAX_REPLIES \
                            and telegram_send(
                                "Urgent alert acknowledged ({0}); repeats stopped."
                                .format(acked)):
                        sent += 1
                    continue
                msg = update.get("message") or {}
                chat = msg.get("chat") or {}
                if str(chat.get("id") or "") != chat_id:
                    continue        # not this chat: read and dropped
                if float(msg.get("date") or 0) < fresh_after:
                    log("telegram commands: an old command is not answered", "DEBUG")
                    continue
                word = telegram_command_word(msg.get("text"))
                if word in ("/ack", "ack"):
                    parts = str(msg.get("text") or "").strip().split()
                    acked = watcher.ack_urgent_alerts(
                        parts[1].strip() if len(parts) > 1 else None)
                    if sent < TELEGRAM_COMMAND_MAX_REPLIES and telegram_send(
                            "Urgent alert acknowledged ({0}); repeats stopped."
                            .format(acked) if acked
                            else "No active urgent alert to acknowledge."):
                        sent += 1
                    continue
                if sent >= TELEGRAM_COMMAND_MAX_REPLIES:
                    continue
                kind = TELEGRAM_COMMAND_REPLIES.get(word)
                if not kind:
                    log("telegram commands: '{0}' is not answered in normal mode".format(word),
                        "DEBUG")
                    continue
                text = TELEGRAM_MODE_TEXT if kind == "status" else TELEGRAM_HELP_TEXT
                if kind == "help" and urgent_ack_enabled():
                    text += "\n/ack [id] - stop urgent S-class repeats"
                if telegram_send(text):
                    sent += 1
            except Exception as e:
                log("telegram command skipped (ignored): {0}".format(e), "WARN")

        # Confirm everything that was read, answered or not, so the next run
        # starts after it instead of reading the same backlog again.
        if newest:
            watcher.tg_cmd_offset = newest + 1
        if sent:
            log("telegram commands answered: {0}".format(sent))
        return sent
    except Exception as e:
        log("telegram command pass failed (ignored): {0}".format(e), "WARN")
        return 0


# ======================================================================
# 5) watch logic
# ======================================================================

class Watcher(object):
    def __init__(self, client):
        self.c = client
        self.movie_no = None
        self.open_dates = []
        self.dates_refreshed_at = 0.0
        self.date_cursor = 0

        self.prev_rest = {}        # playSchdlNo -> remaining seat count
        self.alerted = {}          # playSchdlNo -> set(seat names)
        self.alerted_at = {}       # "playSchdlNo|seat" -> epoch of the last alert
        self.last_seat_check = {}  # playSchdlNo -> epoch
        self.meta = {}             # playSchdlNo -> showtime info (for the message)
        self.seat_fail = {}        # playSchdlNo -> consecutive failures
        self.vpn_fail_notified_at = 0.0   # last scan-failure notice sent (epoch)
        self.fail_streak = 0              # consecutive failed sweeps
        self.pending_notice = set()       # new dates not announced yet (no showtime seen)
        self.pending_alerts = []          # alerts telegram refused, retried next run
        self.urgent_alerts = []           # S-class urgent ack episodes (state.json)
        self.stats = {"dates": 0, "showtimes": 0, "found": 0, "sent": 0, "failed": 0,
                      "unknown": 0, "seat_needed": 0, "seat_ok": 0}

        rows = set(CONFIG["TARGET_ROWS"].upper())
        self.target_rows = rows
        self.target_seat_lo = int(CONFIG["TARGET_SEAT_MIN"])
        self.target_seat_hi = int(CONFIG["TARGET_SEAT_MAX"])
        self.prio_rows = set(CONFIG["PRIORITY_ROWS"].upper())
        self.prio_seat_lo = int(CONFIG["PRIORITY_SEAT_MIN"])
        self.prio_seat_hi = int(CONFIG["PRIORITY_SEAT_MAX"])
        self.s_rows = set(str(CONFIG.get("S_CLASS_ROWS") or "").upper())
        self.s_seat_lo = int(CONFIG.get("S_CLASS_SEAT_MIN") or 0)
        self.s_seat_hi = int(CONFIG.get("S_CLASS_SEAT_MAX") or 0)
        self.last_notice_at = 0.0     # last telegram message of any kind (epoch)
        self.vpn_blacklist = {}       # failed vpn server ip -> epoch when it may be used again
        self.vpn_preferred_ip = ""    # vpn server that worked last time
        self.http_cache = {}          # "seat:<no>" -> {"etag", "last_modified"}
        self.started_at = time.time()
        # Heartbeat baseline when nothing was ever sent. Persisted in
        # state.json; without it every --once run would reset the clock
        # to its own start and the 12h heartbeat could never fire.
        self.first_seen_at = self.started_at
        self.telegram_checked_at = 0.0
        self.telegram_ok = False
        # Next getUpdates offset for the read-only command pass (normal mode).
        self.tg_cmd_offset = 0
        self.movie_no_saved_at = 0.0
        self._today_items = None    # (epoch, play_de, items) from refresh_dates
        self.schema_alerted_at = {}  # drift signature -> epoch of last alert
        if client is not None:
            client.on_schema_drift = self.note_schema_drift
        self.sweep_summary = []       # [(playDe, start, rest, total)] of the last sweep

    # ---------- state file (carried between runs) ----------
    def state_path(self):
        name = str(CONFIG.get("STATE_FILE") or "").strip()
        if not name:
            return ""
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)

    def load_state(self):
        """Read the state.json left by the previous run and continue from it."""
        path = self.state_path()
        if not path or not os.path.exists(path):
            log("no previous state (starting as a first sweep)")
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                st = json.load(f)
            if not isinstance(st, dict):
                raise ValueError("not a dict")
        except Exception as e:
            log("state.json read failed -> starting as a first sweep: {0}".format(e), "WARN")
            return

        try:
            self.open_dates = [str(d) for d in (st.get("open_dates") or [])]
            self.dates_refreshed_at = float(st.get("dates_refreshed_at") or 0)
            self.prev_rest = dict((str(k), int(v))
                                  for k, v in (st.get("prev_rest") or {}).items())
            self.alerted = dict((str(k), set(str(s) for s in (v or [])))
                                for k, v in (st.get("alerted") or {}).items())
            self.alerted_at = dict((str(k), float(v))
                                   for k, v in (st.get("alerted_at") or {}).items())
            self.last_seat_check = dict((str(k), float(v))
                                        for k, v in (st.get("last_seat_check") or {}).items())
            self.vpn_fail_notified_at = float(st.get("vpn_fail_notified_at") or 0)
            self.fail_streak = int(st.get("fail_streak") or 0)
            self.last_notice_at = float(st.get("last_notice_at") or 0)
            # Old state files have no first_seen_at: start the heartbeat
            # clock at migration time rather than never.
            self.first_seen_at = float(st.get("first_seen_at") or 0) or time.time()
            self.vpn_blacklist = dict((str(k), float(v or 0))
                                      for k, v in (st.get("vpn_blacklist") or {}).items())
            self.vpn_preferred_ip = str(st.get("vpn_preferred_ip") or "")
            self.http_cache = dict((str(k), dict(v or {}))
                                   for k, v in (st.get("http_cache") or {}).items())
            self.pending_notice = set(str(d) for d in (st.get("pending_notice") or []))
            self.pending_alerts = [x for x in (st.get("pending_alerts") or [])
                                   if isinstance(x, dict) and x.get("text")]
            self.urgent_alerts = [x for x in (st.get("urgent_alerts") or [])
                                  if isinstance(x, dict) and x.get("id")
                                  and x.get("schdl_no")]
            if self.urgent_alerts:
                log("urgent ack episodes restored: {0} active".format(
                    len([x for x in self.prune_urgent_alerts()
                         if not x.get("acked_at")])))
            if self.pending_alerts:
                log("undelivered alerts restored: {0}".format(len(self.prune_pending_alerts())))
            self.seat_fail = dict((str(k), int(v))
                                  for k, v in (st.get("seat_fail") or {}).items())
            self.telegram_checked_at = float(st.get("telegram_checked_at") or 0)
            self.telegram_ok = bool(st.get("telegram_ok"))
            self.tg_cmd_offset = int(st.get("tg_cmd_offset") or 0)
            self.schema_alerted_at = dict(
                (str(k), float(v or 0))
                for k, v in (st.get("schema_alerted_at") or {}).items())
            # Backoff survives --once runs: a Retry-After / block cooldown
            # must still be honoured by the next scheduled run instead of
            # hammering the site again five minutes later. Only a cooldown a
            # block caused is carried: one left by an internal failure (an
            # unresolved movie code, a parser error) says nothing about the
            # site and would just keep the next sweep from ever running.
            cooldown = float(st.get("cooldown_until") or 0)
            cooldown_is_block = bool(st.get("cooldown_is_block"))
            if cooldown > time.time() and cooldown_is_block and self.c is not None:
                self.c.cooldown_until = cooldown
                self.c.cooldown_is_block = True
                self.c.fail_count = int(st.get("client_fail_count") or 0)
                log("block cooldown restored: {0:.0f}s left".format(
                    cooldown - time.time()), "WARN")
            elif cooldown > time.time():
                log("stale cooldown dropped (no block behind it); sweeping", "WARN")
            mv = str(st.get("movie_no") or "").strip()
            self.movie_no_saved_at = float(st.get("movie_no_saved_at") or 0)
            try:
                ttl = float(CONFIG.get("MOVIE_NO_TTL_HOURS") or 24) * 3600
            except (TypeError, ValueError):
                ttl = 24 * 3600
            fresh = bool(self.movie_no_saved_at) and \
                (time.time() - self.movie_no_saved_at) < ttl
            same_movie = str(st.get("movie_keyword") or "") == str(CONFIG.get("MOVIE_KEYWORD") or "")
            if mv and fresh and same_movie and not str(CONFIG.get("MOVIE_NO") or "").strip():
                CONFIG["MOVIE_NO"] = mv
            elif mv:
                log("stored movie code ignored (stale or for another movie); re-resolving")
            log("state restored: saved {0} / dates {1} / showtimes {2} / alerts {3}".format(
                st.get("updated_at") or "?", len(self.open_dates),
                len(self.prev_rest), len(self.alerted)))
        except Exception as e:
            log("state.json parse failed -> starting as a first sweep: {0}".format(e), "WARN")
            self.open_dates = []
            self.dates_refreshed_at = 0.0
            self.prev_rest = {}
            self.alerted = {}
            self.alerted_at = {}
            self.last_seat_check = {}
            self.pending_notice = set()

    # ---------- self health (scan failed / recovered) ----------
    def note_scan_failure(self, reason):
        """Count failed sweeps and raise one telegram alert past the threshold.

        A dead monitor that says nothing looks exactly like a quiet night, so a
        run of failures has to speak up - at most once per cooldown window.
        """
        self.fail_streak = int(self.fail_streak or 0) + 1
        log("scan failure {0}: {1}".format(self.fail_streak, reason), "WARN")
        try:
            limit = max(1, int(CONFIG.get("FAIL_ALERT_AFTER") or 2))
        except (TypeError, ValueError):
            limit = 2
        try:
            cooldown = max(1, float(CONFIG.get("FAIL_ALERT_COOLDOWN_HOURS") or 6)) * 3600
        except (TypeError, ValueError):
            cooldown = 6 * 3600
        now = time.time()
        last = float(self.vpn_fail_notified_at or 0)
        if self.fail_streak < limit:
            return False
        if last and (now - last) < cooldown:
            log("scan-failure alert throttled (last notice {0})".format(
                datetime.fromtimestamp(last).strftime("%m-%d %H:%M")), "INFO")
            return False
        text = ("⚠️ 송도 돌비 알리미 점검 실패\n\n"
                "연속 {0}회 점검에 성공하지 못했습니다.\n"
                "사유: {1}\n\n"
                "10분마다 다시 시도하고, 자리가 나면 바로 알려드릴게요.").format(
            self.fail_streak, reason)
        def _sent():
            self.mark_notice()
            self.vpn_fail_notified_at = now
            self.save_state()
        # Queued (VPN window): cooldown is consumed only in _sent, after
        # flush_deferred_alerts really delivers. A failed flush leaves
        # vpn_fail_notified_at untouched so the next run can retry.
        result = deliver_alert(text, on_sent=_sent)
        if result == "failed":
            return False
        return True

    def note_schema_drift(self, kind, issues, signature):
        """One distinct alert per drift signature per cooldown window.

        Prefixed [SCHEMA CANARY] so it can never be mistaken for a
        cancellation alert. Cooldown is consumed only after delivery.
        """
        try:
            cooldown = max(1.0, float(
                CONFIG.get("SCHEMA_ALERT_COOLDOWN_HOURS") or 6)) * 3600
        except (TypeError, ValueError):
            cooldown = 6 * 3600
        now = time.time()
        last = float(self.schema_alerted_at.get(signature) or 0)
        if last and (now - last) < cooldown:
            return False
        text = ("[SCHEMA CANARY] api answer shape drift ({0})\n\n"
                "{1}\n\n"
                "This is not a cancellation alert. The sweep keeps running; "
                "the parser may need an update.").format(
            kind, "\n".join("- " + str(x) for x in issues[:10]))
        def _sent():
            self.schema_alerted_at[signature] = now
            self.mark_notice()
            self.save_state()
        result = deliver_alert(text, on_sent=_sent)
        return result != "failed"

    def note_scan_success(self):
        """Say once that the sweeps are working again, after an alerted failure."""
        had = int(self.fail_streak or 0)
        notified_at = float(self.vpn_fail_notified_at or 0)
        self.fail_streak = 0
        if not (had and notified_at):
            return False
        text = ("✅ 송도 돌비 알리미 정상 복구\n\n"
                "연속 {0}회 실패 뒤에 다시 점검에 성공했습니다.\n"
                "계속 감시합니다.").format(had)
        def _sent():
            self.vpn_fail_notified_at = 0.0
            self.mark_notice()
            self.save_state()
        def _failed():
            # Roll back so the next successful sweep retries the notice.
            self.fail_streak = had
            self.vpn_fail_notified_at = notified_at
        result = deliver_alert(text, on_sent=_sent, on_fail=_failed)
        log("scan recovered after {0} failure(s)".format(had))
        if result == "sent":
            pass  # _sent already saved state
        elif result == "queued":
            pass  # _sent/_failed run at flush; final save_state persists it
        else:
            self.save_state()
        return result != "failed"

    def maybe_heartbeat(self):
        """One quiet message when 12 hours passed without any alert at all.

        A bot that says nothing for days looks broken, so it proves it is alive
        once per window - silently, and only when it really sent nothing.
        """
        try:
            hours = float(CONFIG.get("HEARTBEAT_HOURS") or 0)
        except (TypeError, ValueError):
            hours = 0
        if hours <= 0:
            return False
        if not float(self.first_seen_at or 0):
            self.first_seen_at = time.time()
            self.save_state()
        last = float(self.last_notice_at or 0) or float(self.first_seen_at or 0)
        if not last or (time.time() - last) < hours * 3600:
            return False

        lines = ["💤 송도 돌비 알리미 정상 감시 중",
                 "",
                 "마지막 점검: " + datetime.now().strftime("%m/%d %H:%M"),
                 "최근 {0:.0f}시간 동안 새 알림이 없어 생존 신고합니다.".format(hours),
                 ""]
        if self.sweep_summary:
            lines.append("📅 지금 보고 있는 회차")
            rows = sorted(self.sweep_summary,
                          key=lambda t: (str(t[0]), hhmm_to_minutes(t[1]) or 0))
            for play_de, start, rest, total in rows[:8]:
                lines.append("{0} {1} · {2}/{3}석".format(
                    fmt_de(play_de), fmt_hhmm(start), rest, total))
            if len(rows) > 8:
                lines.append("… 외 {0}회차".format(len(rows) - 8))
        text = "\n".join(lines)
        def _sent():
            self.mark_notice()
            log("heartbeat sent (no alert for {0}h)".format(hours))
            self.save_state()
        # Queued/failed: last_notice_at stays put, so it retries next run
        # instead of being suppressed for another heartbeat window.
        result = deliver_alert(text, on_sent=_sent)
        return result != "failed"

    def prune_state(self):
        """Forget showtimes whose date is over so state.json stays small."""
        try:
            keep_days = int(CONFIG.get("STATE_KEEP_DAYS") or 3)
        except (TypeError, ValueError):
            keep_days = 3
        cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%y%m%d")
        for table in (self.prev_rest, self.alerted, self.last_seat_check, self.seat_fail):
            for key in [k for k in table if show_date_of(k) and show_date_of(k) < cutoff]:
                table.pop(key, None)
        for key in [k for k in self.http_cache
                    if show_date_of(k.split(":", 1)[-1]) and show_date_of(k.split(":", 1)[-1]) < cutoff]:
            self.http_cache.pop(key, None)
        horizon = time.time() - max(1, keep_days) * 86400
        for key in [k for k, ts in self.alerted_at.items() if float(ts or 0) < horizon]:
            self.alerted_at.pop(key, None)

    def save_state(self):
        """Write the state.json the next run continues from."""
        path = self.state_path()
        if not path:
            return
        self.prune_state()
        payload = {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "movie_no": self.movie_no,
            "open_dates": self.open_dates,
            "dates_refreshed_at": self.dates_refreshed_at,
            "prev_rest": self.prev_rest,
            "alerted": dict((k, sorted(v)) for k, v in self.alerted.items() if v),
            "alerted_at": self.alerted_at,
            "last_seat_check": self.last_seat_check,
            "vpn_fail_notified_at": self.vpn_fail_notified_at,
            "fail_streak": self.fail_streak,
            "last_notice_at": self.last_notice_at,
            "first_seen_at": self.first_seen_at,
            "vpn_blacklist": self.vpn_blacklist,
            "vpn_preferred_ip": self.vpn_preferred_ip,
            "http_cache": self.http_cache,
            "pending_notice": sorted(self.pending_notice),
            "pending_alerts": self.prune_pending_alerts(),
            "urgent_alerts": self.prune_urgent_alerts(),
            "seat_fail": self.seat_fail,
            "telegram_checked_at": self.telegram_checked_at,
            "telegram_ok": self.telegram_ok,
            "tg_cmd_offset": int(self.tg_cmd_offset or 0),
            "schema_alerted_at": self.schema_alerted_at,
            "cooldown_until": float(getattr(self.c, "cooldown_until", 0) or 0),
            "cooldown_is_block": bool(getattr(self.c, "cooldown_is_block", False)),
            "client_fail_count": int(getattr(self.c, "fail_count", 0) or 0),
            "movie_no_saved_at": self.movie_no_saved_at or time.time(),
            "movie_keyword": CONFIG.get("MOVIE_KEYWORD"),
        }
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())   # a killed run must not leave a half file
            os.replace(tmp, path)      # replace is atomic on the same filesystem
        except Exception as e:
            log("state.json save failed: {0}".format(e), "WARN")

    # ---------- seat matching ----------
    def is_target(self, row, no):
        return row in self.target_rows and self.target_seat_lo <= no <= self.target_seat_hi

    def is_priority(self, row, no):
        return row in self.prio_rows and self.prio_seat_lo <= no <= self.prio_seat_hi

    def is_s_class(self, row, no):
        return row in self.s_rows and self.s_seat_lo <= no <= self.s_seat_hi

    @staticmethod
    def _horz(seat):
        """Horizontal position of a seat, whatever the field is called."""
        for key in ("horzCoor", "horzCoorVal", "seatHorzCoor", "horzCoorNm",
                    "xCoor", "seatXcoor", "horzPos"):
            val = seat.get(key)
            if val in (None, ""):
                continue
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
        return None

    def seats_are_adjacent(self, row, no_a, no_b, seat_index):
        """True when two neighbouring seat numbers really sit next to each other.

        A row can carry a gap (aisle or a skipped number) between n and n+1, so a
        consecutive number is not proof of a 2-seat pair. Coordinates decide when
        the seat map carries them; otherwise a missing seat number between the two
        is treated as a gap.
        """
        if abs(int(no_b) - int(no_a)) != 1:
            return False
        row_seats = [k for k in seat_index if k[0] == row]
        if not row_seats:
            return True
        if not (row, no_a) in seat_index or not (row, no_b) in seat_index:
            return False
        a = self._horz(seat_index[(row, no_a)])
        b = self._horz(seat_index[(row, no_b)])
        if a is not None and b is not None:
            steps = []
            by_no = dict((k[1], self._horz(seat_index[k])) for k in row_seats
                         if self._horz(seat_index[k]) is not None)
            for no in sorted(by_no):
                if no + 1 in by_no and not (no == min(no_a, no_b)):
                    steps.append(abs(by_no[no + 1] - by_no[no]))
            if steps:
                steps.sort()
                typical = steps[len(steps) // 2]
                if typical > 0 and abs(b - a) > typical * 1.5:
                    return False      # a real gap between the two seats
        return True

    def mark_notice(self):
        self.last_notice_at = time.time()

    # ---------- alerts telegram would not take ----------
    def prune_pending_alerts(self):
        """Drop expired/invalid entries and keep only the newest few."""
        now = time.time()
        try:
            cap = max(1, int(CONFIG.get("PENDING_ALERTS_MAX") or 10))
        except (TypeError, ValueError):
            cap = 10
        keep = []
        for it in self.pending_alerts:
            if not isinstance(it, dict) or not it.get("text"):
                continue
            try:
                expires_at = float(it.get("expires_at") or 0)
            except (TypeError, ValueError):
                expires_at = 0
            if expires_at and expires_at <= now:
                continue
            keep.append(it)
        self.pending_alerts = keep[-cap:]
        return self.pending_alerts

    def queue_pending_alert(self, entry):
        """Park an alert telegram refused, for the next run to deliver.

        The text is kept as it was built (it carries the observation time)
        and the seat map is kept as the minimal seat data needed to draw it
        again, so the entry stays small in state.json.
        """
        try:
            ttl = float(CONFIG.get("PENDING_ALERT_TTL_MIN") or 15) * 60
        except (TypeError, ValueError):
            ttl = 15 * 60
        now = time.time()
        item = dict(entry)
        item["created_at"] = now
        item["expires_at"] = now + ttl
        # The same alert failing twice must not stack up: keep the newest copy.
        self.pending_alerts = [x for x in self.pending_alerts
                               if x.get("text") != item.get("text")]
        self.pending_alerts.append(item)
        self.prune_pending_alerts()
        log("alert parked for the next run: {0}".format(item.get("label") or ""), "WARN")
        return item

    def recently_alerted(self, schdl_no, seat, minutes=None):
        """True when this seat was already alerted inside the cooldown window.

        Seats churn: a cancelled seat is held by someone, released again a few
        minutes later. Without this guard the same seat is announced on every
        turn of that cycle.
        """
        if minutes is None:
            try:
                minutes = float(CONFIG.get("REALERT_MINUTES") or 0)
            except (TypeError, ValueError):
                minutes = 0
        if minutes <= 0:
            return False
        ts = float(self.alerted_at.get("{0}|{1}".format(schdl_no, seat)) or 0)
        return bool(ts) and (time.time() - ts) < minutes * 60

    def mark_alerted_at(self, schdl_no, targets):
        now = time.time()
        for r, n in targets:
            self.alerted_at["{0}|{1}{2}".format(schdl_no, r, n)] = now

    # ---------- urgent ack alert (S-class seats only) ----------
    def prune_urgent_alerts(self, now=None):
        """Drop expired episodes; keep acked/exhausted ones as tombstones.

        A tombstone stops the same seats opening a fresh episode inside
        the TTL after the user already acknowledged (or the cap ran out).
        """
        now = time.time() if now is None else now
        keep = []
        for it in self.urgent_alerts:
            if not isinstance(it, dict) or not it.get("id"):
                continue
            try:
                expires_at = float(it.get("expires_at") or 0)
            except (TypeError, ValueError):
                expires_at = 0
            if expires_at and expires_at <= now:
                continue
            keep.append(it)
        self.urgent_alerts = keep[-10:]
        return self.urgent_alerts

    def has_active_urgent(self, now=None):
        now = time.time() if now is None else now
        cap = _urgent_int("URGENT_ACK_MAX_SENDS", 6, 1, 20)
        return any(not it.get("acked_at")
                   and int(it.get("send_count") or 0) < cap
                   and float(it.get("expires_at") or 0) > now
                   for it in self.urgent_alerts)

    def start_urgent_alert(self, meta, s_seats, now=None):
        """Open (and first-send) an urgent episode for new S-class seats.

        Called only after the normal seat alert was really delivered, so
        the urgent channel never announces a seat the main alert lost.
        Returns the episode dict, or None when disabled / duplicate /
        already too close to showtime.
        """
        if not urgent_ack_enabled() or not s_seats:
            return None
        now = time.time() if now is None else now
        schdl_no = str((meta or {}).get("playSchdlNo") or "")
        seats = sorted("{0}{1}".format(r, n) for r, n in s_seats)
        self.prune_urgent_alerts(now)
        for it in self.urgent_alerts:
            if str(it.get("schdl_no")) == schdl_no \
                    and sorted(it.get("seats") or []) == seats:
                log("urgent episode already open/acked for {0} {1}; not repeated"
                    .format(schdl_no, ",".join(seats)), "DEBUG")
                return None
        ttl = _urgent_int("URGENT_ACK_TTL_MINUTES", 60, 5, 720) * 60
        expires_at = now + ttl
        starts = self.starts_at(meta or {})
        if starts is not None:
            try:
                close_min = float(CONFIG.get("BOOKING_CLOSE_MINUTES") or 0)
            except (TypeError, ValueError):
                close_min = 0
            expires_at = min(expires_at,
                             starts.timestamp() - close_min * 60)
        if expires_at <= now:
            log("urgent episode skipped: showtime too close ({0})"
                .format(schdl_no), "DEBUG")
            return None
        digest = hashlib.sha1("{0}|{1}|{2:.0f}".format(
            schdl_no, ",".join(seats), now).encode("utf-8")).hexdigest()[:8]
        entry = {
            "id": digest,
            "schdl_no": schdl_no,
            "seats": seats,
            # ASCII label only: this text goes to every urgent channel.
            "label": "{0} {1} seats {2}".format(
                "{0}/{1}".format(str((meta or {}).get("playDe") or "")[4:6],
                                 str((meta or {}).get("playDe") or "")[6:8]),
                fmt_hhmm((meta or {}).get("playStartTime")),
                ",".join(seats)),
            "created_at": now,
            "expires_at": expires_at,
            "send_count": 0,
            "last_sent_at": 0.0,
            "next_due_at": now,
            "acked_at": 0.0,
            "pushover_receipt": "",
        }
        self.urgent_alerts.append(entry)
        self._send_urgent(entry, now)
        self.save_state()
        return entry

    def _send_urgent(self, entry, now=None):
        """Send one urgent round on every configured channel.

        The round counts toward the cap when at least one channel took
        it. When every channel failed it does not count, and the next
        try is due in 60 s (in --once mode: the next run), so a telegram
        outage cannot burn the cap without the user seeing anything.
        Pushover emergency is sent once per episode (it repeats and is
        acked on the device); ntfy and telegram repeat every round.
        """
        now = time.time() if now is None else now
        if TELEGRAM_DEFERRED["active"]:
            entry["next_due_at"] = now    # serviced again after the flush
            return False
        sent_any = False
        if telegram_send_urgent(entry):
            sent_any = True
        if ntfy_send_urgent(entry):
            sent_any = True
        if CONFIG.get("PUSHOVER_ENABLED") and not entry.get("pushover_receipt"):
            receipt = pushover_send_urgent(entry)
            if receipt:
                entry["pushover_receipt"] = receipt
                sent_any = True
        repeat_sec = _urgent_int("URGENT_ACK_REPEAT_MINUTES", 5, 1, 120) * 60
        if sent_any:
            entry["send_count"] = int(entry.get("send_count") or 0) + 1
            entry["last_sent_at"] = now
            entry["next_due_at"] = now + repeat_sec
            log("urgent S-class alert sent ({0}/{1}) id={2} seats={3}".format(
                entry["send_count"],
                _urgent_int("URGENT_ACK_MAX_SENDS", 6, 1, 20),
                entry.get("id"), ",".join(entry.get("seats") or [])))
        else:
            entry["next_due_at"] = now + 60
            log("urgent S-class alert failed on every channel id={0}; "
                "retrying next run".format(entry.get("id")), "WARN")
        return sent_any

    def service_urgent_alerts(self, now=None):
        """Repeat due unacked episodes; honour Pushover in-app acks.

        Safe to call at every run boundary: disabled, acked, capped and
        expired episodes are all no-ops. Returns the rounds sent.
        """
        if not urgent_ack_enabled():
            return 0
        now = time.time() if now is None else now
        cap = _urgent_int("URGENT_ACK_MAX_SENDS", 6, 1, 20)
        sent = 0
        changed = False
        for entry in self.prune_urgent_alerts(now):
            if entry.get("acked_at"):
                continue
            if entry.get("pushover_receipt") and pushover_receipt_acked(
                    entry.get("pushover_receipt")):
                entry["acked_at"] = now
                changed = True
                log("urgent episode acked in pushover app id={0}"
                    .format(entry.get("id")))
                continue
            if int(entry.get("send_count") or 0) >= cap:
                continue        # cap reached: tombstone until expiry
            if float(entry.get("next_due_at") or 0) > now:
                continue
            if self._send_urgent(entry, now):
                sent += 1
            changed = True
        if changed:
            self.save_state()
        return sent

    def ack_urgent_alerts(self, alert_id=None, now=None):
        """Acknowledge one episode by id, or every active one. Returns count."""
        now = time.time() if now is None else now
        self.prune_urgent_alerts(now)
        acked = 0
        for entry in self.urgent_alerts:
            if entry.get("acked_at"):
                continue
            if alert_id and str(entry.get("id")) != str(alert_id):
                continue
            entry["acked_at"] = now
            acked += 1
            log("urgent episode acknowledged id={0}".format(entry.get("id")))
        if acked:
            self.save_state()
        return acked

    @staticmethod
    def starts_at(item):
        """KST datetime of the showtime start (24:30 belongs to the next day)."""
        minutes = hhmm_to_minutes(item.get("playStartTime"))
        play_de = str(item.get("playDe") or "")
        if minutes is None or len(play_de) != 8 or not play_de.isdigit():
            return None
        try:
            base = datetime.strptime(play_de, "%Y%m%d")
        except ValueError:
            return None
        return base + timedelta(minutes=minutes)

    def in_time_window(self, start_time):
        m = hhmm_to_minutes(start_time)
        if m is None:
            return False
        lo = hhmm_to_minutes(CONFIG["START_TIME_MIN"])
        hi = hhmm_to_minutes(CONFIG["START_TIME_MAX"])
        if CONFIG["INCLUDE_AFTER_MIDNIGHT"]:
            # 11:00 and later, up to 06:00 (includes late shows such as 24:30)
            return m >= lo or m <= 6 * 60
        return lo <= m <= hi

    def eligible(self, item):
        """Is this showtime one we watch?"""
        if str(item.get("theabKindCd") or "").upper() != CONFIG["THEAB_KIND_CD"].upper():
            if CONFIG["THEAB_NAME_KEYWORD"].upper() not in str(item.get("theabExpoNm") or "").upper():
                return False
        # A stored/resolved movie code can go stale (re-release, code
        # reuse). When the answer carries a title, it must still match
        # the keyword; items without a title are judged as before.
        title = html.unescape(str(item.get("movieNm") or item.get("rpstMovieNm") or ""))
        keyword = str(CONFIG.get("MOVIE_KEYWORD") or "")
        if title and keyword and keyword not in title:
            return False
        if item.get("bokdAbleAt") != "Y":
            return False
        if str(item.get("brchBokdUnableAt") or "N") == "Y":
            return False
        if not self.in_time_window(item.get("playStartTime")):
            return False
        # Started already, or so close that booking has closed: nothing to watch.
        start_at = self.starts_at(item)
        if start_at is not None:
            try:
                close = float(CONFIG.get("BOOKING_CLOSE_MINUTES") or 0)
            except (TypeError, ValueError):
                close = 0
            if start_at <= datetime.now() + timedelta(minutes=close):
                return False
        return True

    # ---------- dates ----------
    def refresh_dates(self, force=False):
        """True when the date list is fresh (just read, or still in window).

        False when the read failed: callers must not report a sweep on
        stale dates as a success.
        """
        if not force and (time.time() - self.dates_refreshed_at) < CONFIG["DATES_REFRESH_MINUTES"] * 60:
            return True
        today = datetime.now().strftime("%Y%m%d")
        open_dates = []
        read_ok = False
        read_failed = False
        try:
            forms, open_dates, _ = self.c.schedule(today, self.movie_no, first=True)
            read_ok = True
            if forms:
                # cycle() would ask for today's showtimes again seconds
                # later; hand it this answer instead when it has one.
                self._today_items = (time.time(), today, list(forms))
        except ApiError as e:
            read_failed = True
            log("date list read failed: {0}".format(e), "WARN")
        if not open_dates:
            # The movie has no showtime on today's sheet (end of its run, or a new
            # date opened before the movie was slotted): the Dolby calendar of the
            # branch still says which dates are on sale.
            try:
                _, open_dates, _ = self.c.dolby_schedule(today, first=True)
                read_ok = True
                if open_dates:
                    log("no date for '{0}' on today's sheet -> using the Dolby calendar".format(
                        CONFIG["MOVIE_KEYWORD"]))
            except ApiError as e:
                read_failed = True
                log("Dolby calendar read failed: {0}".format(e), "WARN")
        if open_dates:
            new = [d for d in open_dates if d not in self.open_dates]
            had_previous = bool(self.open_dates)
            self.open_dates = open_dates
            self.dates_refreshed_at = time.time()
            if new and had_previous:
                log("newly opened dates: {0}".format(", ".join(fmt_de(d) for d in new)))
                if CONFIG.get("NOTIFY_NEW_DATE", True):
                    # Tell only about a date our movie really plays on: the showtime
                    # list of that date decides, so the notice waits for the sweep.
                    self.pending_notice.update(new)
            self.pending_notice &= set(self.open_dates)
            log("watching {0} date(s): {1}".format(
                len(self.open_dates), ", ".join(fmt_de(d) for d in self.open_dates)))
            return True
        # No dates came back. That is only a trustworthy answer when a
        # read actually succeeded and none failed; otherwise the caller
        # is looking at stale state (or nothing) and must not succeed.
        return read_ok and not read_failed

    def notify_new_dates(self, dates):
        """One short notice when a date starts selling - before any seat check."""
        days = ", ".join(fmt_de(d) for d in sorted(dates))
        text = ("📅 송도 돌비 새 예매 날짜가 열렸어요\n\n"
                "📅 {0}\n"
                "🎬 {1}\n\n"
                "좌석이 열리는 대로 목표 자리가 나오면 바로 알려드릴게요.").format(
            days, CONFIG["MOVIE_KEYWORD"])
        wanted = set(dates)
        def _sent():
            self.pending_notice -= wanted
            self.mark_notice()
        # pending_notice is consumed only on real delivery; a queued
        # notice that fails at flush stays pending for the next sweep.
        result = deliver_alert(text, on_sent=_sent)
        log("new-date notice: {0} ({1})".format(days, result))
        return result

    def pick_dates(self):
        n = int(CONFIG["DATES_PER_CYCLE"])
        if n <= 0 or n >= len(self.open_dates):
            return list(self.open_dates)
        picked = []
        for _ in range(n):
            picked.append(self.open_dates[self.date_cursor % len(self.open_dates)])
            self.date_cursor += 1
        return picked

    # ---------- seat lookup ----------
    def check_seats(self, schdl_no, force=False, rest=0, total=0):
        now = time.time()
        last = self.last_seat_check.get(schdl_no, 0)
        if not force and (now - last) < 20:
            return None   # never read the same seat map twice within 20 s
        try:
            seats = self.c.seats(schdl_no, rest_hint=rest, total_hint=total)
        except SeatMapUnavailable as e:
            # One clean retry with fresh cookies, then give up for this sweep.
            log("seat map unusable ({0}) -> retry with a new session".format(e), "WARN")
            self.c.reset_session()
            time.sleep(1.5)
            seats = self.c.seats(schdl_no, rest_hint=rest, total_hint=total)
        self.last_seat_check[schdl_no] = time.time()
        return seats

    def target_seats(self, seats):
        found = []
        exclude = set(CONFIG["EXCLUDE_SEAT_CLASS"])
        for x in seats:
            # Seat rule: seatStatCd == 'GERN_SELL' means selectable (available)
            if x.get("seatStatCd") != "GERN_SELL":
                continue
            if x.get("seatClassCd") in exclude:
                continue
            row = str(x.get("rowNm") or "").strip().upper()
            try:
                no = int(x.get("seatNo"))
            except (TypeError, ValueError):
                continue
            if self.is_target(row, no):
                found.append((row, no))
        found.sort(key=lambda t: (t[0], t[1]))
        return found

    # ---------- alerts ----------
    def build_message(self, meta, targets, new_seats, seat_index=None,
                      prev_rest=None, observed_at=None):
        s_class, prio, normal = [], [], []
        for r, n in targets:
            name = "{0}{1}".format(r, n)
            if self.is_s_class(r, n):
                s_class.append(name)
            elif self.is_priority(r, n):
                prio.append(name)
            else:
                normal.append(name)

        # Adjacent pairs, centre pairs first, otherwise at most 3
        pairs_s, pairs_prio, pairs_etc = [], [], []
        for i in range(len(targets) - 1):
            r1, n1 = targets[i]
            r2, n2 = targets[i + 1]
            if r1 == r2 and n2 == n1 + 1 and (
                    seat_index is None or self.seats_are_adjacent(r1, n1, n2, seat_index)):
                label = "{0}{1}+{0}{2}".format(r1, n1, n2)
                if self.is_s_class(r1, n1) and self.is_s_class(r2, n2):
                    pairs_s.append(label)
                elif self.is_priority(r1, n1) and self.is_priority(r2, n2):
                    pairs_prio.append(label)
                else:
                    pairs_etc.append(label)
        pairs = pairs_s or pairs_prio or pairs_etc[:3]
        pair_label = "2연석" if pairs else ""
        best_pair = pairs_s[0] if pairs_s else (pairs_prio[0] if pairs_prio else "")

        start = fmt_hhmm(meta.get("playStartTime"))
        end = fmt_hhmm(meta.get("playEndTime"))

        # Nearly full showtime -> "cancellation"; plenty of room -> plain "seats open"
        try:
            rest = int(meta.get("restSeatCnt") or 0)
            total = int(meta.get("totSeatCnt") or 0)
        except (TypeError, ValueError):
            rest, total = 0, 0
        scarce = total > 0 and (float(rest) / total) <= 0.30

        bulk = len(new_seats or []) >= 4
        lines = []
        if pairs_s:
            lines.append("🏅 송도 돌비 S급 2연석!")
        elif bulk:
            lines.append("🚨 송도 돌비 보류석 대량 방출!")
        elif scarce:
            lines.append("🚨 송도 돌비 취소표 발견!")
        else:
            lines.append("🎯 송도 돌비 목표 좌석 발견")
        lines.append("")
        lines.append("📅 {0}  {1}~{2}".format(fmt_de(meta.get("playDe")), start, end))
        lines.append("🎬 {0} · {1}".format(meta.get("movieNm"), meta.get("theabExpoNm")))
        lines.append("💺 잔여 {0}석 / 전체 {1}석".format(
            meta.get("restSeatCnt"), meta.get("totSeatCnt")))
        lines.append(self.rest_change_line(rest, prev_rest, observed_at))
        lines.append("")
        lines.append("⭐ F~K열 10~16번")
        if s_class:
            lines.append("   🏅 S급 명당: " + ", ".join(s_class))
        if prio:
            lines.append("   ★ 정중앙: " + ", ".join(prio))
        if normal:
            lines.append("   · 그 외: " + ", ".join(normal))
        if pairs:
            lines.append("🔗 {0}: {1}".format(pair_label, ", ".join(pairs)))
        if new_seats:
            lines.append("")
            lines.append("🆕 새로 뜬 좌석: " + ", ".join(new_seats))
            if bulk:
                lines.append("🚨 한 번에 {0}석이 풀렸습니다 (보류석 방출 가능)".format(len(new_seats)))
        if pairs_s:
            lines.append("")
            lines.append("✅ {0} S급 2연석입니다. 두 자리로 바로 잡으세요!".format(best_pair))
        elif pairs_prio:
            lines.append("")
            lines.append("✅ {0} 정중앙 2연석입니다. 두 자리로 바로 잡으세요!".format(best_pair))
        elif s_class or prio:
            lines.append("")
            lines.append("✅ H~J열 11~14번(정중앙)이 포함돼 있어요. 지금 바로 잡으세요!")
        return "\n".join(lines)

    @staticmethod
    def rest_change_line(rest, prev_rest, observed_at=None):
        """One line: when the seat count was observed, and how it moved.

        The first look at a showtime has nothing to compare with, so it
        states the current count alone.
        """
        stamp = (observed_at or datetime.now()).strftime("%H:%M")
        try:
            cur = int(rest)
        except (TypeError, ValueError):
            return "🕒 {0} 기준".format(stamp)
        try:
            was = int(prev_rest)
        except (TypeError, ValueError):
            was = None
        if was is None:
            return "🕒 {0} 기준 · 잔여 {1}석".format(stamp, cur)
        if was == cur:
            return "🕒 {0} 기준 · 잔여 {1}석 (변동 없음)".format(stamp, cur)
        return "🕒 {0} 기준 · 잔여 {1}석 → {2}석".format(stamp, was, cur)

    def alert(self, meta, targets, new_seats, before=None, seats=None,
              prev_rest_before=None):
        seat_index = {}
        for x in seats or []:
            try:
                seat_index[(str(x.get("rowNm") or "").strip().upper(), int(x.get("seatNo")))] = x
            except (TypeError, ValueError):
                continue
        text = self.build_message(meta, targets, new_seats, seat_index=seat_index or None,
                                  prev_rest=prev_rest_before)
        photo = None
        if CONFIG.get("SEAT_MAP_IMAGE", True) and seats:
            photo = render_seat_map(
                seats, meta, self.s_rows, self.s_seat_lo, self.s_seat_hi,
                self.target_rows, self.target_seat_lo, self.target_seat_hi)
        schdl_no = str(meta.get("playSchdlNo") or "")
        seat_text = ", ".join("{0}{1}".format(r, n) for r, n in targets)
        # Only S-class seats that newly appeared open an urgent episode;
        # an S seat that was already open in an earlier alert does not.
        new_names = set(new_seats or [])
        urgent_s_seats = [(r, n) for r, n in targets
                          if self.is_s_class(r, n)
                          and "{0}{1}".format(r, n) in new_names]
        alerted_at_before = dict(
            ("{0}|{1}{2}".format(schdl_no, r, n),
             self.alerted_at.get("{0}|{1}{2}".format(schdl_no, r, n)))
            for r, n in targets)
        def _sent():
            self.stats["sent"] += 1
            self.mark_notice()
            self.mark_alerted_at(schdl_no, targets)
            self.save_state()   # record at once so the same seat is not alerted twice
            # Urgent episode only after the main alert really landed
            # (for a queued alert this runs at flush, VPN already down).
            self.start_urgent_alert(meta, urgent_s_seats)
            log("alert sent: {0} {1} -> {2}".format(
                fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), seat_text))
        def _failed():
            self.stats["failed"] += 1
            # Roll back the tentative confirmation in handle_showtime so
            # the next sweep sees the seat-count rise again and retries.
            # alerted/alerted_at are also restored by flush_deferred_alerts.
            if prev_rest_before is None:
                self.prev_rest.pop(schdl_no, None)
            else:
                self.prev_rest[schdl_no] = prev_rest_before
            log("alert failed (retrying on the next sweep): {0} {1} -> {2}".format(
                fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), seat_text))
            # Also park it in state.json: the next sweep may never see this
            # seat count again (the seat gets held), and an alert telegram
            # refused must not be lost with this run.
            self.queue_pending_alert({
                "text": text,
                "photo": bool(photo),
                "schdl_no": schdl_no,
                "seat_names": [[r, n] for r, n in targets],
                "label": "{0} {1} -> {2}".format(
                    fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), seat_text),
                "meta": dict((k, meta.get(k)) for k in (
                    "playSchdlNo", "playDe", "playStartTime", "playEndTime",
                    "movieNm", "theabExpoNm", "restSeatCnt", "totSeatCnt")),
                "seats": [dict((k, x.get(k)) for k in ("rowNm", "seatNo", "seatStatCd"))
                          for x in (seats or [])],
                # So a successful pending retry can still open the urgent
                # episode the failed first delivery never started.
                "urgent_s_seats": [[r, n] for r, n in urgent_s_seats],
            })
            self.save_state()
        result = deliver_alert(text, schdl_no=schdl_no, before=before, photo=photo,
                               on_sent=_sent, on_fail=_failed,
                               alerted_at_before=alerted_at_before)
        if result == "queued":
            log("alert queued (sent over the normal route after the VPN ends): "
                "{0} {1} -> {2}".format(fmt_de(meta.get("playDe")),
                                        fmt_hhmm(meta.get("playStartTime")), seat_text))
        return result != "failed"

    # ---------- handle one showtime ----------
    def showtime_meta(self, item):
        """Everything the alert needs about one showtime."""
        schdl_no = str(item.get("playSchdlNo"))
        try:
            rest = int(item.get("restSeatCnt"))
        except (TypeError, ValueError):
            rest = 0
        try:
            total = int(item.get("totSeatCnt"))
        except (TypeError, ValueError):
            total = 0
        return {
            "playSchdlNo": schdl_no,
            "playDe": item.get("playDe"),
            "playStartTime": item.get("playStartTime"),
            "playEndTime": item.get("playEndTime"),
            "movieNm": html.unescape(str(item.get("movieNm") or item.get("rpstMovieNm") or "")),
            "theabExpoNm": html.unescape(str(item.get("theabExpoNm") or "")),
            "playKindNm": html.unescape(str(item.get("playKindNm") or "")),
            "restSeatCnt": rest,
            "totSeatCnt": total,
        }

    def handle_showtime(self, item, is_first_sweep):
        """Handle one showtime.

        Returns None when no seat-map check was needed, True when a
        needed check succeeded, False when it failed. prev_rest/alerted
        are confirmed only after the seat map (and any alert) succeeds,
        so a failure leaves the seat-count rise visible to the next
        sweep instead of being swallowed.
        """
        schdl_no = str(item.get("playSchdlNo"))
        meta = self.showtime_meta(item)
        rest = meta["restSeatCnt"]
        self.meta[schdl_no] = meta
        prev = self.prev_rest.get(schdl_no)

        if rest <= 0:
            raw_rest = item.get("restSeatCnt")
            consistent = (str(raw_rest).strip().isdigit() and int(meta["totSeatCnt"]) > 0)
            if not consistent:
                self.stats["unknown"] += 1
                log("{0} {1}: UNKNOWN (rest={2}, total={3}) - state kept".format(
                    fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]),
                    raw_rest, meta["totSeatCnt"]), "WARN")
                return False
            self.prev_rest[schdl_no] = rest
            if self.alerted.get(schdl_no):
                self.alerted[schdl_no] = set()
            return None

        need_seat = False
        reason = ""
        if prev is None:
            need_seat, reason = True, "first look"
        elif rest > prev:
            need_seat, reason = True, "remaining seats {0}->{1}".format(prev, rest)
        else:
            last = self.last_seat_check.get(schdl_no, 0)
            if (time.time() - last) > CONFIG["DEEP_SCAN_MINUTES"] * 60:
                need_seat, reason = True, "periodic seat-map check"

        if not need_seat:
            self.prev_rest[schdl_no] = rest
            return None

        self.stats["seat_needed"] = self.stats.get("seat_needed", 0) + 1
        try:
            seats = self.check_seats(schdl_no, rest=rest, total=meta["totSeatCnt"])
        except SeatMapUnavailable as e:
            self.seat_fail[schdl_no] = self.seat_fail.get(schdl_no, 0) + 1
            log("seat map unusable ({0} {1}): {2} (consecutive {3})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), e,
                self.seat_fail[schdl_no]), "WARN")
            return False
        except ApiError as e:
            self.seat_fail[schdl_no] = self.seat_fail.get(schdl_no, 0) + 1
            log("seat map read failed ({0} {1}): {2}".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), e), "WARN")
            if self.seat_fail[schdl_no] >= 3:
                raise
            return False
        self.seat_fail[schdl_no] = 0
        self.stats["seat_ok"] = self.stats.get("seat_ok", 0) + 1
        if seats is None:
            # 304 / checked seconds ago: map unchanged, observation holds.
            self.prev_rest[schdl_no] = rest
            return True

        targets = self.target_seats(seats)
        names = ["{0}{1}".format(r, n) for r, n in targets]
        before = self.alerted.get(schdl_no, set())
        new_seats = [x for x in names
                     if x not in before and not self.recently_alerted(schdl_no, x)]
        held = [x for x in names if x not in before and x not in new_seats]

        if targets:
            self.stats["found"] += 1
            log("{0} {1} -> target seats {2} (reason: {3}, remaining {4}){5}".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]),
                ", ".join(names), reason, rest,
                " [not re-alerted: {0}]".format(", ".join(held)) if held else ""))
        elif reason != "periodic seat-map check":
            log("{0} {1} -> no target seat (reason: {2}, remaining {3})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), reason, rest))

        if new_seats:
            first_look = (prev is None)
            mode = str(CONFIG.get("ALERT_ON_FIRST_SCAN", "priority")).lower()
            has_prio = any(self.is_priority(r, n) for r, n in targets)
            if first_look and mode == "none":
                log("  (first sweep - alert skipped)", "DEBUG")
            elif first_look and mode == "priority" and not has_prio:
                log("  (first sweep - no centre seat, alert skipped)", "DEBUG")
            else:
                # Tentative confirmation: alert() rolls prev_rest back on
                # delivery failure (including a queued alert failing at
                # flush), and flush restores alerted/alerted_at.
                self.alerted[schdl_no] = set(names)
                self.prev_rest[schdl_no] = rest
                if not self.alert(meta, targets, new_seats, before, seats=seats,
                                  prev_rest_before=prev):
                    self.alerted[schdl_no] = before
                    if prev is None:
                        self.prev_rest.pop(schdl_no, None)
                    else:
                        self.prev_rest[schdl_no] = prev
                    return True   # seat check worked; alert retries next sweep
                return True

        self.alerted[schdl_no] = set(names)
        self.prev_rest[schdl_no] = rest
        return True

    # ---------- one sweep ----------
    def cycle(self, is_first_sweep=False):
        # A sweep never runs past this: the rest is picked up by the next run,
        # and everything found so far is already sent and saved.
        deadline_at = 0.0
        try:
            soft = float(CONFIG.get("SOFT_DEADLINE_SEC") or 0)
        except (TypeError, ValueError):
            soft = 0
        if soft > 0:
            deadline_at = time.time() + soft
        if not self.c.ok():
            return False
        self.stats = {"dates": 0, "showtimes": 0, "found": 0, "sent": 0, "failed": 0,
                      "unknown": 0, "seat_needed": 0, "seat_ok": 0}
        dates_fresh = self.refresh_dates()
        if not self.open_dates:
            log("no open dates - sweep failed, will check again shortly.", "WARN")
            return False

        self.sweep_summary = []
        dates = self.pick_dates()
        # New dates first, then the newest date: that tail is where an opening appears
        # first, so a sweep cut short still covered the useful end.
        dates = sorted(dates, key=lambda d: (0 if d in self.pending_notice else 1,
                                             -int(d) if str(d).isdigit() else 0))
        did_work = False
        ok_dates = 0
        last_error = None
        for play_de in dates:
            if deadline_at and time.time() > deadline_at:
                left = len(dates) - ok_dates
                log("soft deadline reached -> {0} date(s) move to the next run".format(left), "WARN")
                gh_annotate("Soft deadline: {0} date(s) left for the next run".format(left), "warning")
                break
            # first=N with a date: the answer is the showtime list of that date
            # (with first=Y the server only fills the date list, per the page payload)
            cached = self._today_items
            if cached and cached[1] == play_de and cached[2] \
                    and (time.time() - cached[0]) < 60:
                items = list(cached[2])
                self._today_items = None
            else:
                try:
                    items, _, _ = self.c.schedule(play_de, self.movie_no)
                except ApiError as e:
                    # Keep the state of this date untouched: a failed read must never
                    # look like "the seats are gone", which would re-alert next time.
                    last_error = e
                    log("{0}: schedule read failed ({1}) - state kept".format(fmt_de(play_de), e), "WARN")
                    continue
            ok_dates += 1
            self.stats["dates"] += 1
            eligible = [x for x in items if self.eligible(x)]
            self.stats["showtimes"] += len(eligible)
            if not eligible:
                log("{0}: no matching showtime".format(fmt_de(play_de)), "DEBUG")
                self.c.success()
                did_work = True
                continue
            if play_de in self.pending_notice:
                # notify_new_dates consumes pending_notice only on delivery.
                self.notify_new_dates([play_de])
            # New showtimes and the next one to start first: the same reason.
            eligible.sort(key=lambda x: (
                0 if self.prev_rest.get(str(x.get("playSchdlNo"))) is None else 1,
                hhmm_to_minutes(x.get("playStartTime")) or 0))
            summary = ", ".join(
                "{0}({1} seats)".format(fmt_hhmm(x.get("playStartTime")), x.get("restSeatCnt"))
                for x in sorted(eligible, key=lambda y: hhmm_to_minutes(y.get("playStartTime")) or 0))
            log("{0}: {1}".format(fmt_de(play_de), summary))
            for x in eligible:
                self.sweep_summary.append((x.get("playDe"), x.get("playStartTime"),
                                           x.get("restSeatCnt"), x.get("totSeatCnt")))
            for item in eligible:
                self.handle_showtime(item, is_first_sweep)
            self.c.success()
            did_work = True
        if self.stats["showtimes"] and self.stats["unknown"] >= self.stats["showtimes"]:
            raise ApiError("UNKNOWN: every showtime returned an inconsistent answer")
        if not ok_dates and last_error is not None:
            raise last_error      # nothing was read at all -> backoff / failure alert
        if not dates_fresh:
            # Swept stale dates: seats may still have been alerted, but
            # this must not count as a successful sweep / reset failures.
            log("date list refresh failed - sweep not counted as success", "WARN")
            return False
        if self.stats.get("seat_needed") and not self.stats.get("seat_ok"):
            log("every needed seat-map check failed - sweep not a success", "WARN")
            return False
        if did_work:
            self.maybe_heartbeat()
        return did_work


# ======================================================================
# 6) VPN fallback (free VPN Gate) - when the site blocks overseas/cloud IPs
# ======================================================================
#
# Security rules (user requirement: always check security and leaks)
#   1) network split - OpenVPN runs with --route-nopull, the default gateway stays.
#      Only the site host IPs (/32) go through tun; telegram, GitHub and the rest
#      never pass through the VPN.
#   2) time split - while the VPN is up, only public logged-out reads are made.
#      Telegram (bot token) is used only after the VPN is fully down, normal route.
#      Alerts raised during the VPN window are queued and sent after it ends.

# ---- VPN Gate list sources (public, no account, no key, no payment) ----
# The official api answers with only the top ~100 relays, so the Korean part of
# it is short (about twenty to thirty-five entries) and changes from call to
# call. Every mirror below republishes the same VPN Gate directory (University
# of Tsukuba) on its own schedule, so a Korean relay that one source has
# already dropped is often still listed by another. All sources are read on
# every blocked sweep and merged into one pool: in practice that is 100+ unique
# Korean relays instead of about 25, which is what keeps "every server failed"
# from happening.
#
# A wide pool is safe because nothing is trusted from a list: every candidate
# is TCP-probed, opened with the same isolation flags, and then verified against
# the site host before it is used, so a stale entry costs about a second.
#
# Excluded on purpose: lists that mix in non-Korean exits, paid or account-only
# VPNs, and anything that would need a login, an api key or a payment.
VPNGATE_API = "https://www.vpngate.net/api/iphone/"
VPNGATE_MIRRORS = (
    # hourly snapshot of the api response (Cloudflare Worker + Actions)
    "https://raw.githubusercontent.com/GeorgeXie2333/vpngate-list-mirror/main/data/vpngate.csv",
    # hourly build of the same api (aimili)
    "https://openmili.github.io/aimili-vpngate/vpngate.csv",
    # hourly csv mirror of the VPN Gate relay list
    "https://raw.githubusercontent.com/hadi3146/vpngate-mirrors/main/servers.csv",
    # hourly snapshot served as the raw api bytes
    "https://rainsstory.github.io/vpngate-mirror/api/iphone/",
    # every 3 hours, whole directory including every OpenVPN config
    "https://raw.githubusercontent.com/AbolDev/vpngate-mirror/main/vpngate.csv",
    # second 3-hourly copy from an independent fetch
    "https://raw.githubusercontent.com/ezedin63/vpngate-mirror/main/data/vpngate.csv",
)

# Alerts raised during the VPN window (sent after the VPN is down)
TELEGRAM_DEFERRED = {"active": False, "queue": []}

# Pin the site host to the IP sent through the tunnel (safe even if DNS changes)
VPN_ROUTE_PIN = {}
_ORIG_GETADDRINFO = socket.getaddrinfo


def _pinned_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    ip = VPN_ROUTE_PIN.get(host)
    if ip:
        return _ORIG_GETADDRINFO(ip, port, family, type, proto, flags)
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


def vpn_hosts():
    raw = CONFIG.get("VPN_HOSTS") or "www.megabox.co.kr"
    if isinstance(raw, list):
        return [str(h).strip() for h in raw if str(h).strip()]
    return [h.strip() for h in str(raw).split(",") if h.strip()]


def resolve_ipv4(host):
    """IPv4 addresses of host. Empty list on failure."""
    try:
        infos = _ORIG_GETADDRINFO(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except Exception as e:
        log("DNS lookup failed ({0}): {1}".format(host, e), "WARN")
        return []
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    return ips


def probe_tcp(host, timeout=5):
    """Try a TCP connection to host:443. Return the IP used, or None."""
    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        timeout = 5.0
    for ip in resolve_ipv4(host):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect((ip, 443))
            return ip
        except Exception:
            continue
        finally:
            try:
                s.close()
            except Exception:
                pass
    return None


def _run(cmd, timeout=10):
    """Run a command. Return (rc, output) instead of raising."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as e:
        return 99, str(e)


def parse_vpngate_csv(text):
    """Pick the Korean servers from the public VPN Gate CSV, best score/speed first."""
    out = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("*vpn_servers"):
            continue
        if line.startswith("*"):
            line = line[1:]
        try:
            fields = next(csv.reader([line]))
        except Exception:
            continue
        if len(fields) < 15:
            continue
        if str(fields[6]).strip().upper() != "KR":
            continue
        cfg_b64 = str(fields[14]).strip()
        if not cfg_b64:
            continue
        try:
            cfg = base64.b64decode(cfg_b64 + "=" * (-len(cfg_b64) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if "remote " not in cfg or "BEGIN CERTIFICATE" not in cfg:
            continue
        remote_ip, remote_port, proto = "", "", ""
        for cl in cfg.splitlines():
            cl = cl.strip()
            if cl.startswith("remote "):
                parts = cl.split()
                if len(parts) >= 3:
                    remote_ip, remote_port = parts[1], parts[2]
            elif cl.startswith("proto "):
                proto = cl.split()[1]
        if not remote_ip:
            continue

        def _num(v):
            try:
                return int(str(v).strip())
            except (TypeError, ValueError):
                return 0

        out.append({
            "name": str(fields[0]).strip(),
            "ip": remote_ip,
            "listed_ip": str(fields[1]).strip(),
            "score": _num(fields[2]),
            "ping": _num(fields[3]),
            "speed": _num(fields[4]),
            "sessions": _num(fields[7]),
            "port": remote_port,
            "proto": proto,
            "cfg": cfg,
        })
    out.sort(key=lambda s: (s["score"], s["speed"]), reverse=True)
    return out


def tcp_probe(ip, port, timeout=0.9):
    """Seconds to open a TCP connection to ip:port, or None when it is dead."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(float(timeout))
    t0 = time.time()
    try:
        sock.connect((str(ip), int(port)))
        return round(time.time() - t0, 3)
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def probe_candidates(servers, timeout=0.9, workers=24):
    """TCP-answering servers first (fastest first), then udp, then the silent rest.

    Only tcp entries can be probed - a tcp connect to a udp-only port always
    fails - so udp entries keep their score order behind the probed ones.

    The tcp entries that did not answer are kept at the very back instead of
    being dropped: from a cloud runner a filtered port and a dead relay look the
    same, and when every fast candidate turns out to be unusable the pool still
    has to be deep enough to keep going.
    """
    from concurrent.futures import ThreadPoolExecutor
    tcp = [x for x in servers if str(x.get("proto") or "").lower() == "tcp"]
    udp = [x for x in servers if str(x.get("proto") or "").lower() != "tcp"]
    alive = []
    silent = []
    if tcp:
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            jobs = [(x, pool.submit(tcp_probe, x["ip"], x["port"], timeout)) for x in tcp]
            for server, job in jobs:
                try:
                    ms = job.result()
                except Exception:
                    ms = None
                if ms is not None:
                    alive.append((ms, server))
                else:
                    silent.append(server)
    alive.sort(key=lambda t: t[0])
    log("vpn probe: {0} of {1} tcp server(s) answered in {2}s ({3} silent, kept last)".format(
        len(alive), len(tcp), timeout, len(silent)), "INFO")
    ordered = [x for _, x in alive] + udp + silent
    for ms, server in alive[:8]:
        log("vpn probe ok {0}:{1} in {2}s".format(server["ip"], server["port"], ms), "DEBUG")
    return ordered


def parse_vpngate_json(text):
    """KR servers out of a json mirror (whatever key names it uses)."""
    try:
        rows = json.loads(text)
    except Exception:
        return []
    if isinstance(rows, dict):
        for key in ("data", "servers", "result", "list"):
            if isinstance(rows.get(key), list):
                rows = rows[key]
                break
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        low = {str(k).lower(): v for k, v in row.items()}
        country = str(low.get("countryshort") or low.get("country") or low.get("country_code") or "")
        if country and "kr" not in country.lower() and "korea" not in country.lower():
            continue
        cfg_b64 = ""
        for key, val in low.items():
            if "config" in key and isinstance(val, str) and len(val) > 100:
                cfg_b64 = val.strip()
                break
        if not cfg_b64:
            continue
        try:
            cfg = base64.b64decode(cfg_b64 + "=" * (-len(cfg_b64) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if "remote " not in cfg or "BEGIN CERTIFICATE" not in cfg:
            continue
        ip = str(low.get("ip") or low.get("ip_addr") or low.get("hostname") or "").strip()
        port = str(low.get("port") or "").strip()
        proto = ""
        for cl in cfg.splitlines():
            cl = cl.strip()
            if cl.startswith("remote ") and " " in cl:
                parts = cl.split()
                if len(parts) >= 3:
                    ip, port = parts[1], parts[2]
            elif cl.startswith("proto "):
                proto = cl.split()[1]
        if not ip or not port:
            continue
        try:
            score = int(str(low.get("score") or 0).strip() or 0)
        except (TypeError, ValueError):
            score = 0
        out.append({"name": str(low.get("name") or low.get("hostname") or ip),
                    "ip": ip, "listed_ip": ip, "score": score, "ping": 0,
                    "speed": 0, "sessions": 0, "port": port, "proto": proto, "cfg": cfg})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out


# Directives in a mirror-supplied .ovpn that can run code or take over
# the host when openvpn runs under sudo. The config comes from public
# mirrors, so it is untrusted input: strip these lines (outside inline
# <ca>/<cert>/<key> blocks) and also pass --script-security 0.
_OVPN_DANGEROUS = frozenset((
    "up", "down", "route-up", "route-down", "ipchange", "plugin",
    "script-security", "management", "management-client",
    "auth-user-pass-verify", "client-connect", "client-disconnect",
    "learn-address", "tls-verify", "setenv", "daemon", "log", "log-append",
    "status", "writepid", "cd", "chroot", "user", "group", "tmp-dir",
    "askpass", "auth-user-pass", "http-proxy", "socks-proxy",
    "route", "route-gateway", "redirect-gateway", "dhcp-option",
    "block-outside-dns", "register-dns",
))


def sanitize_ovpn_config(cfg):
    """Return the config with host-affecting directives removed."""
    out = []
    in_block = False
    removed = 0
    for line in str(cfg or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("<") and not stripped.startswith("</"):
            in_block = True
        elif stripped.startswith("</"):
            in_block = False
        if not in_block and stripped and not stripped.startswith(("#", ";")):
            directive = stripped.split(None, 1)[0].lower().lstrip("-")
            if directive in _OVPN_DANGEROUS:
                removed += 1
                continue
        out.append(line)
    if removed:
        log("ovpn config sanitized: {0} dangerous directive(s) removed".format(removed), "WARN")
    return "\n".join(out) + "\n"


class VpnBypass(object):
    """Fall back to a free VPN for the site host only, when direct access is blocked."""

    def __init__(self, watcher=None, verify=None):
        self.watcher = watcher
        # verify: callable proving HTTP-level access (e.g.
        # MegaboxClient.verify_access). Raises Blocked on a block /
        # challenge, ApiError on other failures. Injected by main() so
        # this class stays decoupled from the client. When None, only
        # the old TCP probe is available (not used by main()).
        self.verify = verify
        self.mode = "none"      # none / direct / vpn / failed
        self.ok = False
        self.detail = ""
        self.host = ""
        self.server = {}
        self.ip = ""
        self.target_ips = []
        self.dev = "tun"      # real device name (tun0) is read from the log after connecting
        self.openvpn = "openvpn"
        self.proc = None
        self.tmpdir = ""
        self.pidfile = ""
        self.logfile = ""
        self.console = ""
        self.deadline = time.time() + float(CONFIG.get("VPN_DEADLINE_SEC") or 330)
        self.on_ip_change = None
        self.attempts = []
        self.tried = set()     # server ips already attempted in this run

    # ---- used from outside ----
    def summary_text(self):
        if self.mode == "direct":
            return "direct access (no VPN)"
        if self.mode == "vpn":
            return "via VPN {0} ({1}:{2} {3}), telegram after the VPN ends".format(
                self.server.get("name"), self.server.get("ip"),
                self.server.get("port"), self.server.get("proto"))
        return "failed: {0}".format(self.detail or "unknown")

    def _verify_http(self):
        """(ok, blocked, reason): HTTP-level check via the injected callable."""
        if self.verify is None:
            return (True, False, "no verify callable; TCP probe only")
        try:
            self.verify()
            return (True, False, "")
        except Blocked as e:
            return (False, True, str(e))
        except ApiError as e:
            return (False, False, str(e))
        except Exception as e:
            return (False, False, "verify error: {0}".format(e))

    def prepare(self):
        """Try a direct connection first; bring up a VPN only when it is blocked."""
        hosts = vpn_hosts()
        self.host = hosts[0] if hosts else "www.megabox.co.kr"
        t = float(CONFIG["VPN_PREFLIGHT_TIMEOUT_SEC"])

        ip = probe_tcp(self.host, t)
        if ip and not CONFIG["VPN_FORCE"]:
            # TCP open is not enough: a WAF answers 403/challenge on an
            # open connection. Only a real API answer counts as direct.
            ok, blocked, why = self._verify_http()
            if ok:
                log("direct access OK ({0} -> {1}, API verified) - no VPN".format(
                    self.host, ip))
                self.mode, self.ok, self.detail = "direct", True, "direct access works"
                return True
            if not blocked:
                self.mode, self.detail = "failed", "direct API check failed: {0}".format(why)
                log(self.detail, "ERROR")
                return False
            log("direct access blocked at HTTP level ({0}) -> trying a free VPN".format(why),
                "WARN")
        elif ip:
            log("VPN_FORCE=1 - direct TCP works but checking through the VPN", "WARN")
        else:
            log("direct access failed ({0}:443, {1:.0f}s timeout) -> trying a free VPN".format(
                self.host, t), "WARN")

        if not CONFIG["VPN_ENABLED"]:
            self.mode, self.detail = "failed", "direct access blocked + VPN_ENABLED=0"
            log(self.detail, "ERROR")
            return False
        if not sys.platform.startswith("linux"):
            self.mode = "failed"
            self.detail = "the VPN fallback needs Linux (now {0})".format(sys.platform)
            log(self.detail, "ERROR")
            return False

        rc, out = _run(["sudo", "-n", "true"], timeout=10)
        if rc != 0:
            self.mode = "failed"
            self.detail = "passwordless sudo not available (rc={0})".format(rc)
            log(self.detail + ": " + out[:200], "ERROR")
            return False

        if not self.ensure_tools():
            return False

        ok = self._try_servers(hosts)
        if not ok and time.time() < self.deadline - 70:
            # A deep pool can still run dry (a whole snapshot can go stale at
            # once). One more read of the sources costs a few seconds and picks
            # up whatever relay appeared or moved since the first read.
            log("vpn pool exhausted -> reading the sources once more", "WARN")
            ok = self._try_servers(hosts)
        if not ok:
            self.mode = "failed"
            self.detail = "all {0} VPN server(s) failed".format(len(self.attempts))
            log(self.detail, "ERROR")
            return False
        return True

    def _try_servers(self, hosts):
        """Walk the merged KR pool fastest-first. True as soon as the site answers."""
        servers = self.fetch_servers()
        if not servers:
            self.mode = "failed"
            self.detail = "could not fetch any VPN Gate list"
            log(self.detail, "ERROR")
            return False

        for idx, s in enumerate(servers, 1):
            ip = str(s.get("ip") or "")
            tried_key = (ip, str(s.get("port") or ""), str(s.get("proto") or "").lower())
            if tried_key in self.tried:
                continue
            if time.time() > self.deadline:
                log("VPN setup budget ({0}s) reached after {1} attempt(s) -> stopping".format(
                    CONFIG["VPN_DEADLINE_SEC"], len(self.attempts)), "WARN")
                break
            self.tried.add(tried_key)
            left = len(servers) - idx + 1
            wait = float(CONFIG["VPN_CONNECT_WAIT_SEC"])
            if left > 20:
                # While the pool is still deep a hanging relay is not worth the
                # full wait: drop it and move on.
                wait = min(wait, float(CONFIG.get("VPN_CONNECT_FAST_WAIT_SEC") or wait))
            log("VPN server {0}/{1}: {2} ({3}:{4} {5}, score {6}, {7}Mbps, sessions {8}, "
                "{9:.0f}s of budget left)".format(
                    idx, len(servers), s["name"], ip, s["port"], s["proto"],
                    s["score"], s["speed"] // 1000000, s["sessions"],
                    max(0.0, self.deadline - time.time())))
            t0 = time.time()
            ok, why = self.connect(s, wait)
            self.attempts.append({"name": s["name"], "ip": ip, "ok": ok,
                                  "why": why, "seconds": round(time.time() - t0, 1)})
            if not ok:
                # A failed DNS lookup is our own resolver, not a dead relay.
                if "dns lookup failed" not in str(why).lower():
                    self._remember(s, False)
                log("  connect failed: {0} ({1:.1f}s)".format(why, time.time() - t0), "WARN")
                self.teardown()
                continue

            self._log_isolation()
            if probe_tcp(self.host, 6):
                # Pin first so the verify request itself uses the tunnel IP,
                # and reset the session for the new exit IP before verifying.
                if self.target_ips:
                    for h in hosts:
                        VPN_ROUTE_PIN[h] = self.target_ips[0]
                    socket.getaddrinfo = _pinned_getaddrinfo
                self._new_ip()
                ok, blocked, why = self._verify_http()
                if ok:
                    # Preferred only after HTTP proof, never on TCP alone.
                    self._remember(s, True)
                    self.mode, self.ok = "vpn", True
                    self.detail = "via {0} ({1})".format(s["name"], ip)
                    log("site reachable - VPN route API-verified ({0})".format(self.detail))
                    TELEGRAM_DEFERRED["active"] = True
                    return True
                if blocked:
                    # This exit IP is burned at the WAF: blacklist it and
                    # try the next server in the same run.
                    log("  VPN exit blocked at HTTP level ({0}) -> blacklist, next server".format(why),
                        "WARN")
                    self._remember(s, False)
                else:
                    log("  VPN API check failed ({0}) -> next server".format(why), "WARN")
                self.teardown()
                continue

            # The tunnel itself works but the site does not answer through it:
            # that is a site/side state, not a dead relay, so it is not
            # blacklisted - only skipped for the rest of this run.
            log("  tunnel is up but the site is unreachable -> next server", "WARN")
            self.teardown()
        return False

    # ---- tools ----
    def ensure_tools(self):
        found = shutil.which("openvpn")
        if not found:
            for p in ("/usr/sbin/openvpn", "/usr/bin/openvpn", "/sbin/openvpn"):
                if os.path.exists(p):
                    found = p
                    break
        if not found:
            log("openvpn missing -> installing it with apt-get", "INFO")
            t0 = time.time()
            # apt must fit inside the VPN deadline with room left to try
            # servers afterwards; the old 180+240s could eat the whole
            # 8-minute job before a single server was attempted.
            budget = max(30.0, self.deadline - time.time() - 90)
            rc, out = _run(["sudo", "-n", "apt-get", "update", "-qq"],
                           timeout=int(min(60, budget * 0.4)))
            if rc != 0:
                log("apt-get update failed (continuing): {0}".format(out[-300:]), "WARN")
            rc, out = _run(["sudo", "-n", "apt-get", "install", "-y", "-qq",
                            "--no-install-recommends", "openvpn"],
                           timeout=int(min(120, max(30.0, budget * 0.6))))
            for p in ("/usr/sbin/openvpn", "/usr/bin/openvpn", "/sbin/openvpn"):
                if os.path.exists(p):
                    found = p
                    break
            if not found:
                self.mode = "failed"
                self.detail = "openvpn install failed (rc={0})".format(rc)
                log(self.detail + ": " + out[-300:], "ERROR")
                return False
            log("openvpn installed ({0:.0f}s)".format(time.time() - t0))
        self.openvpn = found
        log("openvpn: {0}".format(self.openvpn))
        rc, out = _run([self.openvpn, "--version"], timeout=10)
        if out:
            log("openvpn version: {0}".format(" ".join(out.splitlines()[0].split())))

        if not os.path.exists("/dev/net/tun"):
            log("/dev/net/tun missing -> trying to create it", "WARN")
            _run(["sudo", "-n", "modprobe", "tun"], timeout=20)
            _run(["sudo", "-n", "mkdir", "-p", "/dev/net"], timeout=10)
            _run(["sudo", "-n", "mknod", "/dev/net/tun", "c", "10", "200"], timeout=10)
            _run(["sudo", "-n", "chmod", "666", "/dev/net/tun"], timeout=10)
        if not os.path.exists("/dev/net/tun"):
            self.mode = "failed"
            self.detail = "/dev/net/tun missing (TUN/TAP unavailable)"
            log(self.detail, "ERROR")
            return False
        return True

    def _urls(self):
        urls = [VPNGATE_API]
        urls += list(VPNGATE_MIRRORS)
        raw = str(CONFIG.get("VPN_MIRRORS") or "")
        urls += [x.strip() for x in raw.split(",") if x.strip()]
        return urls

    @staticmethod
    def _source_label(url):
        """Short but unique name for the log (owner/repo for github raw files)."""
        try:
            parts = url.split("/")
            host = parts[2]
        except Exception:
            return str(url)
        if host == "raw.githubusercontent.com" and len(parts) > 5:
            return parts[3] + "/" + parts[4]
        return host

    def _fetch_one(self, url):
        """KR servers out of one list source. Never raises, never fails the sweep."""
        try:
            r = requests.get(url, timeout=float(CONFIG.get("VPN_LIST_TIMEOUT_SEC") or 20),
                             headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            text = r.text
        except Exception as e:
            log("vpn list fetch failed ({0}): {1}".format(self._source_label(url), e), "WARN")
            return []
        out = parse_vpngate_csv(text) or parse_vpngate_json(text)
        if out:
            log("vpn list {0}: {1} KR server(s)".format(self._source_label(url), len(out)))
        else:
            log("vpn list {0}: no KR server".format(self._source_label(url)), "WARN")
        return out

    def fetch_lists(self):
        """Read every source at once and merge them into one Korean pool.

        The sources are different snapshots of one directory, so they overlap
        and each one also holds relays the others have dropped. Merging by ip
        (keeping the best score) is what makes the pool wide; the order inside
        the pool is then decided by the TCP probe, not by the score.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        urls = self._urls()
        groups = []
        # A slow mirror must not hold the whole pool hostage: collect
        # whatever answered inside the remaining VPN budget.
        remaining = max(5.0, self.deadline - time.time() - 60)
        pool = ThreadPoolExecutor(max_workers=max(1, min(8, len(urls))))
        try:
            futures = [pool.submit(self._fetch_one, url) for url in urls]
            try:
                for fut in as_completed(futures, timeout=remaining):
                    out = fut.result()
                    if out:
                        groups.append(out)
            except Exception:
                log("vpn list fetch cut at the time budget ({0}/{1} source(s) in)".format(
                    len(groups), len(urls)), "WARN")
        finally:
            pool.shutdown(wait=False)
        best = {}
        for group in groups:
            for s in group:
                ip = str(s.get("ip") or "")
                if not ip:
                    continue
                # Same relay over UDP and TCP are different chances to
                # connect; deduping by ip alone threw the TCP variant
                # away before it was ever tried.
                key = (ip, str(s.get("port") or ""), str(s.get("proto") or "").lower())
                cur = best.get(key)
                if cur is None or int(s.get("score") or 0) > int(cur.get("score") or 0):
                    best[key] = s
        merged = sorted(best.values(),
                        key=lambda s: (int(s.get("score") or 0), int(s.get("speed") or 0)),
                        reverse=True)
        log("vpn pool: {0} unique KR server(s) merged from {1}/{2} source(s)".format(
            len(merged), len(groups), len(urls)))
        return merged

    def fetch_servers(self):
        servers = self.fetch_lists()
        if not servers:
            return []
        n = max(1, int(CONFIG["VPN_MAX_SERVERS"]))
        _blacklist, preferred = self._memory()
        servers = self._apply_memory(servers)
        ordered = probe_candidates(servers,
                                   float(CONFIG.get("VPN_PROBE_TIMEOUT_SEC") or 0.9),
                                   int(CONFIG.get("VPN_PROBE_WORKERS") or 24))
        if preferred:
            first = [x for x in ordered if x.get("ip") == preferred]
            if first:
                ordered = first + [x for x in ordered if x.get("ip") != preferred]
                log("vpn pool: the last good server {0} goes first".format(preferred))
        log("VPN Gate KR pool: {0} server(s) to try (fastest first, cap {1})".format(
            len(ordered[:n]), n))
        return ordered[:n]

    # ---- blacklist / preferred server, kept in state.json ----
    def _memory(self):
        if self.watcher is None:
            return {}, ""
        return (dict(getattr(self.watcher, "vpn_blacklist", {}) or {}),
                str(getattr(self.watcher, "vpn_preferred_ip", "") or ""))

    def _apply_memory(self, servers):
        blacklist, preferred = self._memory()
        now = time.time()
        blacklist = {ip: float(exp or 0) for ip, exp in blacklist.items() if float(exp or 0) > now}
        if self.watcher is not None:
            self.watcher.vpn_blacklist = blacklist
        live = [x for x in servers if x.get("ip") not in blacklist]
        skipped = len(servers) - len(live)
        if skipped:
            log("vpn memory: {0} server(s) skipped (failed recently)".format(skipped))
        if preferred:
            first = [x for x in live if x.get("ip") == preferred]
            source = "preferred" if first else "preferred-not-listed"
            if first:
                log("vpn memory: trying the last good server {0} first".format(preferred))
                live = first + [x for x in live if x.get("ip") != preferred]
            else:
                log("vpn memory: last good server {0} is {1}".format(preferred, source), "WARN")
        return live

    def _new_ip(self):
        """A new tunnel IP gets a new http session and fresh cookies.

        Cookies issued for one address and then sent from another look like a
        hijacked session to a WAF, which can answer with a fake sold-out page.
        """
        if self.on_ip_change is None:
            return
        try:
            self.on_ip_change()
            log("vpn: new session for the new tunnel ip (cookies warmed again)")
        except Exception as e:
            log("vpn: session reset after the ip change failed ({0})".format(e), "WARN")

    def penalize_slow(self, reason):
        """Blacklist the current node when it answers, but too slowly."""
        ip = str((self.server or {}).get("ip") or "")
        log("slow vpn node {0}: {1}".format(ip or "-", reason), "WARN")
        if self.mode != "vpn" or not ip or self.watcher is None:
            return False
        ttl = float(CONFIG.get("VPN_BLACKLIST_HOURS") or 3) * 3600
        self.watcher.vpn_blacklist[ip] = time.time() + ttl
        if self.watcher.vpn_preferred_ip == ip:
            self.watcher.vpn_preferred_ip = ""
        if self.watcher.vpn_preferred_ip == ip:
            self.watcher.vpn_preferred_ip = ""
        self.watcher.save_state()
        log("vpn memory: {0} skipped for the next {1:.0f}h".format(
            ip, float(CONFIG.get("VPN_BLACKLIST_HOURS") or 3)))
        return True

    def _remember(self, server, ok):
        if self.watcher is None:
            return
        ip = str(server.get("ip") or "")
        if not ip:
            return
        if ok:
            self.watcher.vpn_preferred_ip = ip
            self.watcher.vpn_blacklist.pop(ip, None)
            return
        ttl = float(CONFIG.get("VPN_BLACKLIST_HOURS") or 3) * 3600
        self.watcher.vpn_blacklist[ip] = time.time() + ttl

    # ---- connect ----
    def connect(self, server, wait=None):
        ips = resolve_ipv4(self.host)
        if not ips:
            return False, "{0} DNS lookup failed".format(self.host)
        self.target_ips = ips
        if not self.tmpdir:
            self.tmpdir = tempfile.mkdtemp(prefix="songdo-dolby-vpn-")
        # The config file name carries a marker so teardown can pkill -f it reliably
        cfg_path = os.path.join(self.tmpdir, "songdo-dolby-vpn.ovpn")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(sanitize_ovpn_config(server["cfg"]))
        os.chmod(cfg_path, 0o600)
        self.pidfile = os.path.join(self.tmpdir, "openvpn.pid")
        self.console = os.path.join(self.tmpdir, "openvpn.console.log")
        self.logfile = self.console   # openvpn output goes to stdout
        console = self.console

        cmd = ["sudo", "-n", self.openvpn,
               "--config", cfg_path,
               "--dev", "tun",
               "--dev-type", "tun",
               # keep the default gateway; route only the IPs given with --route
               "--route-nopull",
               # mirror configs are untrusted: never run their scripts
               "--script-security", "0",
               # redirect-gateway / dhcp-option pushed by the server break with --route-nopull
               # ('Options error: ... cannot be used in this context ([PUSH-OPTIONS])')
               # and would reject even healthy servers, so ignore them at push time.
               "--pull-filter", "ignore", "redirect-gateway",
               "--pull-filter", "ignore", "dhcp-option",
               "--data-ciphers", "AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305:AES-128-CBC",
               "--data-ciphers-fallback", "AES-128-CBC",
               "--connect-timeout", "8",
               "--connect-retry-max", "1",
               "--auth-nocache",
               "--writepid", self.pidfile,
               "--verb", "4"]
        for ip in ips:
            cmd += ["--route", ip, "255.255.255.255"]

        log("openvpn start: {0}:{1} ({2}) - only site IP {3} through the tunnel".format(
            server["ip"], server["port"], server["proto"], ", ".join(ips)))
        log("  command: {0}".format(" ".join(cmd)), "DEBUG")
        try:
            with open(console, "w", encoding="utf-8") as c:
                self.proc = subprocess.Popen(cmd, stdout=c, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL)
        except Exception as e:
            return False, "openvpn start failed: {0}".format(e)

        ok, why = self._wait_connected(float(wait or CONFIG["VPN_CONNECT_WAIT_SEC"]))
        if not ok:
            self._dump_logs()
            return False, why

        # Find the tun device name actually opened (tun0 etc.)
        dev = ""
        try:
            with open(self.logfile, "r", encoding="utf-8", errors="replace") as f:
                mt = re.search(r"TUN/TAP device (\S+) opened", f.read())
                if mt:
                    dev = mt.group(1)
        except Exception:
            dev = ""
        if not dev:
            rc, out = _run(["ip", "-o", "link", "show", "type", "tun"], timeout=5)
            for line in out.splitlines():
                name = line.split(":")[1].strip() if ":" in line else ""
                if name and not name.startswith("@"):
                    dev = name
                    break
        self.dev = dev or "tun0"
        log("tun device: {0}".format(self.dev))

        # Check the routes really go through tun; add them directly if not
        for ip in ips:
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            if "dev {0}".format(self.dev) not in out:
                log("  route does not use the tunnel -> adding it: {0}/32".format(ip), "WARN")
                _run(["sudo", "-n", "ip", "route", "add", ip + "/32", "dev", self.dev], timeout=5)
        self.server = server
        self.ip = server["ip"]
        return True, ""

    def _wait_connected(self, timeout):
        done_mark = "Initialization Sequence Completed"
        bad_marks = ("Options error", "AUTH_FAILED", "Cannot open TUN/TAP",
                     "Exiting due to fatal error", "Cannot ioctl TUNSETIFF")
        end = time.time() + timeout
        while time.time() < end:
            txt = ""
            if os.path.exists(self.logfile):
                try:
                    with open(self.logfile, "r", encoding="utf-8", errors="replace") as f:
                        txt = f.read()
                except Exception:
                    txt = ""
            if done_mark in txt:
                return True, ""
            for bad in bad_marks:
                if bad in txt:
                    return False, bad + self._log_tail(txt)
            if self.proc is not None and self.proc.poll() is not None:
                return False, "openvpn exited (code {0}){1}".format(self.proc.returncode, self._log_tail(txt))
            time.sleep(0.5)
        return False, "no connect signal within {0:.0f}s".format(timeout) + self._log_tail(txt)

    @staticmethod
    def _log_tail(txt, lines=6):
        tail = [ln for ln in str(txt or "").splitlines() if ln.strip()][-lines:]
        return (" / " + " | ".join(tail)) if tail else ""

    def _dump_logs(self, lines=25):
        """Log why the connection failed (config/console log only, never the token)."""
        for label, path in (("openvpn output", self.console),):
            txt = ""
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except Exception:
                txt = ""
            tail = [ln for ln in txt.splitlines() if ln.strip()][-lines:]
            log("  {0}: {1}".format(label, " | ".join(tail) if tail else "(empty)"), "WARN")

    def _log_isolation(self):
        """Log that only the site host uses the VPN (telegram/default route do not)."""
        rc, out = _run(["ip", "-o", "link", "show"], timeout=5)
        dev_line = ""
        for line in out.splitlines():
            if self.dev in line:
                dev_line = line.strip()
                break
        log("tunnel device: {0}".format(dev_line or "(check failed)"))
        for ip in self.target_ips:
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            log("route {0} -> {1}".format(ip, " ".join(out.split())))
        rc, out = _run(["ip", "route", "show", "default"], timeout=5)
        log("default route (not via VPN): {0}".format(" | ".join(out.splitlines()) or "(none)"))
        tg_ips = resolve_ipv4("api.telegram.org")
        if tg_ips:
            rc, out = _run(["ip", "route", "get", tg_ips[0]], timeout=5)
            log("telegram route (not via VPN): {0}".format(" ".join(out.split())))

    def teardown(self):
        """Tear the VPN down for sure. Queued alerts go out after this, normal route."""
        TELEGRAM_DEFERRED["active"] = False
        VPN_ROUTE_PIN.clear()
        socket.getaddrinfo = _ORIG_GETADDRINFO
        if self.proc is not None:
            pid = ""
            try:
                with open(self.pidfile, "r", encoding="utf-8") as f:
                    pid = f.read().strip()
            except Exception:
                pid = ""
            if pid:
                _run(["sudo", "-n", "kill", "-TERM", pid], timeout=8)
            else:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
            end = time.time() + 8
            while time.time() < end and self.proc.poll() is None:
                time.sleep(0.3)
            if self.proc.poll() is None:
                if pid:
                    _run(["sudo", "-n", "kill", "-KILL", pid], timeout=8)
                try:
                    self.proc.kill()
                except Exception:
                    pass
            # Clean up any process left behind, using the marker
            _run(["sudo", "-n", "pkill", "-f", "songdo-dolby-vpn"], timeout=8)
            log("openvpn stopped (pid {0})".format(pid or "-"))
            self.proc = None
            self._new_ip()
        for ip in list(self.target_ips):
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            if "dev {0}".format(self.dev) in out:
                _run(["sudo", "-n", "ip", "route", "del", ip + "/32", "dev", self.dev], timeout=5)
        if self.tmpdir and os.path.isdir(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.tmpdir = ""


def flush_deferred_alerts(watcher=None):
    """After the VPN is down, send queued alerts over the normal route."""
    queue = TELEGRAM_DEFERRED["queue"]
    TELEGRAM_DEFERRED["active"] = False
    if not queue:
        return 0, 0
    log("VPN window closed -> sending {0} queued alert(s) over the normal route".format(len(queue)))
    sent = failed = 0
    for it in queue:
        ok = (telegram_send_photo(it["text"], it.get("photo"))
              if it.get("photo") else telegram_send(it["text"]))
        if ok:
            sent += 1
            if it.get("on_sent"):
                it["on_sent"]()
        else:
            failed += 1
            if watcher is not None and it.get("schdl_no"):
                # Roll back alerted AND alerted_at so the next run retries
                # instead of being suppressed by the re-alert cooldown.
                watcher.alerted[it["schdl_no"]] = set(it.get("before") or ())
                for key, old_ts in (it.get("alerted_at_before") or {}).items():
                    if old_ts:
                        watcher.alerted_at[key] = old_ts
                    else:
                        watcher.alerted_at.pop(key, None)
            if it.get("on_fail"):
                it["on_fail"]()
        time.sleep(0.5)
    queue[:] = []
    log("queued alerts: {0} sent / {1} failed".format(sent, failed))
    return sent, failed


def retry_pending_alerts(watcher):
    """Send the alerts a previous run could not deliver.

    Runs before the VPN comes up, while telegram is reachable over the
    plain route. A send that works drops the entry and marks its seats as
    alerted, so the sweep does not repeat the same message seconds later;
    one that fails again stays queued until it expires.
    """
    kept = watcher.prune_pending_alerts()
    if not kept:
        return 0, 0
    log("retrying {0} undelivered alert(s) from the last run".format(len(kept)))
    sent = failed = 0
    remaining = []
    for it in kept:
        photo = None
        if it.get("photo"):
            seats = it.get("seats") or []
            if seats and CONFIG.get("SEAT_MAP_IMAGE", True):
                photo = render_seat_map(
                    seats, it.get("meta") or {},
                    watcher.s_rows, watcher.s_seat_lo, watcher.s_seat_hi,
                    watcher.target_rows, watcher.target_seat_lo, watcher.target_seat_hi)
        ok = telegram_send_photo(it["text"], photo) if photo else telegram_send(it["text"])
        if ok:
            sent += 1
            watcher.mark_notice()
            seats = [(r, n) for r, n in (it.get("seat_names") or [])]
            if it.get("schdl_no") and seats:
                watcher.mark_alerted_at(str(it["schdl_no"]), seats)
            log("undelivered alert sent: {0}".format(it.get("label") or ""))
            urgent_seats = [(r, n) for r, n in (it.get("urgent_s_seats") or [])]
            if urgent_seats:
                watcher.start_urgent_alert(it.get("meta") or {}, urgent_seats)
        else:
            failed += 1
            remaining.append(it)
        time.sleep(0.5)
    watcher.pending_alerts = remaining
    watcher.save_state()
    log("undelivered alerts: {0} sent / {1} still queued".format(sent, failed))
    return sent, failed


def hc_ping():
    """One GET to the healthcheck url after a sweep that really finished.

    A dead man's switch: an external service expects this ping and warns
    when it stops coming. It must never touch the sweep's outcome, so every
    failure is only logged. By the time this runs the tunnel is down, so the
    request goes out over the plain route.
    """
    url = HC_PING_URL or str(CONFIG.get("HC_PING_URL") or "").strip()
    if not url:
        return False
    try:
        r = requests.get(url, timeout=5)
        log("healthcheck ping: HTTP {0}".format(getattr(r, "status_code", "?")))
        return 200 <= int(getattr(r, "status_code", 0)) < 400
    except Exception as e:
        log("healthcheck ping failed (ignored): {0}".format(e), "WARN")
        return False


# ======================================================================
# 7) main
# ======================================================================

def send_test_message():
    """Send the telegram connection test."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = ("✅ 메가박스 송도 돌비 알리미 연결 테스트\n\n"
            "{0}\n"
            "이 메시지가 보이면 텔레그램 설정이 정상입니다.").format(now)
    ok = telegram_send(text)
    if ok:
        log("test message sent. Check telegram.")
    else:
        log("test message failed. Check the README setup steps.", "ERROR")
    return ok


def main():
    parser = argparse.ArgumentParser(
        description="Auditorium seat monitor with telegram alerts")
    parser.add_argument("--test", action="store_true",
                        help="send a telegram test message and exit")
    parser.add_argument("--once", action="store_true",
                        help="run one sweep and exit (for cron/scheduler)")
    parser.add_argument("--dates", type=int, default=None,
                        help="dates per sweep (0=all, default from CONFIG)")
    args = parser.parse_args()

    load_env_file(ENV_FILE)
    apply_env_overrides()
    if args.dates is not None:
        CONFIG["DATES_PER_CYCLE"] = args.dates

    if args.test:
        send_test_message()
        return 0

    log("=" * 66)
    log("watch starting: DOLBY auditorium seat monitor")
    log("movie: {0} / branch {1} / auditorium {2}".format(
        CONFIG["MOVIE_KEYWORD"], CONFIG["BRCH_NO"], CONFIG["THEAB_KIND_CD"]))
    log("fingerprint: {0} UA / Chrome {1} (the OS this script runs on)".format(
        RUN_OS, chrome_major()))
    log("target seats: rows {0} {1}~{2} (★ rows {3} {4}~{5})".format(
        CONFIG["TARGET_ROWS"], CONFIG["TARGET_SEAT_MIN"], CONFIG["TARGET_SEAT_MAX"],
        CONFIG["PRIORITY_ROWS"], CONFIG["PRIORITY_SEAT_MIN"], CONFIG["PRIORITY_SEAT_MAX"]))
    log("time window: {0}~{1} start{2} / poll {3}~{4}s".format(
        fmt_hhmm(CONFIG["START_TIME_MIN"]), fmt_hhmm(CONFIG["START_TIME_MAX"]),
        " + late shows after midnight (24:30 etc.)" if CONFIG["INCLUDE_AFTER_MIDNIGHT"] else "",
        CONFIG["POLL_MIN_SEC"], CONFIG["POLL_MAX_SEC"]))
    log("alerts: re-alert of the same seat after {0} min / new-date notice {1} / "
        "failure alert after {2} failed sweep(s)".format(
            CONFIG["REALERT_MINUTES"], "on" if CONFIG.get("NOTIFY_NEW_DATE", True) else "off",
            CONFIG.get("FAIL_ALERT_AFTER", 2)))
    dpm = int(CONFIG["DATES_PER_CYCLE"])
    log("dates per sweep: {0}{1}".format(
        dpm if dpm > 0 else "all", "" if dpm > 0 else " (many requests)"))
    if not CONFIG["TELEGRAM_BOT_TOKEN"] or not CONFIG["TELEGRAM_CHAT_ID"]:
        log("telegram token/chat_id are empty! alerts go to the console only.", "WARN")

    client = MegaboxClient()
    watcher = Watcher(client)
    watcher.load_state()
    telegram_ok = telegram_check_cached(watcher)
    # ---- read-only commands this cloud copy can answer on its own ----
    # Runs before the VPN goes up (plain route) and does not touch the sweep.
    if telegram_ok:
        answer_telegram_commands(watcher)
    # Urgent repeats due since the last run (acks above already applied).
    # No-op while URGENT_ACK_ENABLED is off.
    watcher.service_urgent_alerts()
    # ---- alerts the last run could not deliver (before the VPN goes up) ----
    if telegram_ok and watcher.pending_alerts:
        retry_pending_alerts(watcher)

    sweep_ok = False

    # ---- site access (free VPN fallback only when blocked) ----
    bypass = VpnBypass(watcher, verify=client.verify_access)
    client.vpn = bypass
    client.http_cache = watcher.http_cache
    bypass.on_ip_change = client.reset_session
    try:
        bypass.prepare()
        if not bypass.ok:
            log("site unavailable: {0}".format(bypass.detail), "ERROR")
            gh_annotate("site access failed + VPN fallback failed: {0}".format(bypass.detail))
            gh_summary("### sweep failed\n\n- network: {0}\n".format(bypass.summary_text()))
            watcher.note_scan_failure(bypass.detail or "site unreachable")
            return 2

        # Resolve the movie code
        for attempt in range(3):
            try:
                watcher.movie_no = client.resolve_movie_no(datetime.now().strftime("%Y%m%d"))
                watcher.movie_no_saved_at = time.time()
                break
            except ApiError as e:
                client.backoff("movie code lookup failed: {0}".format(e),
                               block=isinstance(e, Blocked))
                time.sleep(4)
        else:
            log("could not resolve the movie code. Check the network/settings.", "ERROR")
            gh_annotate("Movie code could not be resolved (check MOVIE_KEYWORD).")
            watcher.note_scan_failure("영화 코드를 찾지 못했습니다 ({0})".format(CONFIG["MOVIE_KEYWORD"]))
            return 1

        log("watch started (Ctrl+C to stop)")
        if args.once:
            log("--once mode: one sweep, then exit.")
        first_sweep = True
        while True:
            did_work = False
            try:
                if not client.ok():
                    if args.once:
                        log("server is blocking requests -> skipping this sweep.", "ERROR")
                        return 2
                    time.sleep(min(30, max(1, client.cooldown_until - time.time())))
                    continue
                try:
                    did_work = watcher.cycle(is_first_sweep=first_sweep)
                    first_sweep = False
                except ApiError as e:
                    client.backoff(str(e), block=isinstance(e, Blocked))
                except requests.RequestException as e:
                    client.backoff("network error: {0}".format(e))
                except Exception as e:
                    log("unexpected error: {0}".format(e), "ERROR")
                    log(traceback.format_exc(), "ERROR")
                    client.backoff("internal error")

                if args.once:
                    watcher.save_state()
                    st = watcher.stats
                    gh_summary(
                        "### sweep result\n\n"
                        "- network: {6}\n"
                        "- checked: dates {0} / showtimes {1}\n"
                        "- showtimes with a target seat {2} / alerts sent {3} / failed {4}\n"
                        "- telegram: {5}".format(
                            st["dates"], st["showtimes"], st["found"],
                            st["sent"], st["failed"],
                            "ok" if telegram_ok else "**check the token/settings (see the bot check above)**",
                            bypass.summary_text()))
                    if not did_work:
                        log("--once: the sweep did not complete (server error/blocked).", "ERROR")
                        watcher.note_scan_failure("점검이 한 날짜도 끝내지 못했습니다")
                        return 2
                    watcher.note_scan_success()
                    sweep_ok = True
                    log("--once: swept once, exiting")
                    return 0

                # Continuous mode only: while an urgent episode is active,
                # poll for its ack and service repeats each cycle instead
                # of only at process start. --once returned above already.
                if watcher.has_active_urgent():
                    answer_telegram_commands(watcher)
                    watcher.service_urgent_alerts()
                wait = random.uniform(CONFIG["POLL_MIN_SEC"], CONFIG["POLL_MAX_SEC"])
                if client.fail_count:
                    wait = max(wait, client.cooldown_until - time.time())
                time.sleep(max(1.0, wait))
            except KeyboardInterrupt:
                log("interrupted (Ctrl+C). Stopping the watch.")
                return 0
    finally:
        # Keep the VPN window and the telegram window fully separate:
        #   1) take the VPN tunnel down completely first
        #   2) only then send queued alerts over the normal route
        bypass.teardown()
        flush_deferred_alerts(watcher)
        # Episodes opened by the flush already sent their first round in
        # on_sent; this only sends rounds that fell due during the sweep.
        watcher.service_urgent_alerts()
        watcher.save_state()
        # 3) the dead man's switch, plain route, never affects the exit code
        if sweep_ok:
            hc_ping()


if __name__ == "__main__":
    sys.exit(main())
