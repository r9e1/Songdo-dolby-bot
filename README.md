# bolt-bot

개인 파이썬 연습 저장소. 오래 쓴 작은 실험 몇 개를 한 곳에 모아 두고, 그중
하나를 GitHub Actions로 주기적으로 돌린다.

## 들어 있는 것

- `textcodec.py` — 텍스트를 압축해서 불투명한 블롭으로 만들고 다시 읽는
  작은 코덱. 키는 저장소에 없다(`PACK_KEY` 환경 변수나 저장소 밖의 `.env`).
  키가 없으면 블롭은 전부 빈 문자열로 읽힌다.
- `grid_practice.py` — 2D 격자 연습 스크립트. 설정한 격자를 한 번 훑고,
  읽은 값을 `state.json`에 남기고, 새로 생긴 칸이 있으면 정해진 곳으로
  요약을 한 번 보낸다. 값은 전부 맨 위 `CONFIG`에서 바꾼다.
- `tests/` — 네트워크를 쓰지 않는 단위 테스트. 소스와 전송은 모두 가짜로
  바꿔서 돌린다.
- `setup/ci.yml` — 워크플로 파일을 웹 편집기에 붙여 넣을 때 쓰는 사본
  (액션을 커밋 SHA로 고정한 판).

## 돌려 보기

```
pip install -r requirements.txt
PACK_KEY=... python3 grid_practice.py --once --dates 0
python3 -m pytest -q
```

`--once`는 한 번만 돌고 끝나고, 인자 없이 실행하면 계속 돈다.

## 주기 실행

`.github/workflows/sync.yml`이 몇 분마다 한 번 `grid_practice.py`를
실행한다. 실행 사이의 기억(이미 본 칸, 지난번 개수)은 `actions/cache`로
`state.json`에 이어지고, 이 파일은 git에서 제외해 둔다. 비밀값은 전부
Actions Secrets에 있고 저장소에는 들어 있지 않다.

## 블롭 만들기

```
python3 textcodec.py pack "새 문구"
python3 textcodec.py show ZzJa...
```
