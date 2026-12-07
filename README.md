# 📚 나만의 추세추종 서재

코스피·코스닥 **전 종목을 차(차트) → 수(수급) → 재(재료) → 시(시황) → 실(실적) 순서로 걸러 보는**
개인용 추세추종 스크리너입니다. Streamlit Community Cloud 무료 호스팅에 그대로 올려
휴대폰·PC 어디서나 `https://...streamlit.app` 주소로 열 수 있습니다.

- **시장 상황** — 코스피·코스닥 지수, 20EMA·50·150일선 위치, 분산일, 6단계 국면 배지,
  3M/6M/1Y 인터랙티브 차트, 업종별 시황판(‘단체 상승’ 업종 클릭 연동)
- **스크리너** — 차 → 수 → 재 → 시 → 실 단계별 퍼널, 차트·수급 **AND/OR** 전환,
  업종·테마 필터, 조건별 백테스트, 조합 히스토리
- **차트북** — 관심종목(기본: 큐리옥스바이오시스템즈 `445680`)과 상위 종목의
  일봉·이동평균 차트, 5일 수급, 분기 실적, 뉴스, 종목 노트
- **연구 노트** — 조건 메모·종목 노트, Markdown으로 내려받기
- **내보내기** — 스크리너 결과를 진짜 `.xlsx`(서식·자동필터·고정 헤더) 또는 UTF-8 BOM `.csv`로

데이터는 네이버 증권 공개 API에서 가져옵니다. 앱은 `scanner.py`가 미리 만들어 둔
**경량 스냅샷**(`data/market_snapshot.json.gz`, 약 5MB)을 읽어 곧바로 뜨고,
‘🔄 실시간 새로고침’을 누르면 지수·관심종목·상위 종목의 현재가만 다시 받아옵니다.

---

## 1. 폴더 구조

```
.
├── app.py                       # Streamlit 앱 (엔트리 포인트)
├── scanner.py                   # 전 종목 스캔 → data/market_snapshot.json.gz
├── requirements.txt
├── .streamlit/config.toml       # 다크 테마(금색·먹색)
├── .github/workflows/daily_scan.yml   # 평일 15:45 KST 자동 스캔
└── data/
    ├── market_snapshot.json.gz  # 전 종목 스냅샷 (커밋 대상 · 5~15MB 이내)
    └── last_scan.json           # 마지막 스캔 요약 (기준일·종목 수·소요 시간)
```

> **저장소 루트가 이 폴더가 되도록 올려 주세요.** 그래야 `app.py`가 메인 파일이 되고
> `.github/workflows/daily_scan.yml`·`.streamlit/config.toml`이 그대로 동작합니다.

## 2. 로컬에서 실행

```bash
pip install -r requirements.txt
streamlit run app.py
```

처음부터 데이터를 새로 만들려면(네트워크 필요, 약 3~5분):

```bash
python scanner.py                       # 전 종목
python scanner.py --limit 60            # 60종목만 시험
python scanner.py --only 005930,445680  # 특정 종목만 (기존 스냅샷 위에 덮어씀)
```

이미 전 종목 스캔 DB(`trendrec.sqlite3`)가 있다면 네트워크 없이 변환할 수 있습니다:

```bash
python scanner.py --from-db ../trendrec.sqlite3
```

## 3. Streamlit Community Cloud 배포 — 3단계

1. **GitHub에 올리기**
   이 폴더를 새 저장소의 **루트**로 커밋·푸시합니다. `data/market_snapshot.json.gz`도 함께 올라가야
   첫 화면부터 2,500여 종목이 뜹니다. (저장소는 Public이 가장 간단하고, Private도 무료 플랜에서 연결 가능)
2. **앱 만들기**
   <https://share.streamlit.io> → **New app** → 저장소·브랜치 선택 → **Main file path**에 `app.py` 입력
   → **Deploy**. 별도 비밀값(secrets)·환경변수는 필요 없습니다.
3. **자동 갱신 켜기**
   GitHub 저장소 → **Settings → Actions → General → Workflow permissions**에서
   **Read and write permissions**를 선택합니다. 그러면 `.github/workflows/daily_scan.yml`이
   평일 15:45(KST)에 전 종목을 다시 스캔해 `data/`를 커밋하고, 앱은 다음 새로고침에 최신 자료를 읽습니다.
   (Actions 탭에서 **Run workflow**로 바로 한 번 돌려 볼 수 있습니다.)

배포 후 주소를 휴대폰 브라우저에서 열고 **홈 화면에 추가**하면 아이콘으로 바로 켤 수 있습니다.

> **1인용 앱입니다.** 노트·관심종목은 앱 서버의 `data/user_state.json`에 저장되므로,
> 주소를 아는 사람은 같은 노트를 보게 됩니다. Streamlit Cloud 앱 설정에서 공개 범위를
> **Private**(또는 workspace 전용)로 두고, 주소는 공유하지 마세요.

## 4. 화면 사용법

| 화면 | 하는 일 |
|---|---|
| **시장** | 지수 국면·이동평균 위치·분산일, 3M/6M/1Y 차트(코스피/코스닥/비교), 점수 분포, 업종 시황. 업종을 누르면 그 업종으로 스크리너가 열립니다. |
| **스크리너** | ①차 ②수 ③재 ④시 ⑤실 단계별 조건을 고르면 위쪽 퍼널에 남는 종목 수가 바로 보입니다. 표의 행을 누르면 그 종목 차트북으로 이동합니다. |
| **차트북** | 왼쪽에서 관심종목을 고르고, 오른쪽에서 일봉·이평선·거래량, 5일 수급, 분기 실적, 뉴스, 내 노트를 봅니다. |
| **연구 노트** | 조건 메모와 종목 노트를 모아 Markdown으로 내려받습니다. |
| **내보내기** | 현재 조건·전체·관심종목을 XLSX/CSV로 내려받습니다. |

### 조건 읽는 법

- **차** — 200일선 강한 돌파(거래량 1.25배·상승률 1.2% 이상), 200일선 위 신고가 돌파, 정배열(20>50>150>200)
- **수** — 최근 5거래일 누적 순매수이면서 3일 연속 또는 5일 중 4일 순매수 (외국인/기관 AND·OR)
- **재** — 제목에 종목명이 있는 뉴스만 인정. 1조 이상 투자·수주, 해외 대기업(엔비디아·애플·TSMC 등) 수주·언급
- **시** — 업종 평균 +0.8% 이상이면서 상승 종목 60% 이상인 ‘단체 상승’, 또는 업종 직접 선택
- **실** — 최근 분기 매출 YoY +10% 이상 / 영업이익 YoY +20% 이상 / 영업이익 흑자전환

점수는 다섯 단계 중 충족한 개수(0~5점)입니다.

## 5. 데이터에 대해

- 출처: 네이버 증권 공개 API(시세·일봉·수급·분기 실적·뉴스). 비공식 API이므로 사전 예고 없이
  모양이 바뀔 수 있고, 요청 속도 제한(초당 60회)을 두고 있습니다. 개인적인 용도로만 사용하세요.
- 스냅샷에는 전 종목의 스크리너 지표와, 차트·백테스트용으로 **시가총액 상위 600종목 + 점수 3점 이상 + 관심종목**의
  일봉(최대 400거래일)이 담깁니다. 나머지 종목의 차트는 열 때 네이버에서 바로 받아옵니다.
- 스냅샷은 커밋해야 하는 파일입니다. 15MB를 넘으면 `scanner.py --top-mcap 400`처럼 줄여 주세요.
- 노트·관심종목·조합 기록은 브라우저 세션과 `data/user_state.json`에 저장됩니다.
  Streamlit Cloud는 재배포 시 파일이 초기화될 수 있으니, 중요한 기록은 ‘내보내기’로 내려받아 두세요.
- 투자 판단과 손익의 책임은 사용자 본인에게 있습니다. 이 앱은 참고 지표 모음입니다.

---

## 부록 — 자동 스캔 워크플로 파일

평일 15:45(KST) 자동 스캔은 `.github/workflows/daily_scan.yml` 파일로 동작합니다.
GitHub 연결 앱에 `workflows` 권한이 없으면 이 파일만 자동으로 올릴 수 없으니,
그럴 때는 GitHub 웹에서 **Add file → Create new file** → 파일 이름에
`.github/workflows/daily_scan.yml` 을 넣고 아래 내용을 그대로 붙여넣은 뒤 **Commit** 하면 됩니다.
(파일을 한 번 넣어 두면 이후 자동 스캔은 `data/`만 고치므로 권한 문제가 없습니다.)

```yaml
name: daily-scan

# 평일 장 마감 뒤(UTC 06:45 = KST 15:45) 전 종목을 다시 스캔해
# data/market_snapshot.json.gz 를 저장소에 커밋합니다.
# Streamlit Cloud는 다음 새로고침에 이 파일을 그대로 읽습니다.

on:
  schedule:
    - cron: "45 6 * * 1-5"
  workflow_dispatch:
    inputs:
      full:
        description: "전 종목 스캔 (끄면 시험용 50종목만)"
        type: boolean
        default: true

permissions:
  contents: write

concurrency:
  group: daily-scan
  cancel-in-progress: false

jobs:
  scan:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - name: 저장소 받기
        uses: actions/checkout@v4

      - name: 파이썬 준비
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip

      - name: 필요한 패키지
        run: pip install requests

      - name: 전 종목 스캔
        run: |
          if [ "${{ github.event_name }}" = "workflow_dispatch" ] && [ "${{ inputs.full }}" = "false" ]; then
            python scanner.py --limit 50
          else
            python scanner.py
          fi

      - name: 스냅샷 크기 확인 (15MB 이하)
        run: |
          python - <<'PY'
          import os, sys
          p = "data/market_snapshot.json.gz"
          mb = os.path.getsize(p) / 1e6
          print(f"스냅샷 {mb:.2f} MB")
          if mb > 15:
              print("::error::스냅샷이 15MB를 넘습니다 — --top-mcap 값을 줄이세요.")
              sys.exit(1)
          PY

      - name: 바뀐 자료 커밋·푸시
        run: |
          git config user.name "trendrec-scan[bot]"
          git config user.email "trendrec-scan@users.noreply.github.com"
          git add data/market_snapshot.json.gz data/last_scan.json
          if git diff --cached --quiet; then
            echo "바뀐 자료가 없습니다."
            exit 0
          fi
          ASOF=$(python -c "import json;print(json.load(open('data/last_scan.json'))['asof'])")
          git commit -m "chore(scan): 전종목 스캔 ${ASOF}"
          git push
```
