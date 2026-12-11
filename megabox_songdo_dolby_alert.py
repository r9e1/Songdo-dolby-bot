#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
메가박스 송도(트리플스트리트) DOLBY CINEMA
<어벤져스: 둠스데이> 취소표(목표 좌석) 텔레그램 알리미
================================================================

- 로그인 없이 동작합니다. (메가박스 공개 조회 API 2개만 사용)
- 2단계 폴링으로 서버 부담을 최소화합니다.
    1단계: 상영시간표(잔여석 수)만 45~75초 랜덤 간격으로 조회  ← 가벼운 요청
    2단계: 잔여석이 "늘었을 때"만 좌석도(seat map)를 조회      ← 무거운 요청
- 목표 좌석이 새로 뜨면 텔레그램으로 1회 알림 (같은 좌석 반복 알림 없음)

사용법은 같은 폴더의 `사용법.txt` 참고.

실행:
    python megabox_songdo_dolby_alert.py --test     텔레그램 연결 테스트만
    python megabox_songdo_dolby_alert.py --once     한 바퀴만 점검하고 종료
    python megabox_songdo_dolby_alert.py            무한 감시 (Ctrl+C 종료)

GitHub Actions 용 메모
    - 텔레그램 토큰/chat_id 는 저장소에 적지 않는다. GitHub Actions Secrets 가
      환경변수 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 로 넣어 준다.
    - 실행 사이의 기억(이미 알린 좌석, 직전 잔여석)은 state.json 에 저장한다.
      워크플로가 actions/cache 로 그 파일을 이어 준다.
    - --once 모드에서 이번 점검이 서버 오류로 끝나면 종료코드 2 를 돌려준다.
"""

import argparse
import base64
import csv
import html
import json
import os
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
    sys.stderr.write("requests 모듈이 없습니다. 먼저 실행하세요:  pip install requests\n")
    sys.exit(1)


# ======================================================================
# 1) 설정  (여기만 고치면 됩니다 / .env 파일로 덮어쓸 수도 있습니다)
# ======================================================================

CONFIG = {
    # ---------- 텔레그램 ----------
    # 값을 여기에 적지 않는다. 환경변수 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
    # (GitHub Actions Secrets) 또는 로컬 .env 파일에서만 채운다.
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_CHAT_ID": "",

    # ---------- 극장 / 영화 ----------
    "BRCH_NO": "4062",            # 메가박스 송도(트리플스트리트)
    "BRCH_NAME": "메가박스 송도(트리플스트리트)",
    "THEAB_KIND_CD": "DBC",       # DOLBY CINEMA 상영관 종류 코드
    "THEAB_NAME_KEYWORD": "DOLBY",  # 상영관 이름에 이 단어가 들어간 회차만
    "MOVIE_KEYWORD": "둠스데이",     # 영화 제목 매칭 키워드 (자동으로 영화코드 조회)
    "MOVIE_NO": "",               # 비워두면 자동 조회, 직접 넣어도 됨 (둠스데이=26078700)

    # ---------- 상영 시작 시각 필터 ----------
    "START_TIME_MIN": "1100",     # 11:00 이후 시작 회차만
    "START_TIME_MAX": "2359",     # 23:59 까지
    "INCLUDE_AFTER_MIDNIGHT": True,   # True = 24:30 같은 심야(자정 이후) 회차도 감시 (11:00 이전 오전 회차만 제외)

    # ---------- 목표 좌석 ----------
    # 화면에 표시되는 좌석 이름 기준 (예: H14 → 열 H, 번호 14)
    "TARGET_ROWS": "FGHIJK",      # 감시할 열
    "TARGET_SEAT_MIN": 10,        # 감시할 좌석번호 시작
    "TARGET_SEAT_MAX": 16,        # 감시할 좌석번호 끝
    "PRIORITY_ROWS": "HIJ",       # ★ 최우선(정중앙) 열
    "PRIORITY_SEAT_MIN": 11,      # ★ 최우선 좌석번호 시작
    "PRIORITY_SEAT_MAX": 14,      # ★ 최우선 좌석번호 끝
    "EXCLUDE_SEAT_CLASS": ["DISABLED_CLS"],   # 장애인석 등 제외

    # ---------- 폴링 / 서버 보호 ----------
    "POLL_MIN_SEC": 45,           # 1단계 조회 최소 간격(초)
    "POLL_MAX_SEC": 75,           # 1단계 조회 최대 간격(초)
    "DATES_PER_CYCLE": 2,         # 한 번에 조회할 날짜 수 (0 = 열린 날짜 전부, 빠르지만 요청 많음)
    "MIN_API_GAP_SEC": 2.5,       # API 요청 사이 최소 간격(초) — 연속 요청 방지
    "DEEP_SCAN_MINUTES": 25,      # 잔여석 변화가 없어도 좌석도를 다시 보는 주기(분)
    "ALERT_ON_FIRST_SCAN": "priority",  # 시작 직후 첫 점검 알림: all / priority(정중앙석만) / none
    "DATES_REFRESH_MINUTES": 10,  # 새로 열린 날짜를 다시 확인하는 주기(분)
    "HTTP_TIMEOUT_SEC": 20,       # 요청 타임아웃
    "BACKOFF_BASE_SEC": 60,       # 403/429/5xx 발생 시 첫 대기(초)
    "BACKOFF_MAX_SEC": 900,       # 최대 대기(초)

    # ---------- 기타 ----------
    "LOG_FILE": "",                    # "" 로 두면 파일 로그 안 함
    "STATE_FILE": "state.json",        # 실행 사이에 이어받을 상태 파일
    "BOOKING_URL": "https://www.megabox.co.kr/booking",

    # ---------- VPN 우회 (메가박스가 해외/클라우드 IP 를 막을 때) ----------
    # 직접 접속이 되면 VPN 을 쓰지 않는다. 막혔을 때만 무료 한국 VPN(VPN Gate)을 쓴다.
    "VPN_ENABLED": True,               # False 면 우회 시도 안 함
    "VPN_FORCE": False,                # True 면 직접 접속이 되어도 VPN 경유로 점검 (시험용)
    "VPN_HOSTS": "www.megabox.co.kr",  # VPN 으로 보낼 호스트 (이 호스트 IP 만 터널 경유)
    "VPN_PREFLIGHT_TIMEOUT_SEC": 5,    # VPN 없이 접속해 보는 타임아웃(초)
    "VPN_CONNECT_WAIT_SEC": 15,        # VPN 서버 한 곳당 연결 대기(초)
    "VPN_MAX_SERVERS": 15,             # 순차로 시도할 한국 서버 수
    "VPN_DEADLINE_SEC": 300,           # VPN 준비 전체에 쓸 최대 시간(초) — 워크플로 8분 제한 안쪽
}

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

BASE_URL = "https://www.megabox.co.kr"
API_SCHEDULE = "/on/oh/ohb/SimpleBooking/selectBokdList.do"
API_SEATMAP = "/on/oh/ohz/PcntSeatChoi/selectSeatList.do"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]

# GitHub Actions 러너는 UTC 로 돈다. 상영 날짜/시간 비교는 항상 한국시각이어야 한다.
if not os.environ.get("TZ"):
    os.environ["TZ"] = "Asia/Seoul"
if hasattr(time, "tzset"):
    try:
        time.tzset()
    except Exception:
        pass


# ======================================================================
# 2) 공통 유틸
# ======================================================================

def load_env_file(path):
    """KEY=VALUE 형식의 .env 파일을 읽어 CONFIG 를 덮어쓴다."""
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
    """환경변수 문자열을 CONFIG 기본값과 같은 타입으로 맞춘다."""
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
    """환경변수(.env 보다 우선)로 CONFIG 를 덮어쓴다. GitHub Actions Secrets 경로."""
    for key in list(CONFIG.keys()):
        raw = os.environ.get(key)
        if raw is not None and str(raw).strip() != "":
            CONFIG[key] = _coerce(key, raw)


def safe_print(msg):
    """콘솔 인코딩(cp949 등)에서 깨져도 죽지 않게 출력."""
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
    """20261218 -> 12/18(금)"""
    try:
        d = datetime.strptime(play_de, "%Y%m%d")
        return "{0}/{1}({2})".format(d.month, d.day, WEEKDAY_KR[d.weekday()])
    except Exception:
        return play_de


def fmt_hhmm(t):
    """'2125' / '21:25' -> '21:25 / 24:05' 형태는 호출부에서 조립"""
    t = str(t or "").strip()
    if len(t) == 4 and t.isdigit():
        return t[:2] + ":" + t[2:]
    return t


def hhmm_to_minutes(t):
    """'2125' -> 1285  (24:30 같은 값도 그대로 분으로 환산)"""
    t = str(t or "").replace(":", "").strip()
    if len(t) < 4 or not t[:4].isdigit():
        return None
    return int(t[:2]) * 60 + int(t[2:4])


# ======================================================================
# 3) 메가박스 클라이언트
# ======================================================================

class ApiError(Exception):
    pass


class MegaboxClient(object):
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
            "Referer": BASE_URL + "/booking",
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/json; charset=UTF-8",
        })
        self._last_call = 0.0
        self._warmed = False
        self.cooldown_until = 0.0
        self.fail_count = 0

    # ---- 내부 ----
    def _pace(self):
        gap = float(CONFIG["MIN_API_GAP_SEC"])
        wait = self._last_call + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def _warmup(self):
        """세션 쿠키(WMONID 등) 확보용. 최초 1회만."""
        if self._warmed:
            return
        try:
            self._pace()
            self.s.get(BASE_URL + "/booking", timeout=CONFIG["HTTP_TIMEOUT_SEC"])
            self._warmed = True
        except Exception as e:
            log("세션 준비 실패(계속 진행): {0}".format(e), "WARN")

    def _post(self, path, payload):
        self._warmup()
        self._pace()
        url = BASE_URL + path
        try:
            r = self.s.post(url, data=json.dumps(payload),
                            timeout=CONFIG["HTTP_TIMEOUT_SEC"])
        except requests.RequestException as e:
            raise ApiError("네트워크 오류: {0}".format(e))

        if r.status_code in (403, 429) or r.status_code >= 500:
            raise ApiError("HTTP {0} (차단/과다요청 의심)".format(r.status_code))
        if r.status_code != 200:
            raise ApiError("HTTP {0}".format(r.status_code))

        try:
            data = r.json()
        except ValueError:
            raise ApiError("JSON 파싱 실패 (응답이 HTML/차단 페이지일 수 있음)")

        if isinstance(data, dict) and data.get("statCd") not in (None, 0) \
                and not data.get("movieFormList") and not data.get("seatListSD01"):
            raise ApiError("API 오류 응답: {0}".format(data.get("msg")))
        return data

    def ok(self):
        return time.time() >= self.cooldown_until

    def backoff(self, why):
        self.fail_count += 1
        wait = min(CONFIG["BACKOFF_MAX_SEC"],
                   CONFIG["BACKOFF_BASE_SEC"] * (2 ** min(self.fail_count - 1, 4)))
        wait += random.uniform(0, 15)
        self.cooldown_until = time.time() + wait
        log("{0} → {1:.0f}초 대기 후 재시도 (연속실패 {2})".format(why, wait, self.fail_count), "WARN")

    def success(self):
        if self.fail_count:
            log("서버 응답 정상화 (연속실패 해제)", "INFO")
        self.fail_count = 0
        self.cooldown_until = 0.0

    # ---- 1단계: 상영시간표 + 잔여석 ----
    def schedule(self, play_de, movie_no):
        payload = {
            "playDe": play_de,
            "movieNo1": movie_no,
            "brchNoListCnt": "1",
            "brchNo1": CONFIG["BRCH_NO"],
        }
        data = self._post(API_SCHEDULE, payload)
        open_dates = [x.get("playDe") for x in (data.get("movieFormDeList") or [])
                      if x.get("formAt") == "Y" and x.get("playDe")]
        server_time = data.get("crtPlayTimeMap") or {}
        return (data.get("movieFormList") or []), open_dates, server_time

    # ---- 2단계: 좌석도 ----
    def seats(self, play_schdl_no):
        payload = {"playSchdlNo": play_schdl_no, "brchNo": CONFIG["BRCH_NO"]}
        data = self._post(API_SEATMAP, payload)
        return data.get("seatListSD01") or []

    # ---- 영화코드 자동 조회 ----
    def resolve_movie_no(self, play_de):
        """영화 목록에서 키워드로 영화코드를 찾는다."""
        if CONFIG["MOVIE_NO"]:
            return str(CONFIG["MOVIE_NO"])
        payload = {"playDe": play_de, "brchNoListCnt": "1", "brchNo1": CONFIG["BRCH_NO"]}
        data = self._post(API_SCHEDULE, payload)
        keyword = CONFIG["MOVIE_KEYWORD"]
        for m in (data.get("movieList") or []):
            if keyword in (m.get("movieNm") or ""):
                log("영화 코드 확인: {0} ({1})".format(m.get("movieNm"), m.get("movieNo")))
                return str(m.get("movieNo"))
        raise ApiError("영화 '{0}' 를 메가박스 목록에서 찾지 못했습니다.".format(keyword))


# ======================================================================
# 4) 텔레그램
# ======================================================================

def gh_annotate(msg, level="error"):
    """GitHub Actions 실행 화면에 경고/오류 표시를 남긴다 (로컬 실행에서는 무시)."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        safe_print("::{0}::{1}".format(level, msg.replace("\n", " ")))


def gh_summary(markdown):
    """Actions 실행 요약(Job Summary)에 한 줄 남긴다."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n")
    except Exception:
        pass


def telegram_check():
    """봇 토큰이 실제로 살아 있는지 확인한다. 토큰 값 자체는 절대 출력하지 않는다."""
    token = str(CONFIG.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        log("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 비어 있습니다 → 알림을 보낼 수 없습니다.", "ERROR")
        gh_annotate("텔레그램 Secrets(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)가 비어 있습니다.")
        return False
    try:
        r = requests.get("https://api.telegram.org/bot{0}/getMe".format(token), timeout=15)
        j = r.json()
        if j.get("ok"):
            bot = j.get("result") or {}
            log("텔레그램 봇 확인 OK: @{0} ({1}) / chat_id {2}".format(
                bot.get("username"), bot.get("first_name"), chat_id))
            return True
        log("텔레그램 봇 확인 실패: HTTP {0} {1} / 토큰 길이 {2}자 (기대 46자)".format(
            r.status_code, j.get("description"), len(token)), "ERROR")
        gh_annotate("텔레그램 봇 토큰이 거부되었습니다 ({0}). Actions Secret TELEGRAM_BOT_TOKEN 값을 다시 확인하세요."
                    .format(j.get("description")))
        return False
    except Exception as e:
        log("텔레그램 봇 확인 예외: {0}".format(e), "WARN")
        return False


def telegram_send(text, silent=False):
    token = CONFIG.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = str(CONFIG.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not chat_id:
        log("텔레그램 토큰/chat_id 미설정 → 알림을 보내지 못했습니다.\n"
            "        (내용)\n" + text, "ERROR")
        gh_annotate("텔레그램 Secrets 가 비어 있어 알림을 보내지 못했습니다.")
        return False
    url = "https://api.telegram.org/bot{0}/sendMessage".format(token)
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
        "disable_notification": silent,
    }
    for attempt in (1, 2):
        try:
            r = requests.post(url, data=payload, timeout=15)
            j = r.json()
            if j.get("ok"):
                return True
            log("텔레그램 전송 실패: {0}".format(j.get("description")), "ERROR")
            gh_annotate("텔레그램 전송 실패: {0}".format(j.get("description")))
            return False
        except Exception as e:
            log("텔레그램 전송 예외({0}/2): {1}".format(attempt, e), "WARN")
            time.sleep(3)
    return False


# ======================================================================
# 5) 감시 로직
# ======================================================================

class Watcher(object):
    def __init__(self, client):
        self.c = client
        self.movie_no = None
        self.open_dates = []
        self.dates_refreshed_at = 0.0
        self.date_cursor = 0

        self.prev_rest = {}        # playSchdlNo -> 잔여석 수
        self.alerted = {}          # playSchdlNo -> set(좌석 이름)
        self.last_seat_check = {}  # playSchdlNo -> epoch
        self.meta = {}             # playSchdlNo -> 회차 정보(메시지용)
        self.seat_fail = {}        # playSchdlNo -> 연속 실패 횟수
        self.vpn_fail_notified_at = 0.0   # 점검 실패 안내를 마지막으로 보낸 시각(epoch)
        self.stats = {"dates": 0, "showtimes": 0, "found": 0, "sent": 0, "failed": 0}

        rows = set(CONFIG["TARGET_ROWS"].upper())
        self.target_rows = rows
        self.target_seat_lo = int(CONFIG["TARGET_SEAT_MIN"])
        self.target_seat_hi = int(CONFIG["TARGET_SEAT_MAX"])
        self.prio_rows = set(CONFIG["PRIORITY_ROWS"].upper())
        self.prio_seat_lo = int(CONFIG["PRIORITY_SEAT_MIN"])
        self.prio_seat_hi = int(CONFIG["PRIORITY_SEAT_MAX"])

    # ---------- 상태 파일 (실행 사이에 이어받기) ----------
    def state_path(self):
        name = str(CONFIG.get("STATE_FILE") or "").strip()
        if not name:
            return ""
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)

    def load_state(self):
        """직전 실행이 남긴 state.json 을 읽어 기억을 이어받는다."""
        path = self.state_path()
        if not path or not os.path.exists(path):
            log("이전 상태 없음 (첫 점검으로 시작)")
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                st = json.load(f)
            if not isinstance(st, dict):
                raise ValueError("형식이 dict 가 아님")
        except Exception as e:
            log("state.json 읽기 실패 → 첫 점검으로 시작: {0}".format(e), "WARN")
            return

        try:
            self.open_dates = [str(d) for d in (st.get("open_dates") or [])]
            self.dates_refreshed_at = float(st.get("dates_refreshed_at") or 0)
            self.prev_rest = dict((str(k), int(v))
                                  for k, v in (st.get("prev_rest") or {}).items())
            self.alerted = dict((str(k), set(str(s) for s in (v or [])))
                                for k, v in (st.get("alerted") or {}).items())
            self.last_seat_check = dict((str(k), float(v))
                                        for k, v in (st.get("last_seat_check") or {}).items())
            self.vpn_fail_notified_at = float(st.get("vpn_fail_notified_at") or 0)
            mv = str(st.get("movie_no") or "").strip()
            if mv and not str(CONFIG.get("MOVIE_NO") or "").strip():
                CONFIG["MOVIE_NO"] = mv
            log("이전 상태 복원: 저장시각 {0} / 날짜 {1}개 / 회차 {2}개 / 알림기록 {3}개".format(
                st.get("updated_at") or "?", len(self.open_dates),
                len(self.prev_rest), len(self.alerted)))
        except Exception as e:
            log("state.json 해석 실패 → 첫 점검으로 시작: {0}".format(e), "WARN")
            self.open_dates = []
            self.dates_refreshed_at = 0.0
            self.prev_rest = {}
            self.alerted = {}
            self.last_seat_check = {}

    def save_state(self):
        """다음 실행이 이어받을 state.json 을 저장한다."""
        path = self.state_path()
        if not path:
            return
        payload = {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "movie_no": self.movie_no,
            "open_dates": self.open_dates,
            "dates_refreshed_at": self.dates_refreshed_at,
            "prev_rest": self.prev_rest,
            "alerted": dict((k, sorted(v)) for k, v in self.alerted.items() if v),
            "last_seat_check": self.last_seat_check,
            "vpn_fail_notified_at": self.vpn_fail_notified_at,
        }
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, path)
        except Exception as e:
            log("state.json 저장 실패: {0}".format(e), "WARN")

    # ---------- 좌석 판정 ----------
    def is_target(self, row, no):
        return row in self.target_rows and self.target_seat_lo <= no <= self.target_seat_hi

    def is_priority(self, row, no):
        return row in self.prio_rows and self.prio_seat_lo <= no <= self.prio_seat_hi

    def in_time_window(self, start_time):
        m = hhmm_to_minutes(start_time)
        if m is None:
            return False
        lo = hhmm_to_minutes(CONFIG["START_TIME_MIN"])
        hi = hhmm_to_minutes(CONFIG["START_TIME_MAX"])
        if CONFIG["INCLUDE_AFTER_MIDNIGHT"]:
            # 11:00 이후 ~ 새벽 06:00 까지 (24:30 같은 심야 회차 포함)
            return m >= lo or m <= 6 * 60
        return lo <= m <= hi

    def eligible(self, item):
        """감시 대상 회차인지 판정."""
        if str(item.get("theabKindCd") or "").upper() != CONFIG["THEAB_KIND_CD"].upper():
            if CONFIG["THEAB_NAME_KEYWORD"].upper() not in str(item.get("theabExpoNm") or "").upper():
                return False
        if item.get("bokdAbleAt") != "Y":
            return False
        if str(item.get("brchBokdUnableAt") or "N") == "Y":
            return False
        if not self.in_time_window(item.get("playStartTime")):
            return False
        return True

    # ---------- 날짜 ----------
    def refresh_dates(self, force=False):
        if not force and (time.time() - self.dates_refreshed_at) < CONFIG["DATES_REFRESH_MINUTES"] * 60:
            return
        today = datetime.now().strftime("%Y%m%d")
        _, open_dates, _ = self.c.schedule(today, self.movie_no)
        if open_dates:
            new = [d for d in open_dates if d not in self.open_dates]
            if new and self.open_dates:
                log("새로 열린 날짜: {0}".format(", ".join(fmt_de(d) for d in new)))
            self.open_dates = open_dates
            self.dates_refreshed_at = time.time()
            log("감시 날짜 {0}개: {1}".format(
                len(self.open_dates), ", ".join(fmt_de(d) for d in self.open_dates)))

    def pick_dates(self):
        n = int(CONFIG["DATES_PER_CYCLE"])
        if n <= 0 or n >= len(self.open_dates):
            return list(self.open_dates)
        picked = []
        for _ in range(n):
            picked.append(self.open_dates[self.date_cursor % len(self.open_dates)])
            self.date_cursor += 1
        return picked

    # ---------- 좌석 조회 ----------
    def check_seats(self, schdl_no, force=False):
        now = time.time()
        last = self.last_seat_check.get(schdl_no, 0)
        if not force and (now - last) < 20:
            return None   # 같은 회차 좌석도를 20초 안에 두 번 보지 않는다
        seats = self.c.seats(schdl_no)
        self.last_seat_check[schdl_no] = time.time()
        return seats

    def target_seats(self, seats):
        found = []
        exclude = set(CONFIG["EXCLUDE_SEAT_CLASS"])
        for x in seats:
            # 메가박스 좌석도 규칙: seatStatCd == 'GERN_SELL' 이면 선택가능(잔여)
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

    # ---------- 알림 ----------
    def build_message(self, meta, targets, new_seats):
        prio, normal = [], []
        for r, n in targets:
            (prio if self.is_priority(r, n) else normal).append("{0}{1}".format(r, n))

        # 연속 2좌석(연석) 찾기 — 정중앙 연석을 우선, 아니면 3개까지만
        pairs_prio, pairs_etc = [], []
        for i in range(len(targets) - 1):
            r1, n1 = targets[i]
            r2, n2 = targets[i + 1]
            if r1 == r2 and n2 == n1 + 1:
                label = "{0}{1}+{0}{2}".format(r1, n1, n2)
                if self.is_priority(r1, n1) and self.is_priority(r2, n2):
                    pairs_prio.append(label)
                else:
                    pairs_etc.append(label)
        pairs = pairs_prio if pairs_prio else pairs_etc[:3]

        start = fmt_hhmm(meta.get("playStartTime"))
        end = fmt_hhmm(meta.get("playEndTime"))

        # 좌석이 거의 다 차 있는 회차면 '취소표', 여유가 많은 회차면 그냥 '자리 있음'
        try:
            rest = int(meta.get("restSeatCnt") or 0)
            total = int(meta.get("totSeatCnt") or 0)
        except (TypeError, ValueError):
            rest, total = 0, 0
        scarce = total > 0 and (float(rest) / total) <= 0.30

        lines = []
        lines.append("🚨 송도 돌비 취소표 발견!" if scarce else "🎯 송도 돌비 목표 좌석 발견")
        lines.append("")
        lines.append("📅 {0}  {1}~{2}".format(fmt_de(meta.get("playDe")), start, end))
        lines.append("🎬 {0}".format(meta.get("movieNm")))
        lines.append("🏛 {0} · {1}".format(meta.get("theabExpoNm"), meta.get("playKindNm")))
        lines.append("💺 잔여 {0}석 / 전체 {1}석".format(
            meta.get("restSeatCnt"), meta.get("totSeatCnt")))
        lines.append("")
        lines.append("⭐ 목표 좌석 (F~K열 10~16번)")
        if prio:
            lines.append("   ★ 정중앙: " + ", ".join(prio))
        if normal:
            lines.append("   · 그 외: " + ", ".join(normal))
        if pairs:
            lines.append("🔗 연석: " + ", ".join(pairs))
        if new_seats:
            lines.append("")
            lines.append("🆕 새로 뜬 좌석: " + ", ".join(new_seats))
        if prio:
            lines.append("")
            lines.append("✅ H~J열 11~14번(정중앙)이 포함돼 있어요. 지금 바로 잡으세요!")
        lines.append("")
        lines.append("🎟 {0}".format(meta.get("deep_link") or CONFIG["BOOKING_URL"]))
        return "\n".join(lines)

    def alert(self, meta, targets, new_seats, before=None):
        text = self.build_message(meta, targets, new_seats)
        if TELEGRAM_DEFERRED["active"]:
            # VPN 이 켜져 있는 동안에는 텔레그램(토큰)을 절대 건드리지 않는다.
            # VPN 을 완전히 내린 뒤 일반망으로 보내도록 대기열에 넣는다.
            TELEGRAM_DEFERRED["queue"].append({
                "text": text,
                "schdl_no": str(meta.get("playSchdlNo") or ""),
                "before": set(before or ()),
            })
            log("알림 보류(VPN 구간에서는 전송 안 함 → 종료 후 일반망으로 전송): {0} {1} → {2}".format(
                fmt_de(meta.get("playDe")), fmt_hhmm(meta.get("playStartTime")),
                ", ".join("{0}{1}".format(r, n) for r, n in targets)))
            self.stats["sent"] += 1
            self.save_state()
            return True
        ok = telegram_send(text)
        if ok:
            self.stats["sent"] += 1
            self.save_state()   # 같은 좌석을 두 번 알리지 않도록 즉시 기록
        else:
            self.stats["failed"] += 1
        log(("알림 전송 완료: " if ok else "알림 전송 실패(다음 점검에서 재시도): ") +
            "{0} {1} → {2}".format(fmt_de(meta.get("playDe")),
                                   fmt_hhmm(meta.get("playStartTime")),
                                   ", ".join("{0}{1}".format(r, n) for r, n in targets)))
        return ok

    # ---------- 회차 1개 처리 ----------
    def handle_showtime(self, item, is_first_sweep):
        schdl_no = str(item.get("playSchdlNo"))
        try:
            rest = int(item.get("restSeatCnt"))
        except (TypeError, ValueError):
            rest = 0

        meta = {
            "playSchdlNo": schdl_no,
            "playDe": item.get("playDe"),
            "playStartTime": item.get("playStartTime"),
            "playEndTime": item.get("playEndTime"),
            "movieNm": html.unescape(str(item.get("movieNm") or item.get("rpstMovieNm") or "")),
            "theabExpoNm": html.unescape(str(item.get("theabExpoNm") or "")),
            "playKindNm": html.unescape(str(item.get("playKindNm") or "")),
            "restSeatCnt": rest,
            "totSeatCnt": item.get("totSeatCnt"),
            "deep_link": "{0}?rpstMovieNo={1}&brchNo1={2}&playDe={3}".format(
                CONFIG["BOOKING_URL"], self.movie_no, CONFIG["BRCH_NO"], item.get("playDe")),
        }
        self.meta[schdl_no] = meta

        prev = self.prev_rest.get(schdl_no)
        self.prev_rest[schdl_no] = rest

        if rest <= 0:
            # 남은 좌석이 없으면 좌석도 조회할 필요 없음
            if self.alerted.get(schdl_no):
                self.alerted[schdl_no] = set()
            return

        need_seat = False
        reason = ""
        if prev is None:
            need_seat, reason = True, "첫 조회"
        elif rest > prev:
            need_seat, reason = True, "잔여석 증가 {0}→{1}".format(prev, rest)
        else:
            last = self.last_seat_check.get(schdl_no, 0)
            if (time.time() - last) > CONFIG["DEEP_SCAN_MINUTES"] * 60:
                need_seat, reason = True, "정기 좌석도 확인"

        if not need_seat:
            return

        try:
            seats = self.check_seats(schdl_no)
        except ApiError as e:
            self.seat_fail[schdl_no] = self.seat_fail.get(schdl_no, 0) + 1
            log("좌석도 조회 실패({0} {1}): {2}".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), e), "WARN")
            if self.seat_fail[schdl_no] >= 3:
                raise
            return
        self.seat_fail[schdl_no] = 0
        if seats is None:
            return

        targets = self.target_seats(seats)
        names = ["{0}{1}".format(r, n) for r, n in targets]
        before = self.alerted.get(schdl_no, set())
        new_seats = [s for s in names if s not in before]

        if targets:
            self.stats["found"] += 1
            log("{0} {1} → 목표좌석 {2} (사유: {3}, 잔여 {4})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]),
                ", ".join(names), reason, rest))
        elif reason != "정기 좌석도 확인":
            log("{0} {1} → 목표좌석 없음 (사유: {2}, 잔여 {3})".format(
                fmt_de(meta["playDe"]), fmt_hhmm(meta["playStartTime"]), reason, rest))

        self.alerted[schdl_no] = set(names)

        if new_seats:
            first_look = (prev is None)
            mode = str(CONFIG.get("ALERT_ON_FIRST_SCAN", "priority")).lower()
            has_prio = any(self.is_priority(r, n) for r, n in targets)
            if first_look and mode == "none":
                log("  (첫 점검 - 알림 생략)", "DEBUG")
            elif first_look and mode == "priority" and not has_prio:
                log("  (첫 점검 - 정중앙석 없음, 알림 생략)", "DEBUG")
            else:
                if not self.alert(meta, targets, new_seats, before):
                    # 전송에 실패했으면 '알렸음'으로 남기지 않는다 → 다음 실행에서 다시 알린다
                    self.alerted[schdl_no] = before

    # ---------- 한 바퀴 ----------
    def cycle(self, is_first_sweep=False):
        if not self.c.ok():
            return False
        self.stats = {"dates": 0, "showtimes": 0, "found": 0, "sent": 0, "failed": 0}
        self.refresh_dates()
        if not self.open_dates:
            log("열린 날짜가 없습니다. 잠시 후 다시 확인합니다.", "WARN")
            return True

        dates = self.pick_dates()
        did_work = False
        for play_de in dates:
            items, _, _ = self.c.schedule(play_de, self.movie_no)
            self.stats["dates"] += 1
            eligible = [x for x in items if self.eligible(x)]
            self.stats["showtimes"] += len(eligible)
            if not eligible:
                log("{0}: 대상 회차 없음".format(fmt_de(play_de)), "DEBUG")
                self.c.success()
                did_work = True
                continue
            summary = ", ".join(
                "{0}({1}석)".format(fmt_hhmm(x.get("playStartTime")), x.get("restSeatCnt"))
                for x in sorted(eligible, key=lambda y: hhmm_to_minutes(y.get("playStartTime")) or 0))
            log("{0}: {1}".format(fmt_de(play_de), summary))
            for item in eligible:
                self.handle_showtime(item, is_first_sweep)
            self.c.success()
            did_work = True
        return did_work


# ======================================================================
# 6) VPN 우회 (무료 한국 VPN Gate) — 메가박스가 해외/클라우드 IP 를 막을 때
# ======================================================================
#
# 보안 원칙 (사용자 요구: "항상 보안, 데이터 유출되는 거 없는지 잘 확인하고 움직여")
#   1) 네트워크 분리 — OpenVPN 을 --route-nopull 로 띄워 기본 게이트웨이는 그대로 둔다.
#      메가박스 호스트 IP(/32)만 tun 으로 보내고, 텔레그램·GitHub 등 나머지 트래픽은
#      VPN 을 지나지 않는다.
#   2) 시간 분리 — VPN 이 켜져 있는 동안에는 메가박스 비로그인 공개 조회만 한다.
#      텔레그램(봇 토큰 사용)은 VPN 을 완전히 내린 뒤 일반망으로만 보낸다.
#      VPN 구간에 생긴 알림은 대기열에 넣었다가 종료 후 전송한다.

VPNOGATE_API = "https://www.vpngate.net/api/iphone/"

# VPN 구간 동안 만들어진 알림을 담아 두는 대기열 (VPN 종료 후 전송)
TELEGRAM_DEFERRED = {"active": False, "queue": []}

# VPN 구간 동안 메가박스 호스트를 터널로 보낸 IP 로 고정한다 (DNS 가 다른 IP 를 줘도 안전하게)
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
    """host 의 IPv4 주소 목록. 실패하면 빈 목록."""
    try:
        infos = _ORIG_GETADDRINFO(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except Exception as e:
        log("DNS 조회 실패({0}): {1}".format(host, e), "WARN")
        return []
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    return ips


def probe_tcp(host, timeout=5):
    """host:443 에 TCP 로 붙어 본다. 되면 쓴 IP 를, 안 되면 None 을 돌려준다."""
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
    """명령 실행 헬퍼. 예외 대신 (rc, 출력) 을 돌려준다."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as e:
        return 99, str(e)


def parse_vpngate_csv(text):
    """VPN Gate 공개 목록(CSV)에서 한국 서버만 골라 점수·속도 순으로 돌려준다."""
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


class VpnBypass(object):
    """직접 접속이 막혔을 때만 무료 한국 VPN 으로 메가박스만 우회한다."""

    def __init__(self):
        self.mode = "none"      # none / direct / vpn / failed
        self.ok = False
        self.detail = ""
        self.host = ""
        self.server = {}
        self.ip = ""
        self.target_ips = []
        self.dev = "tun"      # 실제 장치 이름(tun0)은 연결 후 로그에서 확인한다
        self.openvpn = "openvpn"
        self.proc = None
        self.tmpdir = ""
        self.pidfile = ""
        self.logfile = ""
        self.console = ""
        self.deadline = time.time() + float(CONFIG.get("VPN_DEADLINE_SEC") or 300)
        self.attempts = []

    # ---- 바깥에서 쓰는 것 ----
    def summary_text(self):
        if self.mode == "direct":
            return "메가박스 직접 접속 (VPN 미사용)"
        if self.mode == "vpn":
            return "한국 VPN 경유: {0} ({1}:{2} {3}) · 텔레그램은 VPN 종료 후 일반망 전송".format(
                self.server.get("name"), self.server.get("ip"),
                self.server.get("port"), self.server.get("proto"))
        return "실패: {0}".format(self.detail or "알 수 없음")

    def prepare(self):
        """직접 접속을 먼저 시도하고, 막혀 있으면 VPN 을 세운다."""
        hosts = vpn_hosts()
        self.host = hosts[0] if hosts else "www.megabox.co.kr"
        t = float(CONFIG["VPN_PREFLIGHT_TIMEOUT_SEC"])

        ip = probe_tcp(self.host, t)
        if ip and not CONFIG["VPN_FORCE"]:
            log("메가박스 직접 접속 OK ({0} → {1}) · VPN 없이 진행".format(self.host, ip))
            self.mode, self.ok, self.detail = "direct", True, "직접 접속 성공"
            return True
        if ip:
            log("VPN_FORCE=1 · 직접 접속이 되지만 VPN 경유로 점검합니다", "WARN")
        else:
            log("메가박스 직접 접속 실패 ({0}:443, {1:.0f}초 타임아웃) → 무료 한국 VPN 우회 시도".format(
                self.host, t), "WARN")

        if not CONFIG["VPN_ENABLED"]:
            self.mode, self.detail = "failed", "메가박스 직접 접속 차단 + VPN_ENABLED=0"
            log(self.detail, "ERROR")
            return False
        if not sys.platform.startswith("linux"):
            self.mode = "failed"
            self.detail = "VPN 우회는 Linux 에서만 가능합니다 (현재 {0})".format(sys.platform)
            log(self.detail, "ERROR")
            return False

        rc, out = _run(["sudo", "-n", "true"], timeout=10)
        if rc != 0:
            self.mode = "failed"
            self.detail = "passwordless sudo 사용 불가 (rc={0})".format(rc)
            log(self.detail + ": " + out[:200], "ERROR")
            return False

        if not self.ensure_tools():
            return False

        servers = self.fetch_servers()
        if not servers:
            self.mode = "failed"
            self.detail = "VPN Gate 한국 서버 목록을 받지 못했습니다"
            log(self.detail, "ERROR")
            return False

        for idx, s in enumerate(servers, 1):
            if time.time() > self.deadline:
                log("VPN 준비 시간 한계({0}초) 도달 → 남은 서버 시도 중단".format(
                    CONFIG["VPN_DEADLINE_SEC"]), "WARN")
                break
            log("VPN 서버 {0}/{1} 시도: {2} ({3}:{4} {5}, 점수 {6}, {7}Mbps, 접속자 {8})".format(
                idx, len(servers), s["name"], s["ip"], s["port"], s["proto"],
                s["score"], s["speed"] // 1000000, s["sessions"]))
            t0 = time.time()
            ok, why = self.connect(s)
            self.attempts.append({"name": s["name"], "ip": s["ip"], "ok": ok,
                                  "why": why, "seconds": round(time.time() - t0, 1)})
            if not ok:
                log("  연결 실패: {0} ({1:.1f}초)".format(why, time.time() - t0), "WARN")
                self.teardown()
                continue

            self._log_isolation()
            if probe_tcp(self.host, 6):
                self.mode, self.ok = "vpn", True
                self.detail = "{0} ({1}) 경유".format(s["name"], s["ip"])
                log("메가박스 접속 OK — VPN 경유 확인 ({0})".format(self.detail))
                TELEGRAM_DEFERRED["active"] = True
                # 이후 메가박스 요청이 다른 IP 로 새지 않게 터널로 보낸 IP 로 고정
                for h in hosts:
                    VPN_ROUTE_PIN[h] = self.target_ips[0]
                socket.getaddrinfo = _pinned_getaddrinfo
                return True

            log("  터널은 붙었지만 메가박스 접속 실패 → 다음 서버", "WARN")
            self.teardown()

        self.mode = "failed"
        self.detail = "한국 VPN 서버 {0}곳 모두 실패".format(len(self.attempts))
        log(self.detail, "ERROR")
        return False

    # ---- 준비 도구 ----
    def ensure_tools(self):
        found = shutil.which("openvpn")
        if not found:
            for p in ("/usr/sbin/openvpn", "/usr/bin/openvpn", "/sbin/openvpn"):
                if os.path.exists(p):
                    found = p
                    break
        if not found:
            log("openvpn 미설치 → apt-get 으로 설치합니다", "INFO")
            t0 = time.time()
            rc, out = _run(["sudo", "-n", "apt-get", "update", "-qq"], timeout=180)
            if rc != 0:
                log("apt-get update 실패(계속 진행): {0}".format(out[-300:]), "WARN")
            rc, out = _run(["sudo", "-n", "apt-get", "install", "-y", "-qq",
                            "--no-install-recommends", "openvpn"], timeout=240)
            for p in ("/usr/sbin/openvpn", "/usr/bin/openvpn", "/sbin/openvpn"):
                if os.path.exists(p):
                    found = p
                    break
            if not found:
                self.mode = "failed"
                self.detail = "openvpn 설치 실패 (rc={0})".format(rc)
                log(self.detail + ": " + out[-300:], "ERROR")
                return False
            log("openvpn 설치 완료 ({0:.0f}초)".format(time.time() - t0))
        self.openvpn = found
        log("openvpn: {0}".format(self.openvpn))
        rc, out = _run([self.openvpn, "--version"], timeout=10)
        if out:
            log("openvpn 버전: {0}".format(" ".join(out.splitlines()[0].split())))

        if not os.path.exists("/dev/net/tun"):
            log("/dev/net/tun 없음 → 생성 시도", "WARN")
            _run(["sudo", "-n", "modprobe", "tun"], timeout=20)
            _run(["sudo", "-n", "mkdir", "-p", "/dev/net"], timeout=10)
            _run(["sudo", "-n", "mknod", "/dev/net/tun", "c", "10", "200"], timeout=10)
            _run(["sudo", "-n", "chmod", "666", "/dev/net/tun"], timeout=10)
        if not os.path.exists("/dev/net/tun"):
            self.mode = "failed"
            self.detail = "/dev/net/tun 없음 (TUN/TAP 사용 불가)"
            log(self.detail, "ERROR")
            return False
        return True

    def fetch_servers(self):
        try:
            r = requests.get(VPNOGATE_API, timeout=25, headers={"User-Agent": USER_AGENT})
            r.raise_for_status()
            text = r.text
        except Exception as e:
            log("VPN Gate 목록 조회 실패: {0}".format(e), "WARN")
            return []
        servers = parse_vpngate_csv(text)
        n = max(1, int(CONFIG["VPN_MAX_SERVERS"]))
        log("VPN Gate 한국 서버 {0}곳 확인 (상위 {1}곳 순차 시도)".format(len(servers), min(n, len(servers))))
        return servers[:n]

    # ---- 연결 ----
    def connect(self, server):
        ips = resolve_ipv4(self.host)
        if not ips:
            return False, "{0} DNS 조회 실패".format(self.host)
        self.target_ips = ips
        if not self.tmpdir:
            self.tmpdir = tempfile.mkdtemp(prefix="songdo-dolby-vpn-")
        # 설정 파일 이름에 표식을 남겨 종료 때 pkill -f 로 확실히 정리한다
        cfg_path = os.path.join(self.tmpdir, "songdo-dolby-vpn.ovpn")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(server["cfg"])
        os.chmod(cfg_path, 0o600)
        self.pidfile = os.path.join(self.tmpdir, "openvpn.pid")
        self.console = os.path.join(self.tmpdir, "openvpn.console.log")
        self.logfile = self.console   # openvpn 출력은 표준출력으로 받는다
        console = self.console

        cmd = ["sudo", "-n", self.openvpn,
               "--config", cfg_path,
               "--dev", "tun",
               "--dev-type", "tun",
               # 기본 게이트웨이는 그대로 두고, 아래 --route 로 지정한 IP 만 터널로 보낸다
               "--route-nopull",
               # 서버가 밀어주는 redirect-gateway / dhcp-option 은 --route-nopull 상태에서
               # 'Options error: ... cannot be used in this context ([PUSH-OPTIONS])' 로 떨어져
               # 정상 서버까지 탈락한다. 푸시 단계에서 무시해 기본 경로·DNS 를 건드리지 않는다.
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

        log("OpenVPN 실행: {0}:{1} ({2}) · 메가박스 IP {3} 만 터널 경유".format(
            server["ip"], server["port"], server["proto"], ", ".join(ips)))
        log("  명령: {0}".format(" ".join(cmd)), "DEBUG")
        try:
            with open(console, "w", encoding="utf-8") as c:
                self.proc = subprocess.Popen(cmd, stdout=c, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL)
        except Exception as e:
            return False, "openvpn 실행 실패: {0}".format(e)

        ok, why = self._wait_connected(float(CONFIG["VPN_CONNECT_WAIT_SEC"]))
        if not ok:
            self._dump_logs()
            return False, why

        # 실제로 열린 tun 장치 이름 확인 (tun0 등)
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
        log("tun 장치: {0}".format(self.dev))

        # 라우트가 실제로 tun 으로 갔는지 확인하고, 아니면 직접 넣는다
        for ip in ips:
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            if "dev {0}".format(self.dev) not in out:
                log("  경로가 터널로 가지 않음 → 직접 추가: {0}/32".format(ip), "WARN")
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
                return False, "openvpn 종료(코드 {0}){1}".format(self.proc.returncode, self._log_tail(txt))
            time.sleep(0.5)
        return False, "{0:.0f}초 안에 연결 완료 신호 없음".format(timeout) + self._log_tail(txt)

    @staticmethod
    def _log_tail(txt, lines=6):
        tail = [ln for ln in str(txt or "").splitlines() if ln.strip()][-lines:]
        return (" / " + " | ".join(tail)) if tail else ""

    def _dump_logs(self, lines=25):
        """연결 실패 원인을 로그에 남긴다 (설정·콘솔 로그만, 토큰은 출력하지 않는다)."""
        for label, path in (("openvpn 출력", self.console),):
            txt = ""
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except Exception:
                txt = ""
            tail = [ln for ln in txt.splitlines() if ln.strip()][-lines:]
            log("  {0}: {1}".format(label, " | ".join(tail) if tail else "(비어 있음)"), "WARN")

    def _log_isolation(self):
        """VPN 이 메가박스만 지나가는지 로그로 남긴다 (텔레그램·기본 경로는 VPN 미경유)."""
        rc, out = _run(["ip", "-o", "link", "show"], timeout=5)
        dev_line = ""
        for line in out.splitlines():
            if self.dev in line:
                dev_line = line.strip()
                break
        log("터널 장치: {0}".format(dev_line or "(확인 실패)"))
        for ip in self.target_ips:
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            log("경로 {0} → {1}".format(ip, " ".join(out.split())))
        rc, out = _run(["ip", "route", "show", "default"], timeout=5)
        log("기본 경로(VPN 미경유): {0}".format(" | ".join(out.splitlines()) or "(없음)"))
        tg_ips = resolve_ipv4("api.telegram.org")
        if tg_ips:
            rc, out = _run(["ip", "route", "get", tg_ips[0]], timeout=5)
            log("텔레그램 경로(VPN 미경유): {0}".format(" ".join(out.split())))

    def teardown(self):
        """VPN 을 확실히 내린다. 텔레그램 대기열은 이 뒤에 일반망으로 보낸다."""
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
            # 남은 프로세스가 있으면 표식으로 정리
            _run(["sudo", "-n", "pkill", "-f", "songdo-dolby-vpn"], timeout=8)
            log("OpenVPN 종료 완료 (pid {0})".format(pid or "-"))
            self.proc = None
        for ip in list(self.target_ips):
            rc, out = _run(["ip", "route", "get", ip], timeout=5)
            if "dev {0}".format(self.dev) in out:
                _run(["sudo", "-n", "ip", "route", "del", ip + "/32", "dev", self.dev], timeout=5)
        if self.tmpdir and os.path.isdir(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.tmpdir = ""


def flush_deferred_alerts(watcher=None):
    """VPN 을 내린 뒤, 보류해 둔 알림을 일반망으로 보낸다."""
    queue = TELEGRAM_DEFERRED["queue"]
    TELEGRAM_DEFERRED["active"] = False
    if not queue:
        return 0, 0
    log("VPN 구간 종료 → 보류한 알림 {0}건을 일반망으로 전송합니다".format(len(queue)))
    sent = failed = 0
    for it in queue:
        if telegram_send(it["text"]):
            sent += 1
        else:
            failed += 1
            if watcher is not None and it.get("schdl_no"):
                # 못 보냈으면 '알렸음' 기록을 되돌려 다음 실행에서 다시 알린다
                watcher.alerted[it["schdl_no"]] = set(it.get("before") or ())
        time.sleep(0.5)
    queue[:] = []
    log("보류 알림 전송 결과: 성공 {0}건 / 실패 {1}건".format(sent, failed))
    return sent, failed


def notify_scan_failure(watcher, reason):
    """점검이 아예 안 될 때(차단 + VPN 실패) 6시간에 한 번만 알린다. (일반망 전송)"""
    now = time.time()
    last = float(getattr(watcher, "vpn_fail_notified_at", 0) or 0)
    if now - last < 6 * 3600:
        log("점검 실패 안내는 6시간에 한 번만 보냅니다 (마지막: {0})".format(
            datetime.fromtimestamp(last).strftime("%m-%d %H:%M") if last else "없음"))
        return False
    text = ("⚠️ 송도 돌비 알리미 점검 실패\n\n"
            "메가박스가 해외·클라우드 IP 접속을 막고 있고,\n"
            "무료 한국 VPN 우회도 실패했습니다.\n\n"
            "사유: {0}\n\n"
            "10분마다 다시 시도합니다. 자리가 나면 바로 알려드릴게요.").format(reason)
    if telegram_send(text):
        watcher.vpn_fail_notified_at = now
        watcher.save_state()
        return True
    return False


# ======================================================================
# 7) 메인
# ======================================================================

def send_test_message():
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = ("✅ 메가박스 송도 돌비 알리미 연결 테스트\n\n"
            "{0}\n"
            "이 메시지가 보이면 텔레그램 설정이 정상입니다.\n"
            "이제 `python megabox_songdo_dolby_alert.py` 로 감시를 시작하세요.").format(now)
    ok = telegram_send(text)
    if ok:
        log("테스트 메시지를 보냈습니다. 텔레그램을 확인하세요.")
    else:
        log("테스트 메시지 전송 실패. 사용법.txt 의 2~3단계를 다시 확인하세요.", "ERROR")
    return ok


def main():
    parser = argparse.ArgumentParser(
        description="메가박스 송도 돌비 취소표 텔레그램 알리미")
    parser.add_argument("--test", action="store_true",
                        help="텔레그램 연결 테스트 메시지를 보내고 종료")
    parser.add_argument("--once", action="store_true",
                        help="한 바퀴만 점검하고 종료 (cron/작업스케줄러용)")
    parser.add_argument("--dates", type=int, default=None,
                        help="한 바퀴에 조회할 날짜 수 (0=전부, 기본값은 설정값)")
    args = parser.parse_args()

    load_env_file(ENV_FILE)
    apply_env_overrides()
    if args.dates is not None:
        CONFIG["DATES_PER_CYCLE"] = args.dates

    if args.test:
        send_test_message()
        return 0

    telegram_ok = telegram_check()

    log("=" * 66)
    log("메가박스 송도(트리플스트리트) DOLBY CINEMA 취소표 감시 시작")
    log("영화: {0} / 극장코드 {1} / 관 {2}".format(
        CONFIG["MOVIE_KEYWORD"], CONFIG["BRCH_NO"], CONFIG["THEAB_KIND_CD"]))
    log("목표좌석: {0}열 {1}~{2}번 (★{3}열 {4}~{5}번)".format(
        CONFIG["TARGET_ROWS"], CONFIG["TARGET_SEAT_MIN"], CONFIG["TARGET_SEAT_MAX"],
        CONFIG["PRIORITY_ROWS"], CONFIG["PRIORITY_SEAT_MIN"], CONFIG["PRIORITY_SEAT_MAX"]))
    log("시간대: {0}~{1} 시작 회차{2} / 폴링 {3}~{4}초".format(
        fmt_hhmm(CONFIG["START_TIME_MIN"]), fmt_hhmm(CONFIG["START_TIME_MAX"]),
        " + 자정 이후 심야(24:30 등)" if CONFIG["INCLUDE_AFTER_MIDNIGHT"] else "",
        CONFIG["POLL_MIN_SEC"], CONFIG["POLL_MAX_SEC"]))
    dpm = int(CONFIG["DATES_PER_CYCLE"])
    log("한 주기에 날짜 {0}개씩 조회{1}".format(
        dpm if dpm > 0 else "전부", "" if dpm > 0 else " (요청 많음)"))
    if not CONFIG["TELEGRAM_BOT_TOKEN"] or not CONFIG["TELEGRAM_CHAT_ID"]:
        log("텔레그램 토큰/chat_id 가 비어 있습니다! 알림은 콘솔에만 출력됩니다.", "WARN")

    client = MegaboxClient()
    watcher = Watcher(client)
    watcher.load_state()

    # ---- 메가박스 접속 (막혔을 때만 무료 한국 VPN 으로 우회) ----
    bypass = VpnBypass()
    try:
        bypass.prepare()
        if not bypass.ok:
            log("메가박스 조회 불가: {0}".format(bypass.detail), "ERROR")
            gh_annotate("메가박스 접속 실패 + VPN 우회 실패: {0}".format(bypass.detail))
            gh_summary("### 송도 돌비 알리미 점검 실패\n\n- 네트워크: {0}\n".format(bypass.summary_text()))
            notify_scan_failure(watcher, bypass.detail)
            return 2

        # 영화 코드 확보
        for attempt in range(3):
            try:
                watcher.movie_no = client.resolve_movie_no(datetime.now().strftime("%Y%m%d"))
                break
            except ApiError as e:
                client.backoff("영화코드 조회 실패: {0}".format(e))
                time.sleep(4)
        else:
            log("영화코드를 확인하지 못했습니다. 네트워크/설정을 확인하세요.", "ERROR")
            return 1

        log("감시 시작 (Ctrl+C 로 종료)")
        if args.once:
            log("--once 모드: 한 바퀴 점검하고 종료합니다.")
        first_sweep = True
        while True:
            did_work = False
            try:
                if not client.ok():
                    if args.once:
                        log("서버가 요청을 막아 대기 중입니다 → 이번 점검은 건너뜁니다.", "ERROR")
                        return 2
                    time.sleep(min(30, max(1, client.cooldown_until - time.time())))
                    continue
                try:
                    did_work = watcher.cycle(is_first_sweep=first_sweep)
                    first_sweep = False
                except ApiError as e:
                    client.backoff(str(e))
                except requests.RequestException as e:
                    client.backoff("네트워크 오류: {0}".format(e))
                except Exception as e:
                    log("예상치 못한 오류: {0}".format(e), "ERROR")
                    log(traceback.format_exc(), "ERROR")
                    client.backoff("내부 오류")

                if args.once:
                    watcher.save_state()
                    st = watcher.stats
                    gh_summary(
                        "### 송도 돌비 알리미 점검 결과\n\n"
                        "- 네트워크: {6}\n"
                        "- 확인: 날짜 {0}개 / 회차 {1}개\n"
                        "- 목표좌석이 있던 회차 {2}개 · 알림 전송 성공 {3}건 / 실패 {4}건\n"
                        "- 텔레그램: {5}".format(
                            st["dates"], st["showtimes"], st["found"],
                            st["sent"], st["failed"],
                            "정상" if telegram_ok else "**토큰/설정 확인 필요 (위 로그의 봇 확인 항목)**",
                            bypass.summary_text()))
                    if not did_work:
                        log("--once: 이번 점검을 완료하지 못했습니다 (서버 오류/차단).", "ERROR")
                        return 2
                    log("--once 옵션: 한 바퀴 점검 후 종료")
                    return 0

                wait = random.uniform(CONFIG["POLL_MIN_SEC"], CONFIG["POLL_MAX_SEC"])
                if client.fail_count:
                    wait = max(wait, client.cooldown_until - time.time())
                time.sleep(max(1.0, wait))
            except KeyboardInterrupt:
                log("사용자 중단(Ctrl+C). 감시를 종료합니다.")
                return 0
    finally:
        # VPN 구간과 텔레그램 구간을 완전히 분리한다:
        #   1) VPN 터널을 먼저 완전히 내리고
        #   2) 그 다음에야 일반망으로 보류 알림을 보낸다
        bypass.teardown()
        flush_deferred_alerts(watcher)
        watcher.save_state()


if __name__ == "__main__":
    sys.exit(main())
