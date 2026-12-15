# -*- coding: utf-8 -*-
"""차·수·재·시·실 점수 — 항목별 0.00~1.00 연속 점수

기존 스크리너의 '조건 충족 여부'(동그라미 5개)는 그대로 두고, 같은 조건을
충족한 종목끼리도 돌파 강도·수급 규모·업종 탄력·실적 성장률이 다르다는 점을
점수에 반영한다. 항목마다 0.00~1.00의 연속 점수를 매기고 다섯 개를 더해
0.0~5.0(소수점 첫째 자리) 총점을 만든다.

  · 조건을 충족한 항목 : 기본 0.60 + 강도 가산 0.00~0.40  → 0.60~1.00
  · 조건을 못 채운 항목 : 근접도에 따라                → 0.00~0.30

이 모듈은 점수만 계산한다. 어떤 조건이 충족인지는 각 스캐너의 기존 규칙
(chart_flags · supply_flags · hot · earn_ok)이 정하고, 그 결과(True/False)를
그대로 받아 점수만 덧붙인다. 그래서 필터·동그라미 표시는 예전과 똑같이 동작한다.

  총점 = round(차 + 수 + 재 + 시 + 실, 1)   (각 항목 상한 1.00, 총점 상한 5.0)
"""

MAX_ITEM = 1.00
BASE = 0.60          # 조건을 충족한 항목의 기본 점수
BONUS_CAP = 0.40     # 강도 가산점 상한
NEAR_CAP = 0.30      # 조건을 못 채운 항목이 받을 수 있는 근접 점수의 상한


def _f(v, default=0.0):
    """None/문자/NaN 을 안전하게 float 로."""
    try:
        if v is None:
            return default
        v = float(v)
        if v != v:  # NaN
            return default
        return v
    except (TypeError, ValueError):
        return default


def _clip(x, lo=0.0, hi=1.0):
    return lo if x < lo else (hi if x > hi else x)


def _r2(x):
    return round(_clip(x) * 100) / 100.0


def _with_bonus(bonus):
    """0.60 + 강도 가산(상한 0.40)."""
    return _r2(BASE + min(BONUS_CAP, max(0.0, bonus)))


# ---------------------------------------------------------------- 차 (차트)
def chart_score(c1=False, c2=False, c3=False, c1d=None, c2x=None,
                price=None, ma20=None, ma50=None, ma150=None, ma200=None):
    """차트 0.00~1.00 (강도 가산 최대 0.40)

    충족(셋 중 하나 이상)  0.60 +
      · 중복 충족          1개 0.08 / 2개 0.16 / 3개 0.24
      · 200일선 돌파 최근성(c1)  D-1 0.08 · D-3 0.06 · D-5 0.04 · D-10 0.02
      · 전고점 근접도(c2)        +0% 0.08 · -0.5% 0.065 · -1% 0.05 · -2% 0.03
      · 200일선 이격·정배열 벌어짐(c3)  최대 0.08 (이격 35%↑ 과열은 -0.05)
    미충족
      · 200일선 위 0.10 + 신고가 2% 이내 0.10 + 20>50>150 정렬 0.10 (상한 0.30)
    """
    c1, c2, c3 = bool(c1), bool(c2), bool(c3)
    p = _f(price)
    m20, m50, m150, m200 = _f(ma20), _f(ma50), _f(ma150), _f(ma200)
    n = int(c1) + int(c2) + int(c3)

    if n == 0:
        s = 0.0
        if m200 and p and p > m200:
            s += 0.10
        if c2x is not None and _f(c2x, -99) >= -2:
            s += 0.10
        if m20 and m50 and m150 and p and p > m20 > m50 > m150:
            s += 0.10
        return _r2(min(s, NEAR_CAP))

    bonus = {1: 0.08, 2: 0.16, 3: 0.24}[n]

    if c1:
        d = _f(c1d, 99)
        bonus += 0.08 if d <= 1 else 0.06 if d <= 3 else 0.04 if d <= 5 else 0.02 if d <= 10 else 0.0

    if c2:
        x = _f(c2x, -99)
        bonus += 0.08 if x >= 0 else 0.065 if x >= -0.5 else 0.05 if x >= -1 else 0.03

    if c3 and m200 and p:
        stretch = p / m200 - 1                       # 200일선 이격
        spread = (m20 / m200 - 1) if m20 else 0.0    # 단기선이 200일선 위로 벌어진 폭
        bonus += 0.04 * _clip(stretch / 0.10)
        bonus += 0.04 * _clip(spread / 0.06)
        if stretch > 0.35:                           # 너무 뜬 것은 감점
            bonus -= 0.05

    return _with_bonus(bonus)


# ---------------------------------------------------------------- 수 (수급)
def supply_score(fok=False, ook=False, fs=0, os=0, fsum=0.0, osum=0.0,
                 price=None, mcap=None):
    """수급 0.00~1.00 (강도 가산 최대 0.40)

    충족(외국인 또는 기관)  0.60 +
      · 외국인·기관 동시 충족 0.14
      · 연속 순매수 일수      5일 0.12 · 4일 0.09 · 3일 0.06 · 그 밖 0.02
      · 규모(5일 순매수 ÷ 상장주식수)  1.0% 0.14 · 0.5% 0.11 · 0.25% 0.08 · 0.1% 0.05 · 0보다 크면 0.02
    미충족
      · 5일 누적 순매수가 플러스면 0.10, 규모에 따라 최대 0.25
    """
    fok, ook = bool(fok), bool(ook)
    p = _f(price)
    cap = _f(mcap)
    shares = (cap / p) if (p > 0 and cap > 0) else 0.0

    def size_pct(v):
        return (_f(v) / shares * 100) if shares > 0 else 0.0

    if not (fok or ook):
        best = max(_f(fsum), _f(osum), 0.0)
        if best <= 0:
            return 0.0
        return _r2(min(0.25, 0.10 + 0.15 * _clip(size_pct(best) / 0.5)))

    bonus = 0.14 if (fok and ook) else 0.0

    best_days = max(int(_f(fs)) if fok else 0, int(_f(os)) if ook else 0)
    bonus += 0.12 if best_days >= 5 else 0.09 if best_days == 4 else 0.06 if best_days == 3 else 0.02

    pct = max(size_pct(fsum) if fok else 0.0, size_pct(osum) if ook else 0.0)
    bonus += (0.14 if pct >= 1.0 else 0.11 if pct >= 0.5 else 0.08 if pct >= 0.25
              else 0.05 if pct >= 0.1 else 0.02 if pct > 0 else 0.0)

    return _with_bonus(bonus)


# ---------------------------------------------------------------- 재 (재료)
def material_score(big=False, glob=False):
    """재료 0.00~1.00 (강도 가산 최대 0.40)

    충족(1조 이상 투자·수주 또는 해외 대기업 수주·언급)  0.60 +
      · 1조 이상 투자·수주 0.22
      · 해외 대기업 수주·언급 0.18   (둘 다면 1.00)
    """
    big, glob = bool(big), bool(glob)
    if not (big or glob):
        return 0.0
    bonus = (0.22 if big else 0.0) + (0.18 if glob else 0.0)
    return _with_bonus(bonus)


# ---------------------------------------------------------------- 시 (시황)
def sector_score(hot=False, avg=None, up=None):
    """시황 0.00~1.00 (강도 가산 최대 0.40)

    충족(업종 등락 +0.8% 이상 & 상승 비율 60% 이상)  0.60 +
      · 업종 등락률   3%↑ 0.20 · 2%↑ 0.16 · 1.5%↑ 0.12 · 1.0%↑ 0.09 · 그 밖 0.05
      · 상승 비율     80%↑ 0.20 · 70%↑ 0.15 · 60%↑ 0.09
    미충족
      · 업종 등락률(0.8% 기준)·상승 비율(60% 기준)에 비례해 최대 0.30
    """
    a = _f(avg)
    u = _f(up)
    if hot:
        bonus = (0.20 if a >= 3 else 0.16 if a >= 2 else 0.12 if a >= 1.5
                 else 0.09 if a >= 1.0 else 0.05)
        bonus += 0.20 if u >= 80 else 0.15 if u >= 70 else 0.09
        return _with_bonus(bonus)
    if avg is None and up is None:
        return 0.0
    if a <= 0:
        return 0.0
    return _r2(min(NEAR_CAP, NEAR_CAP * _clip(a / 0.8) * _clip(u / 60 if u else 0)))


# ---------------------------------------------------------------- 실 (실적)
def earn_score(rev=None, op=None, turn=False):
    """실적 0.00~1.00 (강도 가산 최대 0.40)

    충족(매출 +10%↑ 또는 영업이익 +20%↑ 또는 흑자전환)  0.60 +
      · 흑자전환 0.10
      · 매출 증가율      +50%↑ 0.16 · +30%↑ 0.13 · +20%↑ 0.10 · +10%↑ 0.07
      · 영업이익 증가율  +100%↑ 0.16 · +50%↑ 0.14 · +30%↑ 0.11 · +20%↑ 0.07
    미충족
      · 매출·영업이익이 늘었으면 그만큼 최대 0.30
    """
    r = _f(rev, None) if rev is not None else None
    o = _f(op, None) if op is not None else None
    earn_ok = ((r is not None and r >= 10) or (o is not None and o >= 20) or bool(turn))

    if not earn_ok:
        s = 0.0
        if r is not None and r > 0:
            s += 0.15 * _clip(r / 10)
        if o is not None and o > 0:
            s += 0.15 * _clip(o / 20)
        return _r2(min(NEAR_CAP, s))

    bonus = 0.10 if turn else 0.0
    if r is not None:
        bonus += 0.16 if r >= 50 else 0.13 if r >= 30 else 0.10 if r >= 20 else 0.07 if r >= 10 else 0.0
    if o is not None and o > 0:
        bonus += 0.16 if o >= 100 else 0.14 if o >= 50 else 0.11 if o >= 30 else 0.07 if o >= 20 else 0.0
    return _with_bonus(bonus)


# ---------------------------------------------------------------- 부자회사원 타점
# 유튜브 ‘부자회사원’의 직장인 종가매매 추세추종 규칙을 스크리너에 얹은 것.
#   · 20일선에서 너무 멀리 뜬 종목은 추격매수하지 않는다(+25% 이상 = 이격주의)
#   · 20일선 위에서 돌파(200일선 돌파·신고가 근접)했거나, 20일선으로 눌림을 준 자리에서 산다
#   · 손절은 매수가 -7% 또는 20일선 종가 이탈, 익절은 상한 없이 10·20일선 추세를 따라간다
HOT_DISP = 25.0      # 20일선 이격 과열 기준(%)
PULL_MAX = 15.0      # 눌림으로 보는 20일선 이격 상한(%)
STOP_PCT = 7.0       # 손절 — 매수가 대비 -7%
HALF_PCT = 15.0      # +15%에서 절반 익절(나머지 본절 전환)


def disp20(price, ma20):
    """20일선 이격도(%) = (현재가 - 20일선) / 20일선 × 100."""
    p, m = _f(price), _f(ma20)
    if p <= 0 or m <= 0:
        return None
    return round((p / m - 1.0) * 100.0, 1)


def bh_point(price, ma20, c1=False, c2=False, c3=False):
    """부자회사원 타점 — 이격주의 / 돌파 / 눌림 / 대기.

    이격주의 : 20일선 +25% 이상            → 과열, 추격매수 금지
    돌파     : 20일선 위 0~25% + 200일선 돌파(c1) 또는 신고가 근접(c2)
    눌림     : 20일선 위 0~15% + 정배열(c3) 또는 20일선 3% 이내(숨 고르기)
    대기     : 그 밖(20일선 아래·추세 미형성)

    돌려주는 값: {"k": 키, "t": 화면 표시, "d": 20일선 이격도(%)}
    """
    d = disp20(price, ma20)
    if d is None:
        return {"k": "na", "t": "—", "d": None}
    if d >= HOT_DISP:
        return {"k": "hot", "t": "이격주의", "d": d}
    if d < 0:
        return {"k": "wait", "t": "대기", "d": d}
    if c1 or c2:
        return {"k": "break", "t": "돌파", "d": d}
    if d <= PULL_MAX and (c3 or d <= 3):
        return {"k": "pull", "t": "눌림", "d": d}
    return {"k": "wait", "t": "대기", "d": d}


def trade_plan(price, ma20=None, entry=None):
    """현재가·매수가 기준 손절·익절 값 — 화면과 모의계좌가 같이 쓴다."""
    p = _f(price)
    e = _f(entry) if entry is not None else p
    m = _f(ma20)
    return {
        "stop7": int(round(e * (1 - STOP_PCT / 100.0))) if e > 0 else None,
        "ma20": int(round(m)) if m > 0 else None,
        "half": int(round(e * (1 + HALF_PCT / 100.0))) if e > 0 else None,
    }


# ---------------------------------------------------------------- 총점
def total_score(*items):
    """항목 점수들을 더해 0.0~5.0(소수점 첫째 자리)으로."""
    total = 0.0
    for x in items:
        total += _clip(_f(x))
    return round(min(5.0, max(0.0, total)), 1)


def band(score):
    """점수대(내림) — 분포 막대·배지 색에 쓴다. 4.3 → 4."""
    v = _f(score)
    b = int(v)
    return 5 if b >= 5 else (0 if b < 0 else b)


# ---------------------------------------------------------------- 신고가 돌파
# 차·수·재·시·실 점수와 별개로 '오늘 처음 전고점을 넘은 자리'만 따로 표시한다.
# (기존 점수 계산·필터·동그라미는 건드리지 않는다 — 배지·필터만 덧붙인다.)
NH_WINDOW = 250      # 직전 고점을 볼 거래일 수
NH_MIN_DAYS = 60     # 고점을 인정하는 최소 거래일(신규 상장 종목 대비)
NH_VOL_MULT = 2.0    # 당일 거래량 ÷ 직전 20일 평균(당일 제외)
NH_GAIN = 2.0        # 당일 종가 상승률 하한(%)


def new_high(closes, vols, ma20=None, ma200=None):
    """당일 '신고가 돌파' 여부와 근거 — 점수와 별개의 값.

    조건
      · 당일 첫 돌파 — 어제까지는 직전 250거래일(일봉이 짧으면 보유 일봉, 최소 60일)
        최고 종가 이하였고, 오늘 종가가 처음으로 그 위
      · 거래량      — 당일 거래량이 직전 20일 평균(당일 제외)의 2.0배 이상
      · 캔들        — 당일 종가 상승률 +2% 이상
      · 추세        — 종가가 200일선 위
      · 과열 방지   — 20일선 이격 +25% 미만

    돌려주는 값: {"b": bool, "vr": 거래량 배수, "hi": 직전 고점, "gap": 고점 대비 %,
                  "w": 기준 거래일, "first"/"brk"/"vol_ok"/"gain_ok"/"trend_ok"/"cool_ok"}
    """
    closes = list(closes or [])
    vols = list(vols or [])
    n = min(len(closes), len(vols))
    closes, vols = closes[:n], vols[:n]
    out = {"b": False, "vr": None, "hi": None, "gap": None, "disp": None, "w": 0,
           "first": False, "brk": False, "vol_ok": False, "gain_ok": False,
           "trend_ok": False, "cool_ok": False}
    if n < NH_MIN_DAYS + 1 or not closes[-1] or closes[-1] <= 0:
        return out

    w = min(NH_WINDOW, n - 1)
    hi = max(closes[-(w + 1):-1])
    prior = closes[:n - 2]
    y_hi = max(prior[-w:]) if prior else None
    first = bool(y_hi and closes[-2] <= y_hi)      # 어제는 아직 돌파 전
    brk = bool(hi and closes[-1] > hi)             # 오늘 처음 위로

    base = (sum(vols[-21:-1]) / 20.0) if n >= 21 else 0.0
    vr = (vols[-1] / base) if base > 0 else None
    gain = (closes[-1] / closes[-2] - 1.0) * 100.0 if closes[-2] else 0.0
    m20 = _f(ma20) if ma20 is not None else (sum(closes[-20:]) / 20.0 if n >= 20 else 0.0)
    m200 = _f(ma200) if ma200 is not None else (sum(closes[-200:]) / 200.0 if n >= 200 else 0.0)
    trend_ok = bool(m200 and closes[-1] > m200)
    disp = ((closes[-1] / m20 - 1.0) * 100.0) if m20 else None
    cool_ok = disp is not None and disp < HOT_DISP

    out.update({
        "vr": round(vr, 2) if vr is not None else None,
        "hi": int(round(hi)) if hi else None,
        "gap": round((closes[-1] / hi - 1.0) * 100.0, 2) if hi else None,
        "disp": round(disp, 1) if disp is not None else None,
        "w": w, "first": first, "brk": brk,
        "vol_ok": bool(vr is not None and vr >= NH_VOL_MULT),
        "gain_ok": gain >= NH_GAIN,
        "trend_ok": trend_ok, "cool_ok": cool_ok,
    })
    out["b"] = bool(first and brk and out["vol_ok"] and out["gain_ok"]
                    and trend_ok and cool_ok)
    return out
