#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""확장 지표 — 시가총액 순위·상위%, 20일 거래대금, 20일 ADR, 52주 고저 대비, RS,
분기·연간 실적, OPM·ROE.

`scanner.py`(전 종목 스캔)와 `export_snapshot.py`(DB → 스냅샷)가 함께 쓴다.
스냅샷에 담는 값은 전부 **숫자 몇 개**로 줄여 15MB 제한 안에 들어가게 한다.

  python3 metrics.py --refresh          # data/listing.json.gz · data/fin_annual.json.gz 갱신
  python3 metrics.py --refresh --no-annual

스냅샷 필드(짧은 이름):
  mrk  시가총액 순위 (1 = 가장 큼)          mpc  시가총액 상위 % (1.2 = 상위 1.2%)
  tv20 20일 평균 거래대금(억원)             adr  20일 ADR(%)
  h52d 52주 고가 대비(%)                    l52u 52주 저가 대비 상승률(%)
  l52r 52주 저가 대비 상승률 상위 %         rs1/3/6/12  상대 수익률(%)
  rsp1/3/6/12  RS 백분위(100 = 가장 강함)
  qrev/qop/qni  분기 매출·영업이익·순이익 YoY(%)   qopm 분기 영업이익률(%)
  arev/aop/ani  연간(최근 회계연도) YoY(%)          aopm 연간 영업이익률(%)
  roe  ROE(%) = EPS/BPS (TTM)               ild  상장일 추정(YYYYMMDD, '' = 3년 넘음/모름)
  nbar 보관 일봉 수
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
LISTING_CACHE = os.path.join(DATA, "listing.json.gz")
ANNUAL_CACHE = os.path.join(DATA, "fin_annual.json.gz")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://m.stock.naver.com/",
}

LISTING_TTL = 30 * 86400      # 상장일 추정은 한 달에 한 번이면 충분하다
ANNUAL_TTL = 36 * 3600        # 연간 실적은 실적 발표 때만 바뀐다(하루 걸러 한 번)

_pace_lock = threading.Lock()
_next_at = [0.0]
RATE_PER_SEC = 60.0


def _pace():
    with _pace_lock:
        now = time.time()
        wait = _next_at[0] - now
        _next_at[0] = max(now, _next_at[0]) + 1.0 / RATE_PER_SEC
    if wait > 0:
        time.sleep(wait)


def _default_get(url, as_text=False, timeout=8, attempts=3):
    last = None
    for i in range(attempts):
        _pace()
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r.content.decode("euc-kr", "ignore") if as_text else r.json()
            last = "HTTP %s" % r.status_code
            if r.status_code == 404:
                break
            time.sleep(0.6 * (i + 1))
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__
            time.sleep(0.5 * (i + 1))
    raise RuntimeError(last or "failed")


def _get(url, getter=None, as_text=False):
    if getter is None:
        return _default_get(url, as_text=as_text)
    try:
        return getter(url, as_text=as_text)
    except TypeError:
        return getter(url)


# ---------------------------------------------------------------- 숫자
def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            if v != v:          # NaN
                return None
        except Exception:
            pass
        return float(v)
    s = str(v).strip().replace(",", "").replace("+", "")
    if s in ("", "-", "N/A", "n/a", "None", "nan"):
        return None
    mult = 1.0
    if s.endswith("조"):
        mult, s = 1e12, s[:-1]
    elif s.endswith("억"):
        mult, s = 1e8, s[:-1]
    elif s[-1] in ("%", "배", "원", "주"):
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def r1(x):
    return None if x is None else round(x, 1)


def r2(x):
    return None if x is None else round(x, 2)


# ---------------------------------------------------------------- 일봉 지표
def bar_metrics(rows):
    """일봉(오름차순 [[d,o,h,l,c,v]…]) → adr·tv20·h52d·l52u·rs1/3/6/12·nbar."""
    n = len(rows)
    if n < 6:
        return {"nbar": n}
    closes = [float(r[4]) for r in rows]
    highs = [float(r[2]) for r in rows]
    lows = [float(r[3]) for r in rows]
    vols = [float(r[5]) for r in rows]
    c = closes[-1]
    out = {"nbar": n}
    k = min(20, n)
    if k >= 5 and c:
        adr = 0.0
        tv = 0.0
        for i in range(n - k, n):
            if closes[i]:
                adr += (highs[i] - lows[i]) / closes[i]
            tv += closes[i] * vols[i]
        out["adr"] = r2(adr / k * 100)
        out["tv20"] = r1(tv / k / 1e8)
    w = min(250, n)
    hi = max(highs[n - w:])
    lo = min(lows[n - w:])
    out["h52d"] = r1((c / hi - 1) * 100) if hi else None
    out["l52u"] = r1((c / lo - 1) * 100) if lo else None
    for lab, kk in (("1", 21), ("3", 63), ("6", 126), ("12", 252)):
        base = closes[-1 - kk] if n > kk else None
        out["rs" + lab] = r1((c / base - 1) * 100) if base else None
    return out


# ---------------------------------------------------------------- 분기 실적
def quarter_metrics(fin):
    """네이버 분기 실적 JSON → qrev·qop·qni(전년 동기 대비 %)·qopm(영업이익률 %)."""
    if not fin:
        return {}
    keys = [str(x) for x in (fin.get("k") or [])]
    titles = [str(x) for x in (fin.get("t") or [])]
    rows = {r[0]: list(r[1]) for r in (fin.get("rows") or []) if r and len(r) >= 2}
    if not keys or not rows:
        return {}

    latest = None
    p = fin.get("p")
    if p and p in titles:
        latest = titles.index(p)
    if latest is None:
        rev = rows.get("매출액") or []
        idx = [i for i, v in enumerate(rev) if v is not None]
        latest = idx[-1] if idx else None
    if latest is None:
        return {}
    k = keys[latest] if latest < len(keys) else ""

    def cell(title, idx):
        vals = rows.get(title) or []
        return num(vals[idx]) if 0 <= idx < len(vals) else None

    def prev_year_idx(idx):
        key = keys[idx] if idx < len(keys) else ""
        try:
            prev = str(int(key) - 100)
        except ValueError:
            return None
        return keys.index(prev) if prev in keys else None

    out = {}
    pi = prev_year_idx(latest)
    for title, field in (("매출액", "qrev"), ("영업이익", "qop"), ("당기순이익", "qni")):
        cur = cell(title, latest)
        if cur is None:
            continue
        if pi is None:
            continue
        prev = cell(title, pi)
        if prev is None or prev <= 0:
            continue
        out[field] = r1((cur / prev - 1) * 100)
    rev = cell("매출액", latest)
    op = cell("영업이익", latest)
    opm_rows = rows.get("영업이익률") or []
    if 0 <= latest < len(opm_rows) and opm_rows[latest] is not None:
        out["qopm"] = r2(num(opm_rows[latest]))
    elif rev and op is not None and rev > 0:
        out["qopm"] = r2(op / rev * 100)
    return out


# ---------------------------------------------------------------- 연간 실적
def annual_metrics(ann):
    """{'2025': {'r':매출,'o':영업익,'n':순익}, …} → arev·aop·ani(전년 대비 %)·aopm."""
    if not ann:
        return {}
    years = sorted([y for y in ann.keys() if ann[y]], reverse=True)
    if not years:
        return {}
    y0 = years[0]
    y1 = str(int(y0) - 1)
    if y1 not in ann:
        return {}
    cur, prev = ann[y0] or {}, ann[y1] or {}
    out = {}
    for key, field in (("r", "arev"), ("o", "aop"), ("n", "ani")):
        a, b = num(cur.get(key)), num(prev.get(key))
        if a is None or b is None or b <= 0:
            continue
        out[field] = r1((a / b - 1) * 100)
    r, o = num(cur.get("r")), num(cur.get("o"))
    if r and o is not None and r > 0:
        out["aopm"] = r2(o / r * 100)
    return out


# ---------------------------------------------------------------- ROE
def roe_from_mkt(mkt):
    """네이버 종합 시세(totalInfos) → ROE(%) = EPS / BPS. 둘 중 하나가 없으면 PBR/PER."""
    if not mkt:
        return None
    eps = num(mkt.get("eps"))
    bps = num(mkt.get("bps"))
    if eps is not None and bps and bps > 0:
        return r2(eps / bps * 100)
    pbr = num(mkt.get("pbr"))
    per = num(mkt.get("per"))
    if pbr is not None and per and per > 0:
        return r2(pbr / per * 100)
    return None


def mkt_extremes(mkt):
    """52주 최고·최저가(없으면 None)."""
    if not mkt:
        return None, None
    return num(mkt.get("highPriceOf52Weeks")), num(mkt.get("lowPriceOf52Weeks"))


# ---------------------------------------------------------------- 캐시
def load_json_gz(path, default=None):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def save_json_gz(path, obj):
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            with gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as gz:
                gz.write(raw)
        os.replace(tmp, path)
        return True
    except Exception as e:  # noqa: BLE001
        print("[warn] %s 저장 실패: %s" % (path, e), flush=True)
        return False


def load_listing():
    return load_json_gz(LISTING_CACHE)


def load_annual():
    return load_json_gz(ANNUAL_CACHE)


# ---------------------------------------------------------------- 수집
def fetch_listing(code, count=80, getter=None):
    """월봉 첫 봉으로 상장 시기를 추정.

    반환 {"d": "YYYYMMDD", "n": 월봉 수} — 월봉이 count 개면 그보다 오래된 상장이라
    "d" 는 ""(3년 넘음)로 둔다.
    """
    url = ("https://fchart.stock.naver.com/sise.nhn?symbol=%s&timeframe=month&count=%d"
           "&requestType=0" % (code, count))
    txt = _get(url, getter=getter, as_text=True)
    dates = re.findall(r'data="(\d{8})\|', txt)
    if not dates:
        raise RuntimeError("no monthly bars")
    return {"d": "" if len(dates) >= count else dates[0], "n": len(dates)}


def fetch_annual(code, getter=None):
    """연간 실적(확정치만) → {"2025": {"r":매출,"o":영업익,"n":순익}} (단위 억원)."""
    url = "https://m.stock.naver.com/api/stock/%s/finance/annual" % code
    d = _get(url, getter=getter)
    fi = d.get("financeInfo") or {}
    tl = fi.get("trTitleList") or []
    rows = {r.get("title"): (r.get("columns") or {}) for r in fi.get("rowList") or []}
    out = {}

    def cell(title, k):
        return num((rows.get(title) or {}).get(k, {}).get("value"))

    for t in tl:
        if str(t.get("isConsensus") or "N").upper() == "Y":
            continue
        k = str(t.get("key") or "")
        if len(k) < 4:
            continue
        rev, op, ni = cell("매출액", k), cell("영업이익", k), cell("당기순이익", k)
        if rev is None and op is None and ni is None:
            continue
        out[k[:4]] = {"r": rev, "o": op, "n": ni}
    return out


def usable_caches():
    """아직 신선한 캐시만 골라 돌려준다 — 전 종목 스캔이 매일 다시 받지 않도록."""
    now = time.time()
    listing = {c: v for c, v in load_listing().items()
               if now - float((v or {}).get("ts") or 0) <= LISTING_TTL}
    annual = {c: (v.get("y") or {}) for c, v in load_annual().items()
              if now - float((v or {}).get("ts") or 0) <= ANNUAL_TTL}
    return listing, annual


def refresh_caches(codes, getter=None, workers=16, force_listing=False,
                   annual=True, verbose=True, limit=700):
    """상장일·연간 실적 캐시를 필요한 만큼만 새로 받는다(실패한 종목은 기존 값 유지).

    오래된 것부터 `limit` 종목씩만 받아 하루 실행 시간이 길어지지 않게 한다(multiple runs).
    """
    listing = load_listing()
    annual_map = load_annual() if annual else {}
    now = time.time()

    todo_listing = [c for c in codes
                    if force_listing or c not in listing
                    or now - float((listing.get(c) or {}).get("ts") or 0) > LISTING_TTL]
    todo_annual = [c for c in codes
                   if annual and (c not in annual_map
                                  or now - float((annual_map.get(c) or {}).get("ts") or 0) > ANNUAL_TTL)]
    todo_listing.sort(key=lambda c: float((listing.get(c) or {}).get("ts") or 0))
    todo_annual.sort(key=lambda c: float((annual_map.get(c) or {}).get("ts") or 0))
    wait_l, wait_a = len(todo_listing), len(todo_annual)
    if limit:
        todo_listing = todo_listing[:limit]
        todo_annual = todo_annual[:limit]

    if verbose:
        print("[metrics] 상장일 %d종목 · 연간실적 %d종목 갱신 (남은 대기 %d/%d)"
              % (len(todo_listing), len(todo_annual),
                 max(0, wait_l - len(todo_listing)), max(0, wait_a - len(todo_annual))),
              flush=True)
    t0 = time.time()

    def do_listing(code):
        d = fetch_listing(code, getter=getter)
        return code, d

    def do_annual(code):
        d = fetch_annual(code, getter=getter)
        return code, d

    ok_l = ok_a = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(do_listing, c): c for c in todo_listing}
        for f in as_completed(futs):
            code = futs[f]
            try:
                code, d = f.result()
            except Exception:
                continue
            d["ts"] = now
            listing[code] = d
            ok_l += 1
        if todo_annual:
            futs = {ex.submit(do_annual, c): c for c in todo_annual}
            for f in as_completed(futs):
                code = futs[f]
                try:
                    code, d = f.result()
                except Exception:
                    continue
                annual_map[code] = {"y": d, "ts": now}
                ok_a += 1

    if todo_listing:
        save_json_gz(LISTING_CACHE, listing)
    if todo_annual:
        save_json_gz(ANNUAL_CACHE, annual_map)
    if verbose:
        print("[metrics] 상장일 %d/%d · 연간실적 %d/%d · %.0fs"
              % (ok_l, len(todo_listing), ok_a, len(todo_annual), time.time() - t0), flush=True)
    return listing, annual_map


# ---------------------------------------------------------------- 스냅샷 반영
def extend(stock, bars=None, fin=None, mkt=None, annual=None, listing=None):
    """종목 한 건에 확장 지표를 붙인다(없는 값은 넣지 않는다)."""
    got = {}
    if bars:
        got.update(bar_metrics(bars))
    hi, lo = mkt_extremes(mkt)
    price = stock.get("p")
    # 52주 고저는 일봉(수정주가)을 먼저 쓰고, 일봉이 없을 때만 네이버 종합 시세를 쓴다.
    # 감자·액면병합이 있던 종목은 네이버 52주 최고가가 수정되지 않아 크게 어긋난다.
    if price and hi and got.get("h52d") is None and stock.get("h52d") is None:
        got["h52d"] = r1((price / hi - 1) * 100)
    if price and lo and got.get("l52u") is None and stock.get("l52u") is None:
        got["l52u"] = r1((price / lo - 1) * 100)
    got.update(quarter_metrics(fin))
    got.update(annual_metrics(annual))
    roe = roe_from_mkt(mkt)
    if roe is not None:
        got["roe"] = roe
    if listing is not None:
        got["ild"] = listing.get("d") or ""
    stock.update({k: v for k, v in got.items() if v is not None})
    return stock


def _pct_rank(pairs, field, out, higher_better=True, reverse_percentile=True):
    """pairs: [(값, 종목)] — out 에 '상위 %'(작을수록 위) 또는 백분위(100=최강)를 넣는다."""
    vals = [(v, s) for v, s in pairs if v is not None]
    if not vals:
        return
    vals.sort(key=lambda x: x[0], reverse=higher_better)
    n = len(vals)
    for rank, (_v, s) in enumerate(vals, 1):
        if reverse_percentile:
            # 100 = 가장 강함 (RS 백분위)
            s[out] = r1((1 - (rank - 1) / (n - 1)) * 100) if n > 1 else 100.0
        else:
            # 상위 % (작을수록 위)
            s[out] = r1(rank / n * 100)


def finalize(stocks):
    """전 종목을 모아 시가총액 순위/상위%·52주 저가 상승률 상위%·RS 백분위를 채운다."""
    mc = [(s.get("mcap") or 0, s) for s in stocks if (s.get("mcap") or 0) > 0]
    mc.sort(key=lambda x: -x[0])
    n = len(mc)
    for i, (_v, s) in enumerate(mc, 1):
        s["mrk"] = i
        s["mpc"] = r1(i / n * 100)
    _pct_rank([(s.get("l52u"), s) for s in stocks], "l52u", "l52r",
              higher_better=True, reverse_percentile=False)
    for lab in ("1", "3", "6", "12"):
        f = "rs" + lab
        _pct_rank([(s.get(f), s) for s in stocks], f, "rsp" + lab,
                  higher_better=True, reverse_percentile=True)
    return stocks


def main(argv=None):
    ap = argparse.ArgumentParser(description="확장 지표 캐시 갱신")
    ap.add_argument("--refresh", action="store_true", help="상장일·연간 실적 캐시 갱신")
    ap.add_argument("--codes", default="", help="쉼표로 구분한 종목코드 (기본: DB 전체)")
    ap.add_argument("--db", default="", help="미니앱 SQLite 경로")
    ap.add_argument("--no-annual", action="store_true", help="연간 실적은 받지 않는다")
    ap.add_argument("--force-listing", action="store_true", help="상장일을 모두 다시 받는다")
    ap.add_argument("--workers", type=int, default=16)
    args = ap.parse_args(argv)

    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if not codes:
        db = args.db or os.path.join(os.path.dirname(HERE), ".mini-apps",
                                     "072481de-617c-42dd-8719-6cd3b899df4d", "trendrec.sqlite3")
        import sqlite3
        c = sqlite3.connect(db, timeout=20)
        codes = [r[0] for r in c.execute("SELECT code FROM scan ORDER BY mcap DESC")]
        c.close()
    if not args.refresh:
        ap.print_help()
        return 0
    listing, annual = refresh_caches(codes, workers=args.workers,
                                     force_listing=args.force_listing,
                                     annual=not args.no_annual)
    have_l = sum(1 for c in codes if (listing.get(c) or {}).get("d"))
    old_l = sum(1 for c in codes if c in listing and not (listing.get(c) or {}).get("d"))
    have_a = sum(1 for c in codes if (annual.get(c) or {}).get("y"))
    print("[metrics] 상장일 확인 %d종목(신규 추정 %d · 3년 넘음 %d) · 연간실적 %d종목"
          % (len(codes), have_l, old_l, have_a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
