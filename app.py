# -*- coding: utf-8 -*-
"""나만의 추세추종 서재 — Streamlit 앱

차(차트) → 수(수급) → 재(재료) → 시(시황) → 실(실적) 순서로 전 종목을 걸러 보는
개인용 추세추종 스크리너. `scanner.py`가 만든 경량 스냅샷(data/market_snapshot.json.gz)을
기본으로 읽어 즉시 뜨고, 필요할 때 네이버 증권 공개 API로 실시간 시세·차트를 당겨온다.

로컬 실행:
    pip install -r requirements.txt
    streamlit run app.py

Streamlit Cloud:
    저장소의 app.py 를 엔트리 포인트로 지정하면 끝. 자세한 3단계는 README.md 참고.
"""
from __future__ import annotations

import gzip
import html as _html
import io
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

# ================================================================ 기본 설정
st.set_page_config(
    page_title="나만의 추세추종 서재",
    page_icon="📚",
    layout="wide",
    initial_sidebar_state="expanded",
)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
SNAPSHOT = os.environ.get("TRENDREC_SNAPSHOT") or os.path.join(DATA_DIR, "market_snapshot.json.gz")
USER_STATE = os.path.join(DATA_DIR, "user_state.json")
KST = timezone(timedelta(hours=9))
PIN_CODE = "445680"           # 큐리옥스바이오시스템즈 — 기본 관심종목
PIN_NAME = "큐리옥스바이오시스템즈"
REFRESH_MIN_GAP = 20          # 실시간 새로고침 최소 간격(초)

# 색 — 원본 미니앱(다크)과 같은 팔레트
PAPER = "#141310"
CARD = "#1c1a15"
LINE = "#33302a"
INK = "#ece4d2"
INK2 = "#b7ad97"
MUTE = "#8c8474"
BRASS = "#c9a86b"
TEAL = "#5fb3aa"
UP = "#e2685c"                # 상승 = 붉은색 (국내 관례)
DOWN = "#7ea3dc"              # 하락 = 푸른색
FLAT = "#8c8474"

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://m.stock.naver.com/",
}

NAV = ["시장", "스크리너", "차트북", "연구 노트", "내보내기"]
NAV_ICON = {"시장": "📈", "스크리너": "🔎", "차트북": "📖", "연구 노트": "📝", "내보내기": "⬇️"}

DOT_LABEL = ["차트", "수급", "재료", "시황", "실적"]
C_OPTS = {"200일선 강한 돌파": "c1", "200일선 위 신고가": "c2", "정배열": "c3"}
S_OPTS = {"외국인 지속 순매수": "f", "기관 지속 순매수": "o"}
M_OPTS = {"1조 이상 투자·수주": "big", "해외 대기업 수주·언급": "glob"}
E_OPTS = {"매출 YoY +10%↑": "rev", "영업이익 YoY +20%↑": "op", "흑자전환": "turn"}
C_INV = {v: k for k, v in C_OPTS.items()}
S_INV = {v: k for k, v in S_OPTS.items()}
M_INV = {v: k for k, v in M_OPTS.items()}
E_INV = {v: k for k, v in E_OPTS.items()}

SORTS = {
    "점수 높은 순": (["sc", "pct"], [False, False]),
    "등락률 높은 순": (["pct", "sc"], [False, False]),
    "등락률 낮은 순": (["pct", "sc"], [True, False]),
    "거래대금 많은 순": (["tval", "sc"], [False, False]),
    "신고가 가까운 순": (["c2x", "sc"], [False, False]),
    "외국인 순매수 순": (["fsum", "sc"], [False, False]),
    "시가총액 순": (["mcap", "sc"], [False, False]),
    "이름 순": (["name"], [True]),
}


# ================================================================ 스타일
CSS = """
<style>
:root{
  --paper:#141310; --card:#1c1a15; --card2:#232019; --ink:#ece4d2; --ink2:#b7ad97;
  --mute:#8c8474; --line:#33302a; --line2:#282520; --brass:#c9a86b; --brass2:#8b6a37;
  --up:#e2685c; --down:#7ea3dc; --teal:#5fb3aa;
  --upbg:rgba(226,104,92,.14); --downbg:rgba(126,163,220,.14);
  --brassbg:rgba(201,168,107,.13); --tealbg:rgba(95,179,170,.14);
}
[data-testid="stAppViewContainer"]{background:var(--paper);}
[data-testid="stSidebar"]{background:#181611;border-right:1px solid var(--line);}
[data-testid="stSidebar"] .block-container{padding-top:1.1rem;}
.block-container{padding-top:1.1rem;padding-bottom:3rem;max-width:1320px;}
h1,h2,h3,h4{letter-spacing:-.02em;color:var(--ink);}
hr{border-color:var(--line);}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-variant-numeric:tabular-nums;}

/* 브랜드 */
.brand{display:flex;gap:10px;align-items:center;margin:2px 0 14px;}
.brand .bk{width:34px;height:34px;border-radius:9px;background:linear-gradient(145deg,#c9a86b,#8b6a37);
  display:grid;place-items:center;font-size:17px;color:#1b1812;box-shadow:0 2px 8px rgba(0,0,0,.35);}
.brand .bt{font-size:15.5px;font-weight:700;letter-spacing:-.02em;color:var(--ink);line-height:1.15;}
.brand .bs{font-size:10.5px;color:var(--mute);letter-spacing:.06em;margin-top:1px;}

/* 페이지 헤드 */
.phead{display:flex;align-items:flex-end;gap:12px;flex-wrap:wrap;margin:0 0 14px;}
.phead h1{font-size:23px;margin:0;line-height:1.15;}
.phead .psub{font-size:12.5px;color:var(--mute);margin-bottom:2px;}
.phead .sp{flex:1;}
.tag{display:inline-flex;align-items:center;gap:5px;font-size:11px;color:var(--ink2);
  background:var(--card2);border:1px solid var(--line);border-radius:999px;padding:4px 10px;}
.tag b{color:var(--brass);font-weight:600;}

/* 지수 카드 */
.idx{background:linear-gradient(160deg,#201d17 0%,#191712 100%);border:1px solid var(--line);
  border-radius:14px;padding:14px 16px 12px;position:relative;overflow:hidden;}
.idx:before{content:"";position:absolute;inset:0 0 auto 0;height:2px;
  background:linear-gradient(90deg,var(--brass),transparent 70%);opacity:.8;}
.idx .ih{display:flex;justify-content:space-between;align-items:center;gap:8px;}
.idx .nm{font-size:13.5px;font-weight:600;color:var(--ink2);letter-spacing:.02em;}
.idx .val{font-size:27px;font-weight:700;margin:7px 0 1px;letter-spacing:-.02em;color:var(--ink);}
.idx .val em{font-size:13px;font-style:normal;font-weight:600;margin-left:8px;}
.idx .chg{font-size:12px;color:var(--mute);}
.idx .chips{display:flex;flex-wrap:wrap;gap:5px;margin-top:9px;}
.idx .chips span{font-size:10.5px;border-radius:6px;padding:2.5px 6px;border:1px solid var(--line2);color:var(--mute);}
.idx .chips span.on{color:var(--ink2);border-color:#3d382e;background:#221f18;}
.idx .foot{font-size:10.5px;color:var(--mute);margin-top:8px;display:flex;gap:10px;flex-wrap:wrap;}

/* 국면 배지 */
.phase{font-size:10.5px;font-weight:700;border-radius:999px;padding:3.5px 9px;letter-spacing:.02em;white-space:nowrap;}
.phase.strong{color:#f0b7b0;background:var(--upbg);border:1px solid rgba(226,104,92,.35);}
.phase.pressure{color:#e3c894;background:var(--brassbg);border:1px solid rgba(201,168,107,.35);}
.phase.correction{color:#c7c0b2;background:#242118;border:1px solid var(--line);}
.phase.rebound{color:#a9dbd4;background:var(--tealbg);border:1px solid rgba(95,179,170,.32);}
.phase.down,.phase.broken{color:#b8cdee;background:var(--downbg);border:1px solid rgba(126,163,220,.32);}
.phase.na{color:var(--mute);background:#201e19;border:1px solid var(--line);}

/* 단계 카드 */
.stage{display:flex;align-items:center;gap:8px;margin:0 0 2px;}
.stage .snum{width:19px;height:19px;border-radius:6px;background:var(--brass);color:#1b1812;
  font-size:11px;font-weight:800;display:grid;place-items:center;}
.stage b{font-size:14.5px;color:var(--ink);}
.stage i{font-style:normal;font-size:11px;color:var(--brass);letter-spacing:.04em;}
.stage .sd{font-size:10.5px;color:var(--mute);margin-left:2px;}
.stage-note{font-size:10.5px;color:var(--mute);margin:2px 0 0;}

/* 퍼널 */
.funnel{display:flex;align-items:stretch;gap:6px;flex-wrap:wrap;margin:2px 0 12px;}
.fstep{flex:1;min-width:92px;background:var(--card);border:1px solid var(--line);border-radius:10px;
  padding:8px 10px;position:relative;}
.fstep .fl{font-size:10px;color:var(--mute);letter-spacing:.05em;}
.fstep .fv{font-size:18px;font-weight:700;color:var(--ink);line-height:1.2;margin-top:1px;}
.fstep .fd{font-size:10px;color:var(--mute);}
.fstep.on{border-color:#4a4130;background:#201d17;}
.fstep.on .fv{color:var(--brass);}
.farrow{display:grid;place-items:center;color:#4d4636;font-size:15px;padding:0 1px;}

/* 점수 점 */
.dots{display:inline-flex;gap:4px;}
.dot{width:17px;height:17px;border-radius:5px;border:1px solid var(--line);color:#5b5445;
  font-size:9.5px;display:grid;place-items:center;background:#1b1915;}
.dot.on{background:var(--brass);border-color:var(--brass);color:#1b1812;font-weight:700;}

/* 차트북 헤더 */
.bkhead{display:flex;align-items:flex-end;gap:14px;flex-wrap:wrap;padding:2px 0 10px;border-bottom:1px solid var(--line);}
.bkhead h2{margin:0;font-size:22px;}
.bkhead .sub{font-size:11.5px;color:var(--mute);margin-top:3px;}
.bkhead .px{margin-left:auto;text-align:right;}
.bkhead .px b{font-size:24px;letter-spacing:-.02em;}
.bkhead .px span{font-size:13px;margin-left:7px;font-weight:600;}

/* 뉴스 */
.news{display:flex;flex-direction:column;gap:0;}
.news a,.news .ni{display:block;text-decoration:none;border-bottom:1px solid var(--line2);padding:8px 2px;}
.news a:hover{background:#1e1b16;}
.news .nt{font-size:12.8px;color:var(--ink);line-height:1.45;}
.news .nm2{font-size:10.5px;color:var(--mute);margin-top:3px;display:flex;gap:8px;align-items:center;}
.news .tg{font-size:9.5px;border-radius:4px;padding:1px 5px;border:1px solid var(--line);}
.news .tg.big{color:#e3c894;border-color:rgba(201,168,107,.4);background:var(--brassbg);}
.news .tg.glob{color:#a9dbd4;border-color:rgba(95,179,170,.4);background:var(--tealbg);}

/* 관심종목 버튼 영역 */
.wl{display:flex;flex-direction:column;gap:4px;}

/* 조합 카드 */
.combo{background:var(--card);border:1px solid var(--line);border-radius:11px;padding:11px 13px;}
.combo .ch{display:flex;gap:8px;align-items:center;}
.combo .ch b{font-size:13.5px;color:var(--ink);}
.combo .ch em{font-size:10.5px;color:var(--mute);font-style:normal;margin-left:auto;}
.combo .cs{font-size:11.5px;color:var(--ink2);margin-top:6px;line-height:1.5;}

/* 각주 */
.foot-note{font-size:10.5px;color:var(--mute);line-height:1.6;margin-top:16px;
  border-top:1px solid var(--line);padding-top:10px;}

/* 스트림릿 기본 요소 다듬기 */
div[data-testid="stVerticalBlockBorderWrapper"]{background:var(--card);}
div[data-testid="stMetric"]{background:transparent;}
.stButton button{border-radius:8px;}
.stDownloadButton button{border-radius:8px;}
div[data-testid="stTabs"] button{font-size:13px;}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ================================================================ 작은 도우미
def now_kst() -> datetime:
    return datetime.now(KST)


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            if pd.isna(v):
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
    elif s.endswith("%") or s.endswith("배") or s.endswith("원") or s.endswith("주"):
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def f_int(v, dash="—"):
    if v is None:
        return dash
    try:
        if pd.isna(v):
            return dash
    except Exception:
        pass
    return f"{v:,.0f}"


def f_pct(v, digits=2, sign=True):
    if v is None:
        return "—"
    try:
        if pd.isna(v):
            return "—"
    except Exception:
        pass
    return f"{v:+.{digits}f}%" if sign else f"{v:.{digits}f}%"


def pct_color(v):
    if v is None:
        return MUTE
    try:
        if pd.isna(v):
            return MUTE
    except Exception:
        pass
    return UP if v > 0 else (DOWN if v < 0 else MUTE)


def esc(s):
    return _html.escape(str(s if s is not None else ""))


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


def ema(vals, n):
    out = [None] * len(vals)
    k = 2.0 / (n + 1)
    prev = None
    for i, v in enumerate(vals):
        if i == n - 1:
            prev = sum(vals[:n]) / n
            out[i] = prev
        elif i > n - 1:
            prev = v * k + prev * (1 - k)
            out[i] = prev
    return out


def bars_frame(rows):
    """[[YYYYMMDD,o,h,l,c,v], ...] → DataFrame(d datetime, o h l c v)."""
    if not rows:
        return pd.DataFrame(columns=["d", "o", "h", "l", "c", "v"])
    df = pd.DataFrame(rows, columns=["d", "o", "h", "l", "c", "v"])
    df["d"] = pd.to_datetime(df["d"].astype(str), format="%Y%m%d", errors="coerce")
    for col in ("o", "h", "l", "c", "v"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["d", "c"]).reset_index(drop=True)


def market_phase(closes, vols):
    """지수 국면 6단계 — 원본과 같은 규칙."""
    n = len(closes)
    if n < 70:
        return {"k": "na", "label": "자료 부족", "dist": 0, "dd": None,
                "a20": False, "a50": False, "a150": False, "mom5": None}
    ma20 = ema(closes, 20)
    ma50 = sma(closes, 50)
    ma150 = sma(closes, 150)
    c = closes[-1]
    a20 = ma20[-1] is not None and c > ma20[-1]
    a50 = ma50[-1] is not None and c > ma50[-1]
    a150 = ma150[-1] is not None and c > ma150[-1]
    dist = 0
    for i in range(max(1, n - 15), n):
        pc = closes[i - 1]
        if pc and closes[i] < pc and vols[i] > vols[i - 1] and (closes[i] / pc - 1) <= -0.002:
            dist += 1
    hi = max(closes[-250:]) if n >= 250 else max(closes)
    dd = c / hi - 1
    mom5 = (c / closes[-6] - 1) if n > 6 and closes[-6] else 0
    low10 = min(closes[-10:])
    rebound = (mom5 >= 0.015 and c > low10 * 1.02) or (a20 and c / low10 - 1 >= 0.04)

    if a150 and a50 and a20 and dist <= 2 and dd > -0.05:
        k, label = "strong", "강한 상승"
    elif a150 and a50:
        k, label = "pressure", "상승 속 눌림"
    elif a150:
        k, label = "correction", "조정"
    elif rebound:
        k, label = "rebound", "반등 시도"
    elif dd <= -0.15 and (ma20[-1] or c) < (ma50[-1] or c):
        k, label = "down", "하락"
    else:
        k, label = "broken", "추세 이탈"
    return {"k": k, "label": label, "dist": dist, "dd": round(dd * 100, 2),
            "a20": bool(a20), "a50": bool(a50), "a150": bool(a150),
            "mom5": round(mom5 * 100, 2)}


def plot_layout(fig, height=320, legend=True):
    fig.update_layout(
        template="plotly_dark",
        height=height,
        margin=dict(l=6, r=6, t=26, b=6),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="system-ui, -apple-system, 'Malgun Gothic', sans-serif",
                  size=11.5, color=INK2),
        hovermode="x unified",
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0,
                    font=dict(size=10), bgcolor="rgba(0,0,0,0)"),
        dragmode=False,
    )
    fig.update_xaxes(gridcolor="rgba(255,255,255,.045)", zeroline=False,
                     showspikes=False, rangeslider_visible=False)
    fig.update_yaxes(gridcolor="rgba(255,255,255,.06)", zeroline=False)
    return fig


PLOT_CFG = {"displayModeBar": False, "scrollZoom": False, "doubleClick": False}


# ================================================================ 데이터
@st.cache_resource(show_spinner=False)
def load_bundle(path: str, mtime: float):
    raw = None
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                raw = json.load(f)
        else:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}

    stocks = raw.get("stocks") or []
    recs = []
    for s in stocks:
        dots = s.get("dots") or [0, 0, 0, 0, 0]
        ma = s.get("ma") or [None, None, None, None]
        recs.append({
            "code": str(s.get("c")), "name": s.get("n") or s.get("c"),
            "market": s.get("mk") or "", "sector": s.get("s") or "기타",
            "price": s.get("p"), "pct": s.get("pct"), "tval": s.get("tv"),
            "mcap": s.get("mcap") or 0,
            "ma20": ma[0], "ma50": ma[1], "ma150": ma[2], "ma200": ma[3],
            "c1": int(s.get("c1") or 0), "c1d": s.get("c1d"),
            "c2": int(s.get("c2") or 0), "c2x": s.get("c2x"),
            "c3": int(s.get("c3") or 0),
            "fok": int(s.get("fok") or 0), "ook": int(s.get("ook") or 0),
            "fs": s.get("fs") or 0, "os": s.get("os") or 0,
            "fsum": s.get("fsum") or 0, "osum": s.get("osum") or 0,
            "big": int(s.get("big") or 0), "glob": int(s.get("glob") or 0),
            "hot": int(s.get("hot") or 0),
            "rev": s.get("rev"), "op": s.get("op"), "turn": int(s.get("turn") or 0),
            "sc": s.get("sc") or 0,
            "d0": int(dots[0]) if len(dots) > 0 else 0,
            "d1": int(dots[1]) if len(dots) > 1 else 0,
            "d2": int(dots[2]) if len(dots) > 2 else 0,
            "d3": int(dots[3]) if len(dots) > 3 else 0,
            "d4": int(dots[4]) if len(dots) > 4 else 0,
            "bigt": s.get("bigt") or "", "globt": s.get("globt") or "",
        })
    df = pd.DataFrame(recs)
    if df.empty:
        return {"error": "스냅샷에 종목이 없습니다."}
    for col in ("price", "pct", "tval", "mcap", "ma20", "ma50", "ma150", "ma200",
                "c2x", "fsum", "osum", "rev", "op", "sc", "c1d"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.sort_values(["sc", "pct"], ascending=[False, False]).reset_index(drop=True)

    sec = pd.DataFrame(raw.get("sectors") or [])
    if not sec.empty:
        for col in ("avg", "up", "k"):
            sec[col] = pd.to_numeric(sec[col], errors="coerce")
        sec["hot"] = sec["hot"].astype(bool)
        sec = sec.sort_values("avg", ascending=False).reset_index(drop=True)

    indices = {}
    for sym, blk in (raw.get("indices") or {}).items():
        bdf = bars_frame(blk.get("bars") or [])
        if bdf.empty:
            continue
        indices[sym] = {"name": blk.get("name") or sym, "df": bdf,
                        "closes": bdf["c"].tolist(), "vols": bdf["v"].tolist()}

    bars = {c: bars_frame(v) for c, v in (raw.get("bars") or {}).items()}
    return {
        "snap": raw, "stocks": df,
        "by_code": {r["code"]: r for r in recs},
        "sectors": sec, "indices": indices, "bars": bars,
        "deal": raw.get("deal") or {}, "fin": raw.get("fin") or {},
        "news": raw.get("news") or {},
        "asof": raw.get("asof") or "", "generated": raw.get("generated") or 0,
        "universe": raw.get("universe") or len(df),
    }


def get_bundle():
    try:
        mtime = os.path.getmtime(SNAPSHOT)
    except OSError:
        return None
    b = load_bundle(SNAPSHOT, mtime)
    if b is not None and b.get("error"):
        st.error(f"스냅샷을 읽지 못했습니다: {b['error']}")
        return None
    return b


@st.cache_data(ttl=30, show_spinner=False)
def fetch_live(stock_codes: tuple, index_codes: tuple, nonce: int = 0):
    """네이버 실시간 시세 (주식·지수). nonce 는 새로고침용 캐시 무효화 키."""
    del nonce
    out = {}
    s = requests.Session()
    s.headers.update(HEADERS)
    jobs = [
        ("https://polling.finance.naver.com/api/realtime/domestic/stock/%s"
         % ",".join([c for c in stock_codes if c]), stock_codes),
        ("https://polling.finance.naver.com/api/realtime/domestic/index/%s"
         % ",".join([c for c in index_codes if c]), index_codes),
    ]
    for url, keys in jobs:
        if not keys:
            continue
        try:
            r = s.get(url, timeout=6)
            if r.status_code != 200:
                continue
            for d in (r.json().get("datas") or []):
                code = d.get("itemCode")
                if not code:
                    continue
                out[code] = {
                    "price": num(d.get("closePrice")),
                    "pct": num(d.get("fluctuationsRatio")),
                    "change": num(d.get("compareToPreviousClosePrice")),
                    "volume": d.get("accumulatedTradingVolume"),
                    "status": d.get("marketStatus"),
                    "at": d.get("localTradedAt"),
                }
        except Exception:
            continue
    return out


def fetch_bars_live(code: str, count: int = 300, nonce: int = 0):
    """fchart 일봉 — 스냅샷에 없는 종목의 차트·새로고침용."""
    del nonce
    url = ("https://fchart.stock.naver.com/sise.nhn?symbol=%s&timeframe=day&count=%d&requestType=0"
           % (code, count))
    r = requests.get(url, headers=HEADERS, timeout=6)
    if r.status_code != 200:
        raise RuntimeError("HTTP %s" % r.status_code)
    txt = r.content.decode("euc-kr", "ignore")
    rows = []
    for mm in re.finditer(r'data="([^"]+)"', txt):
        p = mm.group(1).split("|")
        if len(p) < 6:
            continue
        try:
            rows.append([int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])])
        except ValueError:
            continue
    if not rows:
        raise RuntimeError("no bars")
    rows.sort(key=lambda x: x[0])
    return bars_frame(rows[-count:])


@st.cache_data(ttl=600, show_spinner=False)
def fetch_detail_live(code: str, nonce: int = 0):
    """분기 실적 + 뉴스 — 스냅샷에 없거나 최신으로 보고 싶을 때."""
    del nonce
    out = {"fin": None, "news": []}
    s = requests.Session()
    s.headers.update(HEADERS)
    try:
        d = s.get("https://m.stock.naver.com/api/stock/%s/finance/quarter" % code, timeout=6).json()
        fi = d.get("financeInfo") or {}
        tl = fi.get("trTitleList") or []
        rows = {r.get("title"): (r.get("columns") or {}) for r in (fi.get("rowList") or [])}
        keys = [t.get("key") for t in tl]
        titles = {t.get("key"): t.get("title") for t in tl}

        def cell(title, k):
            return num((rows.get(title) or {}).get(k, {}).get("value"))

        out["fin"] = {
            "p": titles.get(keys[-1]) if keys else None,
            "k": keys, "t": [titles.get(k) for k in keys],
            "rows": [[t, [cell(t, k) for k in keys]]
                     for t in ("매출액", "영업이익", "당기순이익") if t in rows],
        }
    except Exception:
        pass
    try:
        d = s.get("https://m.stock.naver.com/api/news/stock/%s?pageSize=15&page=1" % code,
                  timeout=6).json()
        items = []
        if isinstance(d, list):
            for el in d:
                if isinstance(el, dict) and isinstance(el.get("items"), list):
                    items.extend(el["items"])
                elif isinstance(el, dict) and el.get("title"):
                    items.append(el)
        seen = set()
        for it in items:
            title = _html.unescape((it.get("title") or "").strip())
            if not title or title in seen:
                continue
            seen.add(title)
            out["news"].append({"t": title, "o": it.get("officeName"),
                                "dt": str(it.get("datetime") or "")[:12],
                                "u": it.get("mobileNewsUrl"), "b": False, "g": False})
            if len(out["news"]) >= 15:
                break
    except Exception:
        pass
    return out


# ================================================================ 사용자 상태
def load_user_state():
    try:
        with open(USER_STATE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_user_state():
    ss = st.session_state
    data = {"watch": ss.get("watch", []), "notes": ss.get("notes", {}),
            "combos": ss.get("combos", []), "memo": ss.get("memo", "")}
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = USER_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, USER_STATE)
    except Exception:
        pass


def init_state():
    ss = st.session_state
    u = load_user_state()
    ss.setdefault("nav", "시장")
    ss.setdefault("watch", u.get("watch") or [PIN_CODE])
    ss.setdefault("notes", u.get("notes") or {})
    ss.setdefault("combos", u.get("combos") or [])
    ss.setdefault("memo", u.get("memo") or "")
    ss.setdefault("F", default_filters())
    ss.setdefault("live", {})
    ss.setdefault("live_at", 0)
    ss.setdefault("live_nonce", 0)
    ss.setdefault("book_code", PIN_CODE)
    ss.setdefault("flash", None)
    ss.setdefault("bt", {})
    ss.setdefault("table_pick", None)
    ss.setdefault("detail_code", None)
    ss.setdefault("detail_dismissed", False)


def default_filters():
    return {"c": [], "cm": "or", "s": [], "sm": "or", "mat": [], "hot": False,
            "sec": [], "e": [], "q": "", "min": 0, "min_tval": 100, "min_mcap": 4000,
            "sort": "점수 높은 순", "n": 100}


def apply_pending():
    """위젯이 만들어진 뒤에는 값을 못 바꾸므로, 다음 실행 맨 앞에서 적용한다."""
    ss = st.session_state
    if "_pending_nav" in ss:
        ss["nav"] = ss.pop("_pending_nav")
    pf = ss.pop("_pending_filters", None)
    if pf is not None:
        ss["f_c"] = [C_INV[k] for k in pf.get("c", []) if k in C_INV]
        ss["f_s"] = [S_INV[k] for k in pf.get("s", []) if k in S_INV]
        ss["f_m"] = [M_INV[k] for k in pf.get("mat", []) if k in M_INV]
        ss["f_e"] = [E_INV[k] for k in pf.get("e", []) if k in E_INV]
        ss["f_cm"] = "AND" if pf.get("cm") == "and" else "OR"
        ss["f_sm"] = "AND" if pf.get("sm") == "and" else "OR"
        ss["f_hot"] = bool(pf.get("hot"))
        ss["f_sec"] = list(pf.get("sec", []))
        ss["f_q"] = pf.get("q", "")
        ss["f_min"] = int(pf.get("min", 0) or 0)
        ss["f_min_tval"] = int(pf.get("min_tval", 100) or 0)
        ss["f_min_mcap"] = int(pf.get("min_mcap", 4000) or 0)
        ss["f_sort"] = pf.get("sort") or "점수 높은 순"
        ss["F"] = dict(default_filters(), **pf)
    pc = ss.pop("_pending_code", None)
    if pc:
        ss["book_code"] = pc


def navigate(page: str, code: str | None = None, filters: dict | None = None):
    ss = st.session_state
    ss["_pending_nav"] = page
    if code:
        ss["_pending_code"] = code
    if filters is not None:
        ss["_pending_filters"] = filters
    st.rerun()


def flash(msg: str, kind: str = "ok"):
    st.session_state["flash"] = (kind, msg)


def show_flash():
    ss = st.session_state
    f = ss.get("flash")
    if not f:
        return
    kind, msg = f
    ss["flash"] = None
    if kind == "ok":
        st.success(msg)
    elif kind == "warn":
        st.warning(msg)
    else:
        st.info(msg)


# ================================================================ 필터 계산
def stage_masks(df: pd.DataFrame, F: dict):
    """차 → 수 → 재 → 시 → 실 순서로 누적 마스크. 반환: (masks, labels)."""
    masks = []
    m = pd.Series(True, index=df.index)
    masks.append(m.copy())  # 시작

    if F.get("c"):
        if F.get("cm") == "and":
            mm = pd.Series(True, index=df.index)
            for k in F["c"]:
                mm &= df[k] == 1
        else:
            mm = df[F["c"]].max(axis=1) == 1
        m &= mm
    masks.append(m.copy())

    if F.get("s"):
        if F.get("sm") == "and":
            mm = (df["fok"] == 1) & (df["ook"] == 1)
            if "f" in F["s"] and "o" not in F["s"]:
                mm = df["fok"] == 1
            if "o" in F["s"] and "f" not in F["s"]:
                mm = df["ook"] == 1
        else:
            mm = pd.Series(False, index=df.index)
            if "f" in F["s"]:
                mm |= df["fok"] == 1
            if "o" in F["s"]:
                mm |= df["ook"] == 1
        m &= mm
    masks.append(m.copy())

    if F.get("mat"):
        mm = pd.Series(False, index=df.index)
        if "big" in F["mat"]:
            mm |= df["big"] == 1
        if "glob" in F["mat"]:
            mm |= df["glob"] == 1
        m &= mm
    masks.append(m.copy())

    if F.get("hot"):
        m &= df["hot"] == 1
    if F.get("sec"):
        m &= df["sector"].isin(F["sec"])
    masks.append(m.copy())

    if F.get("e"):
        mm = pd.Series(False, index=df.index)
        if "rev" in F["e"]:
            mm |= df["rev"].fillna(-999) >= 10
        if "op" in F["e"]:
            mm |= df["op"].fillna(-999) >= 20
        if "turn" in F["e"]:
            mm |= df["turn"] == 1
        m &= mm
    masks.append(m.copy())
    return masks


def apply_filters(df: pd.DataFrame, F: dict):
    masks = stage_masks(df, F)
    m = masks[-1].copy()
    q = (F.get("q") or "").strip()
    if q:
        m &= df["name"].str.contains(q, case=False, na=False) | df["code"].str.contains(q, na=False)
    mn = int(F.get("min") or 0)
    if mn > 0:
        m &= df["sc"] >= mn
    mt = int(F.get("min_tval") or 0)
    if mt > 0:
        m &= df["tval"].fillna(0) >= mt
    mm_cap = int(F.get("min_mcap") or 0)
    if mm_cap > 0:
        m &= (df["mcap"].fillna(0) / 1e8) >= mm_cap
    out = df[m].copy()
    key, asc = SORTS.get(F.get("sort") or "점수 높은 순", SORTS["점수 높은 순"])
    cols = [k for k in key if k in out.columns]
    if cols:
        out = out.sort_values(cols, ascending=asc).reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))
    return out, [int(x.sum()) for x in masks]


def filter_summary(F: dict):
    parts = []
    short_c = {"c1": "강한 돌파", "c2": "신고가", "c3": "정배열"}
    if F.get("c"):
        parts.append("차 " + "+".join(short_c.get(k, k) for k in F["c"])
                     + (" (모두)" if F.get("cm") == "and" else ""))
    if F.get("s"):
        parts.append("수 " + "+".join("외국인" if k == "f" else "기관" for k in F["s"])
                     + (" (모두)" if F.get("sm") == "and" else ""))
    if F.get("mat"):
        parts.append("재 " + "+".join("1조" if k == "big" else "해외" for k in F["mat"]))
    if F.get("hot"):
        parts.append("시 단체 상승")
    if F.get("sec"):
        secs = F["sec"]
        parts.append("시 " + ", ".join(secs[:3]) + (" 외 %d" % (len(secs) - 3) if len(secs) > 3 else ""))
    if F.get("e"):
        parts.append("실 " + "+".join({"rev": "매출", "op": "영업익", "turn": "흑전"}[k] for k in F["e"]))
    if F.get("min"):
        parts.append("%d점↑" % int(F["min"]))
    if F.get("min_tval"):
        parts.append("거래대금 %s억↑" % f"{int(F['min_tval']):,}")
    if F.get("min_mcap"):
        parts.append("시총 %s억↑" % f"{int(F['min_mcap']):,}")
    if F.get("q"):
        parts.append("'%s'" % F["q"])
    return " · ".join(parts) if parts else "조건 없음 (전 종목)"


# ================================================================ 표시용 데이터
DOT_CHARS = ["차", "수", "재", "시", "실"]


def table_frame(df: pd.DataFrame):
    out = pd.DataFrame({
        "순위": df["rank"] if "rank" in df.columns else range(1, len(df) + 1),
        "종목명": df["name"], "코드": df["code"], "업종": df["sector"],
        "현재가": df["price"], "등락률": df["pct"], "점수": df["sc"],
        "차": df["d0"].map({1: "●", 0: ""}),
        "수": df["d1"].map({1: "●", 0: ""}),
        "재": df["d2"].map({1: "●", 0: ""}),
        "시": df["d3"].map({1: "●", 0: ""}),
        "실": df["d4"].map({1: "●", 0: ""}),
        "거래대금(억)": df["tval"], "시총(억)": (df["mcap"] / 1e8).round(0),
        "외국인5일(주)": df["fsum"],
        "매출YoY": df["rev"], "영업익YoY": df["op"], "전고점대비": df["c2x"],
    })
    return out


def style_table(df: pd.DataFrame):
    fmt = {
        "순위": "{:.0f}", "현재가": "{:,.0f}", "점수": "{:.0f}",
        "거래대금(억)": "{:,.1f}", "시총(억)": "{:,.0f}", "외국인5일(주)": "{:,.0f}",
        "매출YoY": "{:+.1f}", "영업익YoY": "{:+.1f}", "전고점대비": "{:+.1f}",
    }

    def _sign(v):
        try:
            if pd.isna(v):
                return f"color:{MUTE}"
        except Exception:
            return f"color:{MUTE}"
        return f"color:{UP};font-weight:600" if v > 0 else (
            f"color:{DOWN};font-weight:600" if v < 0 else f"color:{MUTE}")

    def _score(v):
        try:
            if pd.isna(v):
                return ""
        except Exception:
            return ""
        return f"color:{BRASS};font-weight:700" if v >= 3 else f"color:{INK2}"

    sty = df.style.format(fmt, na_rep="—")
    sty = sty.map(_sign, subset=["등락률", "매출YoY", "영업익YoY"])
    sty = sty.map(_score, subset=["점수"])
    sty = sty.set_properties(**{"font-size": "12px"})
    return sty


def youtube_cols():
    return ["순위", "종목명", "코드", "업종", "현재가", "등락률", "점수",
            "차", "수", "재", "시", "실", "거래대금(억)", "시총(억)", "외국인5일(주)",
            "매출YoY", "영업익YoY", "전고점대비"]


def export_frame(df: pd.DataFrame):
    yn = {1: "O", 0: ""}
    out = pd.DataFrame({
        "종목명": df["name"], "코드": df["code"], "시장": df["market"], "업종": df["sector"],
        "현재가": df["price"], "등락률(%)": df["pct"], "총점": df["sc"],
        "차트": df["d0"].map(yn), "수급": df["d1"].map(yn), "재료": df["d2"].map(yn),
        "시황": df["d3"].map(yn), "실적": df["d4"].map(yn),
        "외국인5일(주)": df["fsum"], "기관5일(주)": df["osum"],
        "매출YoY(%)": df["rev"], "영업이익YoY(%)": df["op"], "흑자전환": df["turn"].map(yn),
        "200일선돌파(일전)": df["c1d"], "전고점대비(%)": df["c2x"],
        "거래대금(억)": df["tval"], "시가총액(억)": (df["mcap"] / 1e8).round(0),
    })
    return out


def to_xlsx(df: pd.DataFrame, sheet="스크리너", meta=None) -> bytes:
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name=sheet)
        ws = w.sheets[sheet]
        head_fill = PatternFill("solid", fgColor="8B6A37")
        head_font = Font(bold=True, color="FFF8EC", size=10)
        for cell in ws[1]:
            cell.fill = head_fill
            cell.font = head_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, col in enumerate(df.columns, start=1):
            try:
                width = max(len(str(col)), *(len(str(v)) for v in df[col].head(200).tolist()))
            except Exception:
                width = 12
            ws.column_dimensions[get_column_letter(i)].width = min(34, max(9, width + 2))
        if meta:
            ws2 = w.book.create_sheet("기준")
            ws2.append(["항목", "값"])
            for k, v in meta.items():
                ws2.append([k, v])
            for cell in ws2[1]:
                cell.fill = head_fill
                cell.font = head_font
            ws2.column_dimensions["A"].width = 18
            ws2.column_dimensions["B"].width = 46
        w.book.properties.creator = "나만의 추세추종 서재"
    return bio.getvalue()


# ================================================================ 차트
def index_chart(bundle, syms, period, compare=False):
    p = {"3M": 63, "6M": 126, "1Y": 260}[period]
    fig = go.Figure()
    shades = {syms[0]: BRASS, (syms[1] if len(syms) > 1 else ""): TEAL}
    for sym in syms:
        blk = bundle["indices"].get(sym)
        if not blk:
            continue
        df = blk["df"]
        cl = df["c"].tolist()
        n0 = max(0, len(df) - p)
        x = df["d"].iloc[n0:]
        base = cl[n0] if cl[n0] else 1
        y = [v / base * 100 for v in cl[n0:]] if compare else cl[n0:]
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", name=blk["name"],
                                 line=dict(color=shades.get(sym, BRASS), width=2.1),
                                 hovertemplate="%{y:,.2f}<extra>" + blk["name"] + "</extra>"))
        if len(syms) == 1:
            for n, nm, col in ((20, "20EMA", BRASS), (50, "50SMA", TEAL),
                               (150, "150SMA", MUTE), (200, "200SMA", "#7c7464")):
                series = ema(cl, n) if n == 20 else sma(cl, n)
                ys = series[n0:]
                if any(v is not None for v in ys):
                    fig.add_trace(go.Scatter(x=x, y=ys, mode="lines", name=nm,
                                             line=dict(color=col, width=1.05, dash="dot" if n >= 150 else "solid"),
                                             hovertemplate="%{y:,.2f}<extra>" + nm + "</extra>"))
    fig.update_layout(yaxis=dict(side="right"))
    if compare:
        fig.add_hline(y=100, line_dash="dot", line_color="#5a5344", line_width=1)
    return plot_layout(fig, height=330)


def sector_chart(sec: pd.DataFrame, top_n=16):
    d = sec.head(top_n).iloc[::-1]
    colors = [UP if (v or 0) > 0 else (DOWN if (v or 0) < 0 else MUTE) for v in d["avg"]]
    fig = go.Figure(go.Bar(
        x=d["avg"], y=d["n"], orientation="h",
        marker=dict(color=colors, opacity=.85,
                    line=dict(color=[BRASS if h else "rgba(0,0,0,0)" for h in d["hot"]], width=1.4)),
        text=[f"{v:+.2f}%" if pd.notna(v) else "" for v in d["avg"]],
        textposition="outside", textfont=dict(size=10, color=INK2),
        hovertemplate="%{y}<br>평균 %{x:+.2f}%<extra></extra>",
    ))
    fig.update_layout(xaxis=dict(title=None, ticksuffix="%"))
    return plot_layout(fig, height=max(240, 24 * len(d) + 40), legend=False)


def score_chart(df: pd.DataFrame):
    dist = df["sc"].value_counts().reindex(range(0, 6), fill_value=0).sort_index()
    colors = [BRASS if i >= 3 else "#3a352b" for i in dist.index]
    fig = go.Figure(go.Bar(
        x=[f"{i}점" for i in dist.index], y=dist.values,
        marker=dict(color=colors, line=dict(color="rgba(0,0,0,0)")),
        text=dist.values, textposition="outside", textfont=dict(size=10.5, color=INK2),
        hovertemplate="%{x} · %{y}종목<extra></extra>",
    ))
    fig.update_layout(yaxis=dict(visible=False))
    return plot_layout(fig, height=210, legend=False)


def stock_chart(bdf: pd.DataFrame, period="6M", code=""):
    if bdf is None or bdf.empty:
        return None
    p = {"3M": 63, "6M": 126, "1Y": 260}[period]
    d = bdf.iloc[-p:] if p < len(bdf) else bdf
    cl = bdf["c"].tolist()
    n0 = len(bdf) - len(d)
    ma = {20: ema(cl, 20), 50: sma(cl, 50), 150: sma(cl, 150), 200: sma(cl, 200)}
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.02,
                        row_heights=[0.76, 0.24])
    fig.add_trace(go.Candlestick(
        x=d["d"], open=d["o"], high=d["h"], low=d["l"], close=d["c"],
        name="일봉", increasing_line_color=UP, increasing_fillcolor=UP,
        decreasing_line_color=DOWN, decreasing_fillcolor=DOWN,
        line=dict(width=1), whiskerwidth=0, showlegend=False,
        hovertext=[f"{x:,.0f}" for x in d["c"]],
    ), row=1, col=1)
    for n, col, width in ((20, BRASS, 1.1), (50, TEAL, 1.1), (150, MUTE, 1.0), (200, "#8d8270", 1.0)):
        ys = ma[n][n0:]
        if any(v is not None for v in ys):
            fig.add_trace(go.Scatter(x=d["d"], y=ys, mode="lines", name=f"{n}일선",
                                     line=dict(color=col, width=width),
                                     hovertemplate="%{y:,.0f}<extra>" + f"{n}일선" + "</extra>"),
                          row=1, col=1)
    vcol = [UP if c >= o else DOWN for o, c in zip(d["o"], d["c"])]
    fig.add_trace(go.Bar(x=d["d"], y=d["v"], name="거래량",
                         marker=dict(color=vcol, opacity=.35), showlegend=False,
                         hovertemplate="%{y:,.0f}주<extra></extra>"), row=2, col=1)
    fig.update_layout(xaxis_rangeslider_visible=False)
    fig.update_yaxes(gridcolor="rgba(255,255,255,.06)", row=1, col=1)
    fig.update_yaxes(gridcolor="rgba(255,255,255,.04)", row=2, col=1)
    plot_layout(fig, height=430)
    fig.update_layout(hovermode="x unified", margin=dict(l=6, r=6, t=24, b=4))
    return fig


def supply_chart(deal_rows):
    if not deal_rows:
        return None
    d = pd.DataFrame(deal_rows, columns=["d", "f", "o"]).tail(5)
    labels = [str(x)[5:].replace("-", "/") for x in d["d"]]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=labels, y=d["f"], name="외국인",
                         marker_color=[UP if v > 0 else DOWN for v in d["f"]],
                         hovertemplate="%{x}<br>%{y:,.0f}주<extra>외국인</extra>"))
    fig.add_trace(go.Bar(x=labels, y=d["o"], name="기관",
                         marker_color=[TEAL if v > 0 else "#41566e" for v in d["o"]],
                         hovertemplate="%{x}<br>%{y:,.0f}주<extra>기관</extra>"))
    fig.update_layout(barmode="relative", yaxis=dict(tickformat="~s"))
    return plot_layout(fig, height=210)


def backtest_chart(rows):
    labels = [r["l"] for r in rows]
    avgs = [r["avg"] if r["avg"] is not None else 0 for r in rows]
    colors = [UP if v > 0 else DOWN for v in avgs]
    fig = go.Figure(go.Bar(
        x=avgs, y=labels, orientation="h",
        marker_color=colors, opacity=.85,
        text=[f"{v:+.2f}% · 승률 {r['win']:.0f}%" if r["avg"] is not None else "—"
              for v, r in zip(avgs, rows)],
        textposition="outside", textfont=dict(size=10.5, color=INK2),
        hovertemplate="%{y}<br>평균 %{x:+.2f}%<extra></extra>",
    ))
    fig.update_layout(xaxis=dict(ticksuffix="%"))
    return plot_layout(fig, height=250, legend=False)


# ================================================================ 사이드바
def sidebar(bundle):
    ss = st.session_state
    with st.sidebar:
        st.markdown(
            '<div class="brand"><div class="bk">📚</div><div>'
            '<div class="bt">나만의 추세추종 서재</div>'
            '<div class="bs">차 · 수 · 재 · 시 · 실</div></div></div>',
            unsafe_allow_html=True)

        st.radio("이동", NAV, key="nav", format_func=lambda x: f"{NAV_ICON[x]}  {x}",
                 label_visibility="collapsed")

        st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)

        asof = bundle.get("asof") or "—"
        gen = bundle.get("generated") or 0
        gen_txt = datetime.fromtimestamp(gen, KST).strftime("%m.%d %H:%M") if gen else "—"
        live_at = ss.get("live_at") or 0
        live_txt = datetime.fromtimestamp(live_at, KST).strftime("%H:%M:%S") if live_at else "—"
        st.markdown(
            f'<div class="combo" style="padding:10px 12px">'
            f'<div class="ch"><b>데이터</b><em>전종목 스캔</em></div>'
            f'<div class="cs">기준일 <b class="mono" style="color:{BRASS}">{esc(asof)}</b> · '
            f'{f_int(len(bundle["stocks"]))}종목<br>'
            f'스캔 {esc(gen_txt)} · 실시간 {esc(live_txt)}</div></div>',
            unsafe_allow_html=True)

        if st.button("🔄 실시간 새로고침", width="stretch",
                     help="지수·관심종목·상위 종목의 현재가를 네이버에서 다시 받아옵니다."):
            do_live_refresh(bundle)

        st.markdown(
            '<div style="font-size:10px;color:#8c8474;line-height:1.55;margin-top:10px">'
            '평일 장 마감 뒤 GitHub Actions가 전종목을 다시 스캔합니다.<br>'
            '차트·수급·실적은 네이버 증권 공개 데이터 기준입니다.</div>',
            unsafe_allow_html=True)


def do_live_refresh(bundle):
    ss = st.session_state
    if time.time() - (ss.get("live_at") or 0) < REFRESH_MIN_GAP:
        flash("방금 새로고침했습니다. 20초 뒤에 다시 시도해 주세요.", "info")
        return
    df = bundle["stocks"]
    codes = [PIN_CODE] + [c for c in ss.get("watch", []) if c != PIN_CODE]
    codes += df.head(20)["code"].tolist()
    if ss.get("book_code"):
        codes.append(ss["book_code"])
    codes = list(dict.fromkeys([c for c in codes if c]))[:70]
    ss["live_nonce"] = (ss.get("live_nonce") or 0) + 1
    with st.spinner("실시간 시세를 받아오는 중…"):
        try:
            live = fetch_live(tuple(codes), ("KOSPI", "KOSDAQ"), ss["live_nonce"])
        except Exception as e:  # noqa: BLE001
            live = {}
            flash(f"실시간 시세를 받지 못했습니다: {e}", "warn")
    if live:
        ss["live"] = live
        ss["live_at"] = time.time()
        n = len([c for c in live if c not in ("KOSPI", "KOSDAQ")])
        flash(f"실시간 시세 {n}종목·지수 2개를 반영했습니다.", "ok")
        st.rerun()
    elif not ss.get("flash"):
        flash("지금은 실시간 시세를 받을 수 없습니다. 잠시 뒤 다시 시도해 주세요.", "warn")


def live_line(bundle):
    ss = st.session_state
    live = ss.get("live") or {}
    if not live:
        return
    df = bundle["stocks"]
    picks = []
    for c in list(dict.fromkeys([PIN_CODE] + list(ss.get("watch", [])[:6])
                                + df.head(4)["code"].tolist())):
        if c in live and live[c].get("price"):
            nm = df.loc[df["code"] == c, "name"]
            name = nm.iloc[0] if len(nm) else c
            picks.append((name, live[c]))
    if not picks:
        return
    cells = "".join(
        f'<span style="display:inline-flex;gap:6px;align-items:baseline;margin-right:14px">'
        f'<b style="color:{INK2};font-weight:600">{esc(n)}</b>'
        f'<span class="mono" style="color:{INK}">{f_int(v.get("price"))}</span>'
        f'<span class="mono" style="color:{pct_color(v.get("pct"))}">{f_pct(v.get("pct"))}</span></span>'
        for n, v in picks[:8])
    at = datetime.fromtimestamp(ss.get("live_at") or 0, KST).strftime("%H:%M:%S")
    st.markdown(
        f'<div class="tag" style="width:100%;justify-content:flex-start;flex-wrap:wrap;gap:10px;'
        f'padding:7px 12px;margin-bottom:12px"><span style="color:{TEAL}">⚡ 실시간</span>'
        f'{cells}<span style="margin-left:auto;color:{MUTE}">{at}</span></div>',
        unsafe_allow_html=True)


# ================================================================ 1. 시장
def page_market(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    live = ss.get("live") or {}

    hot_cnt = int((bundle["sectors"]["hot"].sum() if not bundle["sectors"].empty else 0))
    strong = sum(1 for s in ("KOSPI", "KOSDAQ")
                 if bundle["indices"].get(s) and
                 market_phase(bundle["indices"][s]["closes"], bundle["indices"][s]["vols"])["k"] == "strong")
    st.markdown(
        f'<div class="phead"><h1>시장 상황</h1>'
        f'<span class="psub">20EMA·50·150선 위치, 분산일, 고점 낙폭으로 국면을 읽습니다</span>'
        f'<span class="sp"></span>'
        f'<span class="tag">기준일 <b>{esc(bundle.get("asof"))}</b></span>'
        f'<span class="tag">3점 이상 <b>{int((df["sc"] >= 3).sum())}</b>종목</span>'
        f'<span class="tag">단체 상승 <b>{hot_cnt}</b>업종</span></div>',
        unsafe_allow_html=True)

    live_line(bundle)

    cols = st.columns(2, gap="small")
    for i, sym in enumerate(("KOSPI", "KOSDAQ")):
        with cols[i]:
            render_index_card(bundle, sym, live.get(sym))

    st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
    c1, c2 = st.columns([1.6, 1])
    with c1:
        t1, t2, t3 = st.columns([1.35, 1.6, 1.45])
        with t1:
            which = st.segmented_control("지수", ["코스피", "코스닥"], default="코스피",
                                         key="m_which", label_visibility="collapsed")
        with t2:
            period = st.segmented_control("기간", ["3M", "6M", "1Y"], default="6M",
                                          key="m_period", label_visibility="collapsed")
        with t3:
            compare = st.toggle("둘 다 비교", key="m_compare")
        one = "KOSDAQ" if (which or "코스피") == "코스닥" else "KOSPI"
        syms = ("KOSPI", "KOSDAQ") if compare else (one,)
        st.plotly_chart(index_chart(bundle, syms, period or "6M", compare),
                        width="stretch", config=PLOT_CFG, key="m_idx_chart")
        st.caption("굵은 선 20EMA · 50일선 · 점선 150/200일선. ‘둘 다 비교’는 기간 첫날을 100으로 맞춥니다.")
    with c2:
        st.markdown(
            f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:2px 0 2px">'
            f'차·수·재·시·실 점수 분포</div>', unsafe_allow_html=True)
        st.plotly_chart(score_chart(df), width="stretch", config=PLOT_CFG, key="m_score_chart")
        n3 = int((df["sc"] >= 3).sum())
        n5 = int((df["sc"] >= 5).sum())
        st.markdown(
            f'<div style="font-size:11px;color:{MUTE};margin-top:-6px">'
            f'3점 이상 <b style="color:{BRASS}">{n3}</b>종목 · 5점 만점 <b style="color:{BRASS}">{n5}</b>종목<br>'
            f'스크리너에서 조건을 하나씩 더해 좁혀 보세요.</div>', unsafe_allow_html=True)

    st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)

    # ---- 업종 시황
    sec = bundle["sectors"]
    st.markdown(
        f'<div class="phead" style="margin-bottom:6px"><h1 style="font-size:17px">업종 시황</h1>'
        f'<span class="psub">등락률과 상승 종목 비율 — 테두리가 강조된 업종이 ‘단체 상승’</span></div>',
        unsafe_allow_html=True)
    if sec.empty:
        st.info("업종 시황 자료가 없습니다.")
        return

    hot = sec[sec["hot"]].head(8)
    if not hot.empty:
        st.markdown(f'<div style="font-size:11px;color:{MUTE};margin-bottom:5px">단체 상승 업종 — 누르면 그 업종으로 스크리너가 열립니다</div>',
                    unsafe_allow_html=True)
        hcols = st.columns(min(4, len(hot)))
        for i, row in hot.reset_index(drop=True).iterrows():
            with hcols[i % len(hcols)]:
                if st.button(f"▲ {row['n']}  {row['avg']:+.2f}%", key=f"hotsec_{i}",
                             width="stretch"):
                    F = dict(default_filters(), sec=[row["n"]], sort="점수 높은 순")
                    navigate("스크리너", filters=F)

    cc1, cc2 = st.columns([1.05, 1.35])
    with cc1:
        st.plotly_chart(sector_chart(sec), width="stretch", config=PLOT_CFG, key="m_sector_chart")
    with cc2:
        show = sec.copy()
        show["단체"] = show["hot"].map({True: "▲", False: ""})
        show = show.rename(columns={"n": "업종", "avg": "등락률", "up": "상승비율", "k": "종목수"})
        show = show[["업종", "등락률", "상승비율", "종목수", "단체"]]
        sty = show.style.format({"등락률": "{:+.2f}%", "상승비율": "{:.0f}%", "종목수": "{:.0f}"}, na_rep="—")
        sty = sty.map(lambda v: f"color:{UP};font-weight:600" if v > 0 else (
            f"color:{DOWN};font-weight:600" if v < 0 else f"color:{MUTE}"), subset=["등락률"])
        ev = st.dataframe(sty, width="stretch", height=376, hide_index=True,
                          on_select="rerun", selection_mode="single-row", key="m_sec_table")
        picked = None
        try:
            rows = ev.selection.rows
            if rows:
                picked = show.iloc[rows[0]]["업종"]
        except Exception:
            picked = None
        if picked:
            if st.button(f"‘{picked}’ 업종으로 스크리너 열기", width="stretch", type="primary"):
                navigate("스크리너", filters=dict(default_filters(), sec=[picked]))

    with st.expander("국면 6단계 판정 기준", expanded=False):
        st.markdown(
            "- **강한 상승** — 20EMA·50·150선 위, 분산일 2일 이하, 1년 고점 대비 5% 이내\n"
            "- **상승 속 눌림** — 50·150선은 위, 단기 조정으로 20EMA 아래거나 분산일 증가\n"
            "- **조정** — 150선은 지키지만 50선 아래\n"
            "- **반등 시도** — 150선 아래지만 20EMA 회복 + 10일 저점에서 4% 이상 반등\n"
            "- **하락** — 50·150선 아래 + 1년 고점 대비 15% 이상 하락\n"
            "- **추세 이탈** — 150선 아래로 내려와 중기 추세가 꺾임\n\n"
            "분산일은 최근 15거래일 중 지수가 전일보다 0.2% 이상 빠지면서 거래량이 늘어난 날의 수입니다.")


def render_index_card(bundle, sym, live):
    blk = bundle["indices"].get(sym)
    if not blk:
        st.markdown('<div class="idx"><div class="ih"><span class="nm">%s</span></div>'
                    '<div class="chg">자료 없음</div></div>' % sym, unsafe_allow_html=True)
        return
    closes = blk["closes"]
    vols = blk["vols"]
    ph = market_phase(closes, vols)
    price = closes[-1]
    pct = (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 else 0
    chg = closes[-1] - closes[-2] if len(closes) > 1 else 0
    live_tag = ""
    if live and live.get("price"):
        price = live["price"]
        if live.get("pct") is not None:
            pct = live["pct"]
        if live.get("change") is not None:
            chg = live["change"]
        live_tag = f'<span style="color:{TEAL};font-size:10px">⚡</span>'
    cls = "on" if ph["a20"] else ""
    chips = [
        (f'20EMA {"위" if ph["a20"] else "아래"}', ph["a20"]),
        (f'50선 {"위" if ph["a50"] else "아래"}', ph["a50"]),
        (f'150선 {"위" if ph["a150"] else "아래"}', ph["a150"]),
    ]
    chip_html = "".join(f'<span class="{"on" if on else ""}">{esc(t)}</span>' for t, on in chips)
    dd = ph["dd"]
    dd_txt = f"{dd:+.1f}%" if dd is not None else "—"
    st.markdown(
        f'<div class="idx">'
        f'<div class="ih"><span class="nm">{esc(blk["name"])}</span>'
        f'<span class="phase {ph["k"]}">{esc(ph["label"])}</span></div>'
        f'<div class="val">{price:,.2f} {live_tag}'
        f'<em style="color:{pct_color(pct)}">{f_pct(pct)}</em></div>'
        f'<div class="chg">{esc(str(blk["df"]["d"].iloc[-1].date()))} 기준 · '
        f'전일 대비 <span class="mono" style="color:{pct_color(chg)}">{chg:+,.2f}</span></div>'
        f'<div class="chips">{chip_html}'
        f'<span>분산일 {ph["dist"]}일</span>'
        f'<span>1년 고점대비 {dd_txt}</span></div>'
        f'<div class="foot"><span>5일 모멘텀 {"+" if (ph["mom5"] or 0) >= 0 else ""}{ph["mom5"] if ph["mom5"] is not None else "—"}%</span></div>'
        f'</div>', unsafe_allow_html=True)


# ================================================================ 2. 스크리너
def sync_filters_from_widgets():
    ss = st.session_state
    F = dict(ss.get("F") or default_filters())
    F["c"] = [C_OPTS[x] for x in ss.get("f_c", []) if x in C_OPTS]
    F["s"] = [S_OPTS[x] for x in ss.get("f_s", []) if x in S_OPTS]
    F["mat"] = [M_OPTS[x] for x in ss.get("f_m", []) if x in M_OPTS]
    F["e"] = [E_OPTS[x] for x in ss.get("f_e", []) if x in E_OPTS]
    F["cm"] = "and" if ss.get("f_cm") == "AND" else "or"
    F["sm"] = "and" if ss.get("f_sm") == "AND" else "or"
    F["hot"] = bool(ss.get("f_hot"))
    F["sec"] = list(ss.get("f_sec") or [])
    F["q"] = ss.get("f_q", "")
    F["min"] = int(ss.get("f_min") or 0)
    F["min_tval"] = int(ss.get("f_min_tval") or 0)
    F["min_mcap"] = int(ss.get("f_min_mcap") or 0)
    F["sort"] = ss.get("f_sort") or "점수 높은 순"
    F["n"] = int(ss.get("f_n") or 100)
    ss["F"] = F
    return F


def page_screener(bundle):
    ss = st.session_state
    df = bundle["stocks"]

    # 위젯 기본값 — 세션에 없을 때만 F에서 채운다
    F0 = ss.get("F") or default_filters()
    if "f_c" not in ss:
        ss["f_c"] = [C_INV[k] for k in F0["c"] if k in C_INV]
        ss["f_s"] = [S_INV[k] for k in F0["s"] if k in S_INV]
        ss["f_m"] = [M_INV[k] for k in F0["mat"] if k in M_INV]
        ss["f_e"] = [E_INV[k] for k in F0["e"] if k in E_INV]
        ss["f_cm"] = "AND" if F0["cm"] == "and" else "OR"
        ss["f_sm"] = "AND" if F0["sm"] == "and" else "OR"
        ss["f_hot"] = bool(F0["hot"])
        ss["f_sec"] = list(F0["sec"])
        ss["f_q"] = F0["q"]
        ss["f_min"] = int(F0["min"])
        ss["f_min_tval"] = int(F0.get("min_tval", 100) or 0)
        ss["f_min_mcap"] = int(F0.get("min_mcap", 4000) or 0)
        ss["f_sort"] = F0["sort"]
        ss["f_n"] = int(F0["n"])

    st.markdown(
        f'<div class="phead"><h1>스크리너</h1>'
        f'<span class="psub">차 → 수 → 재 → 시 → 실, 위에서부터 한 단계씩 거릅니다</span>'
        f'<span class="sp"></span>'
        f'<span class="tag">기준일 <b>{esc(bundle.get("asof"))}</b></span>'
        f'<span class="tag">전체 <b>{f_int(len(df))}</b>종목</span></div>',
        unsafe_allow_html=True)

    live_line(bundle)

    with st.container(border=True):
        st.markdown(
            f'<div style="font-size:12px;color:{INK2};margin-bottom:6px">'
            f'<b style="color:{BRASS}">조건</b> · 원하는 단계만 골라도 됩니다. 왼쪽부터 순서대로 좁혀집니다.</div>',
            unsafe_allow_html=True)

        # 1) 차
        hc, mc = st.columns([4.6, 1.15])
        with hc:
            st.markdown('<div class="stage"><span class="snum">1</span><b>차</b><i>차트</i>'
                        '<span class="sd">200일선 돌파 · 신고가 · 정배열</span></div>',
                        unsafe_allow_html=True)
        with mc:
            cm = st.segmented_control("차트 조합", ["OR", "AND"], key="f_cm",
                                      label_visibility="collapsed",
                                      help="OR = 고른 조건 중 하나, AND = 모두")
        st.pills("차트 조건", list(C_OPTS.keys()), selection_mode="multi", key="f_c",
                 label_visibility="collapsed")

        # 2) 수
        hc, mc = st.columns([4.6, 1.15])
        with hc:
            st.markdown('<div class="stage"><span class="snum">2</span><b>수</b><i>수급</i>'
                        '<span class="sd">최근 5거래일 누적 순매수 + 3일 연속 또는 5일 중 4일</span></div>',
                        unsafe_allow_html=True)
        with mc:
            sm = st.segmented_control("수급 조합", ["OR", "AND"], key="f_sm",
                                      label_visibility="collapsed")
        st.pills("수급 조건", list(S_OPTS.keys()), selection_mode="multi", key="f_s",
                 label_visibility="collapsed")

        # 3) 재
        st.markdown('<div class="stage"><span class="snum">3</span><b>재</b><i>재료</i>'
                    '<span class="sd">제목에 종목명이 있는 뉴스만 인정</span></div>',
                    unsafe_allow_html=True)
        st.pills("재료 조건", list(M_OPTS.keys()), selection_mode="multi", key="f_m",
                 label_visibility="collapsed")

        # 4) 시
        st.markdown('<div class="stage"><span class="snum">4</span><b>시</b><i>시황</i>'
                    '<span class="sd">업종·테마 단체 상승</span></div>',
                    unsafe_allow_html=True)
        sec_names = bundle["sectors"]["n"].dropna().tolist() if not bundle["sectors"].empty else []
        s1, s2 = st.columns([1, 2.6])
        with s1:
            st.toggle("단체 상승 업종만", key="f_hot")
        with s2:
            st.multiselect("업종", sec_names, key="f_sec", label_visibility="collapsed",
                           placeholder="업종 직접 고르기 (비우면 전체)")

        # 5) 실
        st.markdown('<div class="stage"><span class="snum">5</span><b>실</b><i>실적</i>'
                    '<span class="sd">분기 매출·영업이익 YoY, 흑자전환</span></div>',
                    unsafe_allow_html=True)
        st.pills("실적 조건", list(E_OPTS.keys()), selection_mode="multi", key="f_e",
                 label_visibility="collapsed")

        st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
        q1, q2, q3, q4 = st.columns([1.7, 1.2, 1, 0.8])
        with q1:
            st.text_input("검색", key="f_q", placeholder="종목명·코드 (예: 큐리옥스, 445680)",
                          label_visibility="collapsed")
        with q2:
            st.selectbox("정렬", list(SORTS.keys()), key="f_sort", label_visibility="collapsed")
        with q3:
            st.selectbox("최소 점수", [0, 1, 2, 3, 4, 5], key="f_min",
                         format_func=lambda v: "점수 전체" if v == 0 else f"{v}점 이상",
                         label_visibility="collapsed")
        with q4:
            if st.button("초기화", width="stretch"):
                ss["F"] = default_filters()
                ss["_pending_filters"] = default_filters()
                st.rerun()

        m1, m2 = st.columns(2)
        with m1:
            st.selectbox("최소 거래대금", [0, 50, 100, 300, 500, 1000], key="f_min_tval",
                         format_func=lambda v: "거래대금 전체" if v == 0 else f"거래대금 {v:,}억↑",
                         label_visibility="collapsed")
        with m2:
            st.selectbox("최소 시가총액", [0, 1000, 2000, 4000, 5000, 10000], key="f_min_mcap",
                         format_func=lambda v: "시총 전체" if v == 0 else f"시총 {v:,}억↑",
                         label_visibility="collapsed")

    F = sync_filters_from_widgets()
    res, counts = apply_filters(df, F)

    # 퍼널
    labels = [("시작", len(df)), ("차", counts[1]), ("수", counts[2]), ("재", counts[3]),
              ("시", counts[4]), ("실", counts[5])]
    fun = []
    prev = None
    for i, (lab, n) in enumerate(labels):
        delta = "" if prev is None else (f"−{prev - n:,}" if prev - n > 0 else "—")
        on = " on" if 0 < i and n != len(df) else ""
        fun.append(f'<div class="fstep{on}"><div class="fl">{lab}</div>'
                   f'<div class="fv mono">{n:,}</div><div class="fd">{delta}</div></div>')
        prev = n
    st.markdown('<div class="funnel">' + '<div class="farrow">›</div>'.join(fun) + "</div>",
                unsafe_allow_html=True)

    st.markdown(
        f'<div style="font-size:11.5px;color:{MUTE};margin:-4px 0 8px">'
        f'<b style="color:{INK2}">{esc(filter_summary(F))}</b> · '
        f'<b style="color:{BRASS}">{len(res):,}</b>종목 통과</div>',
        unsafe_allow_html=True)

    tab1, tab2, tab3 = st.tabs(["오늘의 결과", "차트 조건 백테스트", "조합 히스토리"])
    with tab1:
        render_results(bundle, res, F)
    with tab2:
        render_backtest(bundle)
    with tab3:
        render_combos(bundle, res, F)



# ================================================================ 종목 상세(공용)
def condition_tags(row):
    """차·수·재·시·실 충족 여부를 배지로."""
    if not row:
        return ""

    def tag(on, text, color=BRASS):
        if on:
            style = (f"color:{color};border-color:rgba(201,168,107,.45);"
                     f"background:rgba(201,168,107,.12)")
            mark = "✓"
        else:
            style = f"color:{MUTE};border-color:{LINE};background:transparent"
            mark = "·"
        return f'<span class="tag" style="{style}">{mark} {text}</span>'

    c = []
    if row.get("c1"):
        c.append("200일선 돌파" + (f" D-{int(row['c1d'])}" if row.get("c1d") is not None else ""))
    if row.get("c2"):
        c.append("신고가 " + (f"{row['c2x']:+.1f}%" if row.get("c2x") is not None else "근접"))
    if row.get("c3"):
        c.append("정배열")
    s_ = []
    if row.get("fok"):
        s_.append("외국인 " + ("3일 연속" if (row.get("fs") or 0) >= 3 else "5일 중 4일+"))
    if row.get("ook"):
        s_.append("기관 " + ("3일 연속" if (row.get("os") or 0) >= 3 else "5일 중 4일+"))
    m = []
    if row.get("big"):
        m.append("1조 이상 투자·수주")
    if row.get("glob"):
        m.append("해외 대기업 수주·언급")
    e = []
    if row.get("rev") is not None:
        e.append(f"매출 {row['rev']:+.1f}%")
    if row.get("op") is not None:
        e.append(f"영업익 {row['op']:+.1f}%")
    if row.get("turn"):
        e.append("흑자전환")
    hot = bool(row.get("hot"))
    return " ".join([
        tag(bool(c), "차 · " + (" / ".join(c) if c else "미충족")),
        tag(bool(s_), "수 · " + (" / ".join(s_) if s_ else "미충족")),
        tag(bool(m), "재 · " + (" / ".join(m) if m else "미충족")),
        tag(hot, "시 · " + (f"{esc(row.get('s') or '')} 단체 상승" if hot else "단체 상승 아님"), TEAL),
        tag(bool(e) and (row.get("d4") or row.get("turn")), "실 · " + (" / ".join(e) if e else "자료 없음")),
    ])


def collect_news(bundle, code, limit=15):
    """스냅샷 뉴스 + 실시간 뉴스를 합쳐 최신순으로."""
    base = list(bundle["news"].get(code) or [])
    live = []
    try:
        live = fetch_detail_live(code, st.session_state.get("live_nonce", 0)).get("news") or []
    except Exception:
        live = []
    out, seen = [], set()
    for x in sorted(base + live, key=lambda x: str(x.get("dt") or ""), reverse=True):
        t = x.get("t")
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(x)
        if len(out) >= limit:
            break
    return out, bool(live)


def news_html(items):
    rows = []
    for x in items:
        tags = ""
        if x.get("b"):
            tags += '<span class="tg big">대규모</span>'
        if x.get("g"):
            tags += '<span class="tg glob">해외</span>'
        dt = str(x.get("dt") or "")
        dtxt = f"{dt[4:6]}.{dt[6:8]} {dt[8:10]}:{dt[10:12]}" if len(dt) >= 12 else ""
        inner = (f'<div class="nt">{esc(x.get("t"))}</div>'
                 f'<div class="nm2"><span>{esc(x.get("o") or "")}</span>'
                 f'<span>{dtxt}</span>{tags}</div>')
        if x.get("u"):
            rows.append(f'<a href="{esc(x["u"])}" target="_blank" rel="noopener">{inner}</a>')
        else:
            rows.append(f'<div class="ni">{inner}</div>')
    return '<div class="news">' + "".join(rows) + "</div>"


def fin_frame(fin):
    """분기 실적 → (표, 기간 라벨)."""
    if not fin:
        return None, []
    titles = fin.get("t") or []
    labels = [str(t)[2:7] if len(str(t)) > 6 else str(t) for t in titles]
    rows = [r for r in (fin.get("rows") or [])
            if r and r[0] in ("매출액", "영업이익", "당기순이익")]
    if not rows or not labels:
        return None, []
    data = {lab: [] for lab in labels}
    idx = []
    for r in rows:
        idx.append(r[0])
        for lab, v in zip(labels, r[1]):
            data[lab].append(v)
    df = pd.DataFrame(data, index=idx)
    df.insert(0, "항목", df.index)
    return df.reset_index(drop=True), labels


def render_stock_panel(bundle, code, key_prefix="panel"):
    """스크리너 안에서 바로 열리는 종목 상세."""
    ss = st.session_state
    row = bundle["by_code"].get(code)
    if not row:
        st.warning("이 종목의 스캔 자료가 없습니다.")
        return
    live = (ss.get("live") or {}).get(code) or {}
    price, pct, src = row.get("p"), row.get("pct"), "스캔 기준"
    if live.get("price"):
        price = live["price"]
        pct = live.get("pct")
        src = "⚡ 실시간"
    dots = "".join(
        f'<span class="dot {"on" if row.get("d%d" % i) else ""}">{DOT_CHARS[i]}</span>'
        for i in range(5))

    h1, h2, h3 = st.columns([3.4, 1.35, 0.45])
    with h1:
        st.markdown(
            f'<div class="bkhead" style="padding:2px 0 8px">'
            f'<div><h2 style="font-size:20px">{esc(row.get("n"))}</h2>'
            f'<div class="sub">{esc(row.get("s"))} · {esc(code)} · {src}</div></div>'
            f'<div class="px"><b class="mono">{f_int(price)}</b>'
            f'<span class="mono" style="color:{pct_color(pct)}">{f_pct(pct)}</span></div>'
            f'<div style="display:flex;align-items:center;gap:8px;margin-left:6px">'
            f'<span class="dots">{dots}</span>'
            f'<span style="font-size:11.5px;color:{BRASS};font-weight:700">'
            f'{int(row.get("sc") or 0)}점</span></div></div>', unsafe_allow_html=True)
    with h2:
        if st.button("📖 차트북에서 크게 보기", key=f"{key_prefix}_book_{code}",
                     width="stretch"):
            navigate("차트북", code=code)
    with h3:
        if st.button("✕", key=f"{key_prefix}_x_{code}", help="상세 닫기"):
            ss["detail_dismissed"] = True
            st.rerun()

    bdf = bundle["bars"].get(code)
    if bdf is None or bdf.empty:
        try:
            with st.spinner("차트를 받아오는 중…"):
                bdf = fetch_bars_live(code, 300, ss.get("live_nonce", 0))
        except Exception:
            bdf = None
    pc1, pc2 = st.columns([1.4, 3])
    with pc1:
        period = st.segmented_control("기간", ["3M", "6M", "1Y"], default="6M",
                                      key=f"{key_prefix}_per_{code}",
                                      label_visibility="collapsed")
    if bdf is not None and not bdf.empty:
        st.plotly_chart(stock_chart(bdf, period or "6M", code), width="stretch",
                        config=PLOT_CFG, key=f"{key_prefix}_chart_{code}")
    else:
        st.caption("일봉 자료를 받지 못했습니다. 잠시 뒤 다시 눌러 보세요.")

    st.markdown(condition_tags(row), unsafe_allow_html=True)

    s1, s2 = st.columns([1, 1.15], gap="medium")
    with s1:
        st.markdown(
            f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:10px 0 2px">'
            f'5일 수급 <span style="font-size:10px;color:{MUTE}">외국인·기관 순매수(주)</span></div>',
            unsafe_allow_html=True)
        deal = bundle["deal"].get(code)
        if deal:
            fig = supply_chart(deal)
            if fig:
                st.plotly_chart(fig, width="stretch", config=PLOT_CFG,
                                key=f"{key_prefix}_sup_{code}")
            d = pd.DataFrame(deal, columns=["일자", "외국인", "기관"]).tail(5).iloc[::-1]
            d["일자"] = d["일자"].astype(str).str[5:].str.replace("-", "/")
            sty = d.style.format({"외국인": "{:+,.0f}", "기관": "{:+,.0f}"}, na_rep="—")
            sty = sty.map(lambda v: f"color:{UP};font-weight:600" if v > 0 else (
                f"color:{DOWN};font-weight:600" if v < 0 else ""), subset=["외국인", "기관"])
            st.dataframe(sty, width="stretch", hide_index=True, height=170,
                         key=f"{key_prefix}_deal_{code}")
        else:
            st.caption("수급 자료가 없습니다.")

    with s2:
        st.markdown(
            f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:10px 0 2px">'
            f'분기 실적 <span style="font-size:10px;color:{MUTE}">단위 억원</span></div>',
            unsafe_allow_html=True)
        fin = bundle["fin"].get(code)
        if not fin or not fin.get("rows"):
            try:
                fin = fetch_detail_live(code, ss.get("live_nonce", 0)).get("fin")
            except Exception:
                fin = None
        frame, labels = fin_frame(fin)
        if frame is not None:
            sty = frame.style.format({c: "{:,.1f}" for c in labels}, na_rep="—")
            st.dataframe(sty, width="stretch", hide_index=True, height=170,
                         key=f"{key_prefix}_fin_{code}")
            yoy = []
            if row.get("rev") is not None:
                yoy.append(f"매출 {row['rev']:+.1f}%")
            if row.get("op") is not None:
                yoy.append(f"영업익 {row['op']:+.1f}%")
            if row.get("turn"):
                yoy.append("흑자전환")
            if yoy:
                st.caption(" · ".join(yoy) + f" (최근 분기 {fin.get('p') or ''})")
        else:
            st.caption("실적 자료가 없습니다.")

    news, live_ok = collect_news(bundle, code, 15)
    st.markdown(
        f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:14px 0 4px">'
        f'재료 · 최근 뉴스 <span style="font-size:10px;color:{MUTE}">{len(news)}건'
        f'{" · 실시간" if live_ok else ""}</span></div>', unsafe_allow_html=True)
    if news:
        st.markdown(news_html(news), unsafe_allow_html=True)
    else:
        st.caption("최근 뉴스가 없습니다.")

def render_results(bundle, res, F):
    ss = st.session_state
    if res.empty:
        st.markdown(
            f'<div style="border:1px dashed {LINE};border-radius:12px;padding:34px;text-align:center;'
            f'color:{MUTE};font-size:12.5px">조건에 맞는 종목이 없습니다.<br>'
            f'단계를 하나씩 풀어 보세요.</div>', unsafe_allow_html=True)
        return

    hc1, hc2 = st.columns([3.4, 1])
    with hc2:
        nopt = st.selectbox("표시 개수", [50, 100, 200, 500, "전체"], key="f_n_sel",
                            index=1,
                            format_func=lambda v: f"{v}개" if v != "전체" else f"전체 {len(res):,}개",
                            label_visibility="collapsed")
    n_show = len(res) if nopt == "전체" else int(nopt)
    show = res.head(n_show)
    with hc1:
        st.markdown(
            f'<div style="display:flex;align-items:center;gap:10px;margin:12px 0 6px">'
            f'<span style="font-size:12.5px;color:{INK2}">총 <b style="color:{BRASS}">{len(res):,}</b>종목</span>'
            f'<span style="font-size:10.5px;color:{MUTE}">표시 {len(show):,} · 행을 누르면 아래에 상세가 바로 열립니다</span>'
            f'<span style="flex:1"></span></div>', unsafe_allow_html=True)

    tbl = table_frame(show)
    ev = st.dataframe(style_table(tbl), width="stretch", height=520, hide_index=True,
                      on_select="rerun", selection_mode="single-row", key="screen_table")
    picked = None
    try:
        rws = ev.selection.rows
        if rws:
            picked = show.iloc[rws[0]]
    except Exception:
        picked = None

    if picked is not None:
        ss["detail_code"] = str(picked["code"])
        ss["detail_dismissed"] = False

    detail = ss.get("detail_code")
    if detail and detail not in set(res["code"]):
        ss["detail_code"] = None
        detail = None
    if detail and not ss.get("detail_dismissed"):
        st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        with st.container(border=True):
            render_stock_panel(bundle, detail, key_prefix="scr")

    c2, c3 = st.columns([1.4, 1.2])

    # 내보내기 (현재 조건 전체)
    exp = export_frame(res)
    stamp = now_kst().strftime("%Y%m%d_%H%M")
    meta = {"기준일": bundle.get("asof"), "생성": now_kst().strftime("%Y-%m-%d %H:%M"),
            "조건": filter_summary(F), "종목 수": len(res)}
    with c2:
        st.download_button("⬇️ CSV", exp.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"trendrec_{stamp}.csv", mime="text/csv",
                           width="stretch")
    with c3:
        try:
            xls = to_xlsx(exp, "스크리너", meta)
            st.download_button("⬇️ XLSX", xls, file_name=f"trendrec_{stamp}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               width="stretch")
        except Exception:
            pass

    if not res.empty:
        top = res.head(3)
        names = " · ".join(f"{r['name']} {r['sc']}점" for _, r in top.iterrows())
        st.caption(f"맨 위: {names}")


def run_backtest(bundle, horizon: int):
    """차트 조건별 백테스트 — 저장된 일봉(시총 상위)에서 조건 성립일 이후 수익률."""
    df = bundle["stocks"]
    mcap_codes = df.sort_values("mcap", ascending=False).head(400)["code"].tolist()
    keep = [c for c in mcap_codes if c in bundle["bars"] and len(bundle["bars"][c]) >= 280]
    acc = {"c1": [], "c2": [], "c3": [], "any": [], "all": []}
    for code in keep:
        b = bundle["bars"][code]
        closes = b["c"].tolist()
        vols = b["v"].tolist()
        n = len(closes)
        if n < 280:
            continue
        ma20, ma50, ma150, ma200 = sma(closes, 20), sma(closes, 50), sma(closes, 150), sma(closes, 200)
        v20 = sma(vols, 20)
        rmax = [None] * n
        for i in range(n):
            if i + 1 >= 250:
                rmax[i] = max(closes[i + 1 - 250:i + 1])
        for i in range(250, n - horizon):
            if ma200[i] is None:
                continue
            cc = closes[i]
            f1 = f2 = f3 = False
            for back in range(0, 21):
                k = i - back
                if k < 1 or ma200[k] is None or ma200[k - 1] is None:
                    break
                if closes[k - 1] <= ma200[k - 1] and closes[k] > ma200[k]:
                    vr = (vols[k] / v20[k - 1]) if v20[k - 1] else 0
                    if cc > ma200[i] and vr >= 1.25 and closes[k] / closes[k - 1] - 1 >= 0.012:
                        f1 = True
                    break
            if cc > ma200[i] and rmax[i - 1] and cc / rmax[i - 1] >= 0.98:
                f2 = True
            if all(x is not None for x in (ma20[i], ma50[i], ma150[i], ma200[i])):
                if cc > ma20[i] > ma50[i] > ma150[i] > ma200[i]:
                    f3 = True
            fwd = closes[i + horizon] / cc - 1
            if f1:
                acc["c1"].append(fwd)
            if f2:
                acc["c2"].append(fwd)
            if f3:
                acc["c3"].append(fwd)
            if f1 or f2 or f3:
                acc["any"].append(fwd)
            if f1 and f3:
                acc["all"].append(fwd)

    def agg(v):
        if not v:
            return {"n": 0, "avg": None, "win": None, "med": None}
        s = sorted(v)
        return {"n": len(v), "avg": round(sum(v) / len(v) * 100, 2),
                "win": round(sum(1 for x in v if x > 0) / len(v) * 100, 1),
                "med": round(s[len(s) // 2] * 100, 2)}

    labels = {"c1": "200일선 강한 돌파", "c2": "200일선 위 신고가 돌파", "c3": "정배열",
              "any": "셋 중 하나", "all": "돌파+정배열 동시"}
    rows = [{"k": k, "l": labels[k], **agg(v)} for k, v in acc.items()]
    return {"rows": rows, "universe": len(keep), "horizon": horizon}


def render_backtest(bundle):
    ss = st.session_state
    st.markdown(
        f'<div style="font-size:12px;color:{MUTE};line-height:1.6;margin-bottom:6px">'
        f'시가총액 상위 400종목의 저장된 일봉(종목당 최대 400거래일)에서 각 차트 조건이 성립했던 날을 모두 찾아, '
        f'그 뒤 N거래일 수익률을 모은 값입니다. 수급·재료는 과거 자료가 짧아 넣지 못했습니다.</div>',
        unsafe_allow_html=True)
    h = st.segmented_control("보유 기간", [5, 10, 20, 60], default=20, key="bt_h",
                             format_func=lambda v: f"{v}거래일", label_visibility="collapsed")
    h = int(h or 20)
    key = f"{bundle.get('asof')}:{h}"
    cache = ss.get("bt") or {}
    if key not in cache:
        with st.spinner("백테스트를 계산하는 중…"):
            cache = {key: run_backtest(bundle, h)}
            ss["bt"] = cache
    bt = cache[key]
    rows = bt["rows"]

    st.plotly_chart(backtest_chart(rows), width="stretch", config=PLOT_CFG, key="bt_chart")
    tb = pd.DataFrame([{"조건": r["l"], "신호": r["n"],
                        "평균": r["avg"], "승률": r["win"], "중간값": r["med"]} for r in rows])
    sty = tb.style.format({"신호": "{:,.0f}", "평균": "{:+.2f}%", "승률": "{:.0f}%",
                           "중간값": "{:+.2f}%"}, na_rep="—")
    sty = sty.map(lambda v: f"color:{UP};font-weight:600" if v > 0 else (
        f"color:{DOWN};font-weight:600" if v < 0 else ""), subset=["평균", "중간값"])
    st.dataframe(sty, width="stretch", hide_index=True, key="bt_table")
    st.caption(f"대상 {bt['universe']}종목 · 보유 {h}거래일 · 거래비용·세금 미반영. "
               f"신호가 많을수록 평균은 시장 평균에 가까워집니다.")


def render_combos(bundle, res, F):
    ss = st.session_state
    combos = ss.get("combos") or []
    st.markdown(
        f'<div style="font-size:12px;color:{MUTE};margin-bottom:8px">'
        f'지금 고른 조건과 통과 종목을 기록해 두고, 나중에 한 번에 되살릴 수 있습니다.</div>',
        unsafe_allow_html=True)
    c1, c2 = st.columns([1.4, 3])
    with c1:
        if st.button("＋ 지금 조합 기록", type="primary", width="stretch"):
            top = res.head(10)
            rec = {
                "id": int(time.time()),
                "at": now_kst().strftime("%Y-%m-%d %H:%M"),
                "summary": filter_summary(F),
                "f": dict(F),
                "count": int(len(res)),
                "top": [[r["code"], r["name"], r["price"]] for _, r in top.iterrows()],
                "codes": res["code"].tolist()[:60],
            }
            combos.insert(0, rec)
            ss["combos"] = combos[:30]
            save_user_state()
            flash(f"조합을 기록했습니다 — {len(res):,}종목.", "ok")
            st.rerun()
    with c2:
        if combos:
            st.caption(f"기록 {len(combos)}개 · 최근 30개 보관 · 관심종목·노트와 함께 저장됩니다.")

    if not combos:
        st.info("아직 기록한 조합이 없습니다. 조건을 고른 뒤 ‘지금 조합 기록’을 눌러 보세요.")
        return

    for i, c in enumerate(combos):
        with st.container(border=True):
            ch1, ch2, ch3 = st.columns([3.2, 1.4, 1.2])
            with ch1:
                st.markdown(
                    f'<div class="ch"><b>{esc(c.get("summary"))}</b></div>'
                    f'<div class="cs" style="color:{MUTE}">{esc(c.get("at"))} · '
                    f'통과 <b style="color:{BRASS}">{c.get("count", 0):,}</b>종목 · '
                    f'{esc(", ".join(x[1] for x in (c.get("top") or [])[:4]))}</div>',
                    unsafe_allow_html=True)
            with ch2:
                perf = combo_perf(bundle, c)
                if perf is not None:
                    st.markdown(
                        f'<div style="font-size:11px;color:{MUTE};text-align:right">기록 후 성과<br>'
                        f'<b class="mono" style="font-size:15px;color:{pct_color(perf)}">'
                        f'{f_pct(perf)}</b></div>', unsafe_allow_html=True)
                else:
                    st.markdown(f'<div style="font-size:11px;color:{MUTE};text-align:right">'
                                f'성과 계산 불가</div>', unsafe_allow_html=True)
            with ch3:
                b1, b2 = st.columns(2)
                with b1:
                    if st.button("불러오기", key=f"c_load_{c['id']}_{i}", width="stretch"):
                        navigate("스크리너", filters=dict(c.get("f") or default_filters()))
                with b2:
                    if st.button("삭제", key=f"c_del_{c['id']}_{i}", width="stretch"):
                        ss["combos"] = [x for x in combos if x.get("id") != c.get("id")]
                        save_user_state()
                        st.rerun()


def combo_perf(bundle, combo):
    """기록 시점 가격 대비 지금 가격 — 저장된 일봉이 있는 종목만."""
    top = combo.get("top") or []
    if not top:
        return None
    rets = []
    for code, _n, p0 in top:
        b = bundle["bars"].get(code)
        if b is None or b.empty or not p0:
            continue
        rets.append(b["c"].iloc[-1] / float(p0) - 1)
    if not rets:
        return None
    return round(sum(rets) / len(rets) * 100, 2)


# ================================================================ 3. 차트북
def page_book(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    if ss.pop("_clear_add", False):
        ss["add_q"] = ""
    watch = [c for c in ss.get("watch", []) if c]
    names = dict(zip(df["code"], df["name"]))

    st.markdown(
        f'<div class="phead"><h1>차트북</h1>'
        f'<span class="psub">관심종목과 스크리너 상위 종목을 일봉·수급·실적·재료로 한눈에</span>'
        f'<span class="sp"></span>'
        f'<span class="tag">관심 <b>{len(watch)}</b>종목</span></div>',
        unsafe_allow_html=True)

    left, right = st.columns([1, 3.1], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown(f'<div style="font-size:12px;color:{INK2};font-weight:600;margin-bottom:6px">'
                        f'★ 관심종목</div>', unsafe_allow_html=True)
            for code in watch:
                nm = names.get(code) or bundle["by_code"].get(code, {}).get("n") or code
                sel = code == ss.get("book_code")
                label = f"{'▶ ' if sel else ''}{nm}"
                if st.button(label, key=f"wb_{code}", width="stretch"):
                    ss["book_code"] = code
                    st.rerun()
            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
            with st.form("add_watch", border=False):
                q = st.text_input("종목 추가", placeholder="종목명 또는 6자리 코드",
                                  label_visibility="collapsed", key="add_q")
                submitted = st.form_submit_button("관심종목에 추가", width="stretch")
            if submitted and (q or "").strip():
                code = resolve_code(df, q.strip())
                if code and code not in ss["watch"]:
                    ss["watch"] = ss["watch"] + [code]
                    ss["book_code"] = code
                    ss["_clear_add"] = True
                    save_user_state()
                    flash(f"{names.get(code, code)} — 관심종목에 담았습니다.")
                    st.rerun()
                elif code:
                    flash("이미 담겨 있는 종목입니다.", "info")
                else:
                    flash(f"‘{q}’에 해당하는 종목을 찾지 못했습니다.", "warn")

        with st.container(border=True):
            st.markdown(f'<div style="font-size:12px;color:{INK2};font-weight:600;margin-bottom:6px">'
                        f'오늘의 스크리너 상위</div>', unsafe_allow_html=True)
            top = df.head(8)
            for _, r in top.iterrows():
                if st.button(f"{r['name']} · {int(r['sc'])}점", key=f"tp_{r['code']}",
                             width="stretch"):
                    ss["book_code"] = r["code"]
                    st.rerun()

    with right:
        code = ss.get("book_code") or PIN_CODE
        render_stock_detail(bundle, code)


def resolve_code(df, q):
    if re.fullmatch(r"\d{6}", q):
        return q if (df["code"] == q).any() else None
    hit = df[df["name"].str.replace(" ", "").str.contains(q.replace(" ", ""), case=False, na=False)]
    if len(hit) == 1:
        return hit.iloc[0]["code"]
    if len(hit) > 1:
        exact = hit[hit["name"] == q]
        if len(exact) == 1:
            return exact.iloc[0]["code"]
        return hit.sort_values("mcap", ascending=False).iloc[0]["code"]
    return None


def render_stock_detail(bundle, code):
    ss = st.session_state
    df = bundle["stocks"]
    row = bundle["by_code"].get(code)
    live = (ss.get("live") or {}).get(code) or {}

    name = (row or {}).get("n") or code
    sector = (row or {}).get("s") or "—"
    bdf = bundle["bars"].get(code)
    if bdf is None or bdf.empty:
        bdf = ss.get("bar_override", {}).get(code)
    if bdf is None or bdf.empty:
        try:
            with st.spinner("차트를 받아오는 중…"):
                bdf = fetch_bars_live(code, 300, ss.get("live_nonce", 0))
        except Exception:
            bdf = None

    price = (row or {}).get("p")
    pct = (row or {}).get("pct")
    if live.get("price"):
        price, pct = live["price"], live.get("pct")
    elif bdf is not None and not bdf.empty:
        price = bdf["c"].iloc[-1]
        if len(bdf) > 1:
            pct = (bdf["c"].iloc[-1] / bdf["c"].iloc[-2] - 1) * 100

    sc = int((row or {}).get("sc") or 0)
    dots = [(row or {}).get(f"d{i}", 0) for i in range(5)]
    dot_html = "".join(
        f'<span class="dot {"on" if d else ""}">{DOT_CHARS[i]}</span>' for i, d in enumerate(dots))
    st.markdown(
        f'<div class="bkhead"><div><h2>{esc(name)}</h2>'
        f'<div class="sub">{esc(sector)} · {esc(code)} · '
        f'{"⚡ 실시간" if live.get("price") else "스캔 기준"}</div></div>'
        f'<div class="px"><b class="mono">{f_int(price)}</b>'
        f'<span class="mono" style="color:{pct_color(pct)}">{f_pct(pct)}</span></div>'
        f'<div style="display:flex;align-items:center;gap:8px;margin-left:6px">'
        f'<span class="dots">{dot_html}</span>'
        f'<span style="font-size:11.5px;color:{BRASS};font-weight:700">{sc}점</span></div></div>',
        unsafe_allow_html=True)

    if bdf is None or bdf.empty:
        st.warning("일봉 자료를 받지 못했습니다. 잠시 뒤 ‘차트 새로고침’을 눌러 보세요.")
    else:
        c1, c2, c3 = st.columns([2, 1.1, 1])
        with c1:
            period = st.segmented_control("기간", ["3M", "6M", "1Y"], default="6M",
                                          key="b_period", label_visibility="collapsed")
        with c2:
            if st.button("차트 새로고침", width="stretch"):
                ss["live_nonce"] = (ss.get("live_nonce") or 0) + 1
                try:
                    nb = fetch_bars_live(code, 300, ss["live_nonce"])
                    ss.setdefault("bar_override", {})[code] = nb
                    flash("차트를 최신 일봉으로 갱신했습니다.")
                    st.rerun()
                except Exception as e:  # noqa: BLE001
                    flash(f"차트를 받지 못했습니다: {e}", "warn")
        with c3:
            in_watch = code in ss.get("watch", [])
            if st.button("★ 관심 해제" if in_watch else "☆ 관심 추가", width="stretch"):
                if in_watch:
                    ss["watch"] = [c for c in ss["watch"] if c != code]
                else:
                    ss["watch"] = ss["watch"] + [code]
                save_user_state()
                st.rerun()
        st.plotly_chart(stock_chart(bdf, period or "6M", code), width="stretch",
                        config=PLOT_CFG, key=f"bk_chart_{code}")

    if row:
        st.markdown(condition_tags(row), unsafe_allow_html=True)

    b1, b2 = st.columns([1, 1.25], gap="medium")
    with b1:
        st.markdown(f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:10px 0 2px">'
                    f'5일 수급</div>', unsafe_allow_html=True)
        deal = bundle["deal"].get(code)
        if deal:
            fig = supply_chart(deal)
            if fig:
                st.plotly_chart(fig, width="stretch", config=PLOT_CFG, key=f"bk_sup_{code}")
            d = pd.DataFrame(deal, columns=["일자", "외국인", "기관"]).tail(5).iloc[::-1]
            d["일자"] = d["일자"].astype(str).str[5:].str.replace("-", "/")
            sty = d.style.format({"외국인": "{:+,.0f}", "기관": "{:+,.0f}"}, na_rep="—")
            sty = sty.map(lambda v: f"color:{UP};font-weight:600" if v > 0 else (
                f"color:{DOWN};font-weight:600" if v < 0 else ""), subset=["외국인", "기관"])
            st.dataframe(sty, width="stretch", hide_index=True, height=190,
                         key=f"bk_deal_{code}")
        else:
            st.caption("수급 자료가 없습니다.")
    with b2:
        st.markdown(f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:10px 0 2px">'
                    f'분기 실적 <span style="font-size:10px;color:{MUTE}">단위 억원</span></div>',
                    unsafe_allow_html=True)
        fin = bundle["fin"].get(code)
        if not fin or not fin.get("rows"):
            try:
                fin = fetch_detail_live(code, ss.get("live_nonce", 0)).get("fin")
            except Exception:
                fin = None
        frame, labels = fin_frame(fin)
        if frame is not None:
            sty = frame.style.format({c: "{:,.1f}" for c in labels}, na_rep="—")
            st.dataframe(sty, width="stretch", hide_index=True, height=190,
                         key=f"bk_fin_{code}")
            txt = []
            if row and row.get("rev") is not None:
                txt.append(f"매출 {row['rev']:+.1f}%")
            if row and row.get("op") is not None:
                txt.append(f"영업익 {row['op']:+.1f}%")
            if row and row.get("turn"):
                txt.append("영업익 흑자전환")
            if txt:
                st.caption(" · ".join(txt) + f" (최근 분기 {fin.get('p') or ''})")
        else:
            st.caption("실적 자료가 없습니다.")

    news, live_ok = collect_news(bundle, code, 15)
    st.markdown(
        f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:14px 0 4px">'
        f'재료 · 최근 뉴스 <span style="font-size:10px;color:{MUTE}">{len(news)}건'
        f'{" · 실시간" if live_ok else ""}</span></div>', unsafe_allow_html=True)
    if news:
        st.markdown(news_html(news), unsafe_allow_html=True)
    else:
        st.caption("최근 뉴스가 없습니다.")

    st.markdown(f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:14px 0 4px">'
                f'내 종목 노트</div>', unsafe_allow_html=True)
    notes = ss.get("notes") or {}
    cur = (notes.get(code) or {}).get("text", "")
    txt = st.text_area("종목 노트", value=cur, key=f"note_{code}", height=100,
                       placeholder="왜 보는지, 어디서 사고 어디서 팔지 적어 두세요.",
                       label_visibility="collapsed")
    n1, n2 = st.columns([1, 3])
    with n1:
        if st.button("노트 저장", type="primary", width="stretch", key=f"note_save_{code}"):
            notes[code] = {"text": txt, "updated": now_kst().strftime("%Y-%m-%d %H:%M")}
            ss["notes"] = notes
            save_user_state()
            flash("노트를 저장했습니다.")
            st.rerun()
    if (notes.get(code) or {}).get("updated"):
        with n2:
            st.caption(f"마지막 저장 {notes[code]['updated']}")


# ================================================================ 4. 연구 노트
def page_notes(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    st.markdown(
        f'<div class="phead"><h1>연구 노트</h1>'
        f'<span class="psub">조건 메모와 종목 노트를 한곳에 — 내려받아 보관할 수 있습니다</span>'
        f'<span class="sp"></span>'
        f'<span class="tag">관심 <b>{len(ss.get("watch", []))}</b> · '
        f'기록 <b>{len(ss.get("combos", []))}</b></span></div>',
        unsafe_allow_html=True)

    if ss.get("flash"):
        show_flash()

    with st.container(border=True):
        st.markdown(f'<div style="font-size:13px;color:{INK2};font-weight:600">조건 메모</div>',
                    unsafe_allow_html=True)
        memo = st.text_area(
            "조건 메모", value=ss.get("memo", ""), height=200, key="memo_area",
            label_visibility="collapsed",
            placeholder="예) 200일선 돌파 뒤 거래대금 500억 이상만 본다. 외국인 3일 연속이면 더 믿는다.")
        c1, c2, c3 = st.columns([1.2, 1.2, 2.4])
        with c1:
            if st.button("메모 저장", type="primary", width="stretch"):
                ss["memo"] = memo
                save_user_state()
                flash("조건 메모를 저장했습니다.")
                st.rerun()
        with c2:
            st.download_button("⬇️ 메모 내려받기", memo.encode("utf-8"),
                               file_name=f"trendrec_memo_{now_kst():%Y%m%d}.md",
                               mime="text/markdown", width="stretch")
        with c3:
            if ss.get("memo"):
                st.caption("저장된 메모는 관심종목·노트와 함께 data/user_state.json에 보관됩니다.")

    st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
    st.markdown(f'<div style="font-size:13px;color:{INK2};font-weight:600;margin-bottom:6px">'
                f'종목 노트</div>', unsafe_allow_html=True)
    notes = ss.get("notes") or {}
    watch = ss.get("watch") or []
    codes = list(dict.fromkeys(watch + list(notes.keys())))
    if not codes:
        st.info("관심종목을 담으면 여기에 노트가 모입니다.")
    names = dict(zip(df["code"], df["name"]))
    with st.container(border=True):
        for code in codes[:30]:
            nm = names.get(code) or bundle["by_code"].get(code, {}).get("n") or code
            cur = (notes.get(code) or {}).get("text", "")
            with st.expander(f"{nm} · {code}", expanded=False):
                t = st.text_area("노트", value=cur, key=f"n_{code}", height=110,
                                 label_visibility="collapsed")
                b1, b2 = st.columns([1, 3])
                with b1:
                    if st.button("저장", key=f"ns_{code}", width="stretch"):
                        notes[code] = {"text": t, "updated": now_kst().strftime("%Y-%m-%d %H:%M")}
                        ss["notes"] = notes
                        save_user_state()
                        flash(f"{nm} 노트를 저장했습니다.")
                        st.rerun()
                if (notes.get(code) or {}).get("updated"):
                    with b2:
                        st.caption(f"마지막 저장 {notes[code]['updated']}")

    # 전체 노트 md 내려받기
    lines = [f"# 나만의 추세추종 서재 — 연구 노트", "",
             f"- 기준일: {bundle.get('asof')}", f"- 내려받은 때: {now_kst():%Y-%m-%d %H:%M}", ""]
    if ss.get("memo"):
        lines += ["## 조건 메모", "", ss["memo"], ""]
    if notes:
        lines += ["## 종목 노트", ""]
        for code, v in notes.items():
            nm = names.get(code, code)
            lines += [f"### {nm} ({code})", "", v.get("text", ""), ""]
    if ss.get("combos"):
        lines += ["## 기록한 조합", ""]
        for c in ss["combos"]:
            lines += [f"- {c.get('at')} · {c.get('summary')} · {c.get('count')}종목"]
    st.download_button("⬇️ 연구 노트 전체 내려받기 (Markdown)", "\n".join(lines).encode("utf-8"),
                       file_name=f"trendrec_notes_{now_kst():%Y%m%d}.md", mime="text/markdown")


# ================================================================ 5. 내보내기
def page_export(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    F = ss.get("F") or default_filters()
    res, _ = apply_filters(df, F)

    st.markdown(
        f'<div class="phead"><h1>내보내기</h1>'
        f'<span class="psub">스크리너 결과를 엑셀(.xlsx)이나 CSV로 — 숫자는 그대로, 서식은 보기 좋게</span>'
        f'<span class="sp"></span>'
        f'<span class="tag">기준일 <b>{esc(bundle.get("asof"))}</b></span></div>',
        unsafe_allow_html=True)

    if ss.get("flash"):
        show_flash()

    st.markdown(
        f'<div style="font-size:12.5px;color:{INK2};margin-bottom:8px">'
        f'현재 스크리너 조건 · <b style="color:{BRASS}">{esc(filter_summary(F))}</b> · '
        f'<b>{len(res):,}</b>종목</div>', unsafe_allow_html=True)

    scope = st.radio("내보낼 범위", ["현재 스크리너 조건", "전체 종목", "관심종목"],
                     horizontal=True, key="exp_scope")
    if scope == "현재 스크리너 조건":
        target = res
    elif scope == "전체 종목":
        target = df.copy().reset_index(drop=True)
        target.insert(0, "rank", range(1, len(target) + 1))
    else:
        watch = ss.get("watch") or []
        target = df[df["code"].isin(watch)].copy().reset_index(drop=True)
        target.insert(0, "rank", range(1, len(target) + 1))

    if target.empty:
        st.warning("내보낼 종목이 없습니다.")
        return

    expdf = export_frame(target)
    stamp = now_kst().strftime("%Y%m%d_%H%M")
    meta = {"기준일": bundle.get("asof"),
            "스캔 시각": datetime.fromtimestamp(bundle.get("generated") or 0, KST).strftime("%Y-%m-%d %H:%M"),
            "범위": scope, "조건": filter_summary(F) if scope == "현재 스크리너 조건" else "—",
            "종목 수": len(expdf),
            "출처": "네이버 증권 공개 데이터 · 나만의 추세추종 서재"}

    st.markdown(f'<div style="font-size:12px;color:{MUTE};margin:6px 0">{len(expdf):,}행 × '
                f'{len(expdf.columns)}열</div>', unsafe_allow_html=True)

    c1, c2 = st.columns(2)
    with c1:
        try:
            xls = to_xlsx(expdf, "스크리너", meta)
            st.download_button(
                f"⬇️ 엑셀 내려받기 (.xlsx · {len(xls) / 1024:,.0f} KB)", xls,
                file_name=f"trendrec_{stamp}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary", width="stretch")
        except Exception as e:  # noqa: BLE001
            st.warning(f"엑셀을 만들지 못했습니다({e}). CSV를 이용해 주세요.")
    with c2:
        st.download_button(f"⬇️ CSV (UTF-8 BOM)", expdf.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"trendrec_{stamp}.csv", mime="text/csv", width="stretch")

    st.markdown(f'<div style="font-size:12.5px;color:{INK2};font-weight:600;margin:16px 0 4px">'
                f'미리보기</div>', unsafe_allow_html=True)
    st.dataframe(expdf.head(30), width="stretch", hide_index=True, height=340)

    with st.expander("데이터 갱신 방법", expanded=False):
        st.markdown(
            "- **자동 (권장)** — GitHub Actions가 평일 15:45(KST)에 `scanner.py`를 돌려 "
            "`data/market_snapshot.json.gz`를 저장소에 커밋합니다. Streamlit Cloud는 다음 새로고침에 반영합니다.\n"
            "- **수동** — 저장소를 받은 뒤 `python scanner.py`를 실행하고 바뀐 `data/`를 커밋하세요.\n"
            "- **기존 DB가 있을 때** — `python scanner.py --from-db <경로>/trendrec.sqlite3`로 "
            "네트워크 없이 스냅샷을 만들 수 있습니다.\n"
            "- 앱 안의 **🔄 실시간 새로고침**은 지수·관심종목·상위 종목의 현재가만 당겨옵니다.")


# ================================================================ 실행
def main():
    init_state()
    apply_pending()

    bundle = get_bundle()
    if bundle is None:
        st.markdown("## 📚 나만의 추세추종 서재")
        st.error("스캔 데이터가 없습니다. 프로젝트 폴더의 `data/market_snapshot.json.gz`를 확인해 주세요.")
        st.markdown(
            "```bash\n"
            "# 처음 한 번 (네트워크로 전 종목 스캔)\n"
            "python scanner.py\n\n"
            "# 이미 스캔 DB가 있다면 (네트워크 없이 변환)\n"
            "python scanner.py --from-db ../trendrec.sqlite3\n"
            "```")
        st.stop()

    sidebar(bundle)
    show_flash()

    nav = st.session_state.get("nav", "시장")
    if nav == "시장":
        page_market(bundle)
    elif nav == "스크리너":
        page_screener(bundle)
    elif nav == "차트북":
        page_book(bundle)
    elif nav == "연구 노트":
        page_notes(bundle)
    elif nav == "내보내기":
        page_export(bundle)

    st.markdown(
        '<div class="foot-note">나만의 추세추종 서재 · 네이버 증권 공개 데이터 기준 · '
        '차트 조건은 참고 지표이며 투자 판단과 손익의 책임은 본인에게 있습니다.</div>',
        unsafe_allow_html=True)


main()
