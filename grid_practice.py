#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Grid practice: one pass over a 2D grid, formatted and remembered
================================================================

- The grid is described by data, not by code: which grid, which rows and which
  numbers of interest live in CONFIG at the top of this file.
- Two stages: a light count first, the full grid only when the count moved.
- Anything new in the watched block is written out once (and, when a target is
  configured, sent to one chat). Nothing is repeated.

See README.md for usage.

Run:
    python <this file> --test     send a connection test and exit
    python <this file> --once     one pass, then exit
    python <this file>            loop (Ctrl+C to stop)

Scheduled notes
    - The token and chat id are never stored in the repo; Actions Secrets
      provide them as TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID. Every packed
      string needs PACK_KEY, also a secret.
    - Memory between runs (already seen cells, previous counts) lives in
      state.json, which the workflow restores with actions/cache.
    - In --once mode a pass that ends on a server error exits with code 2.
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

# Packed labels: the axis, subject and host names this tool sends are kept as
# blobs here and rebuilt at import (see textcodec.py).
import textcodec
from textcodec import decode as _t
from textcodec import has_key as has_pack_key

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
    # (GitHub Actions Secrets) or a local .env file fill them in. TELEGRAM_CHAT_ID
    # may hold several ids separated by commas; every alert goes to all of them.
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_CHAT_ID": "",

    # ---------- provider / title ----------
    "TARGET_NO": "4062",            # branch (provider) number
    "TARGET_NAME": _t("ZzJkK7inEsQBKAOb5jsWB/XhQELk+5vv/ZpwmVHFUtfpmqAj4yY7oQoLzDnix6o="),       # display name: the tag that opens every alert
    # The fast-link page of that provider. The link in an alert opens it on
    # the branch itself (base + targetNo=TARGET_NO), never on the main page.
    "TARGET_LINK_BASE": _t("ZzKtM2A9BBXyYvhDIgAcumK4EMXSfKZb/zJdgLsDPHuJ4lZxsz7eJAAhRggbVCEuh0vtCWqBLAevsA2aRHr0H+cpeRx1+jaVPw=="),
    "ALERT_NAME": "모니터 알리미",   # name shown in alert titles; the axis itself comes from the source
    "GROUP_KIND_CODE": "DBC",       # group type code sent with every request
    "GROUP_NAME_KEYWORD": os.environ.get("GROUP_NAME_KEYWORD", _t("ZzIqwR9yeiXyLQ9msxKgigrzpkegoBQzEj8VOK9cRvsJFN+1Ik2R")),  # only sessions whose group name has this
    "TITLE_KEYWORD": os.environ.get("TITLE_KEYWORD", _t("ZzIyG2Fw6DLKx2dmyoAtP1HzczU3kqp+Wtfm/SPkggG/cOe+8a5lH/2FDv9Hrtw=")),  # subject keyword -> subject code
    "TITLE_NO": "",               # empty = resolve automatically; may be set directly

    # ---------- session start filter ----------
    "START_TIME_MIN": "1100",     # only sessions starting at or after 11:00
    "START_TIME_MAX": "2359",     # up to 23:59
    "INCLUDE_AFTER_MIDNIGHT": True,   # True = also watch late shows after midnight (24:30)
    "ENTRY_CLOSE_MINUTES": 20,      # ignore a session that starts inside this window (min)
    "SOFT_DEADLINE_SEC": 120,         # stop a sweep this long after it started, finish next run

    # ---------- target slots ----------
    # Slot names as the source prints them (e.g. H14 -> row H, number 14)
    "TARGET_ROWS": "FGHIJK",      # rows to watch
    "TARGET_SLOT_MIN": 10,        # first slot number to watch
    "TARGET_SLOT_MAX": 16,        # last slot number to watch
    "PRIORITY_ROWS": "HIJ",       # ★ highest priority (dead centre) rows
    "PRIORITY_SLOT_MIN": 11,      # ★ first priority slot number
    "PRIORITY_SLOT_MAX": 14,      # ★ last priority slot number
    "TOP_TIER_ROWS": "HIJ",        # 🏅 top tier (the very centre of the block)
    "TOP_TIER_SLOT_MIN": 12,
    "TOP_TIER_SLOT_MAX": 14,
    "EXCLUDE_SLOT_CLASS": ["DISABLED_CLS"],   # excluded classes (accessible slots etc.)

    # ---------- polling / server protection ----------
    "POLL_MIN_SEC": 45,           # stage 1 minimum interval (sec)
    "POLL_MAX_SEC": 75,           # stage 1 maximum interval (sec)
    "DATES_PER_CYCLE": 2,         # dates per sweep (0 = all open dates; more requests)
    "MIN_API_GAP_SEC": 2.5,       # minimum gap between API calls (sec)
    "API_GAP_JITTER": 0.6,        # random extra wait on top of the gap (0.6 = up to +60%)
    "API_GAP_EXTRA_MIN": 0.2,     # human-like extra delay between calls (sec)
    "API_GAP_EXTRA_MAX": 0.6,     #   ... up to this
    "DEEP_SCAN_MINUTES": 25,      # full grid scan of every session (min), unchanged or not
    "ALERT_ON_FIRST_SCAN": "priority",  # first sweep alert: all / priority / none
    "DATES_REFRESH_MINUTES": 10,  # how often to look for newly opened dates (min)
    "SCHEDULE_CACHE_SEC": 20,     # reuse an identical schedule answer inside one run
    "TELEGRAM_CHECK_HOURS": 6,    # getMe at most this often (cached in state.json)
    "TITLE_NO_TTL_HOURS": 24,     # a stored title code older than this is re-resolved
    "HTTP_TIMEOUT_SEC": 15,       # request timeout
    "LATENCY_WARN_SEC": 4,        # a 200 that takes longer than this is a slow node
    "LATENCY_LIMIT": 5,           # this many slow answers in a row -> blacklist the node
    "BACKOFF_BASE_SEC": 60,       # first backoff on 403/429/5xx (sec)
    "BACKOFF_MAX_SEC": 900,       # maximum backoff (sec)

    # ---------- alerts ----------
    "REALERT_MINUTES": 45,        # the same slot is not alerted again inside this window (min)
    "PENDING_ALERTS_MAX": 10,     # undelivered alerts kept for the next run to retry
    "PENDING_ALERT_TTL_MIN": 15,  # ... and dropped once they are this old (min)
    "NOTIFY_NEW_DATE": True,      # send one short notice when a new play date opens
    "HEARTBEAT_HOURS": 12,        # quiet proof-of-life message when nothing was sent for this long
    "GRID_IMAGE": True,       # draw the grid and send it with the alert (sendPhoto)
    "FAIL_ALERT_AFTER": 3,        # consecutive blocked/unknown sweeps before the self-alert
    "FAIL_ALERT_COOLDOWN_HOURS": 6,   # do not repeat that self-alert inside this window
    "SCHEMA_CANARY_ENABLED": True,    # warn when the api answer shape drifts
    "SCHEMA_ALERT_COOLDOWN_HOURS": 6, # one drift alert per signature in this window

    # ---------- urgent ack alert (top-tier slots only, off by default) ----------
    # When enabled, a newly appeared top-tier slot also opens an urgent
    # episode: a short telegram message with an ACK button (or reply
    # "/ack <id>", or "/ack" for all) repeats until it is acknowledged,
    # the send cap is hit, or it expires - whichever comes first. The
    # normal slot alert above is unchanged and always goes out first.
    # Repeats are serviced at the start of a run (after the ack pass) and
    # after the deferred-alert flush, so the effective repeat cadence in
    # --once mode is the scheduler cadence, not this interval alone.
    "URGENT_ACK_ENABLED": False,      # master switch; False = feature fully off
    "URGENT_ACK_REPEAT_MINUTES": 5,   # minimum gap between urgent repeats (min)
    "URGENT_ACK_MAX_SENDS": 6,        # total urgent sends per episode, first included
    "URGENT_ACK_TTL_MINUTES": 60,     # episode expiry; also capped at session start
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

    # ---------- second source: one dated slate of fixed sessions ----------
    # A different provider's public schedule answer, read once per run next
    # to the sweep above. Its host only answers from a domestic address, so
    # it rides the same tunnel (see VPN_HOSTS). Only a grown free count is
    # news here - a cancelled link - never the first sighting.
    "SECOND_ENABLED": True,
    "SECOND_API_URL": _t("ZzKVpC4EsB7Dxw41joWZQ+ee3PBgXM8rYcbjmTPQ3XmXArq5YqWkNK0fGWPQb+N/wVvk2D3XMJ25K3vfAlp2FQEoqLK/bFvseab9Dst0eY+Q"),
    "SECOND_ORIGIN": _t("ZzL7GtGyzkhmeECboYL0NZftpSA356nfGP3WMi3v/HYSf/aUTLNvjegEPRg34UicbyFY"),
    "SECOND_HOST": _t("ZzJ4QxPtGn3d1APEnmBMd1BS/4dZzOaEaVf0uyMLxogo+kGgWqoPSBqzGg=="),          # host pinned to the tunnel address
    "SECOND_COMPANY_CODE": "A420",
    "SECOND_SITE_NO": "0013",
    "SECOND_SCOPE_CODE": "08",
    "SECOND_TITLE_NO": "30001790",
    "SECOND_FRAME_NO": "018",          # only this group of the site
    "SECOND_DATE": "20261217",           # the one day watched (YYYYMMDD)
    "SECOND_TIMES": "10:05,13:10,16:15,19:20",   # the slate, 'HH:MM'
    "SECOND_LABEL": _t("ZzLH6Myw+40krfIcuTQZrIiaJpubPIjAGiCvpwHz5cmseut9+XYr0k60LKq7"),          # shown in the alert
    "SECOND_LINK_URL": _t("ZzKLsU6twYCfziSqzjpYp+QzvdVv9stj7aLeCCvlb1X6F9+UQpv5AYHPzGxImM30GmiQ9Qf95uq3DBP7uMVWDqgGyocQvuQkOOw65zxR2LJaR7jT"),
    "SECOND_PAGE_URL": _t("ZzKA6IkLcz/uosYoi9Y8tbAuTLKy3RTk2WxzYCc/jid08wBZokAhfxLoWyiqi0Avt1baDLc/VI5FGPiv/2Fo/P03"),   # Referer
    "SECOND_LAST_DATE": "20261217",       # the check stops the day after this
    "SECOND_TIMEOUT_SEC": 20,
    "SECOND_MIN_GAP_SEC": 120,            # floor between two reads in one process
    "SECOND_NOTIFY_NEW_DATE": True,       # one notice when a later date opens
    # New-date probing only ever announces these titles (comma list).
    # This group is watched for one title only; the watch below on the other
    # branch keeps both titles.
    "SECOND_NEW_DATE_TITLES": "듄",
    "SECOND_NEW_DATE_EXTRA_TITLE_NOS": "",  # extra subject numbers to probe
    "SECOND_NEW_DATE_LOOKAHEAD_DAYS": 14, # later dates probed for an opening
    "SECOND_NEW_DATE_GAP_SEC": 1800,      # floor between new-date probes
    "SECOND_NEW_DATE_UNTIL_DAYS": 14,     # keep probing this long past the slate
    # ---- what a session must reach before it is news ----
    # A few cells here are never really taken: the wheelchair spaces stay free
    # in every session, and 16:15 also keeps releasing the corner cell B41.
    # A free count below its own floor is therefore not a cancellation - it is
    # the same cell coming back - so it is ignored, even after a higher count
    # came and went. Format: 'HH:MM=free,HH:MM=free'.
    "SECOND_MIN_FREE": "10:05=7,13:10=7,16:15=8,19:20=7",
    "SECOND_MIN_FREE_DEFAULT": 7,         # for a time not named above (0 = no floor)
    # ---- cell map of one session (the picture that goes with an alert) ----
    # Read from the same site while the tunnel is up. It is the endpoint the
    # cell-selection page itself calls, so it may insist on a signed-in
    # session (a custNo); the first run says which it is and the verdict is
    # kept in state.json for a day. Nothing is guessed: without an answer the
    # alert stays the plain cell count.
    "SECOND_CELL_URL": _t("ZzIwfNppnTjMmOxFgYZmxoRqfEEbdZQNoDwVr150DD9X37r9FUXAkpbYKAo4oVJTGcAI7ecVT2wbJ6PZ3kqNZ+PByTVUix9IjdJIFnFfkZZFfu8="),
    "SECOND_CELLMAP": True,               # probe it, and use it once it answers
    "SECOND_CELL_AREA": "001",           # the area the cell page asks for
    "SECOND_CELL_CUSGD": "01",          # customer grade the cell page sends
    "SECOND_CELL_PROBE_HOURS": 24,        # how often an unavailable answer is re-checked
    "SECOND_GRID_IMAGE": True,            # draw the group and send it with the alert
    "SECOND_TARGET_ROWS": "GHIJKL",      # central block rows (the picture's green)
    "SECOND_TOP_ROWS": "HIJ",            # the very centre rows (gold)
    "SECOND_BAND": 6,                     # cells either side of a row's centre = the block
    "SECOND_TOP_BAND": 2,                 # cells either side of the centre in the top rows

    # ---------- extra session elsewhere: one branch, one date, one time ----------
    # Watched beside the sweep on the same source, at another branch and for
    # another title. Only a grown free count is news (a cancelled link);
    # the first read only records it. On a growth the grid is read once so the
    # message can name the free slots of the central block, best row first.
    "PINNED_ENABLED": True,
    "PINNED_TARGET_NO": "1351",
    "PINNED_GROUP_KEYWORD": _t("ZzIbh3Fh+LhcN+Sl9yQCOFVAJgBHy4vYcNf6/+nInRfuv6X5r9en"),       # only this group of the branch
    "PINNED_TITLE_KEYWORD": "듄",        # only sessions of this title
    "PINNED_DATE": "20261217",            # the one day watched (YYYYMMDD)
    "PINNED_TIMES": "15:35",              # the slate, 'HH:MM'
    "PINNED_LABEL": _t("ZzKQCVILTG8qbxWpiUeNbczNoOVBLDtuUbWd6D0hj2UWvtDY6a4Z79ySD0CmvgZ3ki2D"),          # shown in the alert
    "PINNED_LINK_URL": _t("ZzI/KoO1Hq8RLs1gmDRHoq9+B4VVe7D2fPJrDuBxu6BWm1OgitEYiO/Hentsn0K8kkipX0+06Fn1ATlDATyKHPKcGjRiedSMKSXD6rksUtv2IGhPAw=="),
    "PINNED_LAST_DATE": "20261217",       # the check stops the day after this
    "PINNED_BLOCK_ROWS": "GHIJKLMN",      # the central block that counts
    "PINNED_BEST_ROWS": "M",              # the row the user wants most
    "PINNED_BEST_SLOT_MIN": 11,
    "PINNED_BEST_SLOT_MAX": 15,
    "PINNED_SLOT_DETAIL": True,           # read the grid for free slot names
    "PINNED_BLOCK_SLOT_MIN": 9,           # central columns of the block (picture's green)
    "PINNED_BLOCK_SLOT_MAX": 16,
    "PINNED_GRID_IMAGE": True,            # draw the group and send it with the alert
    "PINNED_SHAPE_PROBE_HOURS": 24,       # how often the group's shape is read and logged
    "PINNED_MIN_GAP_SEC": 120,            # floor between two reads in one process
    "PINNED_NOTIFY_NEW_DATE": True,       # one notice when a later date opens
    # New-date probing announces only these titles (comma list); the dated
    # cancellation watch above keeps its own single title keyword.
    "PINNED_NEW_DATE_TITLES": _t("ZzJB2ct4d5radpCtAXnAGJFoiFpSzk1e+lScB9aT3gFgRy6tc+jcBIM0gbmQcwzTd88x"),
    "PINNED_NEW_DATE_GAP_SEC": 300,       # floor between new-date probes
    "PINNED_NEW_DATE_UNTIL_DAYS": 14,     # keep probing this long past the slate

    # ---------- another branch, same title: one more premium group ----------
    # The sweep's own title and window at a second branch, in the user's chat
    # only. One date list per run, then every open date's sessions; a session's
    # grid is read only when its free count grows, so the alert can name the
    # free central slots and draw the group. The block and the top tier come
    # from the group's own numbering (the middle rows, the middle cells of each
    # row), never from a guess about where that room puts them.
    "SW_ENABLED": True,
    "SW_TARGET_NO": "0052",              # the branch's own number, the site's branch page
    "SW_LABEL": _t("ZzKtytqaeRjEmqCIqo1mQpVUpF8tCcMD0tmRSsHE7wC62aPGjojCOLQnB9xWg0M8"),
    "SW_GROUP_KEYWORD": _t("ZzLQQXGXzNFDSH7k7E9bbGA1oQgfn4BQhRbaiE84l5GiDfBhnPw0"),
    "SW_TITLE_KEYWORD": os.environ.get("SW_TITLE_KEYWORD", _t("ZzJ/dNhzuTvYSbD9Y5PkLNJA+pZV36DPE72gekJBNRRm7N3/Msdk7j0qCjTMLd4=")),
    "SW_BLOCK_BAND": 6,                # cells either side of a row's centre = the block
    "SW_TOP_BAND": 2,                  # ... and of the top tier
    "SW_MID_ROWS": 2,                  # rows either side of the middle row in the block
    "SW_TOP_ROWS": 1,                  # rows either side of it in the top tier
    "SW_GRID_IMAGE": True,             # draw the group and send it with the alert
    "SW_DATES_PER_RUN": 0,             # open dates per run (0 = all)
    "SW_MIN_GAP_SEC": 120,             # floor between two reads in one process
    "SW_SHAPE_PROBE_HOURS": 24,        # how often the group's shape is read and logged
    # One date the user is waiting for gets its own loud treatment: the alert's
    # first line and the picture's front bar name that date, so it cannot be
    # read as another day or another source. Empty = no day singled out.
    "SW_HOT_DATE": "20261222",
    "SW_HOT_BRANCH": _t("ZzKXkD5VhtBjcuYcyoy7PJvHAYzMqNfofHxAt3K9U3NfVf7EVYSJWZ6YGzPRtM90IpHLZJvHmm/t/Uc03g=="),   # what the loud line calls the branch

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
    # hosts sent through the tunnel (their IPs only); the first one is the
    # primary the access check runs against, the rest are routed alongside it
    "VPN_HOSTS": os.environ.get("VPN_HOSTS", _t("ZzKJqSrU4aACf4ZHekDnc6gndTIJm0sV9t/XbLj8q1h/dkmAoWmUgknjL5M9nYr6QSKiNa8x/awgOsncPQ==")),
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

BASE_URL = _t("ZzLR3H0nKj38NEIVQH107hErmOMU3DYT3F+979Ccq46rJNKipCozjyI7P4sjhPDUqiIxCgL8e6UkYhI=")
API_SCHEDULE = _t("ZzINwUoNuSiS3llFCZl9P4YMtze0aR/IJr0ntlVIlOvFoQhj+m52cg1opo8d+kFCyW7PJzwct/ObxfORGmG11qq/fnmYVfxcTZc=")
API_SLOTMAP = _t("ZzJNwkzc5L90zROsj9CN9AJ2PH4mMy1exVjseRIOOY7dKmaZa8YeuT7qsT2t0DYrhrv2DoAFuivgZUD2Lx221TjZ2xRAog==")


def alert_name():
    """Name used in alert titles; keep it generic (the axis comes from the session)."""
    return str(CONFIG.get("ALERT_NAME") or "알리미")


def axis_tag(key="main"):
    """'[label] ' - which source an alert is about, at the very top.

    Each watch names itself from the label it already carries: the sweep's
    branch name, the second source's label, the pinned session's label.
    """
    if key == "second":
        label = str(CONFIG.get("SECOND_LABEL") or "")
    elif key == "pinned":
        label = str(CONFIG.get("PINNED_LABEL") or "")
    elif key == _t("ZzJCPRM6kGbvfgcAC1gbIbnBzCsxf+kYOqrLPPJ3+0RFzPG/Z7VM"):
        label = str(CONFIG.get("SW_LABEL") or "")
    else:
        label = str(CONFIG.get("TARGET_NAME") or "")
    label = label.strip()
    return "[{0}] ".format(label) if label else ""


def branch_link_url(target_no=None, base=""):
    """The provider's fast-link page opened on one branch.

    A link that lands on the main page costs the reader two more taps in the
    seconds that decide whether the cell is still there, so every alert links
    straight at the branch. ``target_no`` defaults to the sweep's own branch.
    """
    root = str(base or CONFIG.get("TARGET_LINK_BASE") or "").strip()
    if target_no is None:
        target_no = CONFIG.get("TARGET_NO")
    no = str(target_no or "").strip()
    if not root:
        return ""
    return "{0}?{1}{2}".format(root, _t("ZzLP66HgmMIDv4WNgITbdtfDq1mi5gLQK7P1uptWCPlob1AHGmG/SGE="), no) if no else root


# The picture's font carries no Korean glyphs, so the cell map is marked in
# Latin letters (the message above it carries the Korean name).
AXIS_ASCII = {"main": _t("ZzIrFWZ0QJMUZ1vKr/+IcUgYUB5Yeczdy6x9ErumywL2lWwOygztO2S5EVb5jqIjCGuVarI="),
               "second": _t("ZzI5o/jpbsC7dqbtrb4L6sDtqGu8BlWV5sm4fAF99e+NmqyqXyx4cPy7AEjA1Q=="),
               "pinned": _t("ZzI3zIVrtJIyLzwWlTM0Ca43eVkRNgKOUdNzjGXn+zf9uWlnQ0PXl8vuJB0VK4lB7EAk"),
               _t("ZzJNcCMHOCWCCkaBoxaOifdGwS9kspKlwDEbgo+kJ8ozBIQOPQJ/"): _t("ZzJ7M6/DDM98bAu/Bd1+U/iPXUbXN9nJxMkyoH6MK5raPBJ9IaLy9UvCtLRUXssgyA4I4KQPQw==")}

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
# runners are Linux, a Windows host reports Windows - and nothing else about
# the browser (family, version) is invented.
RUN_OS = platform.system() or "Linux"

# UA platform token and the sec-ch-ua-platform value each OS sends.
OS_UA_PLATFORM = {
    "Linux": ("X11; Linux x86_64", '"Linux"'),
    "Windows": ("Windows NT 10.0; Win64; x64", '"Windows"'),
    "Darwin": ("Macintosh; Intel Mac OS X 10_15_7", '"macOS"'),
}

# Chrome version used when curl_cffi is absent (plain path only).
DEFAULT_CHROME_MAJOR = "154"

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


# The rest of a Chrome's fetch metadata, as a script on the site's own page
# sends it: a request that carries the client hints but none of these is a
# shape no browser produces, and a WAF scores the whole set together.
FETCH_XHR = {
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}

# The same metadata for a page load (the warm-up GET that collects cookies).
FETCH_NAV = {
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
}


def browser_fetch_headers(origin, referer, accept=None):
    """Headers for one page-side fetch, consistent with the UA sent on top.

    The client hints follow from the same Chrome version as the user agent,
    so the version in sec-ch-ua and the one in the UA can never disagree.
    """
    headers = {
        "Accept": accept or "application/json, text/plain, */*",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        "Origin": str(origin or "").rstrip("/"),
        "Referer": str(referer or ""),
        "User-Agent": chrome_ua(),
    }
    headers.update(chrome_hints())
    headers.update(FETCH_XHR)
    return headers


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


# The console of a scheduled run in a public repository is readable by anyone,
# so detail lines stay out of it there and the remaining lines carry no words
# from the data (Korean runs become dots). CI_LOG_VERBOSE=1 turns it back on.
CI_QUIET = (os.environ.get("GITHUB_ACTIONS") == "true"
            and not os.environ.get("CI_LOG_VERBOSE", "").strip())
HANGUL = re.compile("[\uac00-\ud7a3]+")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*\.(?:co\.kr|kr|com|net|org|do)")


def log(msg, tag="INFO"):
    if CI_QUIET:
        if tag in ("INFO", "DEBUG"):
            return
        msg = str(msg)
        for value in sorted(textcodec.OPENED, key=len, reverse=True):
            if len(value) > 2 and value in msg:
                msg = msg.replace(value, "***")
        msg = HOST.sub("***", msg)
        msg = HANGUL.sub("..", msg)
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
# (subject list -> schedule page -> grid). Core watch
# fields: restCellCnt and playSchdlNo (schedule), cellStatCd (grid).
# Pure checks only - they never raise and never block the sweep; a drift
# is reported through ProviderClient._canary / Watcher.note_schema_drift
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
    forms = data.get(_t("ZzLeO2XzKie02TWml5IsBxyPzdt8OUl6ZMwFdD0KXP7H0xRJJqiT6VQ0D4BCCjs="))
    if first:
        titles = data.get(_t("ZzJmDPskndUPASC4hbbA6WATBfinSG2RI2/PQLvGIYsGjKgMZn5s5Mx0FQ=="))
        if titles is None and forms is None:
            issues.append("subjectList and subjectFormList both missing")
        elif titles is not None and not isinstance(titles, list):
            issues.append("subjectList is {0}, expected list".format(_schema_type(titles)))
        elif isinstance(titles, list):
            _schema_check_items(issues, _t("ZzJmDPskndUPASC4hbbA6WATBfinSG2RI2/PQLvGIYsGjKgMZn5s5Mx0FQ=="), titles,
                                {_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="): "present"})
    if forms is not None and not isinstance(forms, list):
        issues.append("subjectFormList is {0}, expected list".format(_schema_type(forms)))
    elif isinstance(forms, list):
        _schema_check_items(issues, _t("ZzLeO2XzKie02TWml5IsBxyPzdt8OUl6ZMwFdD0KXP7H0xRJJqiT6VQ0D4BCCjs="), forms, {
            "playSchdlNo": "present", "playDe": "present",
            "playStartTime": "present", _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"): "number",
            _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="): "number"})
    elif not first:
        issues.append("subjectFormList missing")
    dates = data.get(_t("ZzLDtIYhdtsaij+NMIY26lPPVp/sgsaO46zwAaxHBxFQolcnyCmboXONRnavYruzig=="))
    if dates is not None:
        if not isinstance(dates, list):
            issues.append("subjectFormDeList is {0}, expected list".format(
                _schema_type(dates)))
        else:
            _schema_check_items(issues, _t("ZzLDtIYhdtsaij+NMIY26lPPVp/sgsaO46zwAaxHBxFQolcnyCmboXONRnavYruzig=="), dates,
                                {"playDe": "present", "formAt": "present"})
    clock = data.get("crtPlayTimeMap")
    if clock is not None and not isinstance(clock, dict):
        issues.append("crtPlayTimeMap is {0}, expected object".format(
            _schema_type(clock)))
    return issues


def schema_issues_grid(data):
    """Drift in a grid answer ([] = shape matches the golden fixture)."""
    if not isinstance(data, dict):
        return ["grid answer is {0}, expected object".format(_schema_type(data))]
    slots = data.get(_t("ZzImhiy+W+pKTdkFbxZ6Wk0R3ZA6B1auy8Xw8PpHQKqL9/jseu1WNr/CuF9Mjg=="))
    if slots is None:
        return ["cellListSD01 missing"]
    if not isinstance(slots, list):
        return ["cellListSD01 is {0}, expected list".format(_schema_type(slots))]
    issues = []
    _schema_check_items(issues, _t("ZzImhiy+W+pKTdkFbxZ6Wk0R3ZA6B1auy8Xw8PpHQKqL9/jseu1WNr/CuF9Mjg=="), slots, {
        "rowNm": "present", _t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw=="): "number", _t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64="): "present"})
    return issues


# ======================================================================
# 3) provider client
# ======================================================================

class ApiError(Exception):
    """A request failed: network error, block, rate limit or a broken payload."""


class Blocked(ApiError):
    """The site answered with a block / rate limit / challenge page."""


class NotModified(Exception):
    """304: the answer is unchanged, the previous one still holds."""


class GridUnavailable(ApiError):
    """The grid came back empty/partial: retry later, never treat as 'no slot'."""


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


class ProviderClient(object):
    def __init__(self):
        self.tls_disabled = False
        self.s, self.impersonated = new_http_session()
        # One user agent for the whole session: changing it per request is itself
        # a bot signal. A new session picks a new one.
        self.session_ua, self.session_hints = random.choice(ua_profiles())
        self.s.headers.update(self._default_headers())
        self._last_call = 0.0
        self._warmed = False
        self._warmed_once = False
        self.cooldown_until = 0.0
        self.cooldown_is_block = False
        self.fail_count = 0
        self.retry_after = 0.0
        self.ua_index = 0
        self.slow_calls = 0
        self.vpn = None
        self.http_cache = {}      # request key -> {"etag": ..., "last_modified": ...}
        self._schedule_cache = {}  # (play_de, title_no, first) -> (epoch, raw answer)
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
            "Referer": BASE_URL + _t("ZzK//Hcm/dlbrLBxjsXIvsj5dc4+tVNq8tdhlkW3B0o9oQXiG+4FcfuQBxNIg1mCCr9PLwozE+FDwzxDRFwUI1vGaA=="),
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/json; charset=UTF-8",
        }
        headers.update(FETCH_XHR)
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

        The entry iframe is the page that issues these requests, so opening it
        (and the entry page around it) once per run looks like a visitor who
        arrived through the site instead of a bare API client.
        """
        if self._warmed:
            return
        # One page is enough to collect cookies and look like a visitor;
        # the second page is only a fallback when the first one fails.
        # (Every reset_session re-warms, and a VPN run resets per server,
        # so the second GET was paid again and again.)
        for i, path in enumerate((_t("ZzK//Hcm/dlbrLBxjsXIvsj5dc4+tVNq8tdhlkW3B0o9oQXiG+4FcfuQBxNIg1mCCr9PLwozE+FDwzxDRFwUI1vGaA=="),
                                  _t("ZzI+R0lHIH1HYLIilCMto5yGiTNWtqu/UNh6WV5xa9gB5H2L0RO91GMy"))):
            try:
                self._pace()
                timeout = 8 if self.impersonated else CONFIG["HTTP_TIMEOUT_SEC"]
                # A page load, not an XHR: the fetch metadata says so, and only
                # the first one in a session can come from nowhere.
                nav = dict(FETCH_NAV)
                if i or self._warmed_once:
                    nav["Sec-Fetch-Site"] = "same-origin"
                r = self.s.get(BASE_URL + path, timeout=timeout, headers=nav)
                if getattr(r, "status_code", 200) < 400:
                    self._warmed_once = True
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
        known = (_t("ZzLeO2XzKie02TWml5IsBxyPzdt8OUl6ZMwFdD0KXP7H0xRJJqiT6VQ0D4BCCjs="), _t("ZzLDtIYhdtsaij+NMIY26lPPVp/sgsaO46zwAaxHBxFQolcnyCmboXONRnavYruzig=="), _t("ZzJmDPskndUPASC4hbbA6WATBfinSG2RI2/PQLvGIYsGjKgMZn5s5Mx0FQ=="), _t("ZzImhiy+W+pKTdkFbxZ6Wk0R3ZA6B1auy8Xw8PpHQKqL9/jseu1WNr/CuF9Mjg=="),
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
        self._warmed_once = False

    def ok(self):
        return time.time() >= self.cooldown_until

    def backoff(self, why, block=None):
        """Wait longer after a failure, and remember why.

        ``block`` separates a real block (403/429/challenge, or the server
        sent Retry-After) from an internal failure such as an unresolved
        title code. Only a block is worth carrying into the next run: a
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

    # ---- stage 1: sessions + remaining slots ----
    def _schedule_payload(self, play_de, title_no, first=False, branch=None):
        """Payload of the entry page schedule call.

        The DBC keys narrow the answer to the premium group(s) of the branch,
        the same way the entry page sends them; ``first`` asks for the date
        list together with the sessions. ``branch`` reads another branch than
        the one being swept (an extra session elsewhere); None means this
        sweep's own branch.
        """
        kind = str(CONFIG["GROUP_KIND_CODE"] or "").upper()
        return {
            "playDe": play_de,
            _t("ZzJjWRKK5199FuV6W7369hnVK1Iruj5WYq/OiMLyBpH4E61uMyT11fE2"): str(title_no or ""),
            _t("ZzI93aKktoGKbqDJ4IteNJo0pKm6G8uVjHdvnco5ISoSXp7UqOEsPsp790S89uE="): "1",
            _t("ZzKYOrVD6xzac21lvgiVkgLpptxuglp6SFdqI3ZoR/NxVy7NA2Fd/wk="): str(branch or CONFIG["TARGET_NO"]),
            "areaCd1": kind,
            "theabKindCd1": kind,
            "spclbYn1": "Y",
            _t("ZzI0HnYr0kolH0stPg5YzbTsZeNU9oc6+fyUZTv605EPoOcmihT0d4Mm"): kind,
            "first": "Y" if first else "N",
        }

    def _schedule_data(self, play_de, title_no, first=False, branch=None):
        """Raw schedule answer, reused for SCHEDULE_CACHE_SEC inside one run.

        verify_access, resolve_title_no, refresh_dates and a sweep ask the
        same question back to back inside one run, so an identical answer
        is reused for a few seconds instead of paid again (slot counts are
        seconds old at most, and any session/IP change clears the cache).
        The whole answer is cached, never a parsed slice: a first=Y call
        fills the branch title list (subjectList) and the open dates but no
        subjectFormList, and resolve_title_no has to see subjectList.
        """
        key = (str(play_de), str(title_no or ""), bool(first),
               str(branch or CONFIG["TARGET_NO"]))
        ttl = float(CONFIG.get("SCHEDULE_CACHE_SEC") or 0)
        if ttl > 0:
            hit = self._schedule_cache.get(key)
            if hit and (time.time() - hit[0]) < ttl:
                return hit[1]
        data = self._post(API_SCHEDULE, self._schedule_payload(play_de, title_no, first, branch))
        if not isinstance(data, dict):
            # Not the object this api returns: an api/parser change, not an
            # empty schedule. Never cache or parse it as "no sessions".
            self._canary("schedule", schema_issues_schedule(data, first))
            raise ApiError("schedule payload changed (not a json object)")
        self._canary("schedule", schema_issues_schedule(data, first))
        if ttl > 0:
            self._schedule_cache[key] = (time.time(), data)
        return data

    def schedule(self, play_de, title_no, first=False, branch=None):
        """(sessions, open dates, server clock map) of one date."""
        data = self._schedule_data(play_de, title_no, first, branch)
        forms = data.get(_t("ZzLeO2XzKie02TWml5IsBxyPzdt8OUl6ZMwFdD0KXP7H0xRJJqiT6VQ0D4BCCjs="))
        if not first and forms is None:
            # The answer came back without the expected list: an api/parser change,
            # not a group without sessions. Never let that read as "nothing open".
            raise ApiError("schedule payload changed (no subjectFormList)")
        open_dates = [x.get("playDe") for x in (data.get(_t("ZzLDtIYhdtsaij+NMIY26lPPVp/sgsaO46zwAaxHBxFQolcnyCmboXONRnavYruzig==")) or [])
                      if x.get("formAt") == "Y" and x.get("playDe")]
        server_time = data.get("crtPlayTimeMap") or {}
        return list(forms or []), list(open_dates), dict(server_time)

    def premium_schedule(self, play_de, first=False, branch=None):
        """Schedule of the premium group(s) alone: no title filter needed."""
        return self.schedule(play_de, "", first, branch)

    def verify_access(self):
        """HTTP-level proof the site answers us (not just TCP 443 open).

        A WAF can accept the TCP connection and still answer 403 / a
        challenge page, so probe_tcp alone must never count as success.
        Raises Blocked on a block/challenge, ApiError on other failures.
        """
        today = datetime.now().strftime("%Y%m%d")
        self.schedule(today, "", first=True)
        return True

    # ---- stage 2: grid ----
    def slots(self, play_schdl_no, rest_hint=0, total_hint=0, branch=None):
        """Slot map of one session.

        An empty (or clearly partial) map while slots are still on sale is a
        broken answer, not a group without slots: raise GridUnavailable so the
        caller retries instead of forgetting the slots it already knew about.
        """
        payload = {"playSchdlNo": play_schdl_no,
                   _t("ZzIL02AVi4qI11Vt7Px4OKsviYZ79sviAuIfQKdZQSETDBL1gGwM3Q=="): str(branch or CONFIG["TARGET_NO"])}
        try:
            data = self._post(API_SLOTMAP, payload, cache_key="slot:" + str(play_schdl_no))
        except NotModified:
            # Same grid as last time: nothing to parse, nothing to alert.
            log("grid not modified (304) for {0}".format(play_schdl_no), "DEBUG")
            return None
        self._canary("grid", schema_issues_grid(data))
        slots = data.get(_t("ZzImhiy+W+pKTdkFbxZ6Wk0R3ZA6B1auy8Xw8PpHQKqL9/jseu1WNr/CuF9Mjg==")) or []
        try:
            rest = int(rest_hint or 0)
        except (TypeError, ValueError):
            rest = 0
        try:
            total = int(total_hint or 0)
        except (TypeError, ValueError):
            total = 0
        log("grid: {0} entries for a {1}-slot group (remaining {2})".format(
            len(slots), total or "?", rest), "INFO")
        if rest > 0 and not slots:
            raise GridUnavailable("empty grid ({0} slot(s) still on sale)".format(rest))
        if total > 0 and 0 < len(slots) < max(10, total * 0.05):
            raise GridUnavailable(
                "partial grid ({0} entries for a {1}-slot group)".format(len(slots), total))
        return slots

    # ---- resolve the title code ----
    @staticmethod
    def _find_title_no(data, keyword):
        """First title code whose title contains the keyword (subjectList / sessions)."""
        for key in (_t("ZzJmDPskndUPASC4hbbA6WATBfinSG2RI2/PQLvGIYsGjKgMZn5s5Mx0FQ=="), _t("ZzLeO2XzKie02TWml5IsBxyPzdt8OUl6ZMwFdD0KXP7H0xRJJqiT6VQ0D4BCCjs=")):
            for m in (data.get(key) or []):
                name = html.unescape(str(m.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or m.get(_t("ZzJ50kE1c890KPnoHOSxNqUgVcSq/xM8j7Smrjz4Ms4iv2cRXyanSJt+mcwO")) or ""))
                if keyword and keyword in name:
                    no = m.get(_t("ZzIz8ypwFLazc11fE21mbhvV9Qb04FCM6y6OCp849hUR20QmUWZ0vcI=")) or m.get(_t("ZzIESTm1OHtT8WC48jjpRRedclENIF88jbC2VRfVcu1XDBo2fwgwx/3THftN"))
                    if no:
                        log("title code: {0} ({1})".format(name, no))
                        return str(no)
        return ""

    def resolve_title_no(self, play_de):
        """Find the title code by keyword; never let this stop the watch."""
        if CONFIG["TITLE_NO"]:
            return str(CONFIG["TITLE_NO"])
        keyword = CONFIG["TITLE_KEYWORD"]

        # 1) the title list of the branch for today (as before). The raw
        #    answer is read, not schedule()'s parsed tuple: with first=Y the
        #    server fills the branch title list as subjectList and returns no
        #    subjectFormList, so the parsed form of that answer is always
        #    empty. It is the same request verify_access has just made, so
        #    the schedule cache hands it over rather than paying a second
        #    call.
        open_dates = []
        try:
            data = self._schedule_data(play_de, "", first=True)
            open_dates = [str(x.get("playDe")) for x in (data.get(_t("ZzLDtIYhdtsaij+NMIY26lPPVp/sgsaO46zwAaxHBxFQolcnyCmboXONRnavYruzig==")) or [])
                          if x.get("formAt") == "Y" and x.get("playDe")]
            no = self._find_title_no(data, keyword)
            if no:
                return no
        except ApiError as e:
            log("title list read failed: {0}".format(e), "WARN")

        # 2) the premium group schedule of the source, subject filter off:
        #    still lists the subject's sessions (and their subjectNo) when the
        #    title list above does not carry it any more. The dates the
        #    server just reported as bookable go first: a title that plays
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
                log("premium calendar read failed ({0}): {1}".format(fmt_de(de), e), "WARN")
                continue
            for item in items:
                name = html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or item.get(_t("ZzJ50kE1c890KPnoHOSxNqUgVcSq/xM8j7Smrjz4Ms4iv2cRXyanSJt+mcwO")) or ""))
                if keyword and keyword in name:
                    no = item.get(_t("ZzIz8ypwFLazc11fE21mbhvV9Qb04FCM6y6OCp849hUR20QmUWZ0vcI=")) or item.get(_t("ZzIESTm1OHtT8WC48jjpRRedclENIF88jbC2VRfVcu1XDBo2fwgwx/3THftN"))
                    if no:
                        log("title code from the premium schedule: {0} ({1})".format(name, no))
                        return str(no)
        raise ApiError("title '{0}' not found in the provider schedule.".format(keyword))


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


def telegram_chat_ids():
    """Every alert target, in the order the secret lists them.

    TELEGRAM_CHAT_ID holds one id (as before) or several separated by
    commas (a private chat and a group channel), so one alert can reach
    everyone watching it. Ids never appear in the log: the run log of a
    public repository is public.
    """
    raw = CONFIG.get("TELEGRAM_CHAT_ID", "")
    parts = [str(x) for x in raw] if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
    out = []
    for part in parts:
        chat_id = str(part).strip()
        if chat_id and chat_id not in out:
            out.append(chat_id)
    return out


def private_chat_ids():
    """The user's own chats: every target that is not a channel or a group.

    A channel/group id is negative. The sweep's own source alerts (and the
    second branch's) go to the positive ids only, while the two extra watches
    still reach everyone the secret lists.
    """
    return [chat_id for chat_id in telegram_chat_ids()
            if not chat_id.startswith("-")]


def _telegram_targets(chats=None):
    """The ids one send goes to: the given ones, otherwise every configured id."""
    if chats is None:
        return telegram_chat_ids()
    out = []
    for chat in chats:
        chat_id = str(chat or "").strip()
        if chat_id and chat_id not in out:
            out.append(chat_id)
    return out


def telegram_check():
    """Check the bot token is alive. The token value itself is never printed."""
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_ids = telegram_chat_ids()
    if not token or not chat_ids:
        log("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are empty -> cannot send alerts.", "ERROR")
        gh_annotate("Telegram secrets (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) are empty.")
        return False
    try:
        r = requests.get("https://api.telegram.org/bot{0}/getMe".format(token), timeout=15)
        j = r.json()
        if j.get("ok"):
            bot = j.get("result") or {}
            log("telegram bot OK: @{0} ({1}) / {2} target(s)".format(
                bot.get("username"), bot.get("first_name"), len(chat_ids)))
            return True
        log("telegram bot check failed: HTTP {0} {1} / token {2} chars (expected 46)".format(
            r.status_code, j.get("description"), len(token)), "ERROR")
        gh_annotate("Telegram bot token rejected ({0}). Check the secret TELEGRAM_BOT_TOKEN."
                    .format(j.get("description")))
        return False
    except Exception as e:
        log("telegram bot check exception: {0}".format(e), "WARN")
        return False


def _telegram_send_one(url, chat_id, text, reply_markup=None):
    """One sendMessage to one chat. True when telegram took it."""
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


def telegram_send(text, reply_markup=None, chats=None):
    """Send to every target in turn; one target failing never stops the rest.

    Returns True when at least one chat took the message, so a run that
    reached the private chat is not queued again just because the group
    channel refused it.
    """
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN", "") or "").strip()
    targets = _telegram_targets(chats)
    if not token or not targets:
        log("telegram token/chat_id not set -> alert not sent.\n"
            "        (text)\n" + text, "ERROR")
        gh_annotate("Telegram secrets are empty, so the alert was not sent.")
        return False
    url = "https://api.telegram.org/bot{0}/sendMessage".format(token)
    sent = 0
    for index, chat_id in enumerate(targets, 1):
        if _telegram_send_one(url, chat_id, text, reply_markup):
            sent += 1
        elif len(targets) > 1:
            log("telegram: target {0}/{1} did not take the message".format(
                index, len(targets)), "WARN")
    return sent > 0


SLOT_BG = (17, 20, 24)
SLOT_TAKEN = (43, 47, 54)
SLOT_OPEN = (63, 85, 102)
SLOT_TARGET = (53, 240, 107)
SLOT_TOP = (255, 195, 0)
# A cell that just came free (a cancellation) is painted in this one colour
# and nothing else uses it, so it cannot be confused with a quiet free cell.
SLOT_NEW = (255, 59, 92)          # #FF3B5C
SLOT_NEW_EDGE = (255, 255, 255)   # a white ring keeps the red square crisp
# The front bar of a group drawn for the one date the user is waiting for.
SLOT_HOT_FRONT = (147, 51, 234)   # #9333EA, a violet no other picture uses
SLOT_FRONT = (30, 39, 51)
TEXT_DIM = (140, 150, 160)
TEXT_BRIGHT = (235, 240, 245)


def new_cell_keys(new_cells):
    """{(row, no)} of the cells that just came free.

    Takes cell names ("S12", the form the alerts carry) or (row, no) pairs;
    anything unreadable is dropped rather than guessed at.
    """
    keys = set()
    for item in new_cells or ():
        if isinstance(item, (tuple, list)) and len(item) == 2:
            row = str(item[0] or "").strip().upper()
            no = _status_int(item[1])
            if row and no and no > 0:
                keys.add((row, no))
            continue
        name = str(item or "").strip().upper()
        head = name.rstrip("0123456789")
        no = _status_int(name[len(head):]) if head and len(head) < len(name) else None
        if not head or not no or no <= 0:
            continue
        keys.add((head, no))
    return keys


def _slot_font(size):
    try:
        from PIL import ImageFont
        return ImageFont.load_default(size=size)
    except Exception:
        from PIL import ImageFont
        return ImageFont.load_default()


def render_grid(slots, meta, s_rows, s_lo, s_hi, t_rows, t_lo, t_hi,
                s_cells=None, t_cells=None, axis="", new_cells=None, front=None):
    """Dark grid PNG (bytes) of one session, or None when Pillow is missing.

    Colours: taken = dark grey, open = dim steel, target zone = bright green,
    top tier = gold, and a cell that just came free = vivid red with a white
    ring ("NEW" in the legend). Labels stay ASCII so the picture renders on any
    runner font.

    Zones are either rectangles (rows + a slot range, the sweep's own shape)
    or explicit cells (s_cells / t_cells), for a group whose centre is not the
    same column in every row. The axis is written inside the front bar, so
    one look at the picture says which source it is; "front" paints that bar
    in another colour for the one session the alert is loud about.

    new_cells names the cells that just opened (cell names or (row, no)
    pairs). A cell that is no longer on sale is not painted red: the picture
    only ever calls a cell new while it can still be bought.
    """
    try:
        from PIL import Image, ImageDraw
    except Exception as e:  # Pillow missing: the alert goes out as text
        log("grid image skipped ({0})".format(e), "WARN")
        return None

    cells = {}
    rows = []
    max_no = 0
    for x in slots or []:
        row = str(x.get("rowNm") or "").strip().upper()
        try:
            no = int(x.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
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
    front_h = 40
    top = pad + front_h + 22             # front bar + slot numbers
    height = top + len(rows) * pitch + 56

    # Cells that are new AND still free right now: those are the ones drawn
    # red, and the legend only carries the NEW key when there is one.
    new_keys = new_cell_keys(new_cells)
    new_keys = set(k for k in new_keys
                   if k in cells and cells[k].get(_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")) == "GERN_SELL")
    items = [("Top", SLOT_TOP), ("Target", SLOT_TARGET),
             ("Open", SLOT_OPEN), ("Taken", SLOT_TAKEN)]
    if new_keys:
        items.insert(0, ("NEW", SLOT_NEW))
    play_de = str(meta.get("playDe") or "")
    date_txt = "{0}/{1}".format(play_de[4:6], play_de[6:8]) if len(play_de) == 8 else play_de
    stamp_txt = "{0}  {1}".format(fmt_hhmm(meta.get("playStartTime")), date_txt)
    # A narrow group would push the legend into the stamp: widen the picture
    # instead of letting the two overlap.
    legend_w = sum(22 + len(label) * 7 for label, _ in items)
    needed = left + legend_w + 16 + len(stamp_txt) * 7 + pad
    width = max(width, needed)

    img = Image.new("RGB", (width, height), SLOT_BG)
    d = ImageDraw.Draw(img)
    small = _slot_font(11)

    # front bar of the group
    d.rounded_rectangle([left, pad, width - pad, pad + front_h - 8], radius=6,
                        fill=front or SLOT_FRONT,
                        outline=SLOT_NEW_EDGE if front else None,
                        width=1 if front else 0)
    if axis:
        d.text((left + 8, pad + front_h / 2 - 12), str(axis).upper(),
               font=_slot_font(11 if not front else 12), fill=TEXT_BRIGHT, anchor="lm")
    d.text(((left + width - pad) / 2, pad + front_h / 2 - 12), "FRONT",
           font=_slot_font(13), fill=TEXT_BRIGHT if front else TEXT_DIM, anchor="mm")

    # slot numbers along the top, every 5th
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
            slot = cells.get((row, no))
            if slot is None:
                d.rounded_rectangle(box, radius=2, fill=SLOT_BG)
                continue
            available = slot.get(_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")) == "GERN_SELL"
            key = (row, no)
            is_new = bool(available and key in new_keys)
            if not available:
                fill = SLOT_TAKEN
            elif is_new:
                fill = SLOT_NEW
            elif (s_cells is not None and key in s_cells) \
                    or (s_cells is None and in_s_row and s_lo <= no <= s_hi):
                fill = SLOT_TOP
            elif (t_cells is not None and key in t_cells) \
                    or (t_cells is None and in_t_row and t_lo <= no <= t_hi):
                fill = SLOT_TARGET
            else:
                fill = SLOT_OPEN
            d.rounded_rectangle(box, radius=2, fill=fill)
            if is_new:
                # a thin white edge: the red square stays solid, and the
                # ring keeps it crisp against the dark grid
                d.rectangle([x, y, x + cell * scale - 1, y + cell * scale - 1],
                            outline=SLOT_NEW_EDGE, width=1)

    # legend (NEW first: the news the picture is sent for)
    ly = height - 34
    lx = left
    for label, color in items:
        d.rounded_rectangle([lx, ly, lx + 12, ly + 12], radius=2, fill=color)
        d.text((lx + 17, ly + 6), label, font=small, fill=TEXT_DIM, anchor="lm")
        lx += 22 + len(label) * 7
    # ASCII only: the runner may carry no Korean font for the picture
    d.text((width - pad, ly + 6), stamp_txt,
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


def _telegram_photo_one(url, chat_id, text, photo):
    """One sendPhoto to one chat. (taken, reason) - never raises."""
    files = {"photo": ("grid.png", photo, "image/png")}
    try:
        r = requests.post(url, timeout=25,
                          data={"chat_id": chat_id, "caption": text},
                          files=files)
        body = r.json()
        if body.get("ok"):
            return True, ""
        if r.status_code == 429:
            wait = _telegram_retry_after(body)
            if wait:
                log("telegram 429 on sendPhoto: waiting {0}s".format(wait), "WARN")
                time.sleep(wait)
                body = requests.post(url, timeout=25,
                                     data={"chat_id": chat_id, "caption": text},
                                     files=files).json()
                if body.get("ok"):
                    return True, ""
        return False, str(body.get("description") or "")
    except Exception as e:
        return False, str(e)


def telegram_send_photo(caption, photo, chats=None):
    """sendPhoto to every target; text on its own to any chat the picture missed."""
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN", "") or "").strip()
    targets = _telegram_targets(chats)
    if not token or not targets or not photo:
        return False
    url = "https://api.telegram.org/bot{0}/sendPhoto".format(token)
    text = caption if len(caption) <= 1024 else caption[:1000].rstrip() + "\n…"
    taken = 0
    missed = []
    for index, chat_id in enumerate(targets, 1):
        ok, reason = _telegram_photo_one(url, chat_id, text, photo)
        if ok:
            taken += 1
            continue
        missed.append(chat_id)
        log("telegram sendPhoto failed on target {0}/{1}: {2}".format(
            index, len(targets), reason or "?"), "WARN")
    # The picture did not reach every target: those chats get the caption as
    # plain text, so nobody is left out and nobody gets the message twice.
    text_taken = False
    if missed:
        text_taken = telegram_send(caption, chats=missed)
    return bool(taken or text_taken)


def deliver_alert(text, schdl_no="", before=None, photo=None,
                  on_sent=None, on_fail=None, alerted_at_before=None, chats=None):
    """Send now, or hold while the VPN tunnel is up and send after it ends.

    Returns "sent", "queued" or "failed". Callers must not consume
    cooldowns / notice timestamps for a "queued" alert: on_sent runs only
    once the message is really delivered (immediately, or from
    flush_deferred_alerts), on_fail runs if delivery ultimately fails.
    "chats" names the targets of this one alert (None = every configured id).
    """
    targets = _telegram_targets(chats)
    if TELEGRAM_DEFERRED["active"]:
        TELEGRAM_DEFERRED["queue"].append({
            "text": text,
            "schdl_no": str(schdl_no or ""),
            "before": set(before or ()),
            "photo": photo,
            "chats": list(targets),
            "on_sent": on_sent,
            "on_fail": on_fail,
            "alerted_at_before": dict(alerted_at_before or {}),
        })
        return "queued"
    ok = telegram_send_photo(text, photo, chats=targets) if photo \
        else telegram_send(text, chats=targets)
    if ok:
        if on_sent:
            on_sent()
        return "sent"
    if on_fail:
        on_fail()
    return "failed"


# ----------------------------------------------------------------------
# urgent ack alert channels (top-tier slots only; see CONFIG URGENT_ACK_*)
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
    return ("[URGENT] top-tier slot open: {0}\n"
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
            or not telegram_chat_ids():
        return False    # no telegram configured; other channels may still work
    markup = {"inline_keyboard": [[
        {"text": "ACK", "callback_data": "ack:" + str(entry.get("id") or "")}]]}
    return telegram_send(urgent_text(entry), reply_markup=markup,
                         chats=private_chat_ids())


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
        "title": "top-tier slot open",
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
    headers = {"Title": "top-tier slot open", "Priority": "urgent",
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
# The local agent is off and the cloud sweep runs every few minutes, so a
# single getUpdates (timeout 0) per run gives "is it alive, which mode is it
# in" an answer without the local agent. Nothing here touches the watch: no
# setting is changed, no slot is booked, and every failure stays inside this
# pass.
#
# The local agent reads the same bot token with a long poll. While it runs it
# collects commands first, so this pass sees only what nobody claimed;
# it answers the few commands below and confirms the rest unread.

# Commands answered here: /mode, /ping (or the Korean name of the mode) ->
# mode line, /status -> every watched axis and the cells it last reported,
# /help -> help, /ack [id] -> stop urgent repeats.
# The ACK inline button on an urgent message arrives as a callback_query
# and is handled the same way. Nothing else is answered.
TELEGRAM_COMMAND_REPLIES = {
    "/mode": "status",
    "mode": "status",
    "현재모드": "status",
    "/status": "sources",
    "status": "sources",
    "상태": "sources",
    "/ping": "status",
    "ping": "status",
    "핑": "status",
    "/help": "help",
    "help": "help",
    "/start": "help",
}

TELEGRAM_COMMAND_MAX_AGE_SEC = 3600   # a command older than this is not answered
TELEGRAM_COMMAND_MAX_REPLIES = 3      # replies per run at most

TELEGRAM_MODE_TEXT = "\U0001F422 현재 [일반 모드] 가동 중 (로컬 에이전트 꺼짐 · 클라우드 5분 감시)"

# The '/' menu Telegram itself shows (setMyCommands). One entry per command
# the pass below really answers, in the order a person would want them, with
# one short Korean line each (Telegram allows 256 characters).
TELEGRAM_COMMANDS = (
    {"command": "status", "description": _t("ZzI1E2DHVmlJQWDdSQxi+oPAvl0x8Y0YosDORvoA/6k//Wa+ur+nw4l4wfQ1AstmPFByOYBGZIlBKF/Lg0neORKD5KLPt+yLW0T4JhpyHWsKDz2q6p3FYJhO5+cS")},
    {"command": "mode", "description": "지금 어떤 모드로 돌고 있는지 한 줄로 확인"},
    {"command": "help", "description": "사용 가능한 명령어 목록 보기"},
    {"command": "ack", "description": "긴급 알림 반복 중지 (/ack [id])"},
)
# Re-register the menu when a week has passed even if it did not change, so a
# lost state.json or a server-side reset heals itself.
TELEGRAM_COMMANDS_REFRESH_SEC = 7 * 24 * 3600


def telegram_help_text(watcher=None):
    """The /help answer: every command this bot answers, in Korean.

    The axis count comes from the same records /status prints, so the two
    answers never disagree; a record that cannot be read just drops the
    number instead of breaking the answer.
    """
    sources = ""
    if watcher is not None:
        try:
            active = [v for v in status_sources(watcher) if v["active"]]
            sources = " {0}곳".format(len(active))
        except Exception as e:
            log("help axis count skipped (ignored): {0}".format(e), "DEBUG")
            sources = ""
    lines = [
        _t("ZzJ0suYfoKdwU2/KrGobMZ9+X2khQ6Z8ebvaZx6cjidVrWsoKiGOVPE234nJzgKVIzCM6L0VNU2jYbI16gTn9EpzdGrnhBV7iXR9WIfdEMUq1jJW+H9h+s9YL3auCCOf"),
        "",
        _t("ZzJUYRDCLGYBbLaaq0mDYibqsWsY/huGHoj0cZnrsq1YpNxGo6XtGpSupaHqr67pbvrvZrHovIzfODDghM4N1hDxzF1OgB7bZvoNjcXHCxcxgxvlorHQE0VO5IK284yPpw1jiiSqFJa+rtgt0ocvU8mhT1i7").format(sources),
        "/mode (현재모드, /ping) — 지금 어떤 모드로 돌고 있는지 한 줄로 확인",
        "/help (/start) — 이 명령어 목록 다시 보기",
        "/ack [id] — 긴급 알림이 반복될 때 그 알림만 멈춤",
        "",
        "⏱ 명령은 5분 주기 점검 때 읽어 답장하므로 최대 5분 안에 옵니다.",
        "(실시간 제어는 로컬 에이전트가 켜졌을 때 \U0001F680 부스트 모드에서 작동)",
    ]
    return "\n".join(lines)


def telegram_commands_menu():
    """The command list setMyCommands registers for the '/' menu."""
    return [dict(c) for c in TELEGRAM_COMMANDS]


def telegram_commands_signature(menu):
    """A short fingerprint of a menu, so an unchanged one is not re-sent."""
    return hashlib.sha1(
        json.dumps(menu, ensure_ascii=False, sort_keys=True)
        .encode("utf-8")).hexdigest()[:16]


def register_telegram_commands(watcher=None, now=None):
    """Register the '/' menu with setMyCommands (no message is sent).

    Returns True when the menu was sent to Telegram. An unchanged menu is
    left alone for a week, so a normal 5-minute run adds no request. Every
    failure is logged and swallowed: answering a command must never depend
    on the menu having been registered.
    """
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        return False
    menu = telegram_commands_menu()
    sig = telegram_commands_signature(menu)
    now = time.time() if now is None else now
    last_at = float(getattr(watcher, "tg_commands_at", 0) or 0) if watcher else 0.0
    last_sig = str(getattr(watcher, "tg_commands_sig", "") or "") if watcher else ""
    if last_sig == sig and last_at and (now - last_at) < TELEGRAM_COMMANDS_REFRESH_SEC:
        return False
    try:
        r = requests.post(
            "https://api.telegram.org/bot{0}/setMyCommands".format(token),
            data={"commands": json.dumps(menu, ensure_ascii=False)}, timeout=15)
        body = r.json()
        if not body.get("ok"):
            log("telegram setMyCommands refused: {0}".format(
                body.get("description")), "WARN")
            return False
    except Exception as e:
        log("telegram setMyCommands failed: {0}".format(type(e).__name__), "WARN")
        return False
    if watcher is not None:
        watcher.tg_commands_at = now
        watcher.tg_commands_sig = sig
        watcher.save_state()
    log("telegram '/' menu registered ({0} commands)".format(len(menu)))
    return True


def telegram_command_word(text):
    """First word of a message, without the @bot suffix, lower case."""
    words = str(text or "").strip().split()
    if not words:
        return ""
    return words[0].split("@")[0].lower()


def telegram_command_message(update):
    """The message a command arrived in: a chat message or a channel post.

    A registered channel is a Telegram channel, so a
    command typed there reaches us as a channel_post, not a message. Both
    carry the same chat / date / text fields, so they are answered the same
    way, in the chat they came from. Anything else is no command message.
    """
    if not isinstance(update, dict):
        return {}
    return update.get("message") or update.get("channel_post") or {}


def answer_telegram_commands(watcher):
    """One getUpdates pass: reply to the mode / help / ack commands.

    Answers a command sent to a private chat, a group, or a registered
    channel (where it arrives as a channel_post). Returns the number of
    replies sent. Every failure is logged and swallowed: a command pass must
    never change the sweep, the VPN setup or the exit code.
    """
    try:
        token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not token:
            return 0
        # Keep the '/' menu listing what this pass really answers. Both
        # checks fail fast on an unchanged menu, so most runs cost nothing.
        register_telegram_commands(watcher)
        chats = telegram_chat_ids()
        if not chats:
            return 0
        try:
            offset = int(getattr(watcher, "tg_cmd_offset", 0) or 0)
        except (TypeError, ValueError):
            offset = 0
        r = requests.get(
            "https://api.telegram.org/bot{0}/getUpdates".format(token),
            params={"offset": offset, "timeout": 0, "limit": 20,
                    "allowed_updates": json.dumps(
                        ["message", "channel_post", "callback_query"])},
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
                    origin = str(chat.get("id") or "")
                    if origin not in chats:
                        continue    # not one of our chats: read and dropped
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
                                .format(acked), chats=[origin]):
                        sent += 1
                    continue
                msg = telegram_command_message(update)
                chat = msg.get("chat") or {}
                origin = str(chat.get("id") or "")
                if origin not in chats:
                    continue        # not one of our chats: read and dropped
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
                            else "No active urgent alert to acknowledge.",
                            chats=[origin]):
                        sent += 1
                    continue
                if sent >= TELEGRAM_COMMAND_MAX_REPLIES:
                    continue
                kind = TELEGRAM_COMMAND_REPLIES.get(word)
                if not kind:
                    log("telegram commands: '{0}' is not answered in normal mode".format(word),
                        "DEBUG")
                    continue
                if kind == "sources":
                    text = telegram_status_text(watcher)
                elif kind == "help":
                    text = telegram_help_text(watcher)
                else:
                    text = TELEGRAM_MODE_TEXT
                if telegram_send(text, chats=[origin]):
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

def in_time_window(start_time):
    """Whether a session start falls inside the watched window (late shows in)."""
    minutes = hhmm_to_minutes(start_time)
    if minutes is None:
        return False
    lo = hhmm_to_minutes(CONFIG["START_TIME_MIN"])
    hi = hhmm_to_minutes(CONFIG["START_TIME_MAX"])
    if CONFIG["INCLUDE_AFTER_MIDNIGHT"]:
        # 11:00 and later, up to 06:00 (includes late shows such as 24:30)
        return minutes >= lo or minutes <= 6 * 60
    return lo <= minutes <= hi


class Watcher(object):
    def __init__(self, client):
        self.c = client
        self.title_no = None
        self.open_dates = []
        self.dates_refreshed_at = 0.0
        self.date_cursor = 0

        self.prev_rest = {}        # playSchdlNo -> remaining slot count
        self.alerted = {}          # playSchdlNo -> set(slot names)
        self.alerted_at = {}       # "playSchdlNo|slot" -> epoch of the last alert
        self.last_slot_check = {}  # playSchdlNo -> epoch
        self.meta = {}             # playSchdlNo -> session info (for the message)
        self.slot_fail = {}        # playSchdlNo -> consecutive failures
        self.vpn_fail_notified_at = 0.0   # last scan-failure notice sent (epoch)
        self.fail_streak = 0              # consecutive failed sweeps
        self.pending_notice = set()       # new dates not announced yet (no session seen)
        self.pending_alerts = []          # alerts telegram refused, retried next run
        self.urgent_alerts = []           # top-tier urgent ack episodes (state.json)
        self.stats = {"dates": 0, "sessions": 0, "found": 0, "sent": 0, "failed": 0,
                      "unknown": 0, "slot_needed": 0, "slot_ok": 0}

        rows = set(CONFIG["TARGET_ROWS"].upper())
        self.target_rows = rows
        self.target_slot_lo = int(CONFIG["TARGET_SLOT_MIN"])
        self.target_slot_hi = int(CONFIG["TARGET_SLOT_MAX"])
        self.prio_rows = set(CONFIG["PRIORITY_ROWS"].upper())
        self.prio_slot_lo = int(CONFIG["PRIORITY_SLOT_MIN"])
        self.prio_slot_hi = int(CONFIG["PRIORITY_SLOT_MAX"])
        self.s_rows = set(str(CONFIG.get("TOP_TIER_ROWS") or "").upper())
        self.s_slot_lo = int(CONFIG.get("TOP_TIER_SLOT_MIN") or 0)
        self.s_slot_hi = int(CONFIG.get("TOP_TIER_SLOT_MAX") or 0)
        self.last_notice_at = 0.0     # last telegram message of any kind (epoch)
        self.vpn_blacklist = {}       # failed vpn server ip -> epoch when it may be used again
        self.vpn_preferred_ip = ""    # vpn server that worked last time
        self.http_cache = {}          # "slot:<no>" -> {"etag", "last_modified"}
        self.started_at = time.time()
        # Heartbeat baseline when nothing was ever sent. Persisted in
        # state.json; without it every --once run would reset the clock
        # to its own start and the 12h heartbeat could never fire.
        self.first_seen_at = self.started_at
        self.telegram_checked_at = 0.0
        self.telegram_ok = False
        # Next getUpdates offset for the read-only command pass (normal mode).
        self.tg_cmd_offset = 0
        # Last '/' menu (setMyCommands) registration: epoch and fingerprint.
        self.tg_commands_at = 0.0
        self.tg_commands_sig = ""
        self.title_no_saved_at = 0.0
        self._today_items = None    # (epoch, play_de, items) from refresh_dates
        self.schema_alerted_at = {}  # drift signature -> epoch of last alert
        self.second_source = {}       # second source: {"prev": {...}, "checked_at", "last_ok"}
        self.pinned = {}              # extra session: same shape as second_source
        self.fourth = {}               # the other branch: prev per session, shape, last_ok
        if client is not None:
            client.on_schema_drift = self.note_schema_drift
        self.sweep_summary = []       # [(playDe, start, rest, total)] of the last sweep
        # The same list carried between runs, so /status can state what the
        # last completed sweep actually saw (dates, sessions, remaining).
        self.last_sweep = []
        self.last_sweep_at = 0.0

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
            self.last_slot_check = dict((str(k), float(v))
                                        for k, v in (st.get("last_slot_check") or {}).items())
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
            self.second_source = dict(st.get("second_source") or {}) \
                if isinstance(st.get("second_source"), dict) else {}
            self.pinned = dict(st.get("pinned") or {}) \
                if isinstance(st.get("pinned"), dict) else {}
            self.fourth = dict(st.get(_t("ZzIYd47M8k+c39CVyurHbBTEfk65QctNjCqr1UF/7WKdKntdrZ6L")) or {}) \
                if isinstance(st.get(_t("ZzL5sqqkO54O1++sWWoSSTV/N9U9loO5/cqYt5Ihd/ZG4hXczXLr")), dict) else {}
            self.last_sweep = [tuple(x) for x in (st.get("last_sweep") or [])
                               if isinstance(x, (list, tuple)) and len(x) == 4]
            self.last_sweep_at = float(st.get("last_sweep_at") or 0)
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
            self.slot_fail = dict((str(k), int(v))
                                  for k, v in (st.get("slot_fail") or {}).items())
            self.telegram_checked_at = float(st.get("telegram_checked_at") or 0)
            self.telegram_ok = bool(st.get("telegram_ok"))
            self.tg_cmd_offset = int(st.get("tg_cmd_offset") or 0)
            self.tg_commands_at = float(st.get("tg_commands_at") or 0)
            self.tg_commands_sig = str(st.get("tg_commands_sig") or "")
            self.schema_alerted_at = dict(
                (str(k), float(v or 0))
                for k, v in (st.get("schema_alerted_at") or {}).items())
            # Backoff survives --once runs: a Retry-After / block cooldown
            # must still be honoured by the next scheduled run instead of
            # hammering the site again five minutes later. Only a cooldown a
            # block caused is carried: one left by an internal failure (an
            # unresolved title code, a parser error) says nothing about the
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
            mv = str(st.get("title_no") or "").strip()
            self.title_no_saved_at = float(st.get("title_no_saved_at") or 0)
            try:
                ttl = float(CONFIG.get("TITLE_NO_TTL_HOURS") or 24) * 3600
            except (TypeError, ValueError):
                ttl = 24 * 3600
            fresh = bool(self.title_no_saved_at) and \
                (time.time() - self.title_no_saved_at) < ttl
            same_title = str(st.get("title_keyword") or "") == str(CONFIG.get("TITLE_KEYWORD") or "")
            if mv and fresh and same_title and not str(CONFIG.get("TITLE_NO") or "").strip():
                CONFIG["TITLE_NO"] = mv
            elif mv:
                log("stored title code ignored (stale or for another title); re-resolving")
            log("state restored: saved {0} / dates {1} / sessions {2} / alerts {3}".format(
                st.get("updated_at") or "?", len(self.open_dates),
                len(self.prev_rest), len(self.alerted)))
        except Exception as e:
            log("state.json parse failed -> starting as a first sweep: {0}".format(e), "WARN")
            self.open_dates = []
            self.dates_refreshed_at = 0.0
            self.prev_rest = {}
            self.alerted = {}
            self.alerted_at = {}
            self.last_slot_check = {}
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
        text = ("⚠️ " + alert_name() + " 점검 실패\n\n"
                "연속 {0}회 점검에 성공하지 못했습니다.\n"
                "사유: {1}\n\n"
                "잠시 후 다시 시도하고, 대상이 나오면 바로 알려드릴게요.").format(
            self.fail_streak, reason)
        def _sent():
            self.mark_notice()
            self.vpn_fail_notified_at = now
            self.save_state()
        # Queued (VPN window): cooldown is consumed only in _sent, after
        # flush_deferred_alerts really delivers. A failed flush leaves
        # vpn_fail_notified_at untouched so the next run can retry.
        result = deliver_alert(text, on_sent=_sent, chats=private_chat_ids())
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
        result = deliver_alert(text, on_sent=_sent,
                               chats=private_chat_ids())
        return result != "failed"

    def note_scan_success(self):
        """Say once that the sweeps are working again, after an alerted failure."""
        had = int(self.fail_streak or 0)
        notified_at = float(self.vpn_fail_notified_at or 0)
        self.fail_streak = 0
        if not (had and notified_at):
            return False
        text = ("✅ " + alert_name() + " 정상 복구\n\n"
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
        result = deliver_alert(text, on_sent=_sent, on_fail=_failed,
                               chats=private_chat_ids())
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

        lines = ["💤 " + axis_tag("main") + alert_name() + " 정상 감시 중",
                 "",
                 "마지막 점검: " + datetime.now().strftime("%m/%d %H:%M"),
                 "최근 {0:.0f}시간 동안 새 알림이 없어 생존 신고합니다.".format(hours),
                 ""]
        if self.sweep_summary:
            lines.append("📊 지금 보고 있는 구간")
            rows = sorted(self.sweep_summary,
                          key=lambda t: (str(t[0]), hhmm_to_minutes(t[1]) or 0))
            for play_de, start, rest, total in rows[:8]:
                lines.append("{0} {1} · {2}/{3}".format(
                    fmt_de(play_de), fmt_hhmm(start), rest, total))
            if len(rows) > 8:
                lines.append("… 외 {0}건".format(len(rows) - 8))
        text = "\n".join(lines)
        def _sent():
            self.mark_notice()
            log("heartbeat sent (no alert for {0}h)".format(hours))
            self.save_state()
        # Queued/failed: last_notice_at stays put, so it retries next run
        # instead of being suppressed for another heartbeat window.
        result = deliver_alert(text, on_sent=_sent,
                               chats=private_chat_ids())
        return result != "failed"

    def prune_state(self):
        """Forget sessions whose date is over so state.json stays small."""
        try:
            keep_days = int(CONFIG.get("STATE_KEEP_DAYS") or 3)
        except (TypeError, ValueError):
            keep_days = 3
        cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%y%m%d")
        for table in (self.prev_rest, self.alerted, self.last_slot_check, self.slot_fail):
            for key in [k for k in table if show_date_of(k) and show_date_of(k) < cutoff]:
                table.pop(key, None)
        for key in [k for k in self.http_cache
                    if show_date_of(k.split(":", 1)[-1]) and show_date_of(k.split(":", 1)[-1]) < cutoff]:
            self.http_cache.pop(key, None)
        horizon = time.time() - max(1, keep_days) * 86400
        for key in [k for k, ts in self.alerted_at.items() if float(ts or 0) < horizon]:
            self.alerted_at.pop(key, None)
        # The /status record follows the same horizon as the tables above.
        self.last_sweep = [x for x in self.last_sweep
                           if str(x[0] or "")[-6:] >= cutoff]

    def save_state(self):
        """Write the state.json the next run continues from."""
        path = self.state_path()
        if not path:
            return
        self.prune_state()
        payload = {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "title_no": self.title_no,
            "open_dates": self.open_dates,
            "dates_refreshed_at": self.dates_refreshed_at,
            "prev_rest": self.prev_rest,
            "alerted": dict((k, sorted(v)) for k, v in self.alerted.items() if v),
            "alerted_at": self.alerted_at,
            "last_slot_check": self.last_slot_check,
            "vpn_fail_notified_at": self.vpn_fail_notified_at,
            "fail_streak": self.fail_streak,
            "last_notice_at": self.last_notice_at,
            "first_seen_at": self.first_seen_at,
            "vpn_blacklist": self.vpn_blacklist,
            "vpn_preferred_ip": self.vpn_preferred_ip,
            "http_cache": self.http_cache,
            "pending_notice": sorted(self.pending_notice),
            "second_source": self.second_source,
            "pinned": self.pinned,
            _t("ZzJSsg2506eR8ihKxtzuURxpjnsIN8ESFaNk7nzez163esf06vZA"): self.fourth,
            "last_sweep": self.last_sweep[-STATUS_SWEEP_MAX:],
            "last_sweep_at": self.last_sweep_at,
            "pending_alerts": self.prune_pending_alerts(),
            "urgent_alerts": self.prune_urgent_alerts(),
            "slot_fail": self.slot_fail,
            "telegram_checked_at": self.telegram_checked_at,
            "telegram_ok": self.telegram_ok,
            "tg_cmd_offset": int(self.tg_cmd_offset or 0),
            "tg_commands_at": float(self.tg_commands_at or 0),
            "tg_commands_sig": self.tg_commands_sig,
            "schema_alerted_at": self.schema_alerted_at,
            "cooldown_until": float(getattr(self.c, "cooldown_until", 0) or 0),
            "cooldown_is_block": bool(getattr(self.c, "cooldown_is_block", False)),
            "client_fail_count": int(getattr(self.c, "fail_count", 0) or 0),
            "title_no_saved_at": self.title_no_saved_at or time.time(),
            "title_keyword": CONFIG.get("TITLE_KEYWORD"),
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

    # ---------- slot matching ----------
    @staticmethod
    def row_range_label(rows, slot_lo, slot_hi):
        """'FGHIJK', 10, 16 -> 'F~K / 10~16' (drawn from CONFIG, never typed twice)."""
        ordered = sorted(set(str(rows or "").upper()))
        if not ordered:
            return "{0}~{1}".format(slot_lo, slot_hi)
        if len(ordered) == 1:
            label = ordered[0]
        elif all(ord(b) - ord(a) == 1 for a, b in zip(ordered, ordered[1:])):
            label = ordered[0] + "~" + ordered[-1]
        else:
            label = ",".join(ordered)
        return "{0} / {1}~{2}".format(label, slot_lo, slot_hi)

    def is_target(self, row, no):
        return row in self.target_rows and self.target_slot_lo <= no <= self.target_slot_hi

    def is_priority(self, row, no):
        return row in self.prio_rows and self.prio_slot_lo <= no <= self.prio_slot_hi

    def is_top_tier(self, row, no):
        return row in self.s_rows and self.s_slot_lo <= no <= self.s_slot_hi

    @staticmethod
    def _horz(slot):
        """Horizontal position of a slot, whatever the field is called."""
        for key in ("horzCoor", "horzCoorVal", _t("ZzKc5dZWmt6gTxnXBVja5CTI6W1iEt+rmbvl8yY0SzDnvqKj7dX+IWgaEdDCZw=="), "horzCoorNm",
                    "xCoor", _t("ZzK0A8PgDQr9sUCPe9BdaFPatssMouPfW6Aak/1CTM0FpmyhX9u1+wQB8Q=="), "horzPos"):
            val = slot.get(key)
            if val in (None, ""):
                continue
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
        return None

    def slots_are_adjacent(self, row, no_a, no_b, slot_index):
        """True when two neighbouring slot numbers really sit next to each other.

        A row can carry a gap (aisle or a skipped number) between n and n+1, so a
        consecutive number is not proof of a 2-slot pair. Coordinates decide when
        the grid carries them; otherwise a missing slot number between the two
        is treated as a gap.
        """
        if abs(int(no_b) - int(no_a)) != 1:
            return False
        row_slots = [k for k in slot_index if k[0] == row]
        if not row_slots:
            return True
        if not (row, no_a) in slot_index or not (row, no_b) in slot_index:
            return False
        a = self._horz(slot_index[(row, no_a)])
        b = self._horz(slot_index[(row, no_b)])
        if a is not None and b is not None:
            steps = []
            by_no = dict((k[1], self._horz(slot_index[k])) for k in row_slots
                         if self._horz(slot_index[k]) is not None)
            for no in sorted(by_no):
                if no + 1 in by_no and not (no == min(no_a, no_b)):
                    steps.append(abs(by_no[no + 1] - by_no[no]))
            if steps:
                steps.sort()
                typical = steps[len(steps) // 2]
                if typical > 0 and abs(b - a) > typical * 1.5:
                    return False      # a real gap between the two slots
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
        and the grid is kept as the minimal slot data needed to draw it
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

    def recently_alerted(self, schdl_no, slot, minutes=None):
        """True when this slot was already alerted inside the cooldown window.

        Slots churn: a cancelled slot is held by someone, released again a few
        minutes later. Without this guard the same slot is announced on every
        turn of that cycle.
        """
        if minutes is None:
            try:
                minutes = float(CONFIG.get("REALERT_MINUTES") or 0)
            except (TypeError, ValueError):
                minutes = 0
        if minutes <= 0:
            return False
        ts = float(self.alerted_at.get("{0}|{1}".format(schdl_no, slot)) or 0)
        return bool(ts) and (time.time() - ts) < minutes * 60

    def mark_alerted_at(self, schdl_no, targets):
        now = time.time()
        for r, n in targets:
            self.alerted_at["{0}|{1}{2}".format(schdl_no, r, n)] = now

    # ---------- urgent ack alert (top-tier slots only) ----------
    def prune_urgent_alerts(self, now=None):
        """Drop expired episodes; keep acked/exhausted ones as tombstones.

        A tombstone stops the same slots opening a fresh episode inside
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

    def start_urgent_alert(self, meta, s_slots, now=None):
        """Open (and first-send) an urgent episode for new top-tier slots.

        Called only after the normal slot alert was really delivered, so
        the urgent channel never announces a slot the main alert lost.
        Returns the episode dict, or None when disabled / duplicate /
        already too close to session.
        """
        if not urgent_ack_enabled() or not s_slots:
            return None
        now = time.time() if now is None else now
        schdl_no = str((meta or {}).get("playSchdlNo") or "")
        slots = sorted("{0}{1}".format(r, n) for r, n in s_slots)
        self.prune_urgent_alerts(now)
        for it in self.urgent_alerts:
            if str(it.get("schdl_no")) == schdl_no \
                    and sorted(it.get("slots") or []) == slots:
                log("urgent episode already open/acked for {0} {1}; not repeated"
                    .format(schdl_no, ",".join(slots)), "DEBUG")
                return None
        ttl = _urgent_int("URGENT_ACK_TTL_MINUTES", 60, 5, 720) * 60
        expires_at = now + ttl
        starts = self.starts_at(meta or {})
        if starts is not None:
            try:
                close_min = float(CONFIG.get("ENTRY_CLOSE_MINUTES") or 0)
            except (TypeError, ValueError):
                close_min = 0
            expires_at = min(expires_at,
                             starts.timestamp() - close_min * 60)
        if expires_at <= now:
            log("urgent episode skipped: session too close ({0})"
                .format(schdl_no), "DEBUG")
            return None
        digest = hashlib.sha1("{0}|{1}|{2:.0f}".format(
            schdl_no, ",".join(slots), now).encode("utf-8")).hexdigest()[:8]
        entry = {
            "id": digest,
            "schdl_no": schdl_no,
            "slots": slots,
            # ASCII label only: this text goes to every urgent channel.
            "label": "{0} {1} slots {2}".format(
                "{0}/{1}".format(str((meta or {}).get("playDe") or "")[4:6],
                                 str((meta or {}).get("playDe") or "")[6:8]),
                fmt_hhmm((meta or {}).get("playStartTime")),
                ",".join(slots)),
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
            log("urgent top-tier alert sent ({0}/{1}) id={2} slots={3}".format(
                entry["send_count"],
                _urgent_int("URGENT_ACK_MAX_SENDS", 6, 1, 20),
                entry.get("id"), ",".join(entry.get("slots") or [])))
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
        """KST datetime of the session start (24:30 belongs to the next day)."""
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
        return in_time_window(start_time)

    def eligible(self, item):
        """Is this session one we watch?"""
        if str(item.get(_t("ZzJ6zB5KKjITTFxFWfgmD3fMBfXTr/Cx3vEl8QsLWTq7tDMxj3NjSguV3cyX")) or "").upper() != CONFIG["GROUP_KIND_CODE"].upper():
            if CONFIG["GROUP_NAME_KEYWORD"].upper() not in str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").upper():
                return False
        # A stored/resolved title code can go stale (re-release, code
        # reuse). When the answer carries a title, it must still match
        # the keyword; items without a title are judged as before.
        title = html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or item.get(_t("ZzJ50kE1c890KPnoHOSxNqUgVcSq/xM8j7Smrjz4Ms4iv2cRXyanSJt+mcwO")) or ""))
        keyword = str(CONFIG.get("TITLE_KEYWORD") or "")
        if title and keyword and keyword not in title:
            return False
        if item.get("bokdAbleAt") != "Y":
            return False
        if str(item.get(_t("ZzLMglM3q6Paggrtlez+3bedCUkbIfznDc14tX4yTbsW8I2BxbA244A8Ynrh05IdHc8=")) or "N") == "Y":
            return False
        if not self.in_time_window(item.get("playStartTime")):
            return False
        # Started already, or so close that entry has closed: nothing to watch.
        start_at = self.starts_at(item)
        if start_at is not None:
            try:
                close = float(CONFIG.get("ENTRY_CLOSE_MINUTES") or 0)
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
            forms, open_dates, _ = self.c.schedule(today, self.title_no, first=True)
            read_ok = True
            if forms:
                # cycle() would ask for today's sessions again seconds
                # later; hand it this answer instead when it has one.
                self._today_items = (time.time(), today, list(forms))
        except ApiError as e:
            read_failed = True
            log("date list read failed: {0}".format(e), "WARN")
        if not open_dates:
            # The title has no session on today's sheet (end of its run, or a new
            # date opened before the title was slotted): the premium calendar of the
            # branch still says which dates are on sale.
            try:
                _, open_dates, _ = self.c.premium_schedule(today, first=True)
                read_ok = True
                if open_dates:
                    log("no date for '{0}' on today's sheet -> using the premium calendar".format(
                        CONFIG["TITLE_KEYWORD"]))
            except ApiError as e:
                read_failed = True
                log("premium calendar read failed: {0}".format(e), "WARN")
        if open_dates:
            new = [d for d in open_dates if d not in self.open_dates]
            had_previous = bool(self.open_dates)
            self.open_dates = open_dates
            self.dates_refreshed_at = time.time()
            if new and had_previous:
                log("newly opened dates: {0}".format(", ".join(fmt_de(d) for d in new)))
                if CONFIG.get("NOTIFY_NEW_DATE", True):
                    # Tell only about a date our title really plays on: the session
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
        """One short notice when a date starts selling - before any slot check."""
        days = ", ".join(fmt_de(d) for d in sorted(dates))
        text = ("📅 " + axis_tag("main") + alert_name() + " 새 구간이 열렸어요\n\n"
                "📅 {0}\n"
                "🎬 {1}\n\n"
                "대상이 열리는 대로 목표 항목이 나오면 바로 알려드릴게요.").format(
            days, CONFIG["TITLE_KEYWORD"])
        link = branch_link_url()
        if link:
            text += _t("ZzLQWZxgWQlER3nSKqq4GNhB0YEZ4tM60P0/mHyox1RDxrumh6GCXhE4JSbfMAQ=").format(link)
        wanted = set(dates)
        def _sent():
            self.pending_notice -= wanted
            self.mark_notice()
        # pending_notice is consumed only on real delivery; a queued
        # notice that fails at flush stays pending for the next sweep.
        result = deliver_alert(text, on_sent=_sent, chats=private_chat_ids())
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

    # ---------- slot lookup ----------
    def check_slots(self, schdl_no, force=False, rest=0, total=0):
        now = time.time()
        last = self.last_slot_check.get(schdl_no, 0)
        if not force and (now - last) < 20:
            return None   # never read the same grid twice within 20 s
        try:
            slots = self.c.slots(schdl_no, rest_hint=rest, total_hint=total)
        except GridUnavailable as e:
            # One clean retry with fresh cookies, then give up for this sweep.
            log("grid unusable ({0}) -> retry with a new session".format(e), "WARN")
            self.c.reset_session()
            time.sleep(1.5)
            slots = self.c.slots(schdl_no, rest_hint=rest, total_hint=total)
        self.last_slot_check[schdl_no] = time.time()
        return slots

    def target_slots(self, slots):
        found = []
        exclude = set(CONFIG["EXCLUDE_SLOT_CLASS"])
        for x in slots:
            # Slot rule: cellStatCd == 'GERN_SELL' means selectable (available)
            if x.get(_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")) != "GERN_SELL":
                continue
            if x.get(_t("ZzKAOMWJvc1HSh0QqwWy29jNo44DczvRy3aszx86E13ZefgkDotDczQ4f2O6")) in exclude:
                continue
            row = str(x.get("rowNm") or "").strip().upper()
            try:
                no = int(x.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
            except (TypeError, ValueError):
                continue
            if self.is_target(row, no):
                found.append((row, no))
        found.sort(key=lambda t: (t[0], t[1]))
        return found

    # ---------- alerts ----------
    def build_message(self, meta, targets, new_slots, slot_index=None,
                      prev_rest=None, observed_at=None):
        top_tier, prio, normal = [], [], []
        for r, n in targets:
            name = "{0}{1}".format(r, n)
            if self.is_top_tier(r, n):
                top_tier.append(name)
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
                    slot_index is None or self.slots_are_adjacent(r1, n1, n2, slot_index)):
                label = "{0}{1}+{0}{2}".format(r1, n1, n2)
                if self.is_top_tier(r1, n1) and self.is_top_tier(r2, n2):
                    pairs_s.append(label)
                elif self.is_priority(r1, n1) and self.is_priority(r2, n2):
                    pairs_prio.append(label)
                else:
                    pairs_etc.append(label)
        pairs = pairs_s or pairs_prio or pairs_etc[:3]
        pair_label = "연속" if pairs else ""
        best_pair = pairs_s[0] if pairs_s else (pairs_prio[0] if pairs_prio else "")

        start = fmt_hhmm(meta.get("playStartTime"))
        end = fmt_hhmm(meta.get("playEndTime"))

        # Nearly full session -> "cancellation"; plenty of room -> plain "slots open"
        try:
            rest = int(meta.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")) or 0)
            total = int(meta.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")) or 0)
        except (TypeError, ValueError):
            rest, total = 0, 0
        scarce = total > 0 and (float(rest) / total) <= 0.30

        bulk = len(new_slots or []) >= 4
        lines = []
        tag = axis_tag("main")
        if pairs_s:
            lines.append("🏅 " + tag + "최상위 연속!")
        elif bulk:
            lines.append("🚨 " + tag + "대량 해제!")
        elif scarce:
            lines.append("🚨 " + tag + "해제된 항목 발견!")
        else:
            lines.append("🎯 " + tag + _t("ZzISlyJNEUxs1yj0abiorD1YEBYrF7ZaNPjYZ0uPnnhvbclo8HuL/rP3By/FWq0iEz2qQTIuUnSyZA=="))
        lines.append("")
        lines.append("📅 {0}  {1}~{2}".format(fmt_de(meta.get("playDe")), start, end))
        lines.append("📌 {0} · {1}".format(meta.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")), meta.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"))))
        lines.append("📊 여유 {0} / 전체 {1}".format(
            meta.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")), meta.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))))
        lines.append(self.rest_change_line(rest, prev_rest, observed_at))
        lines.append("")
        lines.append("⭐ " + self.row_range_label(
            CONFIG["TARGET_ROWS"], self.target_slot_lo, self.target_slot_hi))
        if top_tier:
            lines.append("   🏅 최상위: " + ", ".join(top_tier))
        if prio:
            lines.append("   ★ 중앙: " + ", ".join(prio))
        if normal:
            lines.append("   · 그 외: " + ", ".join(normal))
        if pairs:
            lines.append("🔗 {0}: {1}".format(pair_label, ", ".join(pairs)))
        if new_slots:
            lines.append("")
            lines.append("🆕 새로 열린 항목: " + ", ".join(new_slots))
            if bulk:
                lines.append("🚨 한 번에 {0}개가 풀렸습니다 (대량 해제로 보입니다)".format(len(new_slots)))
        if pairs_s:
            lines.append("")
            lines.append("✅ {0} 최상위 연속입니다. 지금 확인하세요!".format(best_pair))
        elif pairs_prio:
            lines.append("")
            lines.append("✅ {0} 중앙 연속입니다. 지금 확인하세요!".format(best_pair))
        elif top_tier or prio:
            lines.append("")
            lines.append("✅ 중앙 구역 {0} 포함. 지금 확인하세요!".format(
                self.row_range_label(CONFIG["PRIORITY_ROWS"], self.prio_slot_lo,
                                     self.prio_slot_hi)))
        link = branch_link_url()
        if link:
            lines.extend(["", _t("ZzI24YHfLsmJ/gSjBDVt1zZJyTuAAXWzKYNtU52a2anamhhdtJaPGRNMtQ7C").format(link)])
        return "\n".join(lines)

    @staticmethod
    def rest_change_line(rest, prev_rest, observed_at=None):
        """One line: when the slot count was observed, and how it moved.

        The first look at a session has nothing to compare with, so it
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
            return "🕒 {0} 기준 · 여유 {1}".format(stamp, cur)
        if was == cur:
            return "🕒 {0} 기준 · 여유 {1} (변동 없음)".format(stamp, cur)
        return "🕒 {0} 기준 · 여유 {1} → {2}".format(stamp, was, cur)

    def alert(self, meta, targets, new_slots, before=None, slots=None,
              prev_rest_before=None):
        slot_index = {}
        for x in slots or []:
            try:
                slot_index[(str(x.get("rowNm") or "").strip().upper(), int(x.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw=="))))] = x
            except (TypeError, ValueError):
                continue
        text = self.build_message(meta, targets, new_slots, slot_index=slot_index or None,
                                  prev_rest=prev_rest_before)
        photo = None
        if CONFIG.get("GRID_IMAGE", True) and slots:
            photo = render_grid(
                slots, meta, self.s_rows, self.s_slot_lo, self.s_slot_hi,
                self.target_rows, self.target_slot_lo, self.target_slot_hi,
                axis=AXIS_ASCII["main"], new_cells=new_slots)
        schdl_no = str(meta.get("playSchdlNo") or "")
        slot_text = ", ".join("{0}{1}".format(r, n) for r, n in targets)
        # Only top-tier slots that newly appeared open an urgent episode;
        # an S slot that was already open in an earlier alert does not.
        new_names = set(new_slots or [])
        urgent_s_slots = [(r, n) for r, n in targets
                          if self.is_top_tier(r, n)
                          and "{0}{1}".format(r, n) in new_names]
        alerted_at_before = dict(
            ("{0}|{1}{2}".format(schdl_no, r, n),
             self.alerted_at.get("{0}|{1}{2}".format(schdl_no, r, n)))
            for r, n in targets)
        def _sent():
            self.stats["sent"] += 1
            self.mark_notice()
            self.mark_alerted_at(schdl_no, targets)
            self.save_state()   # record at once so the same slot is not alerted twice
            # Urgent episode only after the main alert really landed
            # (for a queued alert this runs at flush, VPN already down).
            self.start_urgent_alert(meta, urgent_s_slots)
            log("alert sent: {0} {1} -> {2}".format(
                fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), slot_text))
        def _failed():
            self.stats["failed"] += 1
            # Roll back the tentative confirmation in handle_session so
            # the next sweep sees the slot-count rise again and retries.
            # alerted/alerted_at are also restored by flush_deferred_alerts.
            if prev_rest_before is None:
                self.prev_rest.pop(schdl_no, None)
            else:
                self.prev_rest[schdl_no] = prev_rest_before
            log("alert failed (retrying on the next sweep): {0} {1} -> {2}".format(
                fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), slot_text))
            # Also park it in state.json: the next sweep may never see this
            # slot count again (the slot gets held), and an alert telegram
            # refused must not be lost with this run.
            self.queue_pending_alert({
                "text": text,
                "photo": bool(photo),
                "schdl_no": schdl_no,
                "slot_names": [[r, n] for r, n in targets],
                # which of them just opened, so the retry picture still
                # paints the cancellation in its own colour
                "new_names": list(new_slots or []),
                "label": "{0} {1} -> {2}".format(
                    fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")), slot_text),
                "meta": dict((k, meta.get(k)) for k in (
                    "playSchdlNo", "playDe", "playStartTime", "playEndTime",
                    _t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="), _t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"), _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"), _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))),
                "slots": [dict((k, x.get(k)) for k in ("rowNm", _t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw=="), _t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")))
                          for x in (slots or [])],
                # So a successful pending retry can still open the urgent
                # episode the failed first delivery never started.
                "urgent_s_slots": [[r, n] for r, n in urgent_s_slots],
            })
            self.save_state()
        result = deliver_alert(text, schdl_no=schdl_no, before=before, photo=photo,
                               on_sent=_sent, on_fail=_failed,
                               alerted_at_before=alerted_at_before,
                               chats=private_chat_ids())
        if result == "queued":
            log("alert queued (sent over the normal route after the VPN ends): "
                "{0} {1} -> {2}".format(fmt_de(meta.get("playDe")),
                                        fmt_hhmm(meta.get("playStartTime")), slot_text))
        return result != "failed"

    # ---------- handle one session ----------
    def session_meta(self, item):
        """Everything the alert needs about one session."""
        schdl_no = str(item.get("playSchdlNo"))
        try:
            rest = int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")))
        except (TypeError, ValueError):
            rest = 0
        try:
            total = int(item.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")))
        except (TypeError, ValueError):
            total = 0
        return {
            "playSchdlNo": schdl_no,
            "playDe": item.get("playDe"),
            "playStartTime": item.get("playStartTime"),
            "playEndTime": item.get("playEndTime"),
            _t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="): html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or item.get(_t("ZzJ50kE1c890KPnoHOSxNqUgVcSq/xM8j7Smrjz4Ms4iv2cRXyanSJt+mcwO")) or "")),
            _t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"): html.unescape(str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "")),
            "playKindNm": html.unescape(str(item.get("playKindNm") or "")),
            _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"): rest,
            _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="): total,
        }

    def handle_session(self, item, is_first_sweep):
        """Handle one session.

        Returns None when no grid check was needed, True when a
        needed check succeeded, False when it failed. prev_rest/alerted
        are confirmed only after the grid (and any alert) succeeds,
        so a failure leaves the slot-count rise visible to the next
        sweep instead of being swallowed.
        """
        schdl_no = str(item.get("playSchdlNo"))
        meta = self.session_meta(item)
        rest = meta[_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")]
        self.meta[schdl_no] = meta
        prev = self.prev_rest.get(schdl_no)

        if rest <= 0:
            raw_rest = item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"))
            consistent = (str(raw_rest).strip().isdigit() and int(meta[_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")]) > 0)
            if not consistent:
                self.stats["unknown"] += 1
                log("{0} {1}: UNKNOWN (rest={2}, total={3}) - state kept".format(
                    fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]),
                    raw_rest, meta[_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")]), "WARN")
                return False
            self.prev_rest[schdl_no] = rest
            if self.alerted.get(schdl_no):
                self.alerted[schdl_no] = set()
            return None

        need_slot = False
        reason = ""
        if prev is None:
            need_slot, reason = True, "first look"
        elif rest > prev:
            need_slot, reason = True, "remaining slots {0}->{1}".format(prev, rest)
        else:
            last = self.last_slot_check.get(schdl_no, 0)
            if (time.time() - last) > CONFIG["DEEP_SCAN_MINUTES"] * 60:
                need_slot, reason = True, "periodic grid check"

        if not need_slot:
            self.prev_rest[schdl_no] = rest
            return None

        self.stats["slot_needed"] = self.stats.get("slot_needed", 0) + 1
        try:
            slots = self.check_slots(schdl_no, rest=rest, total=meta[_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")])
        except GridUnavailable as e:
            self.slot_fail[schdl_no] = self.slot_fail.get(schdl_no, 0) + 1
            log("grid unusable ({0} {1}): {2} (consecutive {3})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), e,
                self.slot_fail[schdl_no]), "WARN")
            return False
        except ApiError as e:
            self.slot_fail[schdl_no] = self.slot_fail.get(schdl_no, 0) + 1
            log("grid read failed ({0} {1}): {2}".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), e), "WARN")
            if self.slot_fail[schdl_no] >= 3:
                raise
            return False
        self.slot_fail[schdl_no] = 0
        self.stats["slot_ok"] = self.stats.get("slot_ok", 0) + 1
        if slots is None:
            # 304 / checked seconds ago: map unchanged, observation holds.
            self.prev_rest[schdl_no] = rest
            return True

        targets = self.target_slots(slots)
        names = ["{0}{1}".format(r, n) for r, n in targets]
        before = self.alerted.get(schdl_no, set())
        new_slots = [x for x in names
                     if x not in before and not self.recently_alerted(schdl_no, x)]
        held = [x for x in names if x not in before and x not in new_slots]

        if targets:
            self.stats["found"] += 1
            log("{0} {1} -> target slots {2} (reason: {3}, remaining {4}){5}".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]),
                ", ".join(names), reason, rest,
                " [not re-alerted: {0}]".format(", ".join(held)) if held else ""))
        elif reason != "periodic grid check":
            log("{0} {1} -> no target slot (reason: {2}, remaining {3})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), reason, rest))

        if new_slots:
            first_look = (prev is None)
            mode = str(CONFIG.get("ALERT_ON_FIRST_SCAN", "priority")).lower()
            has_prio = any(self.is_priority(r, n) for r, n in targets)
            if first_look and mode == "none":
                log("  (first sweep - alert skipped)", "DEBUG")
            elif first_look and mode == "priority" and not has_prio:
                log("  (first sweep - no centre slot, alert skipped)", "DEBUG")
            else:
                # Tentative confirmation: alert() rolls prev_rest back on
                # delivery failure (including a queued alert failing at
                # flush), and flush restores alerted/alerted_at.
                self.alerted[schdl_no] = set(names)
                self.prev_rest[schdl_no] = rest
                if not self.alert(meta, targets, new_slots, before, slots=slots,
                                  prev_rest_before=prev):
                    self.alerted[schdl_no] = before
                    if prev is None:
                        self.prev_rest.pop(schdl_no, None)
                    else:
                        self.prev_rest[schdl_no] = prev
                    return True   # slot check worked; alert retries next sweep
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
        self.stats = {"dates": 0, "sessions": 0, "found": 0, "sent": 0, "failed": 0,
                      "unknown": 0, "slot_needed": 0, "slot_ok": 0}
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
            # first=N with a date: the answer is the session list of that date
            # (with first=Y the server only fills the date list, per the page payload)
            cached = self._today_items
            if cached and cached[1] == play_de and cached[2] \
                    and (time.time() - cached[0]) < 60:
                items = list(cached[2])
                self._today_items = None
            else:
                try:
                    items, _, _ = self.c.schedule(play_de, self.title_no)
                except ApiError as e:
                    # Keep the state of this date untouched: a failed read must never
                    # look like "the slots are gone", which would re-alert next time.
                    last_error = e
                    log("{0}: schedule read failed ({1}) - state kept".format(fmt_de(play_de), e), "WARN")
                    continue
            ok_dates += 1
            self.stats["dates"] += 1
            eligible = [x for x in items if self.eligible(x)]
            self.stats["sessions"] += len(eligible)
            if not eligible:
                log("{0}: no matching session".format(fmt_de(play_de)), "DEBUG")
                self.c.success()
                did_work = True
                continue
            if play_de in self.pending_notice:
                # notify_new_dates consumes pending_notice only on delivery.
                self.notify_new_dates([play_de])
            # New sessions and the next one to start first: the same reason.
            eligible.sort(key=lambda x: (
                0 if self.prev_rest.get(str(x.get("playSchdlNo"))) is None else 1,
                hhmm_to_minutes(x.get("playStartTime")) or 0))
            summary = ", ".join(
                "{0}({1} slots)".format(fmt_hhmm(x.get("playStartTime")), x.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")))
                for x in sorted(eligible, key=lambda y: hhmm_to_minutes(y.get("playStartTime")) or 0))
            log("{0}: {1}".format(fmt_de(play_de), summary))
            for x in eligible:
                self.sweep_summary.append((x.get("playDe"), x.get("playStartTime"),
                                           x.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")), x.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))))
            for item in eligible:
                self.handle_session(item, is_first_sweep)
            self.c.success()
            did_work = True
        # What this sweep saw, kept for /status (a sweep cut short by the soft
        # deadline still reports the dates it did read).
        if self.sweep_summary:
            self.last_sweep = list(self.sweep_summary)
            self.last_sweep_at = time.time()
        if self.stats["sessions"] and self.stats["unknown"] >= self.stats["sessions"]:
            raise ApiError("UNKNOWN: every session returned an inconsistent answer")
        if not ok_dates and last_error is not None:
            raise last_error      # nothing was read at all -> backoff / failure alert
        if not dates_fresh:
            # Swept stale dates: slots may still have been alerted, but
            # this must not count as a successful sweep / reset failures.
            log("date list refresh failed - sweep not counted as success", "WARN")
            return False
        if self.stats.get("slot_needed") and not self.stats.get("slot_ok"):
            log("every needed grid check failed - sweep not a success", "WARN")
            return False
        if did_work:
            self.maybe_heartbeat()
        return did_work


# ======================================================================
# 6) VPN fallback (free VPN Gate) - when the site blocks overseas/cloud IPs
# ======================================================================
#
# Security rules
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
    raw = CONFIG.get("VPN_HOSTS") or _t("ZzIJuQKZdZYcqQbD4F/50vmhO0gTnBgbe2FZSyAPUzbRFWiPgbi3uoim6+Lp52HlGpYW")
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
        # ProviderClient.verify_access). Raises Blocked on a block /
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
        self.host_ips = {}     # host -> [ipv4] routed through the tunnel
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
    def _all_routed_ips(self):
        """Every IP this tunnel carries: the primary host's and the rest."""
        seen = []
        for host_ips in (self.host_ips or {}).values():
            for ip in host_ips or []:
                if ip not in seen:
                    seen.append(ip)
        for ip in self.target_ips or []:
            if ip not in seen:
                seen.append(ip)
        return seen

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
        self.host = hosts[0] if hosts else _t("ZzLT4C0hqqqvN4qxyjgOg+pvwH67cCUmyb0D0rkd/Be7YOfGsICAavpkaESHNgYlgqj7")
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
                    for host, host_ips in (self.host_ips or {self.host: self.target_ips}).items():
                        if host_ips:
                            VPN_ROUTE_PIN[host] = host_ips[0]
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
        hijacked session to a WAF, which can answer with a fake "nothing open" page.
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
        # Every watched host rides the same tunnel, the primary one first. A
        # second source on another host needs its own exit address, so its
        # IPs are resolved before the tunnel comes up and routed with it.
        self.host_ips = {self.host: ips}
        for host in vpn_hosts():
            if host in self.host_ips:
                continue
            extra = resolve_ipv4(host)
            if extra:
                self.host_ips[host] = extra
            else:
                log("{0} DNS lookup failed - not routed through the tunnel".format(host), "WARN")
        if not self.tmpdir:
            self.tmpdir = tempfile.mkdtemp(prefix="monitor-vpn-")
        # The config file name carries a marker so teardown can pkill -f it reliably
        cfg_path = os.path.join(self.tmpdir, "monitor-vpn.ovpn")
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
        for host, host_ips in self.host_ips.items():
            for ip in host_ips:
                cmd += ["--route", ip, "255.255.255.255"]

        log("openvpn start: {0}:{1} ({2}) - only the watched hosts' IPs {3} through the tunnel".format(
            server["ip"], server["port"], server["proto"], ", ".join(self._all_routed_ips())))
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
        for host, host_ips in (self.host_ips or {self.host: self.target_ips}).items():
            for ip in host_ips:
                rc, out = _run(["ip", "route", "get", ip], timeout=5)
                log("route {0} {1} -> {2}".format(host, ip, " ".join(out.split())))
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
            _run(["sudo", "-n", "pkill", "-f", "monitor-vpn"], timeout=8)
            log("openvpn stopped (pid {0})".format(pid or "-"))
            self.proc = None
            self._new_ip()
        for ip in self._all_routed_ips():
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
        ok = (telegram_send_photo(it["text"], it.get("photo"), chats=it.get("chats") or None)
              if it.get("photo")
              else telegram_send(it["text"], chats=it.get("chats") or None))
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
    plain route. A send that works drops the entry and marks its slots as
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
            slots = it.get("slots") or []
            if slots and CONFIG.get("GRID_IMAGE", True):
                photo = render_grid(
                    slots, it.get("meta") or {},
                    watcher.s_rows, watcher.s_slot_lo, watcher.s_slot_hi,
                    watcher.target_rows, watcher.target_slot_lo, watcher.target_slot_hi,
                    axis=AXIS_ASCII["main"], new_cells=it.get("new_names") or [])
        ok = telegram_send_photo(it["text"], photo, chats=it.get("chats") or None) \
            if photo else telegram_send(it["text"], chats=it.get("chats") or None)
        if ok:
            sent += 1
            watcher.mark_notice()
            slots = [(r, n) for r, n in (it.get("slot_names") or [])]
            if it.get("schdl_no") and slots:
                watcher.mark_alerted_at(str(it["schdl_no"]), slots)
            log("undelivered alert sent: {0}".format(it.get("label") or ""))
            urgent_slots = [(r, n) for r, n in (it.get("urgent_s_slots") or [])]
            if urgent_slots:
                watcher.start_urgent_alert(it.get("meta") or {}, urgent_slots)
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
# 7) second source: one dated slate of fixed sessions
# ======================================================================
# A different provider's public schedule answer, read once per run beside the
# sweep above. Its host answers only from a domestic address, so it rides the
# same tunnel (see VPN_HOSTS). Here only a grown free count is news - a
# cancelled link - never the first sighting, and never a sold-out one.

SECOND_TIME_KEYS = ("scnsrttm", "scnstarttm", "scnsttm", "scnfrtm", "starttm", "sttm")
SECOND_FREE_KEYS = (_t("ZzJlmGrwz6kTDW1QLFtSvAHmXe9z+zCzYwYXsavKZinLuUggcVGDRFmoaA=="), _t("ZzI2I0DRFd5z75RfLOg0i+lkmeZATBLaK7GHf4g1+CLX2ykFDtH5P5B94mWv9SWIVQ=="), _t("ZzLiLY9uZFZOvvfyQHXMzH635OTuF/0T5soCIkiKQcaHydGJaNNgfb+uOVA="), _t("ZzKMzyTzxFEBZJM4ZJIjOotAhsy3nV7O4JnIFXohSceSwdSfKWAswWbS7dzL"),
                    _t("ZzIJxLC3vbpJkDHpM+KH+zmtmm4qCjDYa4xc8MceCliW2eHnbtz1Vt2NqmrOKA=="), _t("ZzKkhycwTTRQj7IsO5bzhEgvXgOWdmqE1/91TqYOhHpmJ4xrmgfNEKo2jno0zeevhJA="))
SECOND_TOTAL_KEYS = ("stcnt", _t("ZzIUTdQpX87mFYOdOsUWmD4qRyMYbj4hwJOUVr8dpqCuKQfxrWVwUy9CCF0="), _t("ZzLOjT45gvswXdY5QkC6siTjjrjV+Z5zLNaUN9y+CiWNkjbO53DKXaBDnzerBg=="), _t("ZzIEVswfKgO7/LjAfgyS5jPaMZYYDrsKweR/k9thwvTnYSLUTfSJqLnXUhp9Kg=="))
SECOND_SEQ_KEYS = ("scnsseq", "genscnsseq", "scnseq")
SECOND_END_KEYS = ("scnendtm", "scnendtime", "endtm")
# Version of the rule that reads a cell map (which field marks a sold cell,
# where the zones are). Bump it when the reading changes, so a verdict kept
# from the older rule is asked again instead of silencing the picture.
SECOND_CELL_RULE = 4
SECOND_SUBJECT_KEYS = ("movnm", _t("ZzJ+T87cKJSb/+um9kfTbGSrS6gcTs1LoXAoCIsNDM3QAUMHSL7cHDw="), "movname")
SECOND_FRAME_NO_KEYS = ("scnsno", "scrnno")
SECOND_FRAME_NAME_KEYS = ("scnsnm", "exposcnsnm")


def second_hhmm(value):
    """'10:05' out of 10:05 / 1005 / 100500 / a yyyymmddhhmm stamp. '' if not a time."""
    text = str(value if value is not None else "").strip()
    digits = re.sub(r"[^0-9]", "", text)
    if not digits:
        return ""
    if len(digits) >= 8:
        digits = digits[-4:]      # a full stamp: keep hour and minute
    elif len(digits) == 6:
        digits = digits[:4]       # HHMMSS
    elif len(digits) < 4:
        digits = digits.zfill(4)
    elif len(digits) == 5:
        digits = digits[-4:]
    hh, mm = int(digits[:2]), int(digits[2:])
    if hh > 24 or mm > 59:
        return ""
    return "{0:02d}:{1:02d}".format(hh, mm)


def second_times():
    """The watched start times as 'HH:MM', in config order."""
    raw = CONFIG.get("SECOND_TIMES") or ""
    parts = [str(x) for x in raw] if isinstance(raw, (list, tuple)) else str(raw).split(",")
    out = []
    for part in parts:
        hhmm = second_hhmm(part)
        if hhmm and hhmm not in out:
            out.append(hhmm)
    return out


def _second_lower(mapping):
    """The mapping with lower-case keys (the source mixes cases)."""
    out = {}
    try:
        items = mapping.items()
    except AttributeError:
        return out
    for key, value in items:
        out[str(key).lower()] = value
    return out


def _second_walk(node, ctx=None):
    """Every mapping in the answer, with the scalar values of its ancestors.

    The schedule answer nests the same session under more than one branch
    (a title group, a site group, a slate), and the cell count can sit one
    level below the group and start time. Walking with the ancestors in hand
    reads either layout without pinning one key path.
    """
    if isinstance(node, dict):
        ctx = dict(ctx or {})
        for key, value in node.items():
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                ctx[str(key).lower()] = value
        yield node, ctx
        for value in node.values():
            for item in _second_walk(value, ctx):
                yield item
    elif isinstance(node, list):
        for value in node:
            for item in _second_walk(value, ctx):
                yield item


def _second_pick(local, ctx, keys):
    """First value for one of keys: the mapping's own first, then an ancestor's."""
    for src in (local, ctx or {}):
        for key in keys:
            value = src.get(key)
            if value in (None, ""):
                continue
            return value
    return None


def _second_int(value):
    """A non-negative int out of 6 / '6' / '006' / None (None stays None)."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not re.match(r"^-?[0-9]+$", text):
        return None
    return max(0, int(text))


def parse_second_sessions(payload, times, frame_no):
    """{'HH:MM': {free, total, seq, frame}} for the watched group and slate.

    A sold-out session is a real value (free 0), so only a session that
    carries no count at all is skipped.
    """
    wanted = None if times is None else set(times)
    target = str(frame_no or "").strip().lstrip("0")
    found = {}
    for mapping, ctx in _second_walk(payload):
        local = _second_lower(mapping)
        frame = str(_second_pick(local, ctx, SECOND_FRAME_NO_KEYS) or "").strip().lstrip("0")
        if frame != target:
            continue
        hhmm = second_hhmm(_second_pick(local, ctx, SECOND_TIME_KEYS))
        if not hhmm or (wanted is not None and hhmm not in wanted):
            continue
        free = _second_int(_second_pick(local, ctx, SECOND_FREE_KEYS))
        if free is None:
            continue
        item = {
            "free": free,
            "total": _second_int(_second_pick(local, ctx, SECOND_TOTAL_KEYS)),
            "seq": str(_second_pick(local, ctx, SECOND_SEQ_KEYS) or "").strip(),
            "frame": str(_second_pick(local, ctx, SECOND_FRAME_NAME_KEYS) or "").strip(),
            "end": second_hhmm(_second_pick(local, ctx, SECOND_END_KEYS)),
        }
        # One session may appear in several branches: keep the entry that
        # names its sequence (and a total) over a thinner duplicate.
        current = found.get(hhmm)
        if current is None or (bool(item["seq"]), item["total"] is not None) >= \
                (bool(current["seq"]), current["total"] is not None):
            found[hhmm] = item
    return found


def second_source_due(now=None):
    """(ready, reason): cancellations to the slate day, new-date probing past it."""
    if not CONFIG.get("SECOND_ENABLED", True):
        return False, "SECOND_ENABLED is off"
    _, probing = _new_date_window(
        "SECOND_LAST_DATE", "SECOND_NEW_DATE_UNTIL_DAYS", now)
    if not probing:
        return False, "the watched date and its new-date window are over ({0})".format(
            str(CONFIG.get("SECOND_LAST_DATE") or "").strip())
    return True, ""


def second_show_label(hhmm, date=None):
    """'12/17(목) 16:15' for an alert."""
    date = str(date or CONFIG.get("SECOND_DATE") or "")
    try:
        day = datetime.strptime(date, "%Y%m%d")
        return "{0}/{1}({2}) {3}".format(
            day.month, day.day, "월화수목금토일"[day.weekday()], hhmm)
    except Exception:
        return hhmm


def _carried_state(watcher, name):
    """The carried dict of one extra check, created on first use."""
    state = getattr(watcher, name, None)
    if not isinstance(state, dict):
        state = {}
        setattr(watcher, name, state)
    if not isinstance(state.get("prev"), dict):
        state["prev"] = {}
    return state


def second_state(watcher):
    """The carried dict for this source."""
    return _carried_state(watcher, "second_source")


def second_state_key(hhmm):
    return "{0}|{1}".format(str(CONFIG.get("SECOND_DATE") or ""), hhmm)



# ----------------------------------------------------------------------
# new-date notices for the two dated slates
# ----------------------------------------------------------------------
# The dated watches above only ever read their one slate, so a later date
# opening was invisible. These helpers carry the shared bookkeeping: a
# confirmed later date is queued once, announced once, and a refused send
# stays queued for the next probe instead of being consumed.

def _date_plus(date, days):
    try:
        return (datetime.strptime(str(date), "%Y%m%d")
                + timedelta(days=int(days))).strftime("%Y%m%d")
    except Exception:
        return ""


def _new_date_window(last_key, until_key, now=None):
    """(slate still watched, probing still open) for one dated watch."""
    last = str(CONFIG.get(last_key) or "").strip()
    today = (now or datetime.now()).strftime("%Y%m%d")
    if not last:
        return True, True
    try:
        until_days = int(CONFIG.get(until_key) or 0)
    except (TypeError, ValueError):
        until_days = 0
    return today <= last, today <= (_date_plus(last, until_days) or last)


def _new_date_lists(state):
    for key in ("known_dates", "pending_new_dates", "notified_new_dates"):
        if not isinstance(state.get(key), list):
            state[key] = []
    if not isinstance(state.get("new_date_sessions"), dict):
        state["new_date_sessions"] = {}
    return state


def _new_date_titles(config_key):
    """The titles new-date probing may announce, from a comma list."""
    raw = CONFIG.get(config_key) or ""
    parts = [str(x) for x in raw] if isinstance(raw, (list, tuple)) \
        else str(raw).split(",")
    return [p.strip() for p in parts if p.strip()]


def _new_date_title_allowed(subject, titles):
    """Whether a named subject is one of the new-date titles.

    An unnamed answer is not rejected: the second source is read by subject
    number, so its sessions are already that title's. A named subject that
    matches no allowed title is another subject and never announced.
    """
    name = str(subject or "").strip()
    if not name or not titles:
        return True
    return any(title in name for title in titles)


def _note_new_date_sessions(state, date, times, titles):
    """Remember one opened date's start times and titles for the notice
    and for /status, merging with anything already recorded for it."""
    _new_date_lists(state)
    entry = state["new_date_sessions"].get(str(date))
    if not isinstance(entry, dict):
        entry = {"times": [], "titles": []}
    for hhmm in sorted(str(t) for t in (times or []) if t):
        if hhmm not in entry["times"]:
            entry["times"].append(hhmm)
    entry["times"].sort()
    for title in (titles or []):
        title = str(title or "").strip()
        if title and title not in entry["titles"]:
            entry["titles"].append(title)
    state["new_date_sessions"][str(date)] = entry
    return entry


def _queue_new_dates(state, dates, sessions=None):
    """Queue confirmed later dates not announced yet. Returns the new ones.

    sessions, when given, maps a date to {"times": [...], "titles": [...]}
    so the notice and /status can name the shows, not only the day.
    """
    _new_date_lists(state)
    queued = []
    for date in sorted(str(d) for d in (dates or []) if d):
        detail = (sessions or {}).get(date) or {}
        if detail:
            _note_new_date_sessions(state, date, detail.get("times"),
                                    detail.get("titles"))
        if date not in state["known_dates"]:
            state["known_dates"].append(date)
        if date in state["notified_new_dates"] \
                or date in state["pending_new_dates"]:
            continue
        state["pending_new_dates"].append(date)
        queued.append(date)
    state["known_dates"].sort()
    state["pending_new_dates"].sort()
    return queued


def _new_date_baseline_done(state):
    """Whether a fresh state has already recorded what was open back then."""
    return bool(state.get("new_date_baseline_at"))


def _seed_new_date_baseline(state, dates, details=None):
    """A fresh state takes a baseline instead of announcing what is old.

    Without state.json (first run, an expired cache) every date that is
    already on sale looks like a date that just opened, and the run would
    send one notice per later date at once. So the first pass only records
    them: they are marked as told, remembered for /status, and the marker is
    kept in state.json. The next date that really opens is news again.
    """
    _new_date_lists(state)
    for date in sorted(str(d) for d in (dates or []) if d):
        detail = (details or {}).get(date) or {}
        if detail:
            _note_new_date_sessions(state, date, detail.get("times"),
                                    detail.get("titles"))
        if date not in state["known_dates"]:
            state["known_dates"].append(date)
        if date not in state["notified_new_dates"]:
            state["notified_new_dates"].append(date)
    state["known_dates"].sort()
    state["notified_new_dates"].sort()
    state["new_date_baseline_at"] = time.time()
    return state


def _new_date_day_line(state, date):
    """'12/18(금) 11:00 · 19:00 〈subject name〉' for one opened date."""
    entry = (state.get("new_date_sessions") or {}).get(str(date)) or {}
    line = fmt_de(str(date))
    times = [str(t) for t in (entry.get("times") or []) if t]
    if times:
        line += " " + " · ".join(sorted(times))
    titles = [str(t) for t in (entry.get("titles") or []) if t]
    if titles:
        line += " 〈" + ", ".join(titles) + "〉"
    return line


def _new_date_probe_due(state, gap_key, now=None):
    now = time.time() if now is None else now
    try:
        gap = float(CONFIG.get(gap_key) or 0)
    except (TypeError, ValueError):
        gap = 0
    last = float(state.get("new_date_checked_at") or 0)
    if gap > 0 and last and (now - last) < gap:
        return False
    state["new_date_checked_at"] = now
    return True


def _deliver_new_date_notice(watcher, state, axis_key, label, link_url):
    """Announce every queued date once; a failure stays queued."""
    _new_date_lists(state)
    pending = sorted(state["pending_new_dates"])
    if not pending:
        return 0
    days = ", ".join(fmt_de(d) for d in pending)
    lines = ["📅 " + axis_tag(axis_key) + "새 날짜가 열렸어요", ""]
    lines.extend("📅 " + _new_date_day_line(state, d) for d in pending)
    if label:
        lines.append("📌 " + str(label))
    lines.extend(["", _t("ZzIWQ6Jf2VO/ZRFlBtykJzIeX7DsF2e5ikuSvqnYDLH5+PCSijL8+SiPg1Dz").format(link_url or "")])
    wanted = list(pending)

    def _sent():
        for date in wanted:
            if date in state["pending_new_dates"]:
                state["pending_new_dates"].remove(date)
            if date not in state["notified_new_dates"]:
                state["notified_new_dates"].append(date)
        state["notified_new_dates"].sort()
        watcher.mark_notice()

    def _failed():
        log("{0}: new-date notice not delivered - the next probe retries it"
            .format(axis_key), "WARN")

    result = deliver_alert("\n".join(lines), on_sent=_sent, on_fail=_failed)
    log("{0}: new-date notice {1} ({2})".format(axis_key, days, result))
    return len(wanted) if result == "sent" else 0


def second_fetch_once(date=None, title_no=None):
    """One read of the schedule answer. Raises ApiError on any failure."""
    origin = str(CONFIG.get("SECOND_ORIGIN") or "").rstrip("/")
    headers = browser_fetch_headers(
        origin, str(CONFIG.get("SECOND_PAGE_URL") or origin + "/"))
    params = {
        "coCd": str(CONFIG.get("SECOND_COMPANY_CODE") or ""),
        _t("ZzICNW91PY055voMIjVKIWqGrsUKGNlm5Yz7DD5EQauRsHMN4Ydzfw=="): str(CONFIG.get("SECOND_SITE_NO") or ""),
        _t("ZzL1wvFeOJOM+WVjhkr9bFwllXxZLVxO7wneqW+9nuPEUA3Ou/EMoQ=="): str(date or CONFIG.get("SECOND_DATE") or ""),
        _t("ZzJKcOB9bhWn8iKHvmhvfY9/HHy4qn32E7V6sVa62FRgRycPFnj5"): str(title_no or CONFIG.get("SECOND_TITLE_NO") or ""),
        _t("ZzICsrWuqB3y2P4oicixDgQ7VQvinoPhjYSxv252Bmtvd13dbaA7GGRflKur"): str(CONFIG.get("SECOND_SCOPE_CODE") or ""),
    }
    try:
        r = requests.get(str(CONFIG.get("SECOND_API_URL") or ""), params=params,
                         headers=headers,
                         timeout=float(CONFIG.get("SECOND_TIMEOUT_SEC") or 20))
    except requests.RequestException as e:
        raise ApiError("request failed: {0}".format(e))
    body = r.text or ""
    content_type = str(r.headers.get("Content-Type") or "")
    if r.status_code != 200:
        raise ApiError("HTTP {0}".format(r.status_code))
    if "json" not in content_type.lower() and body.lstrip().startswith("<"):
        raise ApiError("a web page came back instead of json (blocked)")
    try:
        payload = r.json()
    except ValueError as e:
        raise ApiError("answer is not json: {0}".format(e))
    if not isinstance(payload, dict) or str(payload.get("statusCode")) != "0":
        raise ApiError("status {0}".format(
            payload.get("statusCode") if isinstance(payload, dict) else "?"))
    return payload


def second_min_free(hhmm):
    """The free count a session must reach before it counts as a cancellation.

    Below its floor only the cells that are never really taken are left (the
    wheelchair spaces, and on one session a corner cell a link keeps
    releasing), so a count moving inside that range is not news. A time not
    named in SECOND_MIN_FREE falls back to SECOND_MIN_FREE_DEFAULT; 0 means
    no floor at all.
    """
    wanted = second_hhmm(hhmm)
    raw = CONFIG.get("SECOND_MIN_FREE")
    table = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            table[second_hhmm(key)] = value
    else:
        for part in str(raw or "").split(","):
            key, _, value = part.partition("=")
            key = second_hhmm(key)
            if key:
                table[key] = value
    value = _second_int(table.get(wanted))
    if value is None:
        value = _second_int(CONFIG.get("SECOND_MIN_FREE_DEFAULT")) or 0
    return value


def second_fetch(bypass=None, date=None, title_no=None):
    """Read once, and once more on the tunnel's other address if it failed."""
    try:
        return second_fetch_once(date, title_no)
    except ApiError as first:
        host = str(CONFIG.get("SECOND_HOST") or "")
        ips = [ip for ip in ((getattr(bypass, "host_ips", {}) or {}).get(host) or [])
               if ip != VPN_ROUTE_PIN.get(host)]
        if not ips:
            raise
        VPN_ROUTE_PIN[host] = ips[0]
        log("second source: first answer failed ({0}) -> retrying on {1}".format(first, ips[0]),
            "WARN")
        return second_fetch_once(date, title_no)


# A cell is on sale when the answer says both of these: the run's own log
# (2026-12-15) showed 00/Y exactly equal to the schedule's free count, while
# 00/N and 01/N were cells that cannot be sold.
SECOND_CELL_FREE_STATUS = "00"
SECOND_CELL_FREE_SALE = "Y"


def _second_cell_free(status, sale, pass_sold):
    """Whether one cell of a layout answer can be bought right now."""
    if status or sale:
        return status == SECOND_CELL_FREE_STATUS and sale == SECOND_CELL_FREE_SALE
    return not pass_sold          # a thinner answer: only the pass marker


def second_subject_name(payload):
    """The subject the schedule answer is for (the answer's own name)."""
    for mapping, ctx in _second_walk(payload):
        value = _second_pick(_second_lower(mapping), ctx, SECOND_SUBJECT_KEYS)
        if value and str(value).strip():
            return html.unescape(str(value).strip())
    return ""


def _second_cell_objects(payload, limit=6000):
    """Every cell object of a layout answer, wherever the answer nests it."""
    out = []

    def walk(node, depth=0):
        if len(out) >= limit or depth > 10:
            return
        if isinstance(node, dict):
            local = dict((str(k).lower(), v) for k, v in node.items())
            if local.get(_t("ZzI9bP+D1pnhtZZ/T+YYQF8lEkAzcoguW+5jgNvm87DKV41vN1PZSx8Sug==")) not in (None, "") \
                    and local.get(_t("ZzIMOE0wMi9JgYsKTVCs/RPOB8gbThf2bjnj1BQtjJVfs/kQi8wV9A==")) not in (None, ""):
                out.append(local)
                return
            for value in node.values():
                walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1)

    walk(payload)
    return out


def second_cell_map(session):
    """(entries, note): the session's whole cell layout, or ([], why not).

    Read from the endpoint the cell-selection page itself calls, without a
    sign-in: if the site insists on a customer number the answer says so and
    the caller keeps the plain count. Nothing is drawn from a guess.
    """
    url = str(CONFIG.get("SECOND_CELL_URL") or "").strip()
    if not url:
        return [], "SECOND_CELL_URL is empty"
    origin = str(CONFIG.get("SECOND_ORIGIN") or "").rstrip("/")
    headers = browser_fetch_headers(
        origin, str(CONFIG.get("SECOND_PAGE_URL") or origin + "/"))
    params = {
        "coCd": str(CONFIG.get("SECOND_COMPANY_CODE") or ""),
        _t("ZzICNW91PY055voMIjVKIWqGrsUKGNlm5Yz7DD5EQauRsHMN4Ydzfw=="): str(CONFIG.get("SECOND_SITE_NO") or ""),
        _t("ZzL1wvFeOJOM+WVjhkr9bFwllXxZLVxO7wneqW+9nuPEUA3Ou/EMoQ=="): str(CONFIG.get("SECOND_DATE") or ""),
        _t("ZzLv34+BIxwI0L2VVvYCtpMAtr/VMe9RnCX42Zrrs+CvpoJ+BZKTmg=="): str(CONFIG.get("SECOND_FRAME_NO") or ""),
        _t("ZzIvBj1Wk79mEWzYqH3yVPZKxuusHO4Jj/Yb9rCHXs8JNklqiZdpTzc="): str(session.get("seq") or ""),
        # The cell-selection page asks for area 001 with a customer grade; a
        # blank area answers with the room but without the cell states.
        _t("ZzJSAAr5znV/LXPTAR60m/u/SiddWEaEoKeaHGUMk57q5wssWhYWtkA/mpc="): str(CONFIG.get("SECOND_CELL_AREA") or "001"),
        "cusgdCd": str(CONFIG.get("SECOND_CELL_CUSGD") or "01"),
    }
    # A customer number, when the user keeps one in the environment: it is a
    # personal value, so it is read from there only and never written down.
    cust_no = os.environ.get(_t("ZzKmUAbtpsyIrHGuQTMkhWDb/8DizWP2BUt5eWvYsDZZgSm3vkuC04IzMzp3"), "").strip()
    if cust_no:
        params["custNo"] = cust_no
    try:
        r = requests.get(url, params=params, headers=headers,
                         timeout=float(CONFIG.get("SECOND_TIMEOUT_SEC") or 20))
    except requests.RequestException as e:
        return [], "request failed: {0}".format(type(e).__name__)
    if r.status_code != 200:
        return [], "HTTP {0}".format(r.status_code)
    try:
        payload = r.json()
    except ValueError:
        return [], "the answer is not json (blocked?)"
    if not isinstance(payload, dict):
        return [], "the answer is not an object"
    if str(payload.get("statusCode")) != "0":
        return [], "status {0} {1}".format(
            payload.get("statusCode"), str(payload.get("statusMessage") or "").strip())
    cells = _second_cell_objects(payload)
    if not cells:
        return [], "no cell in the answer"
    entries = []
    kinds = {}
    statuses = {}
    pairs = {}
    areas = {}
    taken = 0
    for cell in cells:
        row = str(cell.get(_t("ZzI9bP+D1pnhtZZ/T+YYQF8lEkAzcoguW+5jgNvm87DKV41vN1PZSx8Sug==")) or "").strip().upper()
        no = _second_int(cell.get(_t("ZzIMOE0wMi9JgYsKTVCs/RPOB8gbThf2bjnj1BQtjJVfs/kQi8wV9A==")))
        if not row or no is None:
            continue
        kind_name = str(cell.get("stkndnm") or "").strip()
        if kind_name:
            kinds[kind_name] = kinds.get(kind_name, 0) + 1
        status = str(cell.get(_t("ZzJ+uC20qLWwVMJK+VEgNH/0U/pbjpj556EHS7oiqc/9SqCjtJY1BINWYkQ=")) or "").strip()
        statuses[status] = statuses.get(status, 0) + 1
        sale = str(cell.get(_t("ZzLdPZBnnkq+MAPOFEBDjK6jNu/SHDOCgwHczuZrQTYadNh5nwwZAOj0sGE=")) or "").strip().upper()
        pairs[(status, sale)] = pairs.get((status, sale), 0) + 1
        area = str(cell.get(_t("ZzLLrHWES5PfPR/DnC6GKFRcZZaU6rhuc6oSNFHCNB9QCMes82dytENlCzI=")) or "").strip()
        areas[area] = areas.get(area, 0) + 1
        sold = str(cell.get("movatktno") or "").strip() != ""
        if sold:
            taken += 1
        available = _second_cell_free(status, sale, sold)
        entries.append({"rowNm": row, _t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw=="): no,
                        _t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64="): "GERN_SELL" if available else "TAKEN",
                        "stkndNm": kind_name,
                        "stkndCd": str(cell.get("stkndcd") or "").strip(),
                        _t("ZzJGeHUWDiqlfOvLj0cHygOje4kDouL530UOcDzDBNgXpiVxWyojG3zYYs4="): status,
                        _t("ZzIXV6VMuU9nlUIIt9YMz9t0ECqUIqBYfqX7D3gDOixxEwyDfL+skIc7nlg="): sale})
    # The answer's own vocabulary, once: which field marks a sold cell is not
    # documented anywhere, so the run says what it saw instead of guessing.
    log("second source: cell fields {0}".format(", ".join(
        "{0}={1}".format(k, str(cells[0].get(k))[:16]) for k in sorted(cells[0]))[:400]))
    log("second source: cell map {0} cell(s) read, {1} free, sold-marker hits {2} ({3})".format(
        len(entries), len([x for x in entries if x[_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")] == "GERN_SELL"]), taken,
        ", ".join("{0}={1}".format(k, v) for k, v in sorted(kinds.items()))))
    shape = {}
    for entry in entries:
        shape.setdefault(str(entry.get("rowNm") or ""), []).append(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
    log("second source: cell rows {0}".format(", ".join(
        "{0}:{1}-{2}".format(row, min(numbers), max(numbers))
        for row, numbers in sorted(shape.items()))[:400]))
    log("second source: cell free {0}".format(
        ", ".join("{0}{1}".format(x["rowNm"], x[_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")])
                  for x in entries if x[_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")] == "GERN_SELL")[:300] or "none"))
    log("second source: cell areas {0}".format(
        ", ".join("{0}={1}".format(code or "-", count)
                  for code, count in sorted(areas.items(), key=lambda x: -x[1])[:6])))
    log("second source: cell status x sale {0}".format(
        ", ".join("{0}/{1}={2}".format(code or "-", sale or "-", count)
                  for (code, sale), count in sorted(pairs.items(), key=lambda x: -x[1])[:8])))
    if not entries:
        return [], "no cell with a row and a number"
    return entries, ""


def second_cellmap_verdict(watcher, sessions):
    """(ok, note): whether the cell map answers, and whether it can be trusted.

    Asked once and remembered in state.json for SECOND_CELL_PROBE_HOURS: the
    endpoint belongs to the cell-selection page, so it may want a customer
    number. A picture is only drawn when the map's own free count matches the
    schedule's, because a wrong mapping would draw a wrong group; when it does
    not, the mismatch is logged with the answer's fields and the alert keeps
    the plain count until the mapping rule changes (SECOND_CELL_RULE).
    """
    if not CONFIG.get("SECOND_CELLMAP", True):
        return False, "SECOND_CELLMAP is off"
    state = second_state(watcher)
    saved = state.get("cellmap") if isinstance(state.get("cellmap"), dict) else {}
    try:
        hours = float(CONFIG.get("SECOND_CELL_PROBE_HOURS") or 24)
    except (TypeError, ValueError):
        hours = 24
    at = float(saved.get("at") or 0)
    if saved and at and (time.time() - at) < hours * 3600 \
            and saved.get("rule") == SECOND_CELL_RULE:
        return bool(saved.get("ok")), str(saved.get("note") or "")
    probe = None
    for hhmm in second_times():
        item = sessions.get(hhmm)
        if isinstance(item, dict) and item.get("seq"):
            probe = item
            break
    if probe is None:
        return False, "no session with a sequence number to probe"
    entries, note = second_cell_map(probe)
    ok = bool(entries)
    expected = _status_int(probe.get("free"))
    if ok and expected is not None:
        free = len([x for x in entries if x[_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")] == "GERN_SELL"])
        if abs(free - expected) > max(2, int(expected * 0.2)):
            ok = False
            note = ("the map shows {0} free but the schedule says {1} "
                    "(sold-cell field unread)".format(free, expected))
            log("second source: " + note, "WARN")
    state["cellmap"] = {"ok": ok, "at": time.time(), "note": note,
                        "expected": expected, "rule": SECOND_CELL_RULE}
    log("second source: cell map {0} ({1})".format(
        "available" if ok else "unavailable - alerts keep the plain count",
        note or "read"))
    return ok, note


def second_cell_zones(entries):
    """(top cells, block cells, every cell) read from the group's numbering.

    The block is the cells near each row's own centre, so a group whose rows
    are offset still gets its middle. The top tier is the same idea on the
    centre rows with a narrower band. Nothing is assumed about the room.
    """
    rows = {}
    cells = set()
    for entry in entries or []:
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if not row or no is None:
            continue
        cells.add((row, no))
        rows.setdefault(row, []).append(no)
    block_rows = set(str(CONFIG.get("SECOND_TARGET_ROWS") or "").upper())
    top_rows = set(str(CONFIG.get("SECOND_TOP_ROWS") or "").upper())
    try:
        band = int(CONFIG.get("SECOND_BAND") or 0)
        top_band = int(CONFIG.get("SECOND_TOP_BAND") or 0)
    except (TypeError, ValueError):
        band, top_band = 0, 0
    top, block = set(), set()
    for row, numbers in rows.items():
        if not numbers:
            continue
        centre = (min(numbers) + max(numbers)) / 2.0
        for no in numbers:
            if (not block_rows or row in block_rows) and abs(no - centre) <= band:
                block.add((row, no))
            if row in top_rows and abs(no - centre) <= top_band:
                top.add((row, no))
    return top, block, cells


def second_free_slots(entries, block, top):
    """(free block cell names, free top-tier names) of one layout."""
    names, best = [], []
    for entry in entries or []:
        if entry.get(_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")) != "GERN_SELL":
            continue
        if "장애" in str(entry.get("stkndNm") or "") \
                or "휠체어" in str(entry.get("stkndNm") or ""):
            continue                     # a wheelchair space is not a cell to take
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if not row or no is None:
            continue
        name = "{0}{1}".format(row, no)
        if (row, no) in (block or set()):
            names.append(name)
            if (row, no) in (top or set()):
                best.append(name)
    names.sort()
    best.sort()
    return names, best


def second_caption(hhmm, before, after, item, subject, detail=None, note=""):
    """One cancelled session in the sweep's shape, for the second source."""
    detail = detail or {}
    date = str(CONFIG.get("SECOND_DATE") or "")
    start = second_show_label(hhmm, date)          # '12/17(목) 16:15'
    end = fmt_hhmm(item.get("end")) if item.get("end") else ""
    if end in ("00:00", "0"):
        end = ""
    label = str(CONFIG.get("SECOND_LABEL") or "").strip()
    lines = ["🎯 " + axis_tag("second") + _t("ZzKIlVuqLwwY+9DzzLn+VLqkwIJHzV+GDuVVr5KH+z1jpgbWiqxw36M0uhGlsrrr07tOcg7xAmLtsA=="), ""]
    lines.append("📅 {0}{1}".format(start, "~" + end if end else ""))
    lines.append("📌 " + (axis_line(subject, _t("ZzI6z5gtFxaDGE4x0PmmXr+cwaZIS4e/qigJf9nd/QqkxW/X6Rg=") + label if label else "",
                                     item.get("frame")) or _t("ZzLyrfR/YRWBGz/BsYGRi6Tn53Rt4ZqhDc9cg+QFyaRva5ZkYfeKhqZKMkQRojTTjG4u")))
    lines.append("📊 여유 {0} / 전체 {1}".format(after, item.get("total") or "?"))
    lines.append(Watcher.rest_change_line(after, before))
    lines.append("")
    if detail.get("slots") or detail.get("cells"):
        block_rows = str(CONFIG.get("SECOND_TARGET_ROWS") or "").upper()
        top_rows = str(CONFIG.get("SECOND_TOP_ROWS") or "").upper()
        lines.extend(cells_block(
            detail.get("slots"), detail.get("best"), detail.get("cells"),
            "중앙블록 {0} · ★ {1} 정중앙".format(block_rows or "전체", top_rows or "-"),
            top_rows))
        if detail.get("new"):
            lines.append("")
            lines.append("🆕 새로 열린 항목: " + ", ".join(detail["new"][:16]))
    else:
        lines.append(_t("ZzISv88+HlrxOnYbqQyFyGFahY2JfQWUVkismZbVYlS81oh9QB4ttVuENcPCPg7Qq+63XJJBRzhDtP84eH8N9DVfOw8=") + (" ({0})".format(note) if note else ""))
    lines.append("")
    lines.append(_t("ZzJe36LgiavIalkfRYOWy8QNYoA7ZFVwtNFQXH/fGuWsrtMJwNWBmOJbMIJH8UQEAMbWP8OPi680yODFuHSeITvnP+ZqyKybddRQqS08WzzEL60SyBLv"))
    lines.append("")
    lines.append(_t("ZzID3e5u6/S2BQxjxzmnrWo5s5PI9Br3t8n+QX0mxPDwLgyZwvnag5QXYj6F").format(str(CONFIG.get("SECOND_LINK_URL") or "")))
    return "\n".join(lines)


def second_meta(hhmm, item):
    """The session in the shape render_grid reads."""
    return {"playDe": str(CONFIG.get("SECOND_DATE") or ""),
            "playStartTime": str(hhmm or "").replace(":", ""),
            "playEndTime": str(item.get("end") or "").replace(":", ""),
            _t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="): "",
            _t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"): item.get("frame") or "",
            _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"): item.get("free"),
            _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="): item.get("total")}



def second_new_date_probe(watcher, bypass=None):
    """Queue later dates whose watched group/title sessions have opened.

    Each later date is read on its own (the answer is per date); a date
    already announced or queued is not read again. A date with no session
    yet stays unknown, so the next probe asks again.
    """
    if not CONFIG.get("SECOND_NOTIFY_NEW_DATE", True):
        return 0
    if not CONFIG.get("NOTIFY_NEW_DATE", True):
        return 0
    state = second_state(watcher)
    _new_date_lists(state)
    if not _new_date_probe_due(state, "SECOND_NEW_DATE_GAP_SEC"):
        return _deliver_new_date_notice(
            watcher, state, "second", CONFIG.get("SECOND_LABEL"),
            CONFIG.get("SECOND_LINK_URL"))
    base = str(CONFIG.get("SECOND_DATE") or "").strip()
    today = datetime.now().strftime("%Y%m%d")
    try:
        lookahead = max(0, int(CONFIG.get("SECOND_NEW_DATE_LOOKAHEAD_DAYS") or 0))
    except (TypeError, ValueError):
        lookahead = 0
    titles = _new_date_titles("SECOND_NEW_DATE_TITLES")
    extra_nos = [p.strip() for p in
                 str(CONFIG.get("SECOND_NEW_DATE_EXTRA_TITLE_NOS") or "").split(",")
                 if p.strip()]
    confirmed = []
    details = {}
    for offset in range(1, lookahead + 1):
        date = _date_plus(base, offset)
        if not date or date < today:
            continue
        if date in state["notified_new_dates"] \
                or date in state["pending_new_dates"]:
            continue
        # The slate title by its own number, plus any extra title whose
        # number is configured; a named subject outside the allowed titles
        # is another subject and is never announced.
        for title_no in [None] + extra_nos:
            try:
                if title_no is None:
                    payload = second_fetch(bypass, date=date)
                else:
                    payload = second_fetch(bypass, date=date,
                                           title_no=title_no)
            except ApiError as e:
                log("second source: new-date probe {0} unread ({1})".format(
                    fmt_de(date), e), "DEBUG")
                continue
            subject = second_subject_name(payload)
            if not _new_date_title_allowed(subject, titles):
                continue
            sessions = parse_second_sessions(
                payload, None, str(CONFIG.get("SECOND_FRAME_NO") or ""))
            if sessions:
                if date not in confirmed:
                    confirmed.append(date)
                detail = details.setdefault(date, {"times": [], "titles": []})
                detail["times"].extend(sorted(sessions))
                if subject:
                    detail["titles"].append(subject)
    if not _new_date_baseline_done(state):
        # Fresh state: what is already on sale is a baseline, not news.
        _seed_new_date_baseline(state, confirmed, details)
        log("second source: new-date baseline recorded ({0} later date(s))"
            .format(len(confirmed)))
        return 0
    if confirmed:
        log("second source: later date(s) open: {0}".format(
            ", ".join(_new_date_day_line(
                {"new_date_sessions": dict(
                    (d, {"times": sorted(set(v["times"])),
                         "titles": v["titles"]})
                    for d, v in details.items())}, d)
                for d in confirmed)))
        _queue_new_dates(state, confirmed, details)
    return _deliver_new_date_notice(
        watcher, state, "second", CONFIG.get("SECOND_LABEL"),
        CONFIG.get("SECOND_LINK_URL"))


def second_source_check(watcher, bypass=None):
    """One read of the second source; alerts only on a grown free count.

    The first read of a slate only records the counts, so a restart (or a new
    state cache) never sends a burst of alerts. A count that grew means a
    link was cancelled. Every failure raises ApiError for the caller to
    log: this must never look like a failed sweep.
    """
    ready, why = second_source_due()
    if not ready:
        log("second source: skipped ({0})".format(why))
        return 0
    state = second_state(watcher)
    now = time.time()
    try:
        gap = float(CONFIG.get("SECOND_MIN_GAP_SEC") or 0)
    except (TypeError, ValueError):
        gap = 0
    last = float(state.get("checked_at") or 0)
    if gap > 0 and last and (now - last) < gap:
        log("second source: read {0:.0f}s ago, waiting".format(now - last), "DEBUG")
        return 0
    state["checked_at"] = now

    # A later date opening is news whether or not the slate day is over;
    # its failure must not take the cancellation read down with it.
    try:
        second_new_date_probe(watcher, bypass)
    except Exception as e:
        log("second source: new-date probe failed (ignored): {0}".format(e),
            "WARN")
    slate_active, _ = _new_date_window(
        "SECOND_LAST_DATE", "SECOND_NEW_DATE_UNTIL_DAYS")
    if not slate_active:
        return 0

    times = second_times()
    if not times:
        raise ApiError("SECOND_TIMES is empty")
    payload = second_fetch(bypass)
    sessions = parse_second_sessions(payload, times, str(CONFIG.get("SECOND_FRAME_NO") or ""))
    if not sessions:
        raise ApiError("no watched session in the answer (group {0}, {1})".format(
            CONFIG.get("SECOND_FRAME_NO"), CONFIG.get("SECOND_DATE")))

    prev = state["prev"]
    observed = dict((second_state_key(hhmm), int(item["free"]))
                    for hhmm, item in sessions.items())
    subject = second_subject_name(payload)
    # Whether the group's own cell states can be read decides how a growth is
    # judged: with them, the cells themselves say whether it is news; without
    # them, only the free count's floor can.
    supported, note = second_cellmap_verdict(watcher, sessions)
    grown = []
    ignored = []
    for hhmm in times:
        item = sessions.get(hhmm)
        if item is None:
            log("second source: {0} is missing from the answer".format(hhmm), "WARN")
            continue
        before = prev.get(second_state_key(hhmm))
        if before is None:
            continue
        after = int(item["free"])
        if after <= int(before):
            continue
        floor = second_min_free(hhmm)
        if not supported and floor and after < floor:
            ignored.append((hhmm, int(before), after, floor))
            continue
        grown.append((hhmm, int(before), after))

    if ignored:
        log("second source: ignored below the free floor: {0}".format(
            " / ".join("{0} {1}->{2} (needs {3})".format(h, b, a, f)
                      for h, b, a, f in ignored)))

    log("second source: {0}/{1} session(s) read ({2}){3}".format(
        len(sessions), len(times),
        ", ".join("{0}={1}".format(h, sessions[h]["free"]) for h in sorted(sessions)),
        " - baseline stored" if not prev else ""))
    # What this read saw, kept for /status (the counts alone, plus the name and
    # total when the answer carries them).
    state["last"] = {
        "date": str(CONFIG.get("SECOND_DATE") or ""),
        "at": now,
        "sessions": dict((h, {"free": int(item["free"]), "total": item.get("total"),
                              "frame": item.get("frame") or ""})
                         for h, item in sessions.items()),
        "subject": subject,
    }
    gh_summary("### second source\n\n"
               "- {0} group {1} on {2}: {3}/{4} session(s) read\n"
               "- free: {5}\n"
               "- cancellations: {6}".format(
                   str(CONFIG.get("SECOND_LABEL") or "second source"),
                   CONFIG.get("SECOND_FRAME_NO"), CONFIG.get("SECOND_DATE"),
                   len(sessions), len(times),
                   ", ".join("{0}={1}".format(h, sessions[h]["free"]) for h in sorted(sessions)),
                   len(grown)))

    if not grown:
        # A quiet run still records what was seen; the cell map verdict above
        # already answered whether the group can be read.
        state["prev"] = observed
        state["last_ok"] = now
        return 0

    log("second source: cancellation(s): {0}".format(
        " / ".join("{0} {1}->{2}".format(h, b, a) for h, b, a in grown)))
    # One message per cancelled session in the sweep's own shape, with the
    # group drawn for it when the cell map answers. The state moves only for
    # the sessions that really went out, so a refused send is seen again.
    if not supported:
        log("second source: no cell map ({0}) - alerts carry the count only".format(
            note or "?"))
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    state["alerted"] = alerted
    failed = set()
    quiet = set()
    for hhmm, before, after in grown:
        item = sessions.get(hhmm) or {}
        detail = {}
        photo = None
        if supported:
            entries, why = second_cell_map(item)
            if entries:
                top, block, cells = second_cell_zones(entries)
                names, best = second_free_slots(entries, block, top)
                if not names:
                    # The count grew, but not on a cell we would take: the
                    # cells that are still free sit outside the block (a
                    # corner cell, a wheelchair space). Not news.
                    log("second source: {0} {1}->{2} has no free cell in the "
                        "central block - not sent".format(hhmm, before, after))
                    quiet.add(hhmm)
                    continue
                key = second_state_key(hhmm)
                # Only a cell that opened since this session's last cell map
                # read is news; the same free cell is not sent twice.
                fresh, cell_before = new_free_cells(state, key, names)
                note_free_cells(state, key, names)
                if cell_before is not None and not fresh:
                    log("second source: {0} {1}->{2} but no newly opened "
                        "central cell ({3}) - not sent".format(
                            hhmm, before, after, ", ".join(names)))
                    quiet.add(hhmm)
                    continue
                detail = {"cells": cells, "slots": names, "best": best,
                          "new": fresh, "key": key, "seen_before": cell_before}
                if CONFIG.get("SECOND_GRID_IMAGE", True):
                    photo = render_grid(entries, second_meta(hhmm, item),
                                        set(), 0, 0, set(), 0, 0,
                                        s_cells=top, t_cells=block,
                                        axis=AXIS_ASCII["second"],
                                        new_cells=detail.get("new"))
                    if photo is None:
                        log("second source: picture not drawn, the alert goes as text",
                            "WARN")
            else:
                # The map was trusted a moment ago but this read failed: fall
                # back to the floor rather than to nothing.
                note = why
                floor = second_min_free(hhmm)
                if floor and after < floor:
                    log("second source: {0} {1}->{2} is below its floor and the "
                        "cell map is unreadable - not sent".format(hhmm, before, after))
                    quiet.add(hhmm)
                    continue
                log("second source: cell map read failed ({0}) - count only".format(why))
        caption = second_caption(hhmm, before, after, item, subject, detail, note)

        def _sent(hhmm=hhmm, after=after, names=detail.get("slots")):
            state["prev"][second_state_key(hhmm)] = int(after)
            if names:
                alerted[second_state_key(hhmm)] = list(names)

        def _failed(hhmm=hhmm, key=detail.get("key"),
                    cell_before=detail.get("seen_before")):
            failed.add(hhmm)
            if key:
                # Nobody saw it: the cells must still look new to the next read.
                restore_free_cells(state, key, cell_before)
            log("second source: alert not delivered - the next read retries it", "WARN")

        result = deliver_alert(caption, photo=photo, on_sent=_sent, on_fail=_failed)
        log("second source: alert {0} for {1}{2}".format(
            result, hhmm, " with picture" if photo else ""))
    for hhmm, item in sessions.items():
        if hhmm in failed:
            continue
        state["prev"][second_state_key(hhmm)] = int(item["free"])
    state["last_ok"] = now
    if len(failed) + len(quiet) < len(grown):
        watcher.mark_notice()
    return len(grown) - len(failed) - len(quiet)


# ======================================================================
# 8) extra session elsewhere: one branch, one date, one time
# ======================================================================
# An extra session of the same source at another branch (another city, a
# different title). It rides the sweep's own client and tunnel: nothing about
# the sweep's settings changes, and a failure here is logged and left alone.

def pinned_times():
    """The watched start times as 'HH:MM', in config order."""
    raw = CONFIG.get("PINNED_TIMES") or ""
    parts = [str(x) for x in raw] if isinstance(raw, (list, tuple)) else str(raw).split(",")
    out = []
    for part in parts:
        hhmm = second_hhmm(part)
        if hhmm and hhmm not in out:
            out.append(hhmm)
    return out


def pinned_due(now=None):
    """(ready, reason): cancellations to the slate day, new-date probing past it."""
    if not CONFIG.get("PINNED_ENABLED", True):
        return False, "PINNED_ENABLED is off"
    _, probing = _new_date_window(
        "PINNED_LAST_DATE", "PINNED_NEW_DATE_UNTIL_DAYS", now)
    if not probing:
        return False, "the pinned date and its new-date window are over ({0})".format(
            str(CONFIG.get("PINNED_LAST_DATE") or "").strip())
    return True, ""


def pinned_state(watcher):
    """The carried dict for this session."""
    return _carried_state(watcher, "pinned")


def pinned_find_sessions(client, date, times=None, any_time=False,
                         title_keyword=None):
    """{'HH:MM': {free, total, schdl, group, subject}} of the pinned branch."""
    branch = str(CONFIG.get("PINNED_TARGET_NO") or "")
    sessions, _, _ = client.premium_schedule(date, branch=branch)
    group = str(CONFIG.get("PINNED_GROUP_KEYWORD") or "").upper()
    title = str(CONFIG.get("PINNED_TITLE_KEYWORD") or "") \
        if title_keyword is None else str(title_keyword or "")
    wanted = None if any_time else set(times if times is not None
                                       else pinned_times())
    found = {}
    for item in sessions or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("playDe") or "") != date:
            continue
        if group and group not in str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").upper():
            continue
        subject = html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or ""))
        if title and title not in subject:
            continue
        hhmm = second_hhmm(item.get("playStartTime"))
        if not hhmm or (wanted is not None and hhmm not in wanted):
            continue
        free = _second_int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")))
        if free is None:
            continue
        found[hhmm] = {
            "free": free,
            "total": _second_int(item.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))),
            "schdl": str(item.get("playSchdlNo") or ""),
            "group": str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").strip(),
            "subject": subject,
            "end": second_hhmm(item.get("playEndTime")),
        }
    return found


def pinned_grid(client, session):
    """The group's cell entries for one session ([] when unreadable).

    The grid is the only place a slot name and the room's shape appear, so it
    is read once on a growth. A failure is logged and left alone: the count
    alone is still news.
    """
    try:
        entries = client.slots(session.get("schdl") or "", session.get("free") or 0,
                               session.get("total") or 0,
                               branch=str(CONFIG.get("PINNED_TARGET_NO") or ""))
    except (ApiError, GridUnavailable, requests.RequestException) as e:
        log("pinned: grid unavailable ({0})".format(e), "WARN")
        return []
    return [x for x in (entries or []) if isinstance(x, dict)]


def cell_cells(entries):
    """Every cell of a layout as (row, number) - an aisle is a hole in this set."""
    cells = set()
    for entry in entries or []:
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if row and no is not None:
            cells.add((row, no))
    return cells


# ----------------------------------------------------------------------
# what is new: the free cells a grid read found, remembered per session
# ----------------------------------------------------------------------
# Every axis that reads the group's own cell list on a grown count needs the
# same answer: is this a cell that was not free a moment ago, or the same one
# still sitting there? The last read's free cells are kept per session (in
# that axis's own state dict), so the alert carries only the cells that
# really opened - and a cell that is sold and freed again is news again.

def note_free_cells(state, key, names):
    """Remember the free cells this read found, for the next read to compare."""
    memory = state.get("cells")
    if not isinstance(memory, dict):
        memory = {}
        state["cells"] = memory
    memory[str(key)] = [str(x) for x in (names or [])]
    return memory[str(key)]


def new_free_cells(state, key, names):
    """(cells not free at this session's last read, that list or None).

    None means this session's cells were never read before, so every free
    cell of the block counts as news - but only cells that are really free.
    """
    memory = state.get("cells") if isinstance(state.get("cells"), dict) else {}
    before = memory.get(str(key))
    before_set = set(before or [])
    fresh = [str(x) for x in (names or []) if str(x) not in before_set]
    return fresh, (list(before) if before is not None else None)


def restore_free_cells(state, key, before):
    """Put the memory back after a read whose alert never reached anyone."""
    memory = state.get("cells")
    if not isinstance(memory, dict):
        memory = {}
        state["cells"] = memory
    if before is None:
        memory.pop(str(key), None)
    else:
        memory[str(key)] = [str(x) for x in before]



def split_slot(name):
    """'M12' -> ('M', 12); (\"\", None) for anything else."""
    match = re.match(r"^([A-Z]+)(\d+)$", str(name or "").strip().upper())
    if not match:
        return "", None
    return match.group(1), int(match.group(2))


def adjacent_pairs(names, cells):
    """'M12+M13' for free cells side by side, only when no aisle splits them."""
    free = set(names or [])
    pairs = []
    for name in names or []:
        row, no = split_slot(name)
        if not row or no is None:
            continue
        right = "{0}{1}".format(row, no + 1)
        if right in free and (row, no + 1) in (cells or set()):
            pairs.append("{0}+{1}".format(name, right))
    return pairs


def cells_block(names, best, cells, target_label, top_label=""):
    """The cell lines of a caption: the best row, the rest, adjacent pairs."""
    names = list(names or [])
    best = list(best or [])
    if not names:
        return [_t("ZzJEreoNIqJ8gjWnoGIdVgIGz6WnJefNL92dy/quNQXmTmWZqdIK0MOqtp3+yhmDo3j9V220voI9/DxkEwfV42gJHC8vLEHfAQJe").format(target_label)]
    lines = ["⭐ {0}".format(target_label)]
    if best:
        lines.append("   🏅 최우선{0}: {1}".format(
            "({0})".format(top_label) if top_label else "", ", ".join(best)))
    rest = [x for x in names if x not in best]
    if rest:
        shown = ", ".join(rest[:12])
        if len(rest) > 12:
            shown += " 외 {0}".format(len(rest) - 12)
        lines.append("   · 그 외: " + shown)
    pairs = adjacent_pairs(names, cells)
    if pairs:
        lines.append("🔗 연속: " + ", ".join(pairs[:3]))
    return lines


def pinned_free_slots(entries):
    """(central-block free slot names, best-row ones, best rows) from the grid.

    The block is the configured rows AND the configured cell numbers: a cell
    of row L outside the central columns (L1, L24) is not a cell the user
    would take, so it can never be the reason for an alert.
    """
    block = set(str(CONFIG.get("PINNED_BLOCK_ROWS") or "").upper())
    best_rows = set(str(CONFIG.get("PINNED_BEST_ROWS") or "").upper())
    blo = _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MIN")) or 0
    bhi = _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MAX")) or 0
    lo = _status_int(CONFIG.get("PINNED_BEST_SLOT_MIN")) or 0
    hi = _status_int(CONFIG.get("PINNED_BEST_SLOT_MAX")) or 0
    names = []
    best = []
    for entry in entries or []:
        if str(entry.get(_t("ZzLgaOIru4D7NjRmaSrIfDcnBvdsw4Nca74nFFPjU1I/NowmuKw55qQOy64=")) or "") != "GERN_SELL":
            continue
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if not row or no is None or (block and row not in block):
            continue
        if blo and bhi and not (blo <= no <= bhi):
            continue        # outside the central columns: not the user's cell
        names.append((row, no))
        if row in best_rows and lo <= no <= hi:
            best.append((row, no))
    names.sort()
    best.sort()
    return (["{0}{1}".format(r, n) for r, n in names],
            ["{0}{1}".format(r, n) for r, n in best],
            [r for r, _ in best])


def pinned_shape_probe(watcher, client, state, sessions):
    """Once a day: the group's own shape, so the picture's zones can be checked."""
    try:
        hours = float(CONFIG.get("PINNED_SHAPE_PROBE_HOURS") or 24)
    except (TypeError, ValueError):
        hours = 24
    saved = state.get("shape") if isinstance(state.get("shape"), dict) else {}
    at = float(saved.get("at") or 0)
    if saved and at and (time.time() - at) < hours * 3600:
        return saved
    item = None
    for hhmm in pinned_times():
        if isinstance(sessions.get(hhmm), dict):
            item = sessions[hhmm]
            break
    if item is None or not item.get("schdl"):
        return saved
    entries = pinned_grid(client, item)
    if not entries:
        return saved
    rows = {}
    for entry in entries:
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if row and no is not None:
            rows.setdefault(row, []).append(no)
    shape = {"at": time.time(), "cells": len(entries),
             "rows": dict((row, [min(numbers), max(numbers)])
                          for row, numbers in rows.items())}
    state["shape"] = shape
    log("pinned: group shape {0} cell(s), rows {1}".format(
        len(entries),
        ", ".join("{0}:{1}-{2}".format(row, value[0], value[1])
                  for row, value in sorted(shape["rows"].items()))[:400]))
    return shape


def pinned_meta(date, hhmm, item):
    """The session in the shape render_grid and the caption read it."""
    return {"playDe": date,
            "playStartTime": str(hhmm or "").replace(":", ""),
            "playEndTime": str(item.get("end") or "").replace(":", ""),
            _t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="): item.get("subject") or "",
            _t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"): item.get("group") or "",
            _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"): item.get("free"),
            _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="): item.get("total"),
            "playSchdlNo": item.get("schdl") or ""}


def axis_line(subject, label, group):
    """'subject · branch · group name' (no repeated part)."""
    parts = []
    for value in (subject, label, group):
        text = str(value or "").strip()
        if text and not any(text in existing for existing in parts):
            parts.append(text)
    return " · ".join(parts)


def pinned_caption(entry):
    """One cancellation in the sweep's own shape, for the pinned session."""
    meta = entry.get("meta") or {}
    lines = ["🎯 " + axis_tag("pinned") + _t("ZzKbeODq71mlOSixvVSX1Zyc2fLtui8AtrkqlPWBWS7IlC0OqY0ljQK2K5B17hJa2brDuWAkzXBFwg=="), ""]
    start = fmt_hhmm(meta.get("playStartTime"))
    end = fmt_hhmm(meta.get("playEndTime"))
    span = show_span(start, end)
    lines.append("📅 {0}  {1}".format(fmt_de(meta.get("playDe")), span))
    lines.append("📌 " + (axis_line(meta.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")),
                                     CONFIG.get("PINNED_LABEL"),
                                     meta.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"))) or _t("ZzLtHCQgLrXfN7QrAZ/Cebrn9qJ26Fg+mC7BBVTsWDnJth74d86r5pSaM7YAktFomvKl")))
    lines.append("📊 여유 {0} / 전체 {1}".format(
        entry.get("after"), meta.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")) or "?"))
    lines.append(Watcher.rest_change_line(entry.get("after"), entry.get("before")))
    lines.append("")
    block = str(CONFIG.get("PINNED_BLOCK_ROWS") or "").upper()
    best_rows = str(CONFIG.get("PINNED_BEST_ROWS") or "").upper()
    blo = _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MIN")) or 0
    bhi = _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MAX")) or 0
    lo = _status_int(CONFIG.get("PINNED_BEST_SLOT_MIN")) or 0
    hi = _status_int(CONFIG.get("PINNED_BEST_SLOT_MAX")) or 0
    lines.extend(cells_block(
        entry.get("slots"), entry.get("best"), entry.get("cells"),
        "중앙블록 {0} / {1}~{2} · ★ {3} {4}~{5}".format(block, blo, bhi, best_rows, lo, hi),
        best_rows))
    if entry.get("detail_failed"):
        lines.append(_t("ZzKoIqbaLWglhPFJMHiTYpt9fxXrWbBlVyhrSYkQSYvPH2oaZPjTZOkH7XhoPcXWKsjypeYgznsdp3e6iDNq4Wd2deC5y4O+J/Lc0QL/zfmG7C1Yd7g9gcIvKm0="))
    if entry.get("new"):
        lines.append("")
        lines.append("🆕 새로 열린 항목: " + ", ".join(entry["new"][:16]))
    lines.append("")
    lines.append(_t("ZzLYup3jwOgnc7deGrembmKazdkZ+ps9JWvGUz/tB2i0H/Op0wjdu6s15xDx").format(str(CONFIG.get("PINNED_LINK_URL") or "")))
    return "\n".join(lines)


def pinned_text(grown):
    """The cancellation message with the free central-block slots."""
    label = str(CONFIG.get("PINNED_LABEL") or "").strip()
    date = str(CONFIG.get("PINNED_DATE") or "")
    lines = ["🎬 " + axis_tag("pinned") + _t("ZzKEf2Rbj/5f5H+Suv4iTUvCoYHMlEWa4kHMSziBnwwpT3iHsnrxDLICo4LPaKHVyQpnUqPISZi0gqI="), ""]
    if label:
        lines.append(label)
    for item in grown:
        lines.append("· {0}  {1}석 → {2}석 (+{3})".format(
            second_show_label(item["hhmm"], date), item["before"], item["after"],
            item["after"] - item["before"]))
        if item.get("best"):
            rows = sorted(set(item.get("best_rows") or []))
            lines.append(_t("ZzL986AZWv1x7HgCHrNQliqrIH4k0D9rGwSXannY6omrdc7IqeQ2dMxc0YPmslM/TSNYyhxPiuVZy7/xfeWbsIHMSMxb/6X6zw==").format(
                "".join(rows), ", ".join(item["best"])))
        if item.get("slots"):
            rest = [x for x in item["slots"] if x not in (item.get("best") or [])]
            if rest:
                lines.append(_t("ZzIWKhYllk4+xhD+snu0ZA0JK/ZtrKt4Ebs4Efqh44XWnBtaAxoHk/83QidNulKU5BuP9wKKZHwAcwb/0gqj") + ", ".join(rest[:12]))
        elif item.get("detail_failed"):
            lines.append(_t("ZzKev30H5tsSU9Jn+LBdmfYVdjk7dn8PUDiOo4VfwaGKVxl+FRU95MZQsX3mEtFHtIaWSwoKZNzJYB8iWzSNAV/DBf7Gf4tki2p27xq+g4fxTNZirlQ35wQ+fg=="))
        if item.get("new"):
            lines.append("  🆕 새로 열린 항목: " + ", ".join(item["new"][:16]))
    lines.append("")
    lines.append(_t("ZzK+pmi38jRA7ctGZLhvONOd/RJ8z8/g07/n8VWBNFdLz4WjGDU5vpzsaMY4").format(str(CONFIG.get("PINNED_LINK_URL") or "")))
    return "\n".join(lines)



def pinned_new_date_probe(watcher, client):
    """Queue later dates whose group/title sessions have opened.

    The branch calendar names the open dates; a later date counts only
    once its own schedule carries a session of the watched group/title
    (any start time - a new date need not repeat the slate's time).
    """
    if not CONFIG.get("PINNED_NOTIFY_NEW_DATE", True):
        return 0
    if not CONFIG.get("NOTIFY_NEW_DATE", True):
        return 0
    state = pinned_state(watcher)
    _new_date_lists(state)
    if not _new_date_probe_due(state, "PINNED_NEW_DATE_GAP_SEC"):
        return _deliver_new_date_notice(
            watcher, state, "pinned", CONFIG.get("PINNED_LABEL"),
            CONFIG.get("PINNED_LINK_URL"))
    base = str(CONFIG.get("PINNED_DATE") or "").strip()
    today = datetime.now().strftime("%Y%m%d")
    _, open_dates, _ = client.premium_schedule(
        today, first=True, branch=str(CONFIG.get("PINNED_TARGET_NO") or ""))
    titles = _new_date_titles("PINNED_NEW_DATE_TITLES") or \
        [str(CONFIG.get("PINNED_TITLE_KEYWORD") or "")]
    confirmed = []
    details = {}
    for date in sorted(str(d) for d in (open_dates or []) if d):
        if date <= base or date < today:
            continue
        if date in state["notified_new_dates"] \
                or date in state["pending_new_dates"]:
            continue
        # Each allowed title on its own, so a date opening for either
        # subject counts and the notice can name both subjects' show times.
        for title in titles:
            sessions = pinned_find_sessions(
                client, date, any_time=True, title_keyword=title)
            if not sessions:
                continue
            if date not in confirmed:
                confirmed.append(date)
            detail = details.setdefault(date, {"times": [], "titles": []})
            detail["times"].extend(sorted(sessions))
            detail["titles"].extend(
                item.get("subject") for item in sessions.values()
                if item.get("subject"))
    if not _new_date_baseline_done(state):
        # Fresh state: what is already on sale is a baseline, not news.
        _seed_new_date_baseline(state, confirmed, details)
        log("pinned: new-date baseline recorded ({0} later date(s))"
            .format(len(confirmed)))
        return 0
    if confirmed:
        log("pinned: later date(s) open: {0}".format(
            ", ".join(fmt_de(d) for d in confirmed)))
        _queue_new_dates(state, confirmed, details)
    return _deliver_new_date_notice(
        watcher, state, "pinned", CONFIG.get("PINNED_LABEL"),
        CONFIG.get("PINNED_LINK_URL"))


def pinned_check(watcher, client):
    """One read of the extra session; alerts only on a grown free count.

    Same rule as the second source: the first read of the slate only records
    the counts, and a grown count means a link was cancelled. Raises
    ApiError on a failure so the caller can log it without touching the sweep.
    """
    ready, why = pinned_due()
    if not ready:
        log("pinned: skipped ({0})".format(why))
        return 0
    state = pinned_state(watcher)
    now = time.time()
    try:
        gap = float(CONFIG.get("PINNED_MIN_GAP_SEC") or 0)
    except (TypeError, ValueError):
        gap = 0
    last = float(state.get("checked_at") or 0)
    if gap > 0 and last and (now - last) < gap:
        log("pinned: read {0:.0f}s ago, waiting".format(now - last), "DEBUG")
        return 0
    state["checked_at"] = now

    try:
        pinned_new_date_probe(watcher, client)
    except Exception as e:
        log("pinned: new-date probe failed (ignored): {0}".format(e), "WARN")
    slate_active, _ = _new_date_window(
        "PINNED_LAST_DATE", "PINNED_NEW_DATE_UNTIL_DAYS")
    if not slate_active:
        return 0

    date = str(CONFIG.get("PINNED_DATE") or "")
    times = pinned_times()
    sessions = pinned_find_sessions(client, date, pinned_times())
    if not sessions:
        raise ApiError("no watched session at branch {0} on {1}".format(
            CONFIG.get("PINNED_TARGET_NO"), date))

    # The group's own shape, once a day: the picture's zones can be checked
    # against it instead of trusted.
    pinned_shape_probe(watcher, client, state, sessions)

    prev = state["prev"]
    observed = dict(("{0}|{1}".format(date, hhmm), int(item["free"]))
                    for hhmm, item in sessions.items())
    for hhmm in sorted(sessions):
        item = sessions[hhmm]
        log("pinned: {0} {1} / {2} ({3} free of {4}, schedule {5})".format(
            hhmm, item["group"], item["subject"], item["free"], item["total"] or "?",
            item["schdl"]))
    # What this read saw, kept for /status: the subject and group the schedule
    # itself named, so the answer does not have to guess them.
    state["last"] = {
        "date": date,
        "at": now,
        "sessions": dict((h, {"free": int(item["free"]), "total": item.get("total"),
                              "subject": item.get("subject") or "",
                              "group": item.get("group") or ""})
                         for h, item in sessions.items()),
    }
    grown = []
    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    state["alerted"] = alerted
    for hhmm in times:
        item = sessions.get(hhmm)
        if item is None:
            log("pinned: {0} is missing from the schedule".format(hhmm), "WARN")
            continue
        key = "{0}|{1}".format(date, hhmm)
        before = prev.get(key)
        if before is None:
            continue
        if int(item["free"]) <= int(before):
            continue
        entry = {"hhmm": hhmm, "key": key, "before": int(before), "after": int(item["free"]),
                 "slots": [], "best": [], "best_rows": [], "cells": set(),
                 "new": [], "seen_before": None, "grid_read": False,
                 "detail_failed": False, "photo": None,
                 "meta": pinned_meta(date, hhmm, item)}
        if CONFIG.get("PINNED_SLOT_DETAIL", True) and item.get("schdl"):
            entries = pinned_grid(client, item)
            slots, best, rows = pinned_free_slots(entries)
            entry.update(slots=slots, best=best, best_rows=rows,
                         cells=cell_cells(entries),
                         grid_read=bool(entries),
                         detail_failed=not entries)
            if entries:
                # The group's own cells decide: the central block must really
                # have a free cell, and it must be one that was not free at
                # this session's last read. The same cell still sitting there
                # is never news twice.
                fresh, seen_before = new_free_cells(state, key, slots)
                note_free_cells(state, key, slots)
                entry.update(new=fresh, seen_before=seen_before)
                if not slots:
                    log("pinned: {0} {1}->{2} has no free cell in the central "
                        "block - not sent".format(hhmm, before, item["free"]))
                    continue
                if seen_before is not None and not fresh:
                    log("pinned: {0} {1}->{2} but no newly opened cell in the "
                        "central block ({3}) - not sent".format(
                            hhmm, before, item["free"], ", ".join(slots)))
                    continue
            if entries and CONFIG.get("PINNED_GRID_IMAGE", True):
                entry["photo"] = render_grid(
                    entries, entry["meta"], set(rows),
                    _status_int(CONFIG.get("PINNED_BEST_SLOT_MIN")) or 0,
                    _status_int(CONFIG.get("PINNED_BEST_SLOT_MAX")) or 0,
                    set(str(CONFIG.get("PINNED_BLOCK_ROWS") or "").upper()),
                    _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MIN")) or 0,
                    _status_int(CONFIG.get("PINNED_BLOCK_SLOT_MAX")) or 0,
                    axis=AXIS_ASCII["pinned"], new_cells=entry["new"])
                if entry["photo"] is None:
                    log("pinned: picture not drawn, the alert goes as text", "WARN")
        grown.append(entry)

    log("pinned: {0}/{1} session(s) read ({2}){3}".format(
        len(sessions), len(times),
        ", ".join("{0}={1}".format(h, sessions[h]["free"]) for h in sorted(sessions)),
        " - baseline stored" if not prev else ""))
    gh_summary("### extra session\n\n"
               "- {0} branch {1} on {2}: {3}/{4} session(s) read\n"
               "- free: {5}\n"
               "- cancellations: {6}".format(
                   str(CONFIG.get("PINNED_LABEL") or "extra session"),
                   CONFIG.get("PINNED_TARGET_NO"), date, len(sessions), len(times),
                   ", ".join("{0}={1}".format(h, sessions[h]["free"]) for h in sorted(sessions)),
                   len(grown)))

    if not grown:
        state["prev"] = observed
        state["last_ok"] = now
        return 0

    log("pinned: cancellation(s): {0}".format(
        " / ".join("{0} {1}->{2}".format(x["hhmm"], x["before"], x["after"])
                  for x in grown)))
    # One message per cancelled session, each carrying its own picture; the
    # state moves only for the ones that really went out, so a refused send is
    # seen again as a growth on the next read.
    failed = set()
    for entry in grown:
        key = "{0}|{1}".format(date, entry["hhmm"])
        caption = pinned_caption(entry) if len(grown) == 1 else pinned_text([entry])

        def _sent(key=key, entry=entry):
            state["prev"][key] = int(entry["after"])
            if entry.get("slots"):
                alerted[key] = list(entry["slots"])
            state["last_ok"] = now
            watcher.mark_notice()

        def _failed(hhmm=entry["hhmm"], key=entry["key"],
                    seen_before=entry.get("seen_before"),
                    grid_read=entry.get("grid_read")):
            failed.add(hhmm)
            if grid_read:
                # Nobody saw it: the cells must still look new to the next read.
                restore_free_cells(state, key, seen_before)
            log("pinned: alert not delivered - the next read retries it", "WARN")

        result = deliver_alert(caption, photo=entry.get("photo"),
                               on_sent=_sent, on_fail=_failed)
        log("pinned: alert {0} ({1}{2})".format(
            result, entry["hhmm"], " with picture" if entry.get("photo") else ""))
    for hhmm, item in sessions.items():
        if hhmm in failed:
            continue
        state["prev"]["{0}|{1}".format(date, hhmm)] = int(item["free"])
    state["last_ok"] = now
    return len(grown) - len(failed)


# ======================================================================
# 8.4) another branch of the sweep title: one more premium group
# ======================================================================
# Same source, same title, same time window as the sweep, at a second branch
# the user also wants. It rides the sweep's client and tunnel, and every
# failure stays inside this check. The first sight of a session only records
# its free count (no burst on a new state cache); a grown count means a
# cancellation, and only then is the grid read once, so the alert can name the
# free cells of the middle and draw the group.

def sw_due(now=None):
    """(ready, reason): the other branch is watched while it is switched on."""
    if not CONFIG.get("SW_ENABLED", True):
        return False, "SW_ENABLED is off"
    if not str(CONFIG.get("SW_TARGET_NO") or "").strip():
        return False, "SW_TARGET_NO is empty"
    return True, ""


def sw_state(watcher):
    """The carried dict for this branch."""
    return _carried_state(watcher, "fourth")


def sw_row_index(rows):
    """The middle of a group's row letters, as an index into the sorted rows."""
    if not rows:
        return -1
    return len(rows) // 2


def sw_zones(entries):
    """(top cells, block cells, every cell, block rows, top rows).

    The middle rows of the room are its block and the middle of those rows is
    its top tier; inside one row the cells near that row's own centre are the
    columns that count. An offset row therefore still gets its middle, and
    nothing is assumed about where this group puts its cells.
    """
    numbers = {}
    cells = set()
    for entry in entries or []:
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if not row or no is None:
            continue
        cells.add((row, no))
        numbers.setdefault(row, []).append(no)
    ordered = sorted(numbers)
    if not ordered:
        return set(), set(), set(), "", ""
    try:
        band = int(CONFIG.get("SW_BLOCK_BAND") or 0)
        top_band = int(CONFIG.get("SW_TOP_BAND") or 0)
        mid = int(CONFIG.get("SW_MID_ROWS") or 0)
        top_mid = int(CONFIG.get("SW_TOP_ROWS") or 0)
    except (TypeError, ValueError):
        band, top_band, mid, top_mid = 6, 2, 2, 1
    centre = sw_row_index(ordered)
    block_rows = ordered[max(0, centre - mid):centre + mid + 1]
    top_rows = ordered[max(0, centre - top_mid):centre + top_mid + 1]
    top, block = set(), set()
    for row in ordered:
        row_cells = numbers[row]
        if not row_cells:
            continue
        middle = (min(row_cells) + max(row_cells)) / 2.0
        for no in row_cells:
            if row in block_rows and abs(no - middle) <= band:
                block.add((row, no))
            if row in top_rows and abs(no - middle) <= top_band:
                top.add((row, no))
    return top, block, cells, "".join(block_rows), "".join(top_rows)


def sw_find_sessions(client, date, title_no):
    """{'HH:MM': item} of the other branch's group on one date."""
    sessions, _, _ = client.schedule(date, title_no,
                                     branch=str(CONFIG.get("SW_TARGET_NO") or ""))
    group = str(CONFIG.get("SW_GROUP_KEYWORD") or "").upper()
    title = str(CONFIG.get("SW_TITLE_KEYWORD") or "")
    found = {}
    for item in sessions or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("playDe") or "") != date:
            continue
        if group and group not in str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").upper():
            continue
        subject = html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or ""))
        if title and title not in subject:
            continue
        hhmm = second_hhmm(item.get("playStartTime"))
        free = _second_int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7")))
        if not hhmm or free is None or not in_time_window(hhmm):
            continue
        found[hhmm] = item
    return found


def sw_meta(date, item):
    """The session in the shape render_grid and the caption read it."""
    return {"playDe": date,
            "playStartTime": str(item.get("playStartTime") or "").replace(":", ""),
            "playEndTime": str(item.get("playEndTime") or "").replace(":", ""),
            _t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA="): html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or "")),
            _t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"): str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").strip(),
            _t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"): _second_int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"))),
            _t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="): _second_int(item.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))),
            "playSchdlNo": str(item.get("playSchdlNo") or "")}


def sw_hot_date(day):
    """True when this session falls on the one date the user is waiting for."""
    wanted = str(CONFIG.get("SW_HOT_DATE") or "").strip()
    return bool(wanted) and str(day or "").strip() == wanted


def sw_short_date(day):
    """'20261222' -> '12/22'"""
    text = str(day or "").strip()
    if len(text) == 8 and text.isdigit():
        return "{0}/{1}".format(text[4:6], text[6:8])
    return text


def sw_picture_head(day):
    """(the name in the picture's front bar, the bar's colour) of one session.

    The date the user is waiting for gets its own violet bar and the date in
    the name, so the picture cannot be read as another day or another source.
    The name stays ASCII: the runner may carry no font for anything else.
    """
    if not sw_hot_date(day):
        return AXIS_ASCII[_t("ZzLZ5BLTcPmo+KWRgNgvL6nwIcXpvyJXoIDceISLZQjPuaN4mpqR")], None
    return _t("ZzJZ6af+MxpZ1bePzF3XkevmSoU6Q0XoJsrCaSiG/01zfB3R5Q2zAqNuJJ8r7od7suzBBElkqT8OYVSp").format(sw_short_date(day)), SLOT_HOT_FRONT


def sw_caption(meta, before, after, detail):
    """One cancellation in the sweep's own shape, for the other branch."""
    detail = detail or {}
    day = str(meta.get("playDe") or "")
    if sw_hot_date(day):
        # The date the user is waiting for: the first line says so, loudly.
        lines = [_t("ZzL3xTHUbJOkXbFvuLpGovFAzhwv3ci33ojOLzhaX0WkCQAhhMgV2TIeFBQZUUzhZKyyyFcLOu71g8X6bAFQ7K/9Sy8rtcoEHcz3kuIaCxyS").format(
            str(CONFIG.get("SW_LABEL") or _t("ZzJbezAoV5kYbcL5dcFZ4rJV+M8K8lbbN5cjceyqpIwjcVZ1QGrOOMhWeWkV8FC5")), sw_short_date(day)), ""]
        lines.append("📍 {0} {1} 회차 — 이 날짜입니다!".format(
            str(CONFIG.get("SW_HOT_BRANCH") or "").strip(), fmt_de(day)).strip())
    else:
        lines = ["🎯 " + axis_tag(_t("ZzKAZVJ3j/Cadr/i5zWqlh6Fej3Ej7SKPvIjY2v6EU2MZeyjzZ5I")) + _t("ZzLPjqjEA3wbabDMtoDfBGhnClaVpWRNH/qlQJaTSl4QiWMeZ8HxZFSOWo6wvLyWwDd7kRuDEsgeTA=="), ""]
    lines.append("📅 {0}  {1}".format(
        fmt_de(meta.get("playDe")),
        show_span(fmt_hhmm(meta.get("playStartTime")), meta.get("playEndTime"))))
    lines.append("📌 {0}".format(axis_line(meta.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")), "",
                                            meta.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8"))) or _t("ZzL7t4ch7mrPQ8ZEbRnp8eC+56fk7I5YAnFV1PwZ8jq6+fozOMn6ewMYF7Y1HDY5j4HN")))
    lines.append("📊 여유 {0} / 전체 {1}".format(after, meta.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")) or "?"))
    lines.append(Watcher.rest_change_line(after, before))
    lines.append("")
    if detail.get("cells"):
        lines.extend(cells_block(
            detail.get("slots"), detail.get("best"), detail.get("cells"),
            "중앙블록 {0} · ★ {1} 정중앙".format(detail.get("block_rows") or "-",
                                                detail.get("top_rows") or "-"),
            detail.get("top_rows") or ""))
    else:
        lines.append(_t("ZzIRkIuV41C14q0Ynw0FghYmMBwcbEdAM/PeMcCixiHEQ1/DE1i9GFtTrAN1xJSa+dtvSHt5MMzOLFj+fP0i2ZA6EIahdHkZ87IR2weSjmrFqHQx2c7bQkUJgaWCLZcYrla31OkCKoACLsFi"))
    if detail.get("new"):
        lines.append("")
        lines.append("🆕 새로 열린 항목: " + ", ".join(detail["new"][:16]))
    lines.append("")
    lines.append(_t("ZzJTGfflQLQd4LoVmne/jaUIp9ZQGE8ZWI1B3wFDQMGwIlCWvz9ZfnOrRkUX").format(branch_link_url(CONFIG.get("SW_TARGET_NO"))))
    return "\n".join(lines)


def sw_shape_probe(client, state, date, hhmm, schdl, item):
    """Once a day: the group's own shape, so the picture's zones can be checked."""
    saved = state.get("shape") if isinstance(state.get("shape"), dict) else {}
    try:
        hours = float(CONFIG.get("SW_SHAPE_PROBE_HOURS") or 24)
    except (TypeError, ValueError):
        hours = 24
    at = float(saved.get("at") or 0)
    if saved and at and (time.time() - at) < hours * 3600:
        return saved
    try:
        entries = client.slots(schdl, _second_int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"))) or 0,
                               _second_int(item.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg="))) or 0,
                               branch=str(CONFIG.get("SW_TARGET_NO") or ""))
    except (ApiError, GridUnavailable, requests.RequestException) as e:
        log(_t("ZzJd0/WUZi6pgy27bQSuleTWTyprZOuClYK7u9OSGGYC2u8+FyIhI49IdbbULRWDvWKAd6S/aHnRC5WKEoFpB4k=").format(e), "WARN")
        return saved
    rows = {}
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        row = str(entry.get("rowNm") or "").strip().upper()
        no = _status_int(entry.get(_t("ZzIqpB4LUcHB19HRHLRrPJo2AchQkw0tPRKIvcffDq/DD6KC090nJw==")))
        if row and no is not None:
            rows.setdefault(row, []).append(no)
    if not rows:
        return saved
    shape = {"at": time.time(), "cells": len(entries or []),
             "rows": dict((row, [min(numbers), max(numbers)])
                          for row, numbers in rows.items())}
    state["shape"] = shape
    log(_t("ZzJetwVrUoaBmZyMmJe6RZ9z+JBFHgqmZtavImtxn7Xj8mLc636JDkvAVSshJF2U+qtaybSslZOOdp5beevdoBKa9JoiJQmAKQ==").format(
        shape["cells"],
        ", ".join("{0}:{1}-{2}".format(row, value[0], value[1])
                  for row, value in sorted(shape["rows"].items()))[:400]))
    return shape


def sw_check(watcher, client):
    """One pass over the other branch: dates, sessions, cancellations."""
    ready, why = sw_due()
    if not ready:
        log(_t("ZzK8UE4ypa5c+SA8pygt9Rl6CoI+zo+8eU3JvUNl5uRjw/wgxiXwa7Y/xh+E9rqhn4URbnhV").format(why))
        return 0
    state = sw_state(watcher)
    now = time.time()
    try:
        gap = float(CONFIG.get("SW_MIN_GAP_SEC") or 0)
    except (TypeError, ValueError):
        gap = 0
    last = float(state.get("checked_at") or 0)
    if gap > 0 and last and (now - last) < gap:
        log(_t("ZzJ8U2Qd73sQbMZe/SDwafB4HEBNNyL61Uc9+p2/iVWuAv/RBo2QvtRR9BIcpZdSYOBapHzg3aITSuQsysrsdilIjA==").format(now - last), "DEBUG")
        return 0
    state["checked_at"] = now

    branch = str(CONFIG.get("SW_TARGET_NO") or "")
    title_no = str(getattr(watcher, "title_no", "") or "")
    today = datetime.now().strftime("%Y%m%d")
    if not title_no:
        title_no = client.resolve_title_no(today)
    _, open_dates, _ = client.schedule(today, title_no, first=True, branch=branch)
    dates = sorted(str(d) for d in (open_dates or []) if d)
    if not dates:
        raise ApiError("no open date at branch {0}".format(branch))
    try:
        per_run = int(CONFIG.get("SW_DATES_PER_RUN") or 0)
    except (TypeError, ValueError):
        per_run = 0
    total_dates = len(dates)
    if per_run > 0 and per_run < len(dates):
        cursor = int(state.get("date_cursor") or 0) % len(dates)
        dates = (dates + dates)[cursor:cursor + per_run]
        state["date_cursor"] = (cursor + per_run) % total_dates
    log(_t("ZzIBVLLs627RS5kv/nzTcu3Y6OgZYQgnITZQQOhje+iXANO123U+BXM5Rz9UHu0fOTlQV7oxkNypbAlP0aK+0OZiZhZ59eMnFZjkAeyBtWUMZyoJw78xsnkn").format(
        branch, title_no or "?", len(dates), total_dates))

    prev = state["prev"]
    seen = 0
    first_seen = None
    grown = []
    for date in dates:
        try:
            sessions = sw_find_sessions(client, date, title_no)
        except ApiError as e:
            log(_t("ZzIJNBecUqp4U7mA5E1MnuSUZwI8hC7ujNUOhcatsstlMDCjVl3adtcFeKo+OFMWBN2sEeb2giW2ExqLD/jbSrA3cxsmX1U=").format(fmt_de(date), e), "WARN")
            continue
        if not sessions:
            continue
        for hhmm in sorted(sessions):
            item = sessions[hhmm]
            schdl = str(item.get("playSchdlNo") or "")
            free = _second_int(item.get(_t("ZzKNw2Ok1C9rynsHyLGkovFBKBeSL5s/79euDbSq3E+Q1OEs2gOWYzeyoyT7"))) or 0
            if not schdl:
                continue
            seen += 1
            if first_seen is None:
                first_seen = (date, hhmm, schdl, item)
                # The source's own names for this branch and group, so the run
                # says which source it just read instead of trusting a number.
                log(_t("ZzKZbnFMGwGwkG7obcYnpUHIh/yJTqutRlNQju9CqdAbmAQzE9Fv7wIMeTF+uvrmUU5Wog==").format(
                    str(item.get(_t("ZzLqESW0tkJBDaNRB4gOV9nrqugiu1va/DTI1X3goHdozj8F8J1Zag==")) or item.get(_t("ZzIVbfq8h+LNE3PQK/4I0bJlKHfBWU0TLcYXif+zR4OcdLvQa7ExoE5X")) or branch),
                    str(item.get(_t("ZzJYkx5EbiZ0HWe5P7RKFigvkajReO7dPQ9vdFZ6+xxxQzFLY80yfLG16dg8")) or "").strip(),
                    html.unescape(str(item.get(_t("ZzIzz76HiylMBjl20KehSvT3BfmhXlRfWYYalt4OR+ua7j3olU/EXXA=")) or ""))))
            before = prev.get(schdl)
            prev[schdl] = free
            if before is None or free <= int(before):
                continue
            grown.append((date, hhmm, schdl, int(before), free, item))
    log(_t("ZzLKjdQgnna4rGYDYBFHFMzeNqJ+cgQfjicRcEBLmR7ClQPhUG4vMWGS+/ZOtb/5/ZVaOKG7dzk4+90MoVnDWX1PRRu7VII+YA==").format(
        seen, len(grown), " (baseline stored)" if seen and not grown else ""))
    gh_summary(_t("ZzL9g81uqH4b4UxMqirZEJMEHkX7WPt1S76ltB3unI0j9oLUFe2MsfxY9r4xQenm1tywm8QdtH8wh41VvQmi6hMly8dulVDP9Cw+J8Ipe2PFQHJvzopK4MB8aMS7umvyR/ismIDmtA==").format(branch, seen, len(dates), len(grown)))
    if not grown:
        if first_seen is not None:
            sw_shape_probe(client, state, *first_seen)
        state["last_ok"] = now
        return 0

    alerted = state.get("alerted") if isinstance(state.get("alerted"), dict) else {}
    state["alerted"] = alerted
    sent = 0
    for date, hhmm, schdl, before, after, item in grown:
        meta = sw_meta(date, item)
        entries = []
        try:
            entries = [x for x in (client.slots(schdl, after,
                                                meta.get(_t("ZzIlyPjw7q58oQ66lRoaGcjJvXPJ/Pyq4u9rc5Y1695dVNwKuhZpTj59xPg=")) or 0,
                                                branch=branch) or [])
                       if isinstance(x, dict)]
        except (ApiError, GridUnavailable, requests.RequestException) as e:
            log(_t("ZzIYG9qmA5r9zX4dakolk3NXbQbOGcXbmVYdwf7/+UJUwD/jxtjz4D5yC/wJ+e/6OhwX2ydYlPugStsDSaUz8276YJZQlUg=").format(schdl, e), "WARN")
        detail = {}
        photo = None
        if entries:
            top, block, cells, block_rows, top_rows = sw_zones(entries)
            names, best = second_free_slots(entries, block, top)
            if not names:
                log(_t("ZzK0K7uP9kiep/7C7oP4g/mdb5/ybleR/puvOo167ZG5JT6VdXbeVXxaNsUnOjbZb+BjCSW2T2C/CVl2ylrhkW01wz+kZaRC87qJD9tt6haO+1ZW6RLK7/HSf1w=").format(
                    hhmm, before, after))
                continue
            # Only a cell that opened since this session's last grid read is
            # news; the same middle cell still free is not sent twice.
            fresh, seen_before = new_free_cells(state, schdl, names)
            note_free_cells(state, schdl, names)
            if seen_before is not None and not fresh:
                log(_t("ZzIrPORmSOwxNcc+rvfRmNZKSRzLZWKhZjFw/6VkCsDEawS2qDIwG6pYI5ZD+tVkaOHsGXqkg6y0xeEjuKTf//zdeNcC5ks7mw0hNQwMAw2AfE8NNOPg0ilKSqc95tKiLAQG4Q==").format(hhmm, before, after, ", ".join(names)))
                continue
            detail = {"cells": cells, "slots": names, "best": best,
                      "block_rows": block_rows, "top_rows": top_rows,
                      "new": fresh}
            if CONFIG.get("SW_GRID_IMAGE", True):
                head, front = sw_picture_head(meta.get("playDe"))
                photo = render_grid(entries, meta, set(), 0, 0, set(), 0, 0,
                                    s_cells=top, t_cells=block, axis=head,
                                    front=front, new_cells=detail.get("new"))
        text = sw_caption(meta, before, after, detail)

        def _sent(schdl=schdl, names=detail.get("slots")):
            if names:
                alerted[schdl] = list(names)
            state["last_ok"] = time.time()
            watcher.mark_notice()

        result = deliver_alert(text, photo=photo, chats=private_chat_ids(),
                               on_sent=_sent)
        log(_t("ZzKcKojdQkKH+mBTVlMFu2OtdOCo2HUSXGfawx9a4iTwFc9gvxndPFS4TEUrA0Fgyza1recR/R2Rf0o2JuYXkik=").format(
            result, fmt_de(date), hhmm, " with picture" if photo else ""))
        if result != "failed":
            sent += 1
    state["last_ok"] = now
    return sent


# ======================================================================
# 8.5) /status: which sources are watched, and what each one last saw
# ======================================================================
# The cloud copy answers this before the VPN window goes up, so nothing in
# this section reads the site: every number comes from state.json, i.e. the
# last check that finished. A axis whose watched day is over (its own
# due() says so) is listed as finished and left out of the count, so the
# headline always matches what is really being watched.

STATUS_SWEEP_MAX = 40      # sweep rows carried in state.json for /status
STATUS_LABELS = {
    "main": _t("ZzIv7LjEp/lEUb8dMnJK6I524KG/t4CVUzmubhp+Xf2Nn2kz8MXKHR7n6SRQzKrhK0sldMN7lEfqRiMKbfi+OReylA=="),
    _t("ZzJZ+bJUAFSAI/NSSZV6Jv20eFv58SNssBrek3s4xiZiUbDkUeEs"): _t("ZzLlRjdqNgnXMSrNuHvQEPpnFrPe65zGe7UOVkx9mtCKb1kFXe1adDAIPa8y69YYfq5jcbXH2dD1MfA56R2pDdi5WCWxzoJkBLXwej21pp0="),
    "second": _t("ZzI4asIxHZGol9g9pND3jTg7yZ/KULA8di+BIgrAoelz448REhvUm/SclyNV/wGIyNewH+gdJYW39RNS"),
    "pinned": _t("ZzJjZYVrkKiS+N4XulTVEj1pdceDYU3siMqEYLlHVlTGrgVxpK5B7nCUiH6C0BJDwKSTmLmL5R24b6y8oW3nylJgC8n6OjKvFKgiHCXRG0E="),
}


def _status_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def show_span(start, end):
    """'13:10~15:15', or the start alone when the answer has no end time."""
    start = str(start or "").strip()
    end = str(end or "").strip()
    if not end or end in ("0000", "00:00", "0"):
        return start
    return "{0}~{1}".format(start, fmt_hhmm(end))


def status_stamp(epoch):
    """'12/15 13:35' for an epoch, '' when there is nothing to show."""
    try:
        value = float(epoch or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value).strftime("%m/%d %H:%M")


def status_day_label(date):
    """'20261217' -> '2026-12-17(목)'."""
    try:
        day = datetime.strptime(str(date or ""), "%Y%m%d")
        return "{0:%Y-%m-%d}({1})".format(day, WEEKDAY_KR[day.weekday()])
    except Exception:
        return str(date or "")


def _status_show_time(hhmm):
    return fmt_hhmm(hhmm) or str(hhmm or "")


def _status_sweep_lines(watcher, max_dates=2, max_sessions=3):
    """The last completed sweep: date, session starts, remaining cells."""
    entries = [tuple(x) for x in (getattr(watcher, "last_sweep", None) or [])
               if isinstance(x, (list, tuple)) and len(x) == 4]
    if entries:
        by_date = {}
        for play_de, start, rest, total in entries:
            by_date.setdefault(str(play_de or ""), []).append((start, rest, total))
        dates = sorted(day for day in by_date if day)
        if dates:
            lines = []
            for play_de in dates[:max_dates]:
                shows = sorted(by_date[play_de],
                               key=lambda t: hhmm_to_minutes(t[0]) or 0)
                parts = []
                for start, rest, total in shows[:max_sessions]:
                    parts.append("{0} 여유 {1}".format(
                        _status_show_time(start),
                        "{0}/{1}".format(rest, total) if total else rest))
                if len(shows) > max_sessions:
                    parts.append("외 {0}회차".format(len(shows) - max_sessions))
                lines.append("· 📅 {0} {1}".format(fmt_de(play_de), " · ".join(parts)))
            if len(dates) > max_dates:
                lines.append("· … 외 {0}일".format(len(dates) - max_dates))
            return lines
    # A state file from before the sweep record was kept: the carried counts
    # alone, grouped by the date their session number starts with.
    groups = {}
    for schdl, rest in (getattr(watcher, "prev_rest", None) or {}).items():
        day = show_date_of(schdl)
        if day:
            groups.setdefault(day, []).append(rest)
    lines = []
    for day in sorted(groups)[:max_dates]:
        values = groups[day][:6]
        lines.append("· 📅 {0} {1}회차 · 여유 {2}".format(
            fmt_de("20" + day if len(day) == 6 else day), len(groups[day]),
            " · ".join(str(v) for v in values)))
    if len(groups) > max_dates:
        lines.append("· … 외 {0}일".format(len(groups) - max_dates))
    return lines


def _status_main_lines(watcher):
    """The sweep axis: what it watches and the last confirmed sessions."""
    title = str(CONFIG.get("TITLE_KEYWORD") or "").strip()
    lo = _status_int(CONFIG.get("TARGET_SLOT_MIN"))
    hi = _status_int(CONFIG.get("TARGET_SLOT_MAX"))
    plo = _status_int(CONFIG.get("PRIORITY_SLOT_MIN"))
    phi = _status_int(CONFIG.get("PRIORITY_SLOT_MAX"))
    lines = ["· 🎬 {0} — {1} ({2}~{3}{4})".format(
        title or _t("ZzLqB4vUV7Iyq0UninqQFDI8uvfQVzo2RRX0F0y91kzOt94JkhgvEwMN30t/ET0j"),
        "열린 날짜 전부" if (_status_int(CONFIG.get("DATES_PER_CYCLE")) or 0) <= 0
        else "한 번에 {0}개 날짜".format(_status_int(CONFIG.get("DATES_PER_CYCLE"))),
        _status_show_time(CONFIG.get("START_TIME_MIN")) or "?",
        _status_show_time(CONFIG.get("START_TIME_MAX")) or "?",
        " + 심야" if CONFIG.get("INCLUDE_AFTER_MIDNIGHT") else "")]
    lines.append("· ⭐ 대상 {0} (★ {1})".format(
        Watcher.row_range_label(CONFIG.get("TARGET_ROWS"), lo, hi),
        "{0} {1}~{2}".format(str(CONFIG.get("PRIORITY_ROWS") or "-").upper(), plo, phi)))
    stamp = status_stamp(getattr(watcher, "last_sweep_at", 0))
    if stamp:
        lines.append("· 🕒 마지막 점검 " + stamp)
    lines.extend(_status_sweep_lines(watcher))
    return lines


def _status_cell_parts(times, sessions):
    """'10:05 6/624석 · 13:10 8/624석' for the watched start times."""
    parts = []
    for hhmm in times:
        item = sessions.get(hhmm)
        if not isinstance(item, dict):
            continue
        free = _status_int(item.get("free"))
        if free is None:
            continue
        total = _status_int(item.get("total"))
        parts.append("{0} {1}".format(
            hhmm, "{0}/{1}석".format(free, total) if total else "{0}석".format(free)))
    return parts


def _status_last_cells(state, date, times):
    """The newest counts of one extra check: its last read, else its baseline."""
    last = state.get("last") if isinstance(state.get("last"), dict) else {}
    sessions = last.get("sessions") if isinstance(last.get("sessions"), dict) else {}
    if sessions:
        return sessions, status_stamp(last.get("at"))
    prev = state.get("prev") if isinstance(state.get("prev"), dict) else {}
    carried = {}
    for key, value in prev.items():
        head, _, hhmm = str(key).partition("|")
        if head == date and hhmm:
            carried[hhmm] = {"free": value}
    return carried, status_stamp(state.get("last_ok"))


def _status_new_date_lines(state, titles_key, note=""):
    """New-date watch: its target titles and the dates already opened."""
    titles = _new_date_titles(titles_key)
    lines = ["· 🎯 새 날짜 대상: {0}{1}".format(
        "·".join(titles) if titles else "설정 없음",
        " ({0})".format(note) if note else "")]
    opened = sorted(set(
        [str(d) for d in (state.get("notified_new_dates") or [])]
        + [str(d) for d in (state.get("pending_new_dates") or [])]
        + [str(d) for d in (state.get("new_date_sessions") or {})]))
    if opened:
        lines.append("· 📅 새로 열린 날짜: " + " / ".join(
            _new_date_day_line(state, d) for d in opened))
    else:
        lines.append("· 📅 새로 열린 날짜: 아직 없음")
    return lines


def _status_second_lines(watcher):
    """The dated slate of fixed sessions on the second source."""
    state = watcher.second_source if isinstance(watcher.second_source, dict) else {}
    date = str(CONFIG.get("SECOND_DATE") or "")
    times = second_times()
    lines = ["· 📅 {0} {1}회차 ({2})".format(
        status_day_label(date), len(times), "·".join(times))]
    sessions, stamp = _status_last_cells(state, date, times)
    parts = _status_cell_parts(times, sessions)
    if parts:
        lines.append(_t("ZzKe3akrh1e7VY8j4b/WVm6k4qDsWPvP5CcmR9c7SACkxxzQS/m+8AMLOo+s8+HMda8KS+aCawee5vNW7Mp78v5kJ6wg").format(
            " ({0} 기준)".format(stamp) if stamp else "", " · ".join(parts)))
    else:
        lines.append(_t("ZzLYQWqFyfFg+BWVtvVESzxn4d69sFQo9q0PUcOy+m/PfgRo1vqK+P8tXtFDB3yOlrDwsSTAuGyYa8YmOwGU9eEHxXqwX6UFJYQN/I2MVbgaRWq8iFWEdOZAzBi4BAag88srGU4="))
    lines.extend(_status_new_date_lines(state, "SECOND_NEW_DATE_TITLES"))
    cellmap = state.get("cellmap") if isinstance(state.get("cellmap"), dict) else {}
    if cellmap and not cellmap.get("ok"):
        lines.append(_t("ZzKe9rTXwDIrXX+6huCRkctm4AfCnL7Ba09XJ2PjWGq+p2GpR4wlSepZ52KdMYVhrZGpAYqmO1lB5QA8ag65Jigjr/iXNqGk").format(
            str(cellmap.get("note") or _t("ZzLkiMK6l5QgmSioAoyaqHfL6i1FTU3vArwwRIbc83Ynb2aGZe7Nsl8NS8r6o5Qg2yygZZSDNEspbuA/ZmBCqtGmUM0OtpI="))[:60]))
    lines.append(_t("ZzLOVSznoY6qtGgbn2k4NRobXA1ZuUpRYBPg7uhmWRvoZh8zV0ejzF8aYLv1vz+fO7wRRIIouoeLoiJ7u3mT90HfFDZ2ihvtWHwl2c6PYac/Lz5b"))
    return lines


def _status_pinned_lines(watcher):
    """The extra session: one date, one time, its cells and block."""
    state = watcher.pinned if isinstance(watcher.pinned, dict) else {}
    date = str(CONFIG.get("PINNED_DATE") or "")
    times = pinned_times()
    sessions, stamp = _status_last_cells(state, date, times)
    subject = ""
    for hhmm in times:
        item = sessions.get(hhmm)
        if isinstance(item, dict) and item.get("subject"):
            subject = str(item["subject"])
            break
    if not subject:
        subject = str(CONFIG.get("PINNED_TITLE_KEYWORD") or "")
    lines = ["· 📅 {0} {1} 〈{2}〉".format(
        status_day_label(date), "·".join(times),
        subject or _t("ZzLDItVtj/PTRl0zInfts/VyAKEtF9Avtqa9Z0c4BfgYPz2QKsWs9Gw5Ovp/x81a0j86"))]
    parts = _status_cell_parts(times, sessions)
    if parts:
        lines.append(_t("ZzIqmHaPIE8Ffjceo8V+kWXvQXrxUTlFKJHHQV6Ijcwf1r9EninluqVO5j6sDqVyWWtNn2VoW1ofrD5D04E6MT8w2+m3").format(
            " ({0} 기준)".format(stamp) if stamp else "", " · ".join(parts)))
    else:
        lines.append(_t("ZzJq1SUVsKKbqt+JcecKpuCug6PyKwoakpG5XzNtBXlykmoCFLI1E5981FIxvFoxDm1e0PKF3iev4/+wZog3KYkSa3Y6nSQcSOULIIXk3ad3UvLhIWdn6qjKN18tD6cXIChvEX4="))
    lines.extend(_status_new_date_lines(state, "PINNED_NEW_DATE_TITLES"))
    lo = _status_int(CONFIG.get("PINNED_BEST_SLOT_MIN")) or 0
    hi = _status_int(CONFIG.get("PINNED_BEST_SLOT_MAX")) or 0
    lines.append("· ⭐ 중앙블록 {0} · ★ {1} {2}~{3}".format(
        str(CONFIG.get("PINNED_BLOCK_ROWS") or "").upper() or "전체",
        str(CONFIG.get("PINNED_BEST_ROWS") or "").upper() or "-", lo, hi))
    return lines


def _status_off_text(key):
    """Why a axis is not watched now, in one short line."""
    enabled_key = "SECOND_ENABLED" if key == "second" else "PINNED_ENABLED"
    date_key = "SECOND_LAST_DATE" if key == "second" else "PINNED_LAST_DATE"
    if not CONFIG.get(enabled_key, True):
        return "{0} 설정이 꺼져 있음".format(enabled_key)
    return "{0} 회차 종료(만료) — 날짜를 새로 걸면 다시 돕니다".format(
        status_day_label(CONFIG.get(date_key) or ""))


def _status_fourth_lines(watcher):
    """The other branch: the sweep's title and window, its last read."""
    state = getattr(watcher, "fourth", None)
    state = state if isinstance(state, dict) else {}
    title = str(CONFIG.get("SW_TITLE_KEYWORD") or "").strip()
    lines = ["· 🎬 {0} — 열린 날짜 전부 ({1}~{2}{3})".format(
        title or _t("ZzKyZLs1jp3nxgHEah26envzzw5Yd4ZvxT6WL6ohXvLYzu74o8/Z8Ye1Uc5VRgJI"),
        _status_show_time(CONFIG.get("START_TIME_MIN")) or "?",
        _status_show_time(CONFIG.get("START_TIME_MAX")) or "?",
        " + 심야" if CONFIG.get("INCLUDE_AFTER_MIDNIGHT") else "")]
    shape = state.get("shape") if isinstance(state.get("shape"), dict) else {}
    rows = shape.get("rows") if isinstance(shape.get("rows"), dict) else {}
    try:
        mid_rows = int(CONFIG.get("SW_MID_ROWS") or 0)
        top_rows = int(CONFIG.get("SW_TOP_ROWS") or 0)
    except (TypeError, ValueError):
        mid_rows, top_rows = 2, 1
    if rows:
        ordered = sorted(rows)
        mid = sw_row_index(ordered)
        lines.append("· ⭐ 중앙블록 {0}열 · ★ {1}열 정중앙 · 전체 {2}석".format(
            "".join(ordered[max(0, mid - mid_rows):mid + mid_rows + 1]) or "-",
            "".join(ordered[max(0, mid - top_rows):mid + top_rows + 1]) or "-",
            shape.get("cells") or "?"))
    else:
        lines.append(_t("ZzIiMEda7y9G6bmcIL8JO25vI6iAZNJoQyNFIKz3NSktx/I68RmJNY5BFkHCRe2EwyDP3MHa9ltdCxoanMP4Q0FNOdQP4DZ/iZY0IIwHsCMq24w91r2wlDRgA/MjigzrLry2wXOVsNavTxnhnjxMrJgrEpGYoNUe"))
    stamp = status_stamp(state.get("last_ok"))
    prev = state.get("prev") if isinstance(state.get("prev"), dict) else {}
    if prev:
        lines.append("· 📅 최근 확인 {0}회차{1}".format(
            len(prev), " ({0} 기준)".format(stamp) if stamp else ""))
        sample = sorted(prev.items(), key=lambda kv: str(kv[0]))[:3]
        tail = " 외 {0}회차".format(len(prev) - 3) if len(prev) > 3 else ""
        lines.append("· 🎟 회차별 여유 " + " · ".join(
            "{0}석".format(v) for _k, v in sample) + tail)
    else:
        lines.append(_t("ZzK6tbHOeSQxz9CWhGgeqfzKlwxHI6+9TKqR8fxo0ZOy2IYC7FdN2WyUtzDwsa4arM7dm2tFCrz34kEWE/DBM2fCwf5ZQIrSDuSOiUrDL0JSnIpI67ZbxebCEi6p6QzQzWbaOCc="))
    return lines


def status_sources(watcher):
    """Every watched axis and the lines /status prints for it.

    Built from state.json alone (no request to the site), so both /status and
    the axis count in /help answer inside the command pass without touching
    the sweep.
    """
    sources = [{"key": "main", "label": STATUS_LABELS["main"], "active": True,
               "lines": _status_main_lines(watcher)}]
    for key, due, builder in ((_t("ZzIGP9Gm+JPDQVUnSPPkBJUDOPPq689HkJM9n6ijQSV9I2OEDbeR"), sw_due, _status_fourth_lines),
                              ("second", second_source_due, _status_second_lines),
                              ("pinned", pinned_due, _status_pinned_lines)):
        try:
            ready, _why = due()
        except Exception:
            ready = False
        sources.append({"key": key, "label": STATUS_LABELS[key], "active": bool(ready),
                       "lines": builder(watcher)})
    return sources


def telegram_status_text(watcher):
    """The /status answer: every watched axis and the cells it last saw."""
    sources = status_sources(watcher)
    active = [v for v in sources if v["active"]]
    finished = [v for v in sources if not v["active"]]
    head = _t("ZzLnPDhAbMWfjBMCzY37tKDAYhaQzKSJ/AtI8BPQNLT7jOB+FJ8FDht3gZwFcV0cgeE9g6RjMTfyVjZRT+sLLe9P8xvjMLWc22KuXyBepM8=").format(len(active))
    if finished:
        head += " · 종료 {0}곳".format(len(finished))
    head += ")"
    out = [head, ""]
    for index, axis in enumerate(active, 1):
        out.append("{0}) {1}".format(index, axis["label"]))
        out.extend(axis["lines"])
        out.append("")
    for axis in finished:
        out.append("⏹ " + axis["label"])
        out.append("· " + _status_off_text(axis["key"]))
        out.append("")
    out.append(_t("ZzKjkl1n/+iyU0Yklw7yW0OXp5B4zqFYEdwsG2EFJ7ffnsGjtqOlX1HryvJIxWNMoeVp6m7vL1/ZYH11yzSG38M1NEC7LVI9Fnr87YY1CTRynWpq/uULgc2UjpR8pprG296O5drUIMPU2NZPRIw7+uLc"))
    return "\n".join(out)


# ======================================================================
# 9) main
# ======================================================================

def send_test_message():
    """Send the telegram connection test."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = ("✅ " + alert_name() + " 연결 테스트\n\n"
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
        description="one pass over the practice grid")
    parser.add_argument("--test", action="store_true",
                        help="send a telegram test message and exit")
    parser.add_argument("--once", action="store_true",
                        help="run one sweep and exit (for cron/scheduler)")
    parser.add_argument("--dates", type=int, default=None,
                        help="dates per sweep (0=all, default from CONFIG)")
    args = parser.parse_args()

    load_env_file(ENV_FILE)
    apply_env_overrides()
    if not has_pack_key():
        log("PACK_KEY is not set: the packed strings cannot be read. "
            "Set it as an env var (or in a local .env) and run again.", "ERROR")
        return 2
    if args.dates is not None:
        CONFIG["DATES_PER_CYCLE"] = args.dates

    if args.test:
        send_test_message()
        return 0

    log("=" * 66)
    log("pass starting: PREMIUM group grid check")
    log("title: {0} / branch {1} / group {2}".format(
        CONFIG["TITLE_KEYWORD"], CONFIG["TARGET_NO"], CONFIG["GROUP_KIND_CODE"]))
    log("fingerprint: {0} UA / Chrome {1} (the OS this script runs on)".format(
        RUN_OS, chrome_major()))
    log("target slots: rows {0} {1}~{2} (★ rows {3} {4}~{5})".format(
        CONFIG["TARGET_ROWS"], CONFIG["TARGET_SLOT_MIN"], CONFIG["TARGET_SLOT_MAX"],
        CONFIG["PRIORITY_ROWS"], CONFIG["PRIORITY_SLOT_MIN"], CONFIG["PRIORITY_SLOT_MAX"]))
    log("time window: {0}~{1} start{2} / poll {3}~{4}s".format(
        fmt_hhmm(CONFIG["START_TIME_MIN"]), fmt_hhmm(CONFIG["START_TIME_MAX"]),
        " + late shows after midnight (24:30 etc.)" if CONFIG["INCLUDE_AFTER_MIDNIGHT"] else "",
        CONFIG["POLL_MIN_SEC"], CONFIG["POLL_MAX_SEC"]))
    log("alerts: re-alert of the same slot after {0} min / new-date notice {1} / "
        "failure alert after {2} failed sweep(s)".format(
            CONFIG["REALERT_MINUTES"], "on" if CONFIG.get("NOTIFY_NEW_DATE", True) else "off",
            CONFIG.get("FAIL_ALERT_AFTER", 2)))
    dpm = int(CONFIG["DATES_PER_CYCLE"])
    log("dates per sweep: {0}{1}".format(
        dpm if dpm > 0 else "all", "" if dpm > 0 else " (many requests)"))
    if not CONFIG["TELEGRAM_BOT_TOKEN"] or not telegram_chat_ids():
        log("telegram token/chat_id are empty! alerts go to the console only.", "WARN")

    client = ProviderClient()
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

        # Resolve the title code
        for attempt in range(3):
            try:
                watcher.title_no = client.resolve_title_no(datetime.now().strftime("%Y%m%d"))
                watcher.title_no_saved_at = time.time()
                break
            except ApiError as e:
                client.backoff("title code lookup failed: {0}".format(e),
                               block=isinstance(e, Blocked))
                time.sleep(4)
        else:
            log("could not resolve the title code. Check the network/settings.", "ERROR")
            gh_annotate("Title code could not be resolved (check TITLE_KEYWORD).")
            watcher.note_scan_failure("대상 코드를 찾지 못했습니다 ({0})".format(CONFIG["TITLE_KEYWORD"]))
            return 1

        # ---- second source: one dated slate, cancellations only ----
        # Read inside the same domestic-address window as the sweep and fully
        # fenced off: a failure here is logged and can never change the sweep,
        # the exit code or the healthcheck ping.
        try:
            second_source_check(watcher, bypass)
        except Exception as e:
            log("second source check failed (ignored): {0}".format(e), "WARN")
            log(traceback.format_exc(), "DEBUG")
            gh_summary("### second source\n\n- check failed (ignored): {0}\n".format(
                str(e)[:300]))

        # ---- extra session elsewhere: one branch, one date, one time ----
        # Same fence: the sweep and its exit code never depend on this.
        try:
            pinned_check(watcher, client)
        except Exception as e:
            log("pinned check failed (ignored): {0}".format(e), "WARN")
            log(traceback.format_exc(), "DEBUG")
            gh_summary("### extra session\n\n- check failed (ignored): {0}\n".format(
                str(e)[:300]))

        # ---- another branch of the sweep title: one more premium group ----
        # Same fence: the sweep and its exit code never depend on this.
        try:
            sw_check(watcher, client)
        except Exception as e:
            log(_t("ZzLTLu5d4mntB8YkIJh2IMuvjvBcQoMQNllfZm2QxBhP+acznYaUnBM1MG4ifDNM7otBNw5D1xrR5x8SQ2SUwdWd6g==").format(e), "WARN")
            log(traceback.format_exc(), "DEBUG")
            gh_summary(_t("ZzLBB+8kC4svh2SsFqCIngghEJ05ITJ4Rk9fEBkkPYF2wKEhIZAu7lZtdt2M3uMTJG5TxhsbLwX7uq0SBDRrYFioxqDCUAYr/YSS").format(
                str(e)[:300]))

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
                        "- checked: dates {0} / sessions {1}\n"
                        "- sessions with a target slot {2} / alerts sent {3} / failed {4}\n"
                        "- telegram: {5}".format(
                            st["dates"], st["sessions"], st["found"],
                            st["sent"], st["failed"],
                            "ok" if telegram_ok else "**check the token/settings (see the bot check above)**",
                            bypass.summary_text()))
                    if not did_work:
                        log("--once: the sweep did not complete (server error/blocked).", "ERROR")
                        watcher.note_scan_failure("점검이 한 구간도 끝내지 못했습니다")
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
