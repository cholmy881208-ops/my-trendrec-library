#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""나만의 추세추종 서재 — 전 종목 일일 스캐너 (Streamlit Cloud 용)

네이버 증권 공개 API로 코스피·코스닥 전 종목을 훑어
차(차트) · 수(수급) · 재(재료) · 시(시황) · 실(실적) 지표를 계산하고,
Streamlit 앱이 곧바로 읽을 수 있는 **경량 스냅샷**(data/market_snapshot.json.gz)을 만든다.

  python scanner.py                          # 전 종목 스캔 → data/market_snapshot.json.gz
  python scanner.py --limit 60               # 앞 60종목만 (시험)
  python scanner.py --only 005930,445680     # 특정 종목만 (기존 스냅샷 위에 덮어쓰기)
  python scanner.py --no-news --workers 24   # 뉴스 생략, 동시 요청 확대
  python scanner.py --from-db trendrec.sqlite3 --out data/market_snapshot.json.gz
                                             # 기존 SQLite → 스냅샷 변환 (네트워크 없이)

GitHub Actions(.github/workflows/daily_scan.yml)가 평일 장 마감 뒤 이 파일을 실행하고,
바뀐 data/ 를 저장소에 커밋하면 Streamlit Cloud 앱이 다음 새로고침에 자동 반영한다.
"""
import argparse
import gzip
import html as _html
import json
import os
import random
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import requests

import scoring

# ---------------------------------------------------------------- 상수
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "data", "market_snapshot.json.gz")
DEFAULT_INDEX_JSON = os.path.join(HERE, "data", "last_scan.json")

KST = timezone(timedelta(hours=9))
BARS_FETCH = 420          # 종목당 받아 오는 일봉 수 (백테스트 표본 확보)
BARS_KEEP = 400           # 스냅샷에 남기는 일봉 수
INDEX_BARS = 420          # 지수 일봉 (1년 차트 + 150일선)
RATE_PER_SEC = 60.0       # 네이버에 보내는 초당 요청 수 상한
WATCH_DEFAULT = "445680"  # 큐리옥스바이오시스템즈 — 차트북 기본 관심종목
TOP_MCAP_DEFAULT = 600    # 차트·백테스트용 일봉을 담아 둘 시가총액 상위 종목 수
TOP_SCORE_DEFAULT = 3     # 점수가 이 값 이상인 종목의 일봉도 함께 보관
SNAPSHOT_VERSION = 1

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://m.stock.naver.com/",
}

_tl = threading.local()
_rate_lock = threading.Lock()
_next_at = [0.0]


def session():
    s = getattr(_tl, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        ad = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8)
        s.mount("https://", ad)
        _tl.s = s
    return s


def _pace():
    """전역 요청 속도 제한 — 네이버에 부담을 주지 않는다."""
    with _rate_lock:
        now = time.time()
        wait = _next_at[0] - now
        _next_at[0] = max(now, _next_at[0]) + 1.0 / RATE_PER_SEC
    if wait > 0:
        time.sleep(wait)


def get(url, timeout=8.0, attempts=3, as_text=False):
    last = None
    for i in range(attempts):
        _pace()
        try:
            r = session().get(url, timeout=timeout)
            if r.status_code == 200:
                if as_text:
                    # fchart 는 euc-kr 로 내려온다
                    return r.content.decode("euc-kr", "ignore")
                return r.json()
            last = "HTTP %s" % r.status_code
            if r.status_code in (429, 403, 500, 502, 503, 504):
                time.sleep(1.2 * (i + 1) + random.random() * 0.5)
            elif r.status_code == 404:
                break
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__
            time.sleep(0.5 * (i + 1) + random.random() * 0.3)
    raise RuntimeError(last or "failed")


# ---------------------------------------------------------------- 공통 도우미
def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("+", "")
    if s in ("", "-", "N/A", "n/a", "None"):
        return None
    mult = 1.0
    if s.endswith("조"):
        mult, s = 1e12, s[:-1]
    elif s.endswith("억"):
        mult, s = 1e8, s[:-1]
    elif s.endswith("%") or s.endswith("배") or s.endswith("원") or s.endswith("주"):
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def pretty_date(d):
    d = str(d or "")
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if len(d) == 8 else d


def now_kst():
    return datetime.now(KST)


def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def rolling_max(vals, n):
    out = [None] * len(vals)
    for i in range(len(vals)):
        if i + 1 >= n:
            out[i] = max(vals[i + 1 - n:i + 1])
    return out


def r2(x):
    return None if x is None else round(x, 2)


def px(x):
    if x is None:
        return None
    return int(round(x)) if abs(x) >= 100 else round(x, 2)


# ---------------------------------------------------------------- 유니버스 / 업종
PREF_RE = re.compile(r"(우B?C?|우C)$")
EXCLUDE_NAME = ("리츠", "스팩", "ETN", "인버스", "레버리지")


def is_common_stock(name, end_type):
    if end_type != "stock":
        return False
    core = (name or "").replace(" ", "")
    if not core:
        return False
    for w in EXCLUDE_NAME:
        if w in core:
            return False
    if PREF_RE.search(core):
        return False
    return True


def fetch_market_list(market):
    """marketValue 목록 페이지네이션 (pageSize 상한 100)."""
    out = []
    page = 1
    while True:
        d = get("https://m.stock.naver.com/api/stocks/marketValue/%s?page=%d&pageSize=100"
                % (market, page))
        stocks = d.get("stocks") or []
        for x in stocks:
            x["_mkt"] = market
        out.extend(stocks)
        total = d.get("totalCount") or 0
        if not stocks or page * 100 >= total:
            break
        page += 1
    return out


def build_universe(verbose=True):
    raw = []
    for m in ("KOSPI", "KOSDAQ"):
        raw.extend(fetch_market_list(m))
    uni, seen = [], set()
    for x in raw:
        code = str(x.get("itemCode") or "")
        name = (x.get("stockName") or "").strip()
        if not code or not name or code in seen:
            continue
        if not is_common_stock(name, x.get("stockEndType")):
            continue
        seen.add(code)
        uni.append({
            "c": code, "n": name, "m": x.get("_mkt"),
            "mcap": num(x.get("marketValueRaw")) or num(x.get("marketValue")) or 0,
        })
    if verbose:
        k = sum(1 for u in uni if u["m"] == "KOSPI")
        print("[universe] 원본 %d → 보통주 %d (코스피 %d · 코스닥 %d)"
              % (len(raw), len(uni), k, len(uni) - k), flush=True)
    return uni


def fetch_industry_board(verbose=True):
    """업종(79개) 시황 + 종목→업종 매핑. 반환: (groups, code→업종명)"""
    d = get("https://m.stock.naver.com/api/stocks/industry?page=1&pageSize=100")
    groups = d.get("groups") or []
    cmap = {}
    for g in groups:
        no = g.get("no")
        name = g.get("name")
        total = g.get("totalCount") or 0
        page = 1
        while no is not None:
            try:
                gd = get("https://m.stock.naver.com/api/stocks/industry/%s?page=%d&pageSize=100"
                         % (no, page))
            except Exception:
                break
            stocks = gd.get("stocks") or []
            for x in stocks:
                c = str(x.get("itemCode") or "")
                if c and c not in cmap:
                    cmap[c] = name
            if not stocks or page * 100 >= (gd.get("totalCount") or total):
                break
            page += 1
    if verbose:
        print("[industry] 업종 %d개 · 매핑된 종목 %d개" % (len(groups), len(cmap)), flush=True)
    return groups, cmap


def sector_hot_map(groups):
    hot = {}
    for g in groups:
        tot = (g.get("riseCount") or 0) + (g.get("fallCount") or 0) + (g.get("steadyCount") or 0)
        rate = num(g.get("changeRate")) or 0
        up = ((g.get("riseCount") or 0) / tot * 100) if tot else 0
        hot[g.get("name")] = bool(rate >= 0.8 and up >= 60)
    return hot


def sector_stat_map(groups):
    """업종명 → (등락률, 상승 비율) — 시황 점수의 강도."""
    stat = {}
    for g in groups:
        tot = (g.get("riseCount") or 0) + (g.get("fallCount") or 0) + (g.get("steadyCount") or 0)
        rate = num(g.get("changeRate")) or 0
        up = ((g.get("riseCount") or 0) / tot * 100) if tot else 0
        stat[g.get("name")] = (rate, up)
    return stat


def sector_rows(groups):
    """앱이 바로 쓰는 업종 시황 행."""
    out = []
    for g in groups:
        tot = (g.get("riseCount") or 0) + (g.get("fallCount") or 0) + (g.get("steadyCount") or 0)
        avg = num(g.get("changeRate")) or 0
        up = ((g.get("riseCount") or 0) / tot * 100) if tot else 0
        out.append({"n": g.get("name"), "k": tot or g.get("totalCount") or 0,
                    "avg": round(avg, 2), "up": round(up),
                    "hot": bool(avg >= 0.8 and up >= 60)})
    out.sort(key=lambda x: -(x["avg"] or 0))
    return out


# ---------------------------------------------------------------- 시세 수집
def fetch_bars(code, count=BARS_FETCH):
    txt = get("https://fchart.stock.naver.com/sise.nhn?symbol=%s&timeframe=day&count=%d&requestType=0"
              % (code, count), as_text=True)
    name = None
    m = re.search(r'<chartdata[^>]*name="([^"]*)"', txt)
    if m:
        name = _html.unescape(m.group(1)).strip()
    rows = []
    for mm in re.finditer(r'data="([^"]+)"', txt):
        p = mm.group(1).split("|")
        if len(p) < 6:
            continue
        try:
            rows.append((p[0], float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])))
        except ValueError:
            continue
    if not rows:
        raise RuntimeError("no bars")
    rows.sort(key=lambda x: x[0])
    return name, rows


def fetch_integration(code):
    d = get("https://m.stock.naver.com/api/stock/%s/integration" % code)
    deal = []
    for x in d.get("dealTrendInfos") or []:
        bd = str(x.get("bizdate") or "")
        if len(bd) == 8:
            bd = "%s-%s-%s" % (bd[:4], bd[4:6], bd[6:])
        if not bd:
            continue
        deal.append({"d": bd, "f": num(x.get("foreignerPureBuyQuant")),
                     "o": num(x.get("organPureBuyQuant")),
                     "p": num(x.get("closePrice"))})
    deal.sort(key=lambda r: r["d"])
    totals = {}
    for i in d.get("totalInfos") or []:
        totals[i.get("code")] = i.get("value")
    return {"deal": deal[-10:], "totals": totals, "industry": d.get("industryCode"),
            "name": d.get("stockName")}


def trim_fin(fin):
    """스냅샷에 담을 만큼만 남긴 분기 실적 (매출·영업이익·당기순이익)."""
    if not fin:
        return None
    rows = [r for r in (fin.get("rows") or [])
            if r and r[0] in ("매출액", "영업이익", "당기순이익")]
    if not rows:
        return None
    return {"p": fin.get("p"), "k": fin.get("k"), "t": fin.get("t"), "rows": rows}


def fetch_fin(code):
    d = get("https://m.stock.naver.com/api/stock/%s/finance/quarter" % code)
    fi = d.get("financeInfo") or {}
    tl = fi.get("trTitleList") or []
    rows = {r.get("title"): (r.get("columns") or {}) for r in (fi.get("rowList") or [])}
    keys = [t.get("key") for t in tl]
    titles = {t.get("key"): t.get("title") for t in tl}
    cons = {t.get("key"): (t.get("isConsensus") == "Y") for t in tl}

    def cell(title, k):
        return num((rows.get(title) or {}).get(k, {}).get("value"))

    actual = [k for k in keys if not cons.get(k)]
    latest = actual[-1] if actual else (keys[-1] if keys else None)
    res = {"k": keys, "t": [titles.get(k) for k in keys], "rows": [], "p": None,
           "rev": None, "rev_yoy": None, "op": None, "op_yoy": None, "turn": False}
    for title in ("매출액", "영업이익", "당기순이익", "영업이익률", "PER", "EPS"):
        if title in rows:
            res["rows"].append([title, [cell(title, k) for k in keys]])
    if latest:
        res["p"] = titles.get(latest)
        res["rev"] = cell("매출액", latest)
        res["op"] = cell("영업이익", latest)
        try:
            prev = str(int(latest) - 100)   # 전년 동기
        except ValueError:
            prev = None
        if prev and prev in keys:
            prev_rev = cell("매출액", prev)
            prev_op = cell("영업이익", prev)
            if res["rev"] is not None and prev_rev and prev_rev > 0:
                res["rev_yoy"] = round((res["rev"] / prev_rev - 1) * 100, 1)
            if res["op"] is not None and prev_op is not None:
                if prev_op > 0:
                    res["op_yoy"] = round((res["op"] / prev_op - 1) * 100, 1)
                elif res["op"] > 0:
                    res["turn"] = True
    return res


# ---------------------------------------------------------------- 재료(뉴스) 판정
GLOBAL_KW = ["엔비디아", "nvidia", "애플", "apple", "테슬라", "tesla", "마이크로소프트",
             "microsoft", "tsmc", "asml", "퀄컴", "qualcomm", "브로드컴", "broadcom",
             "인텔", "intel", "구글", "google", "아마존", "amazon", "메타", "meta",
             "오픈ai", "openai", "amd", "소니", "sony", "도요타", "toyota", "보잉", "boeing",
             "에어버스", "airbus", "화웨이", "huawei", "샤오미", "xiaomi", "오라클", "oracle",
             "arm"]
BIG_ACTION = ["투자", "증설", "수주", "공급계약", "계약", "합작", "인수", "m&a", "인수합병",
              "양해각서", "mou", "협약", "발주", "증산", "신설", "공장", "팹", "라인 증설"]
CO_ACTION = ["공급", "수주", "계약", "협력", "채택", "납품", "투자", "지분", "인수",
             "파트너", "양산", "도입", "발주", "공동 개발", "개발"]
MARKET_WORDS = ["증시", "코스피", "코스닥", "개미", "거래소", "마켓", "랠리", "지수",
                "환율", "금리", "국채", "공매도", "주간", "속보", "월가", "뉴욕"]
NAME_SUFFIX = ["스페이스", "시스템즈", "사이언스", "로직스", "로보틱스", "에너빌리티",
               "일렉트릭", "홀딩스", "Ent.", "지주", "산업", "테크", "테크놀로지",
               "바이오", "제약", "전자", "화학", "중공업", "건설"]
GLOBAL_RE = re.compile(r"(?<![a-z])(" + "|".join(k for k in GLOBAL_KW if k.isascii()) + r")(?![a-z])")
EXTRA_ALIAS = {
    "009540": ["한국조선해양"], "079550": ["LIG"], "005490": ["포스코"],
    "207940": ["삼성바이오"], "036570": ["엔씨"], "267260": ["현대일렉트릭"],
    "445680": ["큐리옥스"], "000270": ["기아"], "030200": ["KT"], "017670": ["SKT"],
    "003490": ["대한항공"], "011200": ["HMM"], "108860": ["셀바스"],
}


def _amounts(text):
    out = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*조", text):
        try:
            out.append(float(m.group(1)) * 1e12)
        except ValueError:
            pass
    for m in re.finditer(r"(\d[\d,]*)\s*억", text):
        try:
            out.append(float(m.group(1).replace(",", "")) * 1e8)
        except ValueError:
            pass
    return out


def name_hit(title, name, code=""):
    t = (title or "").lower()
    n = (name or "").lower().strip()
    if not n:
        return False
    if n in t:
        return True
    n2 = n.replace(" ", "")
    if n2 and n2 != n and n2 in t.replace(" ", ""):
        return True
    for suf in NAME_SUFFIX:
        ls = suf.lower()
        if n.endswith(ls) and len(n) - len(ls) >= 2 and n[:-len(ls)] in t:
            return True
    if len(n) >= 6 and n[:4] in t:
        return True
    for a in EXTRA_ALIAS.get(code, []):
        if a.lower() in t:
            return True
    return False


def news_flags(title, name="", code=""):
    if not name_hit(title, name, code):
        return False, False
    t = (title or "").lower()
    t = t.replace("메타바이오", "").replace("메타버스", "").replace("메타인지", "")
    if any(w in t for w in MARKET_WORDS):
        return False, False
    amts = _amounts(t)
    amt = max(amts) if amts else 0
    big = False
    if any(k in t for k in BIG_ACTION):
        if amt >= 1e12:
            big = True
        elif amt >= 1e11 and any(k in t for k in ("수주", "공급계약", "계약", "발주")):
            big = True
    has_co = any(k in t for k in CO_ACTION)
    glob = has_co and (any(k in t for k in GLOBAL_KW if not k.isascii())
                       or bool(GLOBAL_RE.search(t)))
    return big, glob


def fetch_news(code, name="", limit=10):
    d = get("https://m.stock.naver.com/api/news/stock/%s?pageSize=15&page=1" % code)
    items = []
    if isinstance(d, list):
        for el in d:
            if isinstance(el, dict) and isinstance(el.get("items"), list):
                items.extend(el["items"])
            elif isinstance(el, dict) and el.get("title"):
                items.append(el)
    out, seen = [], set()
    for it in items:
        title = _html.unescape((it.get("title") or "").strip())
        if not title or title in seen:
            continue
        seen.add(title)
        dt = str(it.get("datetime") or "")
        if len(dt) >= 8 and dt[:8].isdigit():
            try:
                age = (now_kst().date() - datetime.strptime(dt[:8], "%Y%m%d").date()).days
            except ValueError:
                age = 0
            if age > 21:
                continue
        big, glob = news_flags(title, name, code)
        out.append({"t": title, "o": it.get("officeName"), "dt": dt[:12],
                    "u": it.get("mobileNewsUrl"), "b": big, "g": glob})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 지표
def chart_flags(closes, vols, ma20, ma50, ma150, ma200):
    n = len(closes)
    c = closes[-1]
    f = {"c1": False, "c2": False, "c3": False, "c1d": None, "c2x": None}
    if n < 30 or ma200[-1] is None:
        return f
    v20 = sma(vols, 20)
    for back in range(0, min(20, n - 1)):
        i = n - 1 - back
        if i < 1 or ma200[i] is None or ma200[i - 1] is None:
            continue
        if closes[i - 1] <= ma200[i - 1] and closes[i] > ma200[i]:
            vr = (vols[i] / v20[i - 1]) if v20[i - 1] else 0
            gain = closes[i] / closes[i - 1] - 1
            if c > ma200[-1] and vr >= 1.25 and gain >= 0.012:
                f["c1"] = True
                f["c1d"] = back
            break
    hi = rolling_max(closes, 250)
    if c > ma200[-1]:
        base = hi[-2] if n >= 2 and hi[-2] else (max(closes[-250:-1]) if n > 251 else max(closes[:-1]))
        if base:
            ratio = c / base
            f["c2x"] = round((ratio - 1) * 100, 2)
            if ratio >= 0.98:
                f["c2"] = True
    if all(x is not None for x in (ma20[-1], ma50[-1], ma150[-1], ma200[-1])):
        if c > ma20[-1] > ma50[-1] > ma150[-1] > ma200[-1]:
            f["c3"] = True
    return f


def supply_flags(deal):
    out = {"fs": 0, "os": 0, "fsum": 0.0, "osum": 0.0, "fpos": 0, "opos": 0,
           "fok": False, "ook": False, "days": 0}
    rows = [x for x in (deal or []) if x.get("d")][-5:]
    if not rows:
        return out
    fs = 0
    for x in reversed(rows):
        if (x.get("f") or 0) > 0:
            fs += 1
        else:
            break
    os_ = 0
    for x in reversed(rows):
        if (x.get("o") or 0) > 0:
            os_ += 1
        else:
            break
    fsum = sum((x.get("f") or 0) for x in rows)
    osum = sum((x.get("o") or 0) for x in rows)
    fpos = sum(1 for x in rows if (x.get("f") or 0) > 0)
    opos = sum(1 for x in rows if (x.get("o") or 0) > 0)
    out.update({"fs": fs, "os": os_, "fsum": fsum, "osum": osum, "fpos": fpos,
                "opos": opos, "days": len(rows)})
    out["fok"] = fsum > 0 and (fs >= 3 or fpos >= 4)
    out["ook"] = osum > 0 and (os_ >= 3 or opos >= 4)
    return out


def analyze(code, name, bars, deal, fin, news, sector, hot, market=None, mcap=0, sector_stat=None):
    """한 종목의 차-수-재-시-실 계산.

    조건 충족 여부(dots)는 예전 그대로 0/1이고, 점수(sc)는 항목별 강도를
    반영한 0.0~5.0 소수점 첫째 자리 값이다(scoring.py).
    """
    if not bars:
        return None
    bars = bars[-BARS_KEEP:]
    closes = [b[4] for b in bars]
    vols = [b[5] for b in bars]
    n = len(closes)
    if n < 30:
        return None
    ma20, ma50, ma150, ma200 = sma(closes, 20), sma(closes, 50), sma(closes, 150), sma(closes, 200)
    prev = closes[-2] if n > 1 else closes[-1]
    pct = (closes[-1] / prev - 1) * 100 if prev else 0
    fl = chart_flags(closes, vols, ma20, ma50, ma150, ma200)
    sup = supply_flags(deal)
    fin = fin or {}
    news = news or []
    bigs = [x for x in news if x.get("b")]
    globs = [x for x in news if x.get("g")]
    earn_r = fin.get("rev_yoy")
    earn_o = fin.get("op_yoy")
    turn = bool(fin.get("turn"))
    earn_ok = bool((earn_r is not None and earn_r >= 10) or
                   (earn_o is not None and earn_o >= 20) or turn)
    seg = closes[-20:]
    base = seg[0] if seg else 0
    sp = [round((x / base - 1) * 100, 1) if base else 0 for x in seg]
    dots = [1 if (fl["c1"] or fl["c2"] or fl["c3"]) else 0,
            1 if (sup["fok"] or sup["ook"]) else 0,
            1 if (bigs or globs) else 0,
            1 if hot else 0,
            1 if earn_ok else 0]
    s_avg, s_up = sector_stat if sector_stat else (None, None)
    pts = [scoring.chart_score(fl["c1"], fl["c2"], fl["c3"], fl["c1d"], fl["c2x"],
                               closes[-1], ma20[-1], ma50[-1], ma150[-1], ma200[-1]),
           scoring.supply_score(sup["fok"], sup["ook"], sup["fs"], sup["os"],
                                sup["fsum"], sup["osum"], closes[-1], mcap),
           scoring.material_score(bigs, globs),
           scoring.sector_score(hot, s_avg, s_up),
           scoring.earn_score(earn_r, earn_o, turn)]
    nh = scoring.new_high(closes, vols, ma20[-1], ma200[-1])   # 신고가 돌파(점수와 별개)
    return {
        "c": code, "n": name, "mk": market, "s": sector,
        "p": px(closes[-1]), "pct": r2(pct), "tv": r2(closes[-1] * vols[-1] / 1e8),
        "mcap": mcap or 0,
        "ma": [px(ma20[-1]), px(ma50[-1]), px(ma150[-1]), px(ma200[-1])],
        "c1": 1 if fl["c1"] else 0, "c1d": fl["c1d"],
        "c2": 1 if fl["c2"] else 0, "c2x": fl["c2x"],
        "c3": 1 if fl["c3"] else 0,
        "fok": 1 if sup["fok"] else 0, "ook": 1 if sup["ook"] else 0,
        "fs": sup["fs"], "os": sup["os"],
        "fsum": round(sup["fsum"]), "osum": round(sup["osum"]),
        "big": 1 if bigs else 0, "glob": 1 if globs else 0,
        "hot": 1 if hot else 0,
        "rev": earn_r, "op": earn_o, "turn": 1 if turn else 0,
        "sc": scoring.total_score(*pts), "pts": pts, "dots": dots,
        "nh": 1 if nh["b"] else 0, "nhv": nh["vr"], "nhp": nh["hi"],
        "nhd": nh["gap"], "nhw": nh["w"],
        "bigt": (bigs[0]["t"][:70] if bigs else ""),
        "globt": (globs[0]["t"][:70] if globs else ""),
    }


# ---------------------------------------------------------------- RS(상대강도)
# 전 종목의 최근 3·6·9·12개월 수익률을 가중 합산(3개월 40% · 나머지 각 20%)한 뒤
# 전 종목 안에서 백분위 순위(1~99, 상위 1%가 99)를 매긴다. IBD/오닐 방식의 RS 평점.
RS_WEIGHTS = ((63, 0.40), (126, 0.20), (189, 0.20), (252, 0.20))
RS_MIN_CLOSES = 64      # 3개월(63거래일) 수익률을 내려면 종가 64개 필요
RS_BADGE = 80           # 화면·필터에서 강조하는 RS 기준


def rs_weighted_return(closes):
    n = len(closes or [])
    if n < RS_MIN_CLOSES or not closes[-1] or closes[-1] <= 0:
        return None
    last = closes[-1]
    acc = wsum = 0.0
    for days, w in RS_WEIGHTS:
        if n > days:
            base = closes[-1 - days]
            if base and base > 0:
                acc += w * (last / base - 1.0)
                wsum += w
    return (acc / wsum) if wsum > 0 else None


def rs_rank(scores):
    items = [(c, s) for c, s in (scores or {}).items() if s is not None]
    n = len(items)
    if not n:
        return {}
    items.sort(key=lambda x: (x[1], x[0]))
    return {c: max(1, min(99, int(round(99.0 * (i + 1) / n))))
            for i, (c, _) in enumerate(items)}


def compute_rs(conn, keep=320):
    """DB 일봉만으로 전 종목 RS 를 계산한다 → {code: 1~99}."""
    series = {}
    for code, _d, c in conn.execute("SELECT code, d, c FROM bars ORDER BY code, d"):
        series.setdefault(code, []).append(c)
    scores = {}
    for code, closes in series.items():
        r = rs_weighted_return(closes[-keep:])
        if r is not None:
            scores[code] = r
    return rs_rank(scores)


# ---------------------------------------------------------------- 스캔
def scan_one(item, do_news=True, keep_bars=False):
    code = item["c"]
    res = {"code": code, "name": item["n"], "market": item["m"], "mcap": item.get("mcap") or 0,
           "bars": None, "deal": None, "fin": None, "news": None, "ok": False}
    try:
        name, rows = fetch_bars(code)
        res["bars"] = rows
        if name:
            res["name"] = name
    except Exception:
        pass
    try:
        ig = fetch_integration(code)
        res["deal"] = ig["deal"]
    except Exception:
        pass
    news_full = None
    if res["bars"]:
        try:
            res["fin"] = fetch_fin(code)
        except Exception:
            res["fin"] = None
        if do_news:
            try:
                news_full = fetch_news(code, res["name"], 15)
                res["news"] = news_full
            except Exception:
                res["news"] = None
    if res["bars"]:
        res["a"] = analyze(code, res["name"], res["bars"], res["deal"], res["fin"],
                           news_full, item.get("sector") or "기타", item.get("hot"),
                           item.get("m"), item.get("mcap") or 0, item.get("sec_stat"))
        res["ok"] = bool(res["a"])
    if not keep_bars or not res["bars"]:
        res["bars"] = None
    else:
        res["bars"] = res["bars"][-BARS_KEEP:]
    res["fin"] = trim_fin(res["fin"])
    if res["news"]:
        res["news"] = res["news"][:5]
    if res["deal"]:
        res["deal"] = [{"d": x["d"], "f": x["f"], "o": x["o"]} for x in res["deal"][-5:]]
    return res


def scores_from_row(r, sector_stat=None):
    """scan 행에 저장된 지표만으로 항목별 점수를 다시 계산한다."""
    a, u = sector_stat if sector_stat else (None, None)
    return [scoring.chart_score(r.get("c1"), r.get("c2"), r.get("c3"), r.get("c1d"), r.get("c2x"),
                                r.get("price"), r.get("ma20"), r.get("ma50"), r.get("ma150"), r.get("ma200")),
            scoring.supply_score(r.get("fok"), r.get("ook"), r.get("fs"), r.get("os"),
                                 r.get("fsum"), r.get("osum"), r.get("price"), r.get("mcap")),
            scoring.material_score(r.get("big"), r.get("glob")),
            scoring.sector_score(r.get("hot"), a, u),
            scoring.earn_score(r.get("rev"), r.get("op"), r.get("turn"))]


def snapshot_from_scan(rows, bars_map, deal_map, fin_map, news_map, idx_map, sectors,
                       universe_n, elapsed_ms, ok_bars, asof):
    return {
        "v": SNAPSHOT_VERSION,
        "generated": int(time.time()),
        "asof": pretty_date(asof),
        "universe": universe_n,
        "scan_ms": int(elapsed_ms),
        "ok_bars": int(ok_bars),
        "indices": idx_map,
        "sectors": sectors,
        "stocks": rows,
        "bars": bars_map,
        "deal": deal_map,
        "fin": fin_map,
        "news": news_map,
    }


def write_snapshot(snap, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    raw = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as f:
        # mtime=0 → 같은 자료면 같은 바이트 (깃 커밋이 불필요하게 늘지 않는다)
        with gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as gz:
            gz.write(raw)
    os.replace(tmp, out_path)
    size = os.path.getsize(out_path)
    print("[snapshot] %s · %.2f MB (원본 %.1f MB) · %d종목 · 일봉 %d종목"
          % (out_path, size / 1e6, len(raw) / 1e6, len(snap.get("stocks") or []),
             len(snap.get("bars") or {})), flush=True)
    return size


def write_sidecar(snap, path):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        meta = {k: snap.get(k) for k in ("v", "generated", "asof", "universe", "scan_ms", "ok_bars")}
        meta["stocks"] = len(snap.get("stocks") or [])
        meta["bars"] = len(snap.get("bars") or {})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:  # noqa: BLE001
        print("[warn] last_scan.json 쓰기 실패: %s" % e)


def load_existing(path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ---------------------------------------------------------------- 모드 1: 살아 있는 스캔
def run_live(args):
    t0 = time.time()
    watch = [x.strip() for x in (args.watch or WATCH_DEFAULT).split(",") if x.strip()]

    # 1) 업종 시황 + 종목→업종
    try:
        groups, cmap = fetch_industry_board()
    except Exception as e:  # noqa: BLE001
        print("[industry] 새로 받지 못했습니다(%s) — 업종 없이 계속" % e, flush=True)
        groups, cmap = [], {}
    hot_map = sector_hot_map(groups)
    stat_map = sector_stat_map(groups)
    secs = sector_rows(groups)

    # 2) 유니버스
    uni = build_universe()
    only = [x.strip() for x in (args.only or "").split(",") if x.strip()]
    if only:
        uni = [u for u in uni if u["c"] in set(only)]
    if args.limit:
        uni = uni[:args.limit]
    if not uni:
        print("[stop] 스캔할 종목이 없습니다.", flush=True)
        return 1
    for u in uni:
        u["sector"] = cmap.get(u["c"], "기타")
        u["hot"] = hot_map.get(u["sector"], False)
        u["sec_stat"] = stat_map.get(u["sector"])

    # 3) 차트용 일봉을 보관할 종목: 시총 상위 + 점수 상위(이전 스냅샷 기준) + 관심종목
    keep = set(watch) | {u["c"] for u in sorted(uni, key=lambda x: -(x.get("mcap") or 0))[:args.top_mcap]}
    prev = load_existing(args.out)
    if prev:
        for s in prev.get("stocks") or []:
            if (s.get("sc") or 0) >= args.top_score:
                keep.add(s.get("c"))
        keep |= set((prev.get("bars") or {}).keys())
    if only:
        keep = {u["c"] for u in uni}

    # 4) 지수 일봉
    idx_map = {}
    for sym in ("KOSPI", "KOSDAQ"):
        try:
            _, rows = fetch_bars(sym, INDEX_BARS)
            idx_map[sym] = {"name": "코스피" if sym == "KOSPI" else "코스닥",
                            "bars": [[int(r[0]), round(r[1], 2), round(r[2], 2), round(r[3], 2),
                                      round(r[4], 2), int(r[5])] for r in rows]}
            print("[index] %s %d일 (마지막 %s)" % (sym, len(rows), rows[-1][0]), flush=True)
        except Exception as e:  # noqa: BLE001
            print("[index] %s 실패: %s" % (sym, e), flush=True)
            if prev and prev.get("indices", {}).get(sym):
                idx_map[sym] = prev["indices"][sym]

    # 5) 종목 스캔
    total = len(uni)
    done = ok_bars = 0
    failures = []
    rows_out, bars_map, deal_map, fin_map, news_map = [], {}, {}, {}, {}
    t_scan = time.time()

    def handle(r):
        nonlocal ok_bars
        a = r.get("a")
        if a:
            ok_bars += 1
            rows_out.append(a)
            if r.get("bars"):
                bars_map[r["code"]] = [[int(b[0]), round(b[1], 2), round(b[2], 2), round(b[3], 2),
                                        round(b[4], 2), int(b[5])] for b in r["bars"]]
            if r.get("deal"):
                deal_map[r["code"]] = [[x["d"], x["f"], x["o"]] for x in r["deal"]]
            if r.get("fin"):
                fin_map[r["code"]] = r["fin"]
            if r.get("news"):
                news_map[r["code"]] = r["news"]

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(scan_one, u, not args.no_news, u["c"] in keep): u for u in uni}
        try:
            for f in as_completed(futs):
                done += 1
                u = futs[f]
                try:
                    r = f.result()
                except Exception as e:  # noqa: BLE001
                    failures.append((u["c"], str(e)[:60]))
                    continue
                handle(r)
                if done % 200 == 0 or done == total:
                    el = time.time() - t_scan
                    rate = done / el if el else 0
                    print("[scan] %d/%d · 일봉 %d · %.0fs 경과 (남은 ~%.0fs)"
                          % (done, total, ok_bars, el, (total - done) / rate if rate else 0),
                          flush=True)
        except KeyboardInterrupt:
            print("\n[scan] 중단 — 지금까지 받은 자료로 스냅샷을 만듭니다.", flush=True)
            for f in futs:
                f.cancel()

    # 일시적인 실패(레이트리밋·타임아웃)로 빠진 종목은 느린 속도로 한 번 더 시도한다.
    ok_codes = {r["c"] for r in rows_out}
    retry = [u for u in uni if u["c"] not in ok_codes]
    for rnd in range(2):
        if not retry:
            break
        print("[retry] 받지 못한 %d종목 재시도 %d/2" % (len(retry), rnd + 1), flush=True)
        still = []
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {ex.submit(scan_one, u, not args.no_news, u["c"] in keep): u for u in retry}
            for f in as_completed(futs):
                u = futs[f]
                try:
                    r = f.result()
                except Exception as e:  # noqa: BLE001
                    failures.append((u["c"], str(e)[:60]))
                    still.append(u)
                    continue
                if r.get("a"):
                    handle(r)
                else:
                    still.append(u)
        retry = still

    if not rows_out:
        print("[stop] 받아 온 종목이 없습니다. 기존 스냅샷을 건드리지 않습니다.", flush=True)
        return 2

    asof = ""
    for b in bars_map.values():
        if b:
            asof = max(asof, str(b[-1][0]))
    if not asof and idx_map:
        for v in idx_map.values():
            if v.get("bars"):
                asof = max(asof, str(v["bars"][-1][0]))

    # 부분 실행(--only/--limit)은 기존 스냅샷 위에 덮어쓴다
    partial = bool(only or args.limit)
    if partial and prev:
        old = {s["c"]: s for s in prev.get("stocks") or []}
        for s in rows_out:
            old[s["c"]] = s
        rows_out = list(old.values())
        bars_map = {**(prev.get("bars") or {}), **bars_map}
        deal_map = {**(prev.get("deal") or {}), **deal_map}
        fin_map = {**(prev.get("fin") or {}), **fin_map}
        news_map = {**(prev.get("news") or {}), **news_map}
        secs = secs or prev.get("sectors") or []
        idx_map = idx_map or prev.get("indices") or {}
        asof = asof or (prev.get("asof") or "").replace("-", "")
        universe_n = prev.get("universe") or len(rows_out)
    else:
        universe_n = total

    snap = snapshot_from_scan(rows_out, bars_map, deal_map, fin_map, news_map, idx_map, secs,
                              universe_n, (time.time() - t_scan) * 1000, ok_bars, asof)
    size = write_snapshot(snap, args.out)
    write_sidecar(snap, args.sidecar or DEFAULT_INDEX_JSON)

    secs_t = time.time() - t0
    passed = sum(1 for s in rows_out if (s.get("sc") or 0) >= 3)
    print("[완료] %d종목 스캔 · 일봉 %d · %.1f초 · 기준일 %s · 3점 이상 %d종목"
          % (total, ok_bars, secs_t, snap["asof"], passed), flush=True)
    if failures:
        print("[경고] 실패 %d건 (예: %s)" % (len(failures), failures[:5]), flush=True)
    if size > 15 * 1e6:
        print("[경고] 스냅샷이 15MB를 넘습니다 — --top-mcap 값을 줄이세요.", flush=True)
    return 0


# ---------------------------------------------------------------- 모드 2: SQLite → 스냅샷
def run_from_db(args):
    db = args.from_db
    if not os.path.exists(db):
        print("[stop] DB 파일이 없습니다: %s" % db)
        return 2
    c = sqlite3.connect(db, timeout=30)
    c.row_factory = sqlite3.Row
    t0 = time.time()

    scan_rows = [dict(r) for r in c.execute("SELECT * FROM scan")]
    meta = {r["k"]: r["v"] for r in c.execute("SELECT k,v FROM meta")}
    universe = [dict(r) for r in c.execute("SELECT * FROM universe")]

    board_js = c.execute("SELECT js FROM board ORDER BY ts DESC LIMIT 1").fetchone()
    groups = json.loads(board_js["js"]).get("groups") if board_js else []
    secs = sector_rows(groups)
    stat_map = {x["n"]: (x["avg"], x["up"]) for x in secs}

    idx_map = {}
    for sym, label in (("KOSPI", "코스피"), ("KOSDAQ", "코스닥")):
        rows = c.execute("SELECT d,o,h,l,c,v FROM idx WHERE sym=? ORDER BY d", (sym,)).fetchall()
        if rows:
            idx_map[sym] = {"name": label,
                            "bars": [[int(r["d"]), round(r["o"], 2), round(r["h"], 2),
                                      round(r["l"], 2), round(r["c"], 2), int(r["v"])]
                                     for r in rows[-INDEX_BARS:]]}

    watch = [x.strip() for x in (args.watch or WATCH_DEFAULT).split(",") if x.strip()]
    keep = set(watch)
    top = [r["code"] for r in c.execute(
        "SELECT code FROM scan ORDER BY mcap DESC LIMIT ?", (args.top_mcap,))]
    keep |= set(top)
    keep |= {r["code"] for r in c.execute(
        "SELECT code FROM scan WHERE sc>=?", (args.top_score,))}
    all_codes = {r["code"] for r in c.execute("SELECT code FROM scan")}
    keep &= all_codes

    # RS(상대강도) — full_scan.py 가 scan.rs 에 계산해 두었다면 그걸 쓰고, 없으면 DB 일봉으로 계산
    rs_map = {}
    try:
        rs_cols = {x[1] for x in c.execute("PRAGMA table_info(scan)")}
    except Exception:
        rs_cols = set()
    if "rs" in rs_cols:
        rs_map = {r[0]: r[1] for r in c.execute("SELECT code, rs FROM scan") if r[1] is not None}
    if not rs_map:
        try:
            rs_map = compute_rs(c)
        except Exception as e:  # noqa: BLE001
            print("[warn] RS 계산 실패: %s" % e)
            rs_map = {}

    stocks = []
    for r in scan_rows:
        try:
            dots = json.loads(r.get("dots") or "[]")
        except Exception:
            dots = [0, 0, 0, 0, 0]
        try:
            sp = json.loads(r.get("sp") or "[]")
        except Exception:
            sp = []
        try:
            pts = json.loads(r.get("pts") or "[]")
        except Exception:
            pts = []
        if len(pts) != 5:
            # 예전 DB — 저장된 지표로 항목 점수를 다시 계산한다
            pts = scores_from_row(r, stat_map.get(r.get("sector") or "기타"))
        stocks.append({
            "c": r["code"], "n": r["name"], "mk": r.get("market"), "s": r.get("sector") or "기타",
            "p": r.get("price"), "pct": r.get("pct"), "tv": r.get("tval"), "mcap": r.get("mcap") or 0,
            "ma": [r.get("ma20"), r.get("ma50"), r.get("ma150"), r.get("ma200")],
            "c1": int(r.get("c1") or 0), "c1d": r.get("c1d"),
            "c2": int(r.get("c2") or 0), "c2x": r.get("c2x"),
            "c3": int(r.get("c3") or 0),
            "fok": int(r.get("fok") or 0), "ook": int(r.get("ook") or 0),
            "fs": r.get("fs") or 0, "os": r.get("os") or 0,
            "fsum": round(r.get("fsum") or 0), "osum": round(r.get("osum") or 0),
            "big": int(r.get("big") or 0), "glob": int(r.get("glob") or 0),
            "hot": int(r.get("hot") or 0),
            "rev": r.get("rev"), "op": r.get("op"), "turn": int(r.get("turn") or 0),
            "sc": scoring.total_score(*pts), "pts": pts, "dots": dots,
            "rs": rs_map.get(r["code"]),
            "nh": int(r.get("nh") or 0), "nhv": r.get("nhv"), "nhp": r.get("nhp"),
            "nhd": r.get("nhd"), "nhw": r.get("nhw"),
            "bigt": r.get("bigt") or "", "globt": r.get("globt") or "",
        })

    bars_map = {}
    for code in keep:
        rows = c.execute("SELECT d,o,h,l,c,v FROM bars WHERE code=? ORDER BY d", (code,)).fetchall()
        if rows:
            bars_map[code] = [[int(x["d"]), round(x["o"], 2), round(x["h"], 2), round(x["l"], 2),
                               round(x["c"], 2), int(x["v"])] for x in rows[-BARS_KEEP:]]

    deal_map = {}
    for code in all_codes:
        rows = c.execute("SELECT d,f,o FROM deal WHERE code=? ORDER BY d", (code,)).fetchall()
        if rows:
            deal_map[code] = [[x["d"], x["f"], x["o"]] for x in rows[-5:]]

    fin_map, news_map = {}, {}
    for r in c.execute("SELECT code,js FROM fin"):
        try:
            t = trim_fin(json.loads(r["js"]))
        except Exception:
            t = None
        if t:
            fin_map[r["code"]] = t
    for r in c.execute("SELECT code,js FROM news"):
        try:
            items = json.loads(r["js"]) or []
        except Exception:
            items = []
        if items:
            news_map[r["code"]] = [{"t": x.get("t"), "o": x.get("o"), "dt": x.get("dt"),
                                    "u": x.get("u"), "b": bool(x.get("big")),
                                    "g": bool(x.get("glob"))} for x in items[:5]]

    asof = meta.get("asof") or (c.execute("SELECT MAX(d) FROM bars").fetchone()[0] or "")
    snap = snapshot_from_scan(
        stocks, bars_map, deal_map, fin_map, news_map, idx_map, secs,
        int(num(meta.get("scan_universe")) or len(universe) or len(stocks)),
        (time.time() - t0) * 1000,
        int(num(meta.get("scan_ok_bars")) or len(bars_map)), asof)
    snap["generated"] = int(num(meta.get("scan_ts")) or time.time())
    if meta.get("scan_ms"):
        snap["scan_ms"] = int(num(meta.get("scan_ms")) or snap["scan_ms"])
    c.close()

    size = write_snapshot(snap, args.out)
    write_sidecar(snap, args.sidecar or DEFAULT_INDEX_JSON)
    passed = sum(1 for s in stocks if (s.get("sc") or 0) >= 3)
    print("[완료] DB → 스냅샷 · %d종목 · 일봉 %d종목 · 3점 이상 %d · 기준일 %s"
          % (len(stocks), len(bars_map), passed, snap["asof"]))
    if size > 15 * 1e6:
        print("[경고] 스냅샷이 15MB를 넘습니다 — --top-mcap 값을 줄이세요.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="나만의 추세추종 서재 — 전 종목 스캐너")
    ap.add_argument("--out", default=DEFAULT_OUT, help="스냅샷 경로 (기본 data/market_snapshot.json.gz)")
    ap.add_argument("--sidecar", default=DEFAULT_INDEX_JSON, help="스캔 요약 JSON 경로")
    ap.add_argument("--limit", type=int, default=0, help="앞 N종목만 (시험)")
    ap.add_argument("--only", type=str, default="", help="쉼표로 구분한 종목코드만")
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--no-news", action="store_true", help="뉴스 수집 생략 (2배 빠름)")
    ap.add_argument("--watch", type=str, default=WATCH_DEFAULT, help="항상 일봉을 담을 관심종목")
    ap.add_argument("--top-mcap", type=int, default=TOP_MCAP_DEFAULT,
                    help="차트·백테스트용 일봉을 담을 시가총액 상위 종목 수")
    ap.add_argument("--top-score", type=float, default=TOP_SCORE_DEFAULT,
                    help="이 점수 이상 종목의 일봉도 담기")
    ap.add_argument("--from-db", type=str, default="", help="네트워크 없이 SQLite에서 스냅샷 생성")
    args = ap.parse_args(argv)

    if args.from_db:
        return run_from_db(args)
    return run_live(args)


if __name__ == "__main__":
    sys.exit(main())
