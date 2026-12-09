# 송도 돌비 취소표 알리미 (GitHub Actions)

메가박스 송도(트리플스트리트) **DOLBY CINEMA** 의 〈어벤져스: 둠스데이〉 회차를
10분마다 자동으로 확인해서, 목표 좌석(F~K열 10~16번, 특히 H~J열 11~14번 정중앙)이
새로 풀리면 **텔레그램으로 즉시 알려 주는** 작업입니다.
PC 를 켜 둘 필요 없이 GitHub 서버에서 돕니다.

- 예매는 하지 않습니다. 좌석 변경·결제는 직접 하셔야 합니다.
- 메가박스 로그인 없이 공개 조회 주소만 씁니다.
- 텔레그램 토큰은 저장소에 적지 않고 **Actions Secrets** 에만 보관합니다.

## 구성

| 파일 | 역할 |
| --- | --- |
| `megabox_songdo_dolby_alert.py` | 확인 스크립트. `--once` 로 한 바퀴만 점검하고 종료 |
| `.github/workflows/alert.yml` | 10분마다 위 스크립트를 실행하는 GitHub Actions 워크플로 |
| `state.json` | 실행 사이에 이어받는 기억 (이미 알린 좌석 / 직전 잔여석). **저장소에 커밋하지 않고** `actions/cache` 로만 이어집니다 |
| `requirements.txt` | 의존성 (`requests`) |

## 필요한 Secrets (Settings → Secrets and variables → Actions)

| 이름 | 값 |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | @BotFather 로 만든 봇 토큰 |
| `TELEGRAM_CHAT_ID` | 알림 받을 텔레그램 chat_id |

토큰을 코드·커밋·이슈 어디에도 적지 마세요. 워크플로가 환경변수로 넣어 줍니다.

## 동작 방식

1. 열려 있는 모든 날짜(`--dates 0`)의 상영시간표를 조회합니다.
2. 잔여석이 늘었거나, 처음 보는 회차이거나, 25분이 지난 회차만 좌석도를 조회합니다.
3. 목표 좌석 중 **직전 실행에서 알리지 않은 좌석**이 있으면 텔레그램으로 한 번 보냅니다.
4. `state.json` 에 알림 기록을 저장해서 다음 실행(10분 뒤)이 같은 좌석을 다시 알리지 않습니다.
5. 텔레그램 전송에 실패하면 그 좌석을 "알렸음"으로 남기지 않고, **다음 실행에서 다시 시도**합니다.
6. 실행이 끝나면 Actions 화면(요약)에 확인한 날짜·회차 수와 전송 성공/실패 건수를 남깁니다.

## 직접 고치고 싶을 때

`megabox_songdo_dolby_alert.py` 맨 위 `CONFIG` 를 고치거나, 워크플로의 `env:` 에
같은 이름의 환경변수를 넣으면 그 값이 우선합니다. 자주 쓰는 것:

| 키 | 기본값 | 설명 |
| --- | --- | --- |
| `START_TIME_MIN` / `START_TIME_MAX` | `1100` / `2359` | 이 시간대에 시작하는 회차만 |
| `INCLUDE_AFTER_MIDNIGHT` | `False` | `True` 면 24:30 같은 심야 회차도 |
| `TARGET_ROWS` / `TARGET_SEAT_MIN` / `TARGET_SEAT_MAX` | `FGHIJK` / 10 / 16 | 목표 좌석 범위 |
| `PRIORITY_ROWS` / `PRIORITY_SEAT_MIN` / `PRIORITY_SEAT_MAX` | `HIJ` / 11 / 14 | 정중앙(최우선) |
| `MOVIE_KEYWORD` | `둠스데이` | 영화 제목 매칭 키워드 |
| `ALERT_ON_FIRST_SCAN` | `priority` | 기억이 비었을 때 첫 점검 알림 범위 (`all` / `priority` / `none`) |

## 실행 시간(무료 한도) 참고

이 저장소는 **공개(public)** 저장소라서 GitHub Actions 실행 시간이 무제한 무료입니다.
10분 간격(하루 144회)을 그대로 써도 비용이 들지 않습니다.

- 나중에 이 저장소를 **비공개로 바꾸면** GitHub Free 한도는 월 2,000분이라
  10분 간격은 약 13~14일에 한도를 다 씁니다. 그때는 간격을 늘리세요.

```yaml
on:
  schedule:
    - cron: '*/30 * * * *'   # 30분마다 (하루 48회)
```

추가로, GitHub 은 저장소에 60일간 커밋이 없으면 예약 워크플로를 자동으로 꺼 버립니다.

## 한도/오류 확인

- Actions 탭 → 실행 목록에서 초록불이면 정상, 빨간불이면 로그 확인.
- 종료코드 `2` 는 "메가박스가 요청을 막았거나(403/429) 점검을 끝내지 못함" 입니다.
  이 경우 몇 분 뒤 자동 실행이 다시 시도합니다.
- 텔레그램이 안 오면 Secrets 값과 봇에게 말을 건 chat_id 가 맞는지 확인하세요.
