# -*- coding: utf-8 -*-
"""나만의 추세추종 서재 — Streamlit 앱 (피클 미니앱과 같은 모양)

차(차트) → 수(수급) → 재(재료) → 시(시황) → 실(실적) 순서로 전 종목을 걸러 보는
개인용 추세추종 스크리너. `scanner.py`가 만든 경량 스냅샷(data/market_snapshot.json.gz)을
기본으로 읽어 즉시 뜨고, 필요할 때 네이버 증권 공개 API로 실시간 시세·차트를 당겨온다.

디자인은 피클 앱 안의 미니앱(`mini-apps/trendrec-library/index.html`)과 같은
종이색 바탕 · 금색 포인트 · 카드/리스트 중심 레이아웃을 쓴다.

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

import scoring

# ================================================================ 기본 설정
st.set_page_config(
    page_title="나만의 추세추종 서재",
    page_icon="📖",
    layout="wide",
    initial_sidebar_state="collapsed",
)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
SNAPSHOT = os.environ.get("TRENDREC_SNAPSHOT") or os.path.join(DATA_DIR, "market_snapshot.json.gz")
USER_STATE = os.path.join(DATA_DIR, "user_state.json")
KST = timezone(timedelta(hours=9))
PIN_CODE = "445680"           # 큐리옥스바이오시스템즈 — 기본 관심종목
# 추적관찰 기본 목록 — 모의계좌·사용자 관심 종목 (처음 한 번만 채워진다)
WATCH_DEFAULT = ["445680", "028050", "011200", "263860", "181710", "006340"]
PIN_NAME = "큐리옥스바이오시스템즈"
REFRESH_MIN_GAP = 20          # 실시간 새로고침 최소 간격(초)
RS_FILTER = 80                # RS(상대강도) 필터 기준 — 80 이상이면 최근 3~12개월 수익률 상위 20%

# 색 — 미니앱(종이·금색) 팔레트
PAPER = "#f4eee0"
CARD = "#fbf7ec"
CARD2 = "#f7f1e2"
LINE = "#ded2ba"
LINE2 = "#ece3d0"
INK = "#211e19"
INK2 = "#5d5546"
MUTE = "#8d8371"
BRASS = "#8b6a37"
BRASS2 = "#c9a86b"
TEAL = "#2f7f78"
UP = "#c0392b"                # 상승 = 붉은색 (국내 관례)
DOWN = "#2b5aa8"              # 하락 = 푸른색
FLAT = "#8d8371"

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Referer": "https://m.stock.naver.com/",
}

NAV = ["시장", "스크리너", "차트북", "연구", "내보내기"]

DOT_LABEL = ["차트", "수급", "재료", "시황", "실적"]
DOT_CHARS = ["차", "수", "재", "시", "실"]
C_OPTS = {"200일선 강한 돌파": "c1", "200일선 위 신고가": "c2", "정배열": "c3"}
S_OPTS = {"외국인 지속 순매수": "f", "기관 지속 순매수": "o"}
M_OPTS = {"1조 이상 투자·수주": "big", "해외 대기업 수주·언급": "glob"}
E_OPTS = {"매출 YoY +10%↑": "rev", "영업이익 YoY +20%↑": "op", "흑자전환": "turn"}
C_INV = {v: k for k, v in C_OPTS.items()}
S_INV = {v: k for k, v in S_OPTS.items()}
M_INV = {v: k for k, v in M_OPTS.items()}
E_INV = {v: k for k, v in E_OPTS.items()}

PH_LABEL = {"strong": "강한 상승", "pressure": "상승 속 눌림", "correction": "조정",
            "broken": "추세 이탈", "down": "하락", "rebound": "반등 시도", "na": "자료 부족"}

SORTS = {
    "점수 순": (["sc", "pct"], [False, False]),
    "등락률 순": (["pct", "sc"], [False, False]),
    "하락률 순": (["pct", "sc"], [True, False]),
    "거래대금 순": (["tval", "sc"], [False, False]),
    "시총 순": (["mcap", "sc"], [False, False]),
    "신고가 근접": (["c2x", "sc"], [False, False]),
    "외국인 순매수": (["fsum", "sc"], [False, False]),
    "RS 순": (["rs", "sc"], [False, False]),
    "이름 순": (["name"], [True]),
}


# ================================================================ 스타일
CSS = """
<style>
@import url("https://fonts.googleapis.com/css2?family=Hahmlet:wght@500;600;700&family=JetBrains+Mono:wght@400;600&display=swap");
:root{
  --paper:#f4eee0; --card:#fbf7ec; --card2:#f7f1e2; --ink:#211e19; --ink2:#5d5546;
  --mute:#8d8371; --line:#ded2ba; --line2:#ece3d0; --brass:#8b6a37; --brass2:#c9a86b;
  --up:#c0392b; --down:#2b5aa8; --flat:#8d8371; --teal:#2f7f78; --warn:#a8721f;
  --upbg:rgba(192,57,43,.10); --downbg:rgba(43,90,168,.10); --brassbg:rgba(139,106,55,.12);
  --tealbg:rgba(47,127,120,.10); --warnbg:rgba(168,114,31,.10);
  --sh:0 1px 2px rgba(70,52,20,.05), 0 10px 26px rgba(70,52,20,.055);
  --serif:"Hahmlet","Nanum Myeongjo",Georgia,serif;
  --sans:Pretendard,-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;
  --mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,monospace;
}
html,body{background:var(--paper)!important;color:var(--ink)!important;font-family:var(--sans)!important}
[data-testid="stAppViewContainer"]{
  background-color:var(--paper)!important;
  background-image:repeating-linear-gradient(to bottom,transparent 0 27px,rgba(139,106,55,.05) 27px 28px);
}
[data-testid="stHeader"]{background:transparent!important;height:0}
[data-testid="stDecoration"]{display:none}
[data-testid="stToolbar"]{right:8px}
[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"]{display:none!important}
[data-testid="stAppDeployButton"]{display:none}
footer{display:none}
.block-container{max-width:1080px!important;padding:1.2rem 16px 2.4rem!important}
h1,h2,h3,h4,h5{font-family:var(--serif);color:var(--ink);letter-spacing:-.02em}
p,li,span,label,div{letter-spacing:-.01em}
hr{border-color:var(--line)}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.up{color:var(--up)} .down{color:var(--down)} .flat{color:var(--mute)}

/* ---------- 브랜드 바 ---------- */
.bar{display:flex;align-items:center;gap:10px;padding:2px 2px 12px}
.bar .seal{width:34px;height:34px;border-radius:8px;flex:0 0 auto;background:var(--brass);
  color:#fdf8ec;display:grid;place-items:center;font-family:var(--serif);font-size:19px;line-height:1;
  box-shadow:inset 0 0 0 2px rgba(255,255,255,.28)}
.bar .brand{font-family:var(--serif);font-size:18px;font-weight:700;letter-spacing:-.02em;line-height:1.15}
.bar .brand em{display:block;font-style:normal;font-family:var(--mono);font-size:10.5px;
  color:var(--mute);letter-spacing:.03em;font-weight:400;margin-top:2px}

/* ---------- 상단 탭 ---------- */
.st-key-nav{padding:0 0 8px;border-bottom:1px solid var(--line2);margin-bottom:12px}
.st-key-nav [data-testid="stHorizontalBlock"]{gap:2px!important}
.st-key-nav button{background:transparent!important;border:0!important;border-bottom:2px solid transparent!important;
  border-radius:0!important;color:var(--mute)!important;font-family:var(--sans)!important;
  font-size:13px!important;font-weight:600!important;padding:8px 2px 9px!important;min-height:0!important;
  width:100%;box-shadow:none!important;white-space:nowrap;overflow:hidden;letter-spacing:-.03em}
.st-key-nav button:hover{color:var(--ink2)!important;background:rgba(139,106,55,.06)!important}
.st-key-nav button[kind="primary"],.st-key-nav button[data-testid*="BaseButton-primary"]{
  border-bottom:2px solid var(--brass)!important;color:var(--ink)!important}

/* ---------- 새로고침 (오른쪽 위) ---------- */
.st-key-refresh{display:flex;justify-content:flex-end;margin-top:-48px;padding-right:38px;
  position:relative;z-index:3}
.st-key-refresh button{border:1px solid var(--line)!important;background:var(--card)!important;
  color:var(--ink2)!important;border-radius:999px!important;padding:5px 12px!important;
  font-size:12px!important;font-weight:600!important;min-height:0!important;box-shadow:none!important}
.st-key-refresh button:hover{border-color:var(--brass2)!important;color:var(--brass)!important}

/* ---------- 카드 컨테이너 (border=True + key="card_...") ---------- */
[class*="st-key-card_"],[data-testid="stVerticalBlockBorderWrapper"]{
  background:var(--card)!important;border:1px solid var(--line2)!important;
  border-radius:16px!important;box-shadow:var(--sh)}
[data-testid="stExpander"] details{border:1px solid var(--line2)!important;border-radius:12px!important;
  background:var(--card)!important;box-shadow:none!important}
[data-testid="stExpander"] summary{font-size:12.5px!important;color:var(--ink2)!important;font-weight:600!important}

/* ---------- 섹션 제목 ---------- */
.sec-h{display:flex;align-items:baseline;gap:8px;margin:20px 2px 9px}
.sec-h h2{font-family:var(--serif);font-size:16px;margin:0;letter-spacing:-.02em}
.sec-h span{font-size:11.5px;color:var(--mute)}
.sec-h .ln{flex:1;height:1px;background:var(--line);margin-bottom:4px}

/* ---------- 스캔 띠 ---------- */
.scanbar{display:grid;gap:7px;margin:2px 0 4px}
@media(min-width:640px){.scanbar{grid-template-columns:1fr 1fr}}
.scanbar .sb{display:flex;align-items:center;gap:8px;padding:9px 12px;border:1px dashed var(--line);
  border-radius:10px;background:var(--card);font-size:12px;color:var(--ink2)}
.scanbar .sb b{font-size:10.5px;font-weight:700;letter-spacing:.02em;border-radius:5px;padding:2px 6px;
  background:var(--brassbg);color:var(--brass)}
.scanbar .sb.live b{background:var(--tealbg);color:var(--teal)}
.scanbar .sb span{font-family:var(--mono);font-size:11.5px;color:var(--mute)}

/* ---------- 지수 카드 ---------- */
.st-key-idxgrid{display:grid;gap:10px;grid-template-columns:1fr}
@media(min-width:760px){.st-key-idxgrid{grid-template-columns:1fr 1fr}}
.card{background:var(--card);border:1px solid var(--line2);border-radius:16px;box-shadow:var(--sh)}
.idx{padding:14px 15px 12px;cursor:pointer;position:relative;overflow:hidden}
.idx.sel{border-color:var(--brass2);box-shadow:0 0 0 1px var(--brass2),var(--sh)}
.idx .top{display:flex;align-items:center;gap:8px}
.idx .nm{font-family:var(--serif);font-weight:700;font-size:15px}
.idx .val{font-family:var(--mono);font-size:23px;font-weight:600;letter-spacing:-.03em;margin:6px 0 1px}
.idx .chg{font-size:12.5px;font-weight:600;font-family:var(--mono)}
.idx .why{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:9px;font-size:11px;color:var(--mute)}
.phase{font-size:11px;font-weight:700;padding:3px 8px;border-radius:999px;border:1px solid;
  white-space:nowrap;margin-left:auto;font-family:var(--sans)}
.ph-strong{color:var(--up);border-color:var(--up);background:var(--upbg)}
.ph-pressure{color:var(--warn);border-color:var(--warn);background:var(--warnbg)}
.ph-correction{color:var(--ink2);border-color:var(--line);background:transparent}
.ph-broken{color:var(--down);border-color:var(--down);background:var(--downbg)}
.ph-down{color:var(--down);border-color:var(--down);background:var(--downbg)}
.ph-rebound{color:var(--teal);border-color:var(--teal);background:var(--tealbg)}
.ph-na{color:var(--mute);border-color:var(--line);background:transparent}

/* ---------- 점수 분포 ---------- */
.dist{display:flex;gap:4px;height:56px;align-items:flex-end}
.dcol{flex:1;text-align:center}
.dbar{border-radius:4px 4px 0 0;margin:0 6px}
.dlab{font-size:9px;color:var(--mute);margin-top:3px}
.dval{font-size:9.5px;color:var(--ink2)}
.dnote{font-size:10.5px;color:var(--mute);margin-top:5px}

/* ---------- 목록 행 ---------- */
.rowcard{text-align:left;width:100%;max-width:100%;min-width:0;box-sizing:border-box;overflow:hidden;
  border:1px solid var(--line2);background:var(--card);
  border-radius:12px;padding:9px 11px;margin:0 0 7px;cursor:pointer}
.rowcard:hover{background:var(--card2)}
.rowcard.pinned{border-color:var(--brass2);box-shadow:0 0 0 1px var(--brass2) inset}
.rl{display:flex;align-items:center;gap:9px;min-width:0}
.score{width:37px;height:30px;flex:0 0 auto;border-radius:9px;display:grid;place-items:center;
  font-family:var(--mono);font-size:11.5px;font-weight:700;letter-spacing:-.04em;border:1.5px solid var(--line);
  color:var(--mute);background:transparent}
.score.s5{border-color:var(--brass);color:var(--brass);background:var(--brassbg)}
.score.s4{border-color:var(--brass2);color:var(--brass)}
.score.s3{border-color:var(--line);color:var(--ink2)}
.scbar{display:flex;align-items:center;gap:10px;margin:8px 0 0;padding:9px 11px;
  border:1px dashed var(--line);border-radius:10px;background:var(--card2);flex-wrap:wrap}
.scbar .tot{font-family:var(--mono);font-size:21px;font-weight:700;color:var(--brass);letter-spacing:-.03em}
.scbar .cap{font-size:10px;color:var(--mute);margin-left:-6px}
.scbar .items{display:flex;gap:9px;margin-left:auto}
.scbar .sci{display:flex;flex-direction:column;align-items:center;gap:1px;min-width:30px;
  font-family:var(--mono);font-size:11.5px;color:var(--ink2)}
.scbar .sci b{font-size:9.5px;color:var(--mute);font-weight:700;font-family:var(--sans)}
.rid{min-width:0;flex:1}
.rid b{font-size:14.5px;font-weight:700;letter-spacing:-.02em;display:block;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;color:var(--ink)}
.rid em{font-style:normal;font-size:10.5px;color:var(--mute)}
.rp{text-align:right;flex:0 0 auto}
.rp b{display:block;font-family:var(--mono);font-size:14px;font-weight:600}
.rp span{font-size:11.5px;font-weight:600;font-family:var(--mono)}
.rr{display:flex;align-items:center;gap:7px;margin-top:6px;padding-left:46px;flex-wrap:nowrap;min-width:0;max-width:100%}
/* RS 배지가 있는 줄은 둘째 줄도 배지 열에 맞춰 민다 */
.rowcard.rsx .rr{padding-left:85px}
.dots{display:inline-flex;gap:3px;flex:0 0 auto}
.dot{width:6px;height:6px;border-radius:50%;background:var(--line);display:inline-block}
.dot.on{background:var(--brass)}
.dot[data-l="차"].on{background:var(--brass)}
.dot[data-l="수"].on{background:var(--teal)}
.dot[data-l="재"].on{background:var(--up)}
.dot[data-l="시"].on{background:var(--warn)}
.dot[data-l="실"].on{background:var(--down)}
/* 요약 줄은 카드 폭 안에서 손가락으로 좌우 스크롤(넘칠 때 오른쪽이 흐려진다) */
.rmeta{display:block;font-size:11px;color:var(--mute);white-space:nowrap;
  flex:1 1 auto;min-width:0;max-width:100%;
  overflow-x:auto;overflow-y:hidden;-webkit-overflow-scrolling:touch;
  overscroll-behavior-x:contain;scrollbar-width:none;-ms-overflow-style:none;
  mask-image:linear-gradient(to right,#000 0,#000 calc(100% - 20px),rgba(0,0,0,0) 100%);
  -webkit-mask-image:linear-gradient(to right,#000 0,#000 calc(100% - 20px),rgba(0,0,0,0) 100%)}
.rmeta::-webkit-scrollbar{display:none;width:0;height:0}
.bar-line{flex:1;height:3px;background:var(--line2);border-radius:3px;overflow:hidden;min-width:40px}
.bar-line i{display:block;height:100%;border-radius:3px;opacity:.6}
.hotmark{color:var(--brass);font-size:10px;font-weight:600;font-family:var(--sans)}
.empty{font-size:12.5px;color:var(--mute);padding:14px 4px;text-align:center}
.listfoot{text-align:center;font-size:11px;color:var(--mute);padding:6px 0 2px}

/* 행 전체를 누를 수 있게 하는 투명 버튼 (r_ 로 시작하는 컨테이너) */
[class*="st-key-r_"]{position:relative!important;margin:0!important}
[class*="st-key-r_"] [data-testid="stButton"]{position:absolute!important;inset:0!important;
  z-index:4;margin:0!important;width:100%!important;height:100%!important}
[class*="st-key-r_"] button{position:absolute!important;inset:0!important;width:100%!important;
  height:100%!important;opacity:0!important;border:0!important;background:transparent!important;
  padding:0!important;min-height:0!important;cursor:pointer;box-shadow:none!important;
  color:transparent!important}
[class*="st-key-r_"]:hover .rowcard,[class*="st-key-r_"]:hover .bk{background:var(--card2)}
/* 행 오른쪽 아래 ☆/★ — 추적관찰 담기·빼기 (카드 위에 겹쳐 둔다. 열로 나누면 좁은 화면에서 쌓인다) */
[class*="st-key-rw_"]{position:relative!important;margin:0!important}
[class*="st-key-wst_"]{position:absolute!important;right:3px!important;bottom:3px!important;
  width:32px!important;height:32px!important;min-height:0!important;margin:0!important;
  padding:0!important;z-index:6}
[class*="st-key-wst_"] [data-testid="stButton"]{width:100%!important;height:100%!important;
  min-height:0!important;margin:0!important;position:static!important}
[class*="st-key-wst_"] button{width:100%!important;height:100%!important;min-height:0!important;
  padding:0!important;margin:0!important;border-radius:8px!important;line-height:1!important;
  font-size:15px!important;border:0!important;background:transparent!important;
  color:var(--brass)!important;box-shadow:none!important}
[class*="st-key-wst_"] button:hover{background:var(--brassbg)!important}
.st-key-list{gap:0!important}
.st-key-list [data-testid="stVerticalBlock"]{gap:0!important}

/* ---------- 필터 ---------- */
.st-key-fgrid{display:grid;gap:9px}
@media(min-width:760px){.st-key-fgrid{grid-template-columns:1fr 1fr}}
.fh{display:flex;align-items:center;gap:7px;margin:0 0 6px}
.fh .n{width:19px;height:19px;border-radius:50%;background:var(--brass);color:#fdf8ec;
  font-size:10.5px;font-weight:700;display:grid;place-items:center;flex:0 0 auto}
.fh b{font-family:var(--serif);font-size:14px}
.fh i{font-style:normal;font-size:11px;color:var(--mute)}
.fnote{font-size:10.5px;color:var(--mute);margin-top:4px;line-height:1.45}
.sumline{font-size:11.5px;color:var(--mute);margin:2px 0 8px}
.sumline b{color:var(--ink2)}
.listhead{display:flex;align-items:center;gap:8px;margin:2px 2px 8px;flex-wrap:wrap}
.listhead .cnt{font-size:12.5px;color:var(--ink2);font-weight:600}
.listhead .cnt b{font-family:var(--mono);color:var(--ink);font-size:14px}

/* ---------- 차트북 카드 ---------- */
.st-key-bookgrid,.st-key-bookgrid2,.st-key-fgrid,.st-key-idxgrid{display:grid;gap:9px}
.st-key-bookgrid>[data-testid="stElementContainer"],.st-key-bookgrid2>[data-testid="stElementContainer"],
.st-key-fgrid>[data-testid="stElementContainer"],.st-key-idxgrid>[data-testid="stElementContainer"]{min-width:0}
@media(min-width:700px){.st-key-bookgrid,.st-key-bookgrid2{grid-template-columns:repeat(3,1fr)}}
@media(min-width:1000px){.st-key-bookgrid,.st-key-bookgrid2{grid-template-columns:repeat(4,1fr)}}
@media(min-width:760px){.st-key-fgrid{grid-template-columns:1fr 1fr}}
.st-key-bookgrid{gap:9px}
.bk{padding:10px 11px 9px;cursor:pointer;display:flex;flex-direction:column;gap:5px}
.bk .nm{font-size:13px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--ink)}
.bk .nm em{font-style:normal;font-size:10px;color:var(--mute);font-weight:400;display:block}
.bk .pv{font-family:var(--mono);font-size:14.5px;font-weight:600}
.bk .pc{font-size:11px;font-weight:600;font-family:var(--mono)}
.bk svg{width:100%;height:34px;display:block;margin:1px 0}
.bk .mam{font-size:9.5px;letter-spacing:.02em;display:flex;gap:6px;color:var(--mute);font-family:var(--mono)}
.bk .bksum{font-size:9.5px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  border-top:1px dashed var(--line2);padding-top:4px;margin-top:1px}

/* ---------- 부자회사원 타점 ---------- */
.bh{display:inline-flex;align-items:center;gap:4px;font-size:10px;font-weight:700;
  padding:2px 6px;border-radius:6px;border:1px solid var(--line);line-height:1.3;white-space:nowrap;font-family:var(--sans)}
.bh i{font-style:normal;font-family:var(--mono);font-weight:600;font-size:9.5px;opacity:.92}
.bh-break{color:var(--teal);border-color:var(--teal);background:var(--tealbg)}
.bh-pull{color:var(--brass);border-color:var(--brass2);background:var(--brassbg)}
.bh-hot{color:var(--warn);border-color:var(--warn);background:var(--warnbg)}
.bh-wait{color:var(--mute);border-color:var(--line);background:transparent}

/* ---------- RS(상대강도) 배지 ---------- */
.rsb{width:30px;height:30px;flex:0 0 auto;border-radius:9px;line-height:1;
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  border:1.5px solid var(--line);color:var(--mute);background:transparent;font-family:var(--sans)}
.rsb i{font-style:normal;font-size:6.5px;font-weight:700;letter-spacing:.06em;opacity:.88}
.rsb b{font-family:var(--mono);font-size:11.5px;font-weight:700;letter-spacing:-.04em;margin-top:1px}
.rsb.hi{border-color:var(--teal);color:var(--teal);background:var(--tealbg)}
.rss{font-family:var(--mono);font-size:9.5px;font-weight:700;color:var(--mute)}
.rss.hi{color:var(--teal)}
/* ---------- 신고가 돌파(점수와 별개) ---------- */
.nhb{display:inline-flex;align-items:center;gap:3px;flex:0 0 auto;font-size:10px;font-weight:700;
  padding:2px 6px;border-radius:6px;border:1px solid var(--up);color:var(--up);background:var(--upbg);
  line-height:1.3;white-space:nowrap;font-family:var(--sans)}
.nhb i{font-style:normal;font-family:var(--mono);font-weight:600;font-size:9.5px;opacity:.92}
.nhline{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:8px 0 2px;padding:7px 9px;
  border:1px dashed var(--line);border-radius:9px;background:var(--card2);
  font-size:11.5px;color:var(--ink2);font-family:var(--sans)}
.nhline b{font-size:11.5px;color:var(--up)}
.nhline.off b{color:var(--mute)}
.nhline span{font-size:10.5px;color:var(--mute)}
.rsline{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:8px 0 2px;padding:7px 9px;
  border:1px dashed var(--line);border-radius:9px;background:var(--card2);
  font-size:11.5px;color:var(--ink2);font-family:var(--sans)}
.rsline b{font-family:var(--mono);font-size:14px;color:var(--teal);letter-spacing:-.03em}
.rsline span{font-size:10.5px;color:var(--mute)}
.bhrules{margin-top:12px;border:1px solid var(--line2);border-left:3px solid var(--brass);border-radius:10px;
  background:var(--card2);padding:10px 12px 11px;display:grid;gap:6px}
.bhrules .hd{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap}
.bhrules .hd b{font-family:var(--serif);font-size:13.5px;color:var(--ink)}
.bhrules .hd span{font-size:10.5px;color:var(--mute)}
.bhrules .br{display:grid;grid-template-columns:52px 1fr;gap:8px;font-size:11.8px;color:var(--ink2);line-height:1.5}
.bhrules .br>b{font-size:10.5px;font-weight:700;color:var(--brass);letter-spacing:.01em;padding-top:1px}
.bhrules .br i{font-style:normal;font-family:var(--mono);font-size:11px;color:var(--ink)}
.bhrules .br.warn b{color:var(--warn)}
.bhrules .fn{font-size:10px;color:var(--mute);line-height:1.45;border-top:1px dashed var(--line);
  padding-top:6px;margin-top:2px}

/* ---------- 상세 패널 ---------- */
.grab{width:38px;height:4px;border-radius:4px;background:var(--line);margin:2px auto 10px}
.sh-h{display:flex;align-items:flex-start;gap:10px}
.sh-h .t{flex:1;min-width:0}
.sh-h h3{font-family:var(--serif);font-size:19px;margin:0;letter-spacing:-.02em}
.sh-h .sub{font-size:11.5px;color:var(--mute);font-family:var(--mono);margin-top:2px}
.sh-h .px{text-align:right}
.sh-h .px b{font-family:var(--mono);font-size:19px;display:block}
.sh-h .px span{font-size:12.5px;font-weight:600;font-family:var(--mono)}
.pillrow{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 2px}
.pill{font-size:10.5px;font-weight:600;border:1px solid var(--line);border-radius:999px;
  padding:3px 8px;color:var(--mute);font-family:var(--sans)}
.pill.on{border-color:var(--brass);color:var(--brass);background:var(--brassbg)}
table.tbl{width:100%;border-collapse:collapse;font-size:12px;margin:2px 0 4px}
table.tbl th,table.tbl td{padding:6px 4px;text-align:right;border-bottom:1px solid var(--line2);
  font-family:var(--mono);font-variant-numeric:tabular-nums}
table.tbl th{font-weight:600;color:var(--mute);font-size:10.5px;letter-spacing:.02em;font-family:var(--sans)}
table.tbl th:first-child,table.tbl td:first-child{text-align:left;font-family:var(--sans)}
.news{display:grid;gap:8px}
.news a{color:inherit;text-decoration:none;display:block;padding:8px 10px;border:1px solid var(--line2);
  border-radius:10px;background:var(--card2)}
.news a:hover{border-color:var(--brass2)}
.news .nt{font-size:12.5px;line-height:1.4;font-weight:600}
.news .nm2{font-size:10px;color:var(--mute);font-family:var(--mono);margin-top:3px;display:flex;
  gap:6px;flex-wrap:wrap}
.tag{font-family:var(--sans);font-weight:700;padding:1px 5px;border-radius:4px;font-size:9.5px;letter-spacing:.02em}
.tag.big{background:var(--upbg);color:var(--up)}
.tag.glob{background:var(--downbg);color:var(--down)}

/* ---------- 각주 ---------- */
.foot{font-size:10.5px;color:var(--mute);text-align:center;padding:18px 10px 4px;line-height:1.6}
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:12px;margin:6px 0}
.kv dt{color:var(--mute)}
.kv dd{margin:0;font-family:var(--mono);text-align:right}
.combo{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border:1px solid var(--line2);
  border-radius:12px;background:var(--card);margin-bottom:7px}
.combo .ci{flex:1;min-width:0}
.combo .cd{font-size:10.5px;color:var(--mute);font-family:var(--mono)}
.combo .cf{font-size:12px;color:var(--ink2);margin-top:2px;line-height:1.4}
.combo .cr{text-align:right;flex:0 0 auto}
.combo .cr b{display:block;font-family:var(--mono);font-size:14px}
.combo .cr span{font-size:10px;color:var(--mute)}

/* 스트림릿 기본 요소 다듬기 */
.stButton button{border-radius:8px;font-family:var(--sans)}
.stDownloadButton button{border-radius:8px;font-family:var(--sans)}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,[data-testid="stSelectbox"] div[data-baseweb="select"]{
  background:var(--card)!important;border-radius:10px!important}
[data-testid="stTextArea"] textarea{font-size:13.5px;line-height:1.6}
[data-testid="stDataFrame"]{border:1px solid var(--line2);border-radius:12px;overflow:hidden}
.stDownloadButton button[data-testid="stBaseButton-secondary"],
[data-testid="stBaseButton-secondary"]{background:var(--card);border-color:var(--line);color:var(--ink2)}
.stAlert{border-radius:10px;font-size:12.5px}
[data-testid="stCaptionContainer"]{color:var(--mute)}
@media(max-width:640px){
  .block-container{padding:.9rem 12px 2rem!important}
  .bar{padding-bottom:8px}
  .bar .brand{font-size:16.5px}
  .st-key-refresh{margin-top:-44px;padding-right:32px}
  .st-key-nav button{font-size:11.5px!important;padding:7px 0 8px!important}
  /* 좁은 화면에서도 탭 줄은 한 줄로 유지(스트림릿이 세로로 쌓지 않게) */
  .st-key-nav [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:0!important}
  .st-key-nav [data-testid="stColumn"]{width:auto!important;flex:1 1 0!important;min-width:0!important}
  .sec-h{margin:16px 2px 8px}
  .idx .val{font-size:21px}
}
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


def f_yoy(v, digits=1):
    """YoY 증가율 — 소수점 한 자리."""
    if v is None:
        return "—"
    try:
        if pd.isna(v):
            return "—"
    except Exception:
        return "—"
    return f"{v:+.{digits}f}%"


def f_eok(v_won):
    """원 단위 시가총액 → '1.2조' / '7,985억'."""
    if v_won is None:
        return "—"
    try:
        if pd.isna(v_won) or not v_won:
            return "—"
    except Exception:
        return "—"
    eok = float(v_won) / 1e8
    if eok >= 10000:
        return f"{eok / 10000:,.1f}조"
    return f"{eok:,.0f}억"


def f_eok2(v_eok):
    """억 단위 값(거래대금) → '2.05조' / '1,307억'."""
    if v_eok is None:
        return "—"
    try:
        if pd.isna(v_eok) or not v_eok:
            return "—"
    except Exception:
        return "—"
    v = float(v_eok)
    if v >= 10000:
        return f"{v / 10000:,.2f}조"
    return f"{v:,.0f}억"


def pct_color(v):
    if v is None:
        return MUTE
    try:
        if pd.isna(v):
            return MUTE
    except Exception:
        pass
    return UP if v > 0 else (DOWN if v < 0 else MUTE)


def cx(v):
    """등락 방향 클래스."""
    if v is None:
        return "flat"
    try:
        if pd.isna(v):
            return "flat"
    except Exception:
        return "flat"
    return "up" if v > 0 else ("down" if v < 0 else "flat")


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
        height=height,
        margin=dict(l=4, r=4, t=24, b=4),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Pretendard, -apple-system, 'Malgun Gothic', sans-serif",
                  size=11.5, color=INK2),
        hovermode="x unified",
        hoverlabel=dict(bgcolor=CARD, bordercolor=LINE, font=dict(color=INK, size=11)),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0,
                    font=dict(size=10, color=MUTE), bgcolor="rgba(0,0,0,0)"),
        dragmode=False,
    )
    fig.update_xaxes(gridcolor="rgba(139,106,55,.10)", zeroline=False,
                     showspikes=False, rangeslider_visible=False,
                     tickfont=dict(size=10, color=MUTE), linecolor=LINE)
    fig.update_yaxes(gridcolor="rgba(139,106,55,.10)", zeroline=False,
                     tickfont=dict(size=10, color=MUTE), side="right")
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
            "sc": round(float(s.get("sc") or 0), 1),
            "pts": s.get("pts") or [],
            "rs": s.get("rs"),
            "nh": int(s.get("nh") or 0), "nhv": s.get("nhv"), "nhp": s.get("nhp"),
            "nhd": s.get("nhd"), "nhw": s.get("nhw"),
            "d0": int(dots[0]) if len(dots) > 0 else 0,
            "d1": int(dots[1]) if len(dots) > 1 else 0,
            "d2": int(dots[2]) if len(dots) > 2 else 0,
            "d3": int(dots[3]) if len(dots) > 3 else 0,
            "d4": int(dots[4]) if len(dots) > 4 else 0,
            "bigt": s.get("bigt") or "", "globt": s.get("globt") or "",
        })
    # 부자회사원 타점 — 20일선 이격도와 진입 타점(돌파/눌림/이격주의/대기)
    for r in recs:
        bh = scoring.bh_point(r["price"], r["ma20"], r["c1"], r["c2"], r["c3"])
        r["disp"], r["bh_k"], r["bh_t"] = bh["d"], bh["k"], bh["t"]
    df = pd.DataFrame(recs)
    if df.empty:
        return {"error": "스냅샷에 종목이 없습니다."}
    for col in ("price", "pct", "tval", "mcap", "ma20", "ma50", "ma150", "ma200",
                "c2x", "fsum", "osum", "rev", "op", "sc", "c1d", "disp", "rs",
                "nhv", "nhp", "nhd", "nhw"):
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
    ss.setdefault("watch", u.get("watch") or list(WATCH_DEFAULT))
    ss.setdefault("notes", u.get("notes") or {})
    ss.setdefault("combos", u.get("combos") or [])
    ss.setdefault("memo", u.get("memo") or "")
    ss.setdefault("F", default_filters())
    ss.setdefault("live", {})
    ss.setdefault("live_at", 0)
    ss.setdefault("live_nonce", 0)
    ss.setdefault("book_code", PIN_CODE)
    ss.setdefault("book_open", False)
    ss.setdefault("flash", None)
    ss.setdefault("bt", {})
    ss.setdefault("detail_code", None)
    ss.setdefault("detail_dismissed", False)
    ss.setdefault("n_show", 50)
    ss.setdefault("m_which", "코스피")
    ss.setdefault("m_period", "6M")
    ss.setdefault("sec_all", False)


def default_filters():
    return {"c": [], "cm": "or", "s": [], "sm": "or", "mat": [], "hot": False,
            "sec": [], "e": [], "q": "", "min": 0, "min_tval": 100, "min_mcap": 4000,
            "exh": False, "wl": False, "rs_min": 0, "nh": False, "sort": "점수 순"}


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
        ss["f_exh"] = bool(pf.get("exh"))
        ss["f_rs"] = bool(pf.get("rs_min"))
        ss["f_nh"] = bool(pf.get("nh"))
        ss["f_wl"] = bool(pf.get("wl"))
        ss["f_sec"] = list(pf.get("sec", []))
        ss["f_q"] = pf.get("q", "")
        ss["f_min"] = float(pf.get("min", 0) or 0)
        ss["f_min_tval"] = int(pf.get("min_tval", 100) or 0)
        ss["f_min_mcap"] = int(pf.get("min_mcap", 4000) or 0)
        ss["f_sort"] = pf.get("sort") or "점수 순"
        ss["F"] = dict(default_filters(), **pf)
        ss["n_show"] = 50
    pc = ss.pop("_pending_code", None)
    if pc:
        ss["book_code"] = pc
        ss["book_open"] = True


def navigate(page: str, code: str | None = None, filters: dict | None = None):
    ss = st.session_state
    ss["_pending_nav"] = page
    ss["detail_code"] = None
    ss["detail_dismissed"] = False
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
    """차 → 수 → 재 → 시 → 실 순서로 누적 마스크."""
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
    mn = float(F.get("min") or 0)
    if mn > 0:
        m &= df["sc"] >= mn
    # ★ 추적관찰만 보기 — 내가 담은 종목이 기준이므로 거래대금·시총 하한은 풀어 준다
    watch_only = bool(F.get("wl"))
    if watch_only:
        m &= df["code"].isin(watch_codes())
    else:
        mt = int(F.get("min_tval") or 0)
        if mt > 0:
            m &= df["tval"].fillna(0) >= mt
        mm_cap = int(F.get("min_mcap") or 0)
        if mm_cap > 0:
            m &= (df["mcap"].fillna(0) / 1e8) >= mm_cap
    if F.get("exh"):
        m &= df["bh_k"] != "hot"
    if F.get("nh"):
        m &= df["nh"].fillna(0) == 1
    rs_min = int(F.get("rs_min") or 0)
    if rs_min > 0 and "rs" in df.columns and df["rs"].notna().any():
        m &= df["rs"].fillna(0) >= rs_min
    out = df[m].copy()
    key, asc = SORTS.get(F.get("sort") or "점수 순", SORTS["점수 순"])
    cols = [k for k in key if k in out.columns]
    if cols:
        out = out.sort_values(cols, ascending=asc).reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))
    return out, [int(x.sum()) for x in masks]


def filter_summary(F: dict):
    parts = []
    watch_only = bool(F.get("wl"))
    short_c = {"c1": "200일선 돌파", "c2": "신고가", "c3": "정배열"}
    if F.get("c"):
        parts.append("차(" + "+".join(short_c.get(k, k) for k in F["c"]) + ")")
    if F.get("s"):
        parts.append("수(" + "+".join("외국인" if k == "f" else "기관" for k in F["s"]) + ")")
    if F.get("mat"):
        parts.append("재(" + "+".join("1조" if k == "big" else "해외" for k in F["mat"]) + ")")
    if F.get("hot"):
        parts.append("시(상승업종)")
    if F.get("sec"):
        secs = F["sec"]
        parts.append("시(" + ", ".join(secs[:2]) + (" 외 %d" % (len(secs) - 2) if len(secs) > 2 else "") + ")")
    if F.get("e"):
        parts.append("실(" + "+".join({"rev": "매출", "op": "영업익", "turn": "흑전"}[k] for k in F["e"]) + ")")
    if F.get("min"):
        parts.append("%.1f점↑" % float(F["min"]))
    if F.get("min_tval") and not watch_only:
        parts.append("거래대금 %s↑" % f"{int(F['min_tval']):,}억")
    if F.get("min_mcap") and not watch_only:
        parts.append("시총 %s↑" % f"{int(F['min_mcap']):,}억")
    if F.get("exh"):
        parts.append("과열 제외")
    if F.get("rs_min"):
        parts.append("RS %d↑" % int(F["rs_min"]))
    if F.get("nh"):
        parts.append("신고가 돌파")
    if F.get("wl"):
        parts.append("★ 추적관찰만")
    if F.get("q"):
        parts.append("'%s'" % F["q"])
    return " · ".join(parts) if parts else "조건 없음(전체)"


# ================================================================ 내보내기 자료
def export_frame(df: pd.DataFrame):
    yn = {1: "O", 0: ""}
    out = pd.DataFrame({
        "종목명": df["name"], "코드": df["code"], "시장": df["market"], "업종": df["sector"],
        "현재가": df["price"], "등락률(%)": df["pct"], "총점": df["sc"].round(1),
        "RS": df["rs"] if "rs" in df.columns else "",
        "신고가돌파": df["nh"].map(yn) if "nh" in df.columns else "",
        "신고가거래량(배)": df["nhv"] if "nhv" in df.columns else "",
        "차트": df["d0"].map(yn), "수급": df["d1"].map(yn), "재료": df["d2"].map(yn),
        "시황": df["d3"].map(yn), "실적": df["d4"].map(yn),
        "외국인5일(주)": df["fsum"], "기관5일(주)": df["osum"],
        "매출YoY(%)": df["rev"], "영업이익YoY(%)": df["op"], "흑자전환": df["turn"].map(yn),
        "200일선돌파(일전)": df["c1d"], "전고점대비(%)": df["c2x"],
        "타점": df["bh_t"], "20일선이격(%)": df["disp"],
        "거래대금(억)": df["tval"], "시가총액(억)": (df["mcap"] / 1e8).round(0),
    })
    return out


def to_xlsx(df: pd.DataFrame, sheet="스크리너", meta=None) -> bytes:
    from openpyxl import load_workbook  # noqa: F401  (엔진 확인용)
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
                               (150, "150SMA", MUTE), (200, "200SMA", "#a5977c")):
                series = ema(cl, n) if n == 20 else sma(cl, n)
                ys = series[n0:]
                if any(v is not None for v in ys):
                    fig.add_trace(go.Scatter(x=x, y=ys, mode="lines", name=nm,
                                             line=dict(color=col, width=1.05,
                                                       dash="dot" if n >= 150 else "solid"),
                                             hovertemplate="%{y:,.2f}<extra>" + nm + "</extra>"))
    if compare:
        fig.add_hline(y=100, line_dash="dot", line_color="#b9aa8c", line_width=1)
    elif syms and (blk := bundle["indices"].get(syms[0])) and len(blk["df"]):
        # 현재 지수 수평선 + 가격 라벨
        lastv = float(blk["df"]["c"].iloc[-1])
        col = shades.get(syms[0], BRASS)
        fig.add_hline(y=lastv, line_dash="dot", line_color=col, line_width=1)
        fig.add_annotation(x=1, xref="paper", y=lastv, yref="y", text=f" {lastv:,.0f} ",
                           showarrow=False, xanchor="right", yanchor="bottom",
                           bgcolor=col, bordercolor=col, borderpad=2,
                           font=dict(color="#fdf8ec", size=10))
    fig.update_yaxes(tickformat=",.2f" if compare else ",.0f")
    fig.update_xaxes(tickformat="%y.%m", hoverformat="%Y.%m.%d")
    plot_layout(fig, height=300)
    fig.update_layout(margin=dict(l=4, r=44, t=24, b=4))
    return fig


def stock_chart(bdf: pd.DataFrame, period="6M"):
    """종가선 + 이동평균 — 미니앱 상세와 같은 모양.

    가격 축 눈금(천 단위 콤마), 현재가 수평선과 가격 라벨, 기간 최고·최저 라벨,
    마우스·터치 호버 시 날짜별 가격과 이동평균선 값을 함께 보여 준다.
    """
    if bdf is None or bdf.empty:
        return None
    p = {"3M": 63, "6M": 126, "1Y": 260}[period]
    d = bdf.iloc[-p:] if p < len(bdf) else bdf
    cl = bdf["c"].tolist()
    n0 = len(bdf) - len(d)
    ma = {20: ema(cl, 20), 50: sma(cl, 50), 150: sma(cl, 150), 200: sma(cl, 200)}
    up = cl[-1] >= cl[n0]
    line_col = UP if up else DOWN
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03,
                        row_heights=[0.78, 0.22])
    fig.add_trace(go.Scatter(x=d["d"], y=d["c"], mode="lines", name="종가",
                             line=dict(color=line_col, width=1.8),
                             fill="tozeroy", fillcolor="rgba(192,57,43,.06)" if up else "rgba(43,90,168,.06)",
                             hovertemplate="%{y:,.0f}원"), row=1, col=1)
    for n, col, width in ((20, BRASS, 1.1), (50, TEAL, 1.05),
                          (150, MUTE, 1.0), (200, "#a5977c", 1.0)):
        ys = ma[n][n0:]
        if any(v is not None for v in ys):
            fig.add_trace(go.Scatter(x=d["d"], y=ys, mode="lines", name=f"{n}일선",
                                     line=dict(color=col, width=width,
                                               dash="dot" if n >= 150 else "solid"),
                                     hovertemplate="%{y:,.0f}원"),
                          row=1, col=1)
    vcol = [UP if c >= o else DOWN for o, c in zip(d["o"], d["c"])]
    fig.add_trace(go.Bar(x=d["d"], y=d["v"], name="거래량",
                         marker=dict(color=vcol, opacity=.28), showlegend=False,
                         hovertemplate="%{y:,.0f}주"), row=2, col=1)

    # 기간 최고·최저 지점에 점과 라벨(선과 겹쳐도 읽히게 배경을 깐다)
    cv = d["c"].to_numpy()
    hi_i, lo_i = int(cv.argmax()), int(cv.argmin())
    hi, lo = float(cv[hi_i]), float(cv[lo_i])
    last = float(cv[-1])
    half = len(cv) / 2
    for idx, val, col, nm in ((hi_i, hi, BRASS, "최고"), (lo_i, lo, TEAL, "최저")):
        fig.add_trace(go.Scatter(x=[d["d"].iloc[idx]], y=[val], mode="markers",
                                 marker=dict(size=6, color=col, line=dict(width=0)),
                                 showlegend=False, hoverinfo="skip"), row=1, col=1)
        right = idx > half
        fig.add_annotation(x=d["d"].iloc[idx], y=val, xref="x", yref="y",
                           text=f"{nm} {val:,.0f}", showarrow=False, yanchor="middle",
                           xanchor="right" if right else "left",
                           xshift=-8 if right else 8,
                           font=dict(size=9.5, color=col), bgcolor=CARD,
                           bordercolor=col, borderwidth=.5, borderpad=2)

    # 현재가 수평선 + 가격 라벨 (차트 안 오른쪽)
    fig.add_hline(y=last, line=dict(color=line_col, width=1, dash="dot"), row=1, col=1)
    fig.add_annotation(x=1, xref="paper", y=last, yref="y",
                       text=f" {last:,.0f} ", showarrow=False,
                       xanchor="right", yanchor="bottom", bgcolor=line_col,
                       bordercolor=line_col, borderpad=2.5,
                       font=dict(color="#fdf8ec", size=10.5))

    plot_layout(fig, height=380)
    fig.update_layout(hovermode="x unified", margin=dict(l=4, r=54, t=24, b=4), bargap=.35)
    fig.update_xaxes(rangeslider_visible=False, hoverformat="%Y.%m.%d",
                     showspikes=True, spikemode="across", spikesnap="cursor",
                     spikethickness=1, spikecolor="rgba(139,106,55,.45)",
                     spikedash="dot", tickformat="%y.%m", nticks=7)
    fig.update_yaxes(tickformat=",.0f", row=1, col=1)
    fig.update_yaxes(tickformat=".2s", row=2, col=1)
    # 첫 값이 0에서 시작하지 않도록 축을 데이터에 맞춘다 (200일선까지 포함)
    m200 = [v for v in ma[200][n0:] if v]
    lo_r = min([lo] + m200)
    hi_r = max([hi] + m200)
    fig.update_yaxes(range=[lo_r * 0.985, hi_r * 1.02], row=1, col=1)
    return fig


def sparkline(vals, color, w=120, h=34):
    """차트북 카드용 미니 선그래프 (SVG 문자열)."""
    vals = [v for v in (vals or []) if v is not None]
    if len(vals) < 2:
        return ""
    mn, mx = min(vals), max(vals)
    if mx == mn:
        mx = mn + 1
    n = len(vals)
    pts = " ".join(f"{i * w / (n - 1):.1f},{h - 3 - (v - mn) / (mx - mn) * (h - 6):.1f}"
                   for i, v in enumerate(vals))
    return (f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none">'
            f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.4" '
            f'stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>')


# ================================================================ HTML 조각
def sec_h(title: str, sub: str = "") -> str:
    return (f'<div class="sec-h"><h2>{esc(title)}</h2>'
            f'<span>{esc(sub)}</span><div class="ln"></div></div>')


def dots_html(row, gap: int = 3) -> str:
    out = []
    for i, ch in enumerate(DOT_CHARS):
        on = " on" if row.get(f"d{i}") else ""
        out.append(f'<span class="dot{on}" data-l="{ch}"></span>')
    return f'<span class="dots" style="gap:{gap}px">' + "".join(out) + "</span>"


def row_meta(r) -> list[str]:
    out = []
    if r.get("mcap"):
        out.append("시총 " + f_eok(r.get("mcap")))
    if r.get("tval"):
        out.append("거래 " + f_eok2(r.get("tval")))
    if r.get("fok"):
        fs = int(r.get("fs") or 0)
        out.append("외국인 " + (f"{fs}일 연속" if fs >= 3 else "5일 순매수"))
    if r.get("ook"):
        os_ = int(r.get("os") or 0)
        out.append("기관 " + (f"{os_}일 연속" if os_ >= 3 else "5일 순매수"))
    if r.get("rev") is not None and not pd.isna(r.get("rev")):
        out.append("매출 " + f_yoy(r["rev"]))
    if r.get("op") is not None and not pd.isna(r.get("op")):
        out.append("영업 " + f_yoy(r["op"]))
    if r.get("turn"):
        out.append("흑자전환")
    if r.get("c1"):
        out.append("200일선 돌파" + (f" D-{int(r['c1d'])}" if r.get("c1d") is not None
                                     and not pd.isna(r.get("c1d")) else ""))
    if r.get("c2") and r.get("c2x") is not None and not pd.isna(r.get("c2x")):
        out.append("신고가 " + f"{r['c2x']:+.1f}%")
    if r.get("c3"):
        out.append("정배열")
    if not out:
        out.append(r.get("sector") or "")
    return out[:5]


def is_watch(code: str) -> bool:
    return str(code) in [str(c) for c in st.session_state.get("watch", [])]


def watch_codes() -> list[str]:
    return [str(c) for c in (st.session_state.get("watch") or []) if c]


def toggle_watch(code: str, name: str | None = None) -> bool:
    """추적관찰 담기/빼기 — user_state.json 에 저장한다. 담았으면 True."""
    ss = st.session_state
    code = str(code)
    w = watch_codes()
    if code in w:
        w.remove(code)
        on = False
    else:
        w.append(code)
        on = True
    ss["watch"] = w
    save_user_state()
    nm = name or code
    flash(f"{nm} — {'★ 추적관찰에 담았습니다' if on else '추적관찰에서 뺐습니다'}")
    return on


def bh_badge(row, wait: bool = False) -> str:
    """부자회사원 타점 배지 — 돌파 / 눌림 / 이격주의 (대기는 wait=True 일 때만)."""
    k = row.get("bh_k") or "na"
    if k == "na" or (k == "wait" and not wait):
        return ""
    t = row.get("bh_t") or "대기"
    d = row.get("disp")
    dtxt = "" if d is None or pd.isna(d) else f' <i>{float(d):+.1f}%</i>'
    return f'<span class="bh bh-{k}">{esc(t)}{dtxt}</span>'


def rs_badge(row) -> str:
    """RS(상대강도) 1~99 배지 — 80 이상이면 청록으로 강조. 자료가 없으면 그리지 않는다."""
    v = row.get("rs")
    if v is None or pd.isna(v):
        return ""
    v = int(round(float(v)))
    top = max(1, 100 - v)
    tip = f"RS(상대강도) {v} — 전체 종목 중 최근 3~12개월 수익률 상위 {top}%"
    return (f'<span class="rsb{" hi" if v >= 80 else ""}" title="{esc(tip)}">'
            f'<i>RS</i><b>{v}</b></span>')


def rs_text(row) -> str:
    """차트북 카드용 짧은 RS 글자 — RS 94."""
    v = row.get("rs")
    if v is None or pd.isna(v):
        return ""
    v = int(round(float(v)))
    return f'<span class="rss{" hi" if v >= 80 else ""}">RS {v}</span> '


def nh_badge(row) -> str:
    """신고가 돌파 배지 — 직전 250거래일 고점을 오늘 처음 넘은 종목만. 없으면 빈 문자열."""
    flag = row.get("nh")
    if flag is None or pd.isna(flag) or int(flag) != 1:
        return ""
    vr = row.get("nhv")
    hi = row.get("nhp")
    gap = row.get("nhd")
    w = int(row.get("nhw") or 250)
    hitxt = (f"{int(round(float(hi))):,}원"
             if hi is not None and not pd.isna(hi) else "전고점")
    bits = [f"직전 {w}거래일 최고 종가 {hitxt}을 오늘 처음 넘었습니다"]
    if gap is not None and not pd.isna(gap):
        bits.append(f"돌파 {float(gap):+.2f}%")
    vtxt = ""
    if vr is not None and not pd.isna(vr):
        vtxt = f'<i>×{float(vr):.1f}</i>'
        bits.append(f"거래량 {float(vr):.1f}배")
    return (f'<span class="nhb" title="{esc(" · ".join(bits))}">신고가 돌파'
            f'{" " + vtxt if vtxt else ""}</span>')


def row_html(r, live=None) -> str:
    code = str(r["code"])
    price = f_int(r.get("price"))
    pct = r.get("pct")
    if live and live.get("price"):
        price = f_int(live["price"])
        pct = live.get("pct")
    sc = round(float(r.get("sc") or 0), 1)
    scls = " s5" if sc >= 5 else (" s4" if sc >= 4 else (" s3" if sc >= 3 else ""))
    meta = " · ".join(row_meta(r))
    rbadge = rs_badge(r)
    return (
        f'<div class="rowcard{" pinned" if is_watch(code) else ""}{" rsx" if rbadge else ""}">'
        f'<div class="rl"><span class="score{scls}">{sc:.1f}</span>'
        f'{rbadge}'
        f'<div class="rid"><b>{esc(r.get("name"))}</b>'
        f'<em>{esc(r.get("sector"))} · {code}</em></div>'
        f'<div class="rp"><b>{price}</b><span class="{cx(pct)}">{f_pct(pct)}</span></div></div>'
        f'<div class="rr" style="padding-right:26px">{nh_badge(r)}{bh_badge(r)}{dots_html(r)}'
        f'<span class="rmeta">{esc(meta)}</span></div>'
        f'</div>'
    )


def clickable(key: str, html: str, label: str = "›") -> bool:
    """카드/행 전체를 누를 수 있게 감싼다 (투명 버튼을 카드 위에 겹침).

    버튼은 CSS로 카드 위에 겹쳐 투명하게 만든다. CSS가 닿지 않는 환경에서도
    카드 아래에 작은 ‘›’ 버튼으로 남아 눌러 쓸 수 있다.
    """
    with st.container(key=f"r_{key}"):
        st.markdown(html, unsafe_allow_html=True)
        return st.button(label, key=f"rbtn_{key}")


def idx_card_html(bundle, sym, live, selected) -> str:
    blk = bundle["indices"].get(sym)
    if not blk:
        return (f'<div class="card idx"><div class="top"><div class="nm">{esc(sym)}</div></div>'
                f'<div class="empty">자료 없음</div></div>')
    closes, vols = blk["closes"], blk["vols"]
    ph = market_phase(closes[-260:], vols[-260:]) if len(closes) >= 70 else market_phase(closes, vols)
    price = closes[-1]
    pct = (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 else 0
    chg = closes[-1] - closes[-2] if len(closes) > 1 else 0
    if live and live.get("price"):
        price = live["price"]
        if live.get("pct") is not None:
            pct = live["pct"]
        if live.get("change") is not None:
            chg = live["change"]
    why = [
        "20EMA " + ("위" if ph["a20"] else "아래"),
        "50선 " + ("위" if ph["a50"] else "아래"),
        "150선 " + ("위" if ph["a150"] else "아래"),
        "분산일 " + str(ph["dist"]) + "일",
        "고점대비 " + (f"{ph['dd']:+.1f}%" if ph["dd"] is not None else "—"),
    ]
    arrow = "▲" if chg > 0 else ("▼" if chg < 0 else "—")
    return (
        f'<div class="card idx{" sel" if selected else ""}">'
        f'<div class="top"><div class="nm">{esc(blk["name"])}</div>'
        f'<div class="phase ph-{ph["k"]}">{esc(ph["label"])}</div></div>'
        f'<div class="val">{price:,.2f}</div>'
        f'<div class="chg {cx(pct)}">{arrow} {abs(chg):,.2f} · {f_pct(pct)}</div>'
        f'<div class="why">' + "".join(f"<i>{esc(w)}</i>" for w in why) + "</div></div>"
    )


def dist_html(df: pd.DataFrame) -> str:
    band = df["sc"].apply(lambda v: 0 if pd.isna(v) else max(0, min(5, int(float(v)))))
    dist = band.value_counts().reindex(range(0, 6), fill_value=0).sort_index()
    mx = max(int(dist.max()), 1)
    bars = ""
    for i, v in dist.items():
        hgt = max(3, round(int(v) / mx * 52))
        color = "var(--brass)" if i >= 4 else ("var(--brass2)" if i >= 3 else "var(--line)")
        lab = f"{i}점대" if i < 5 else "5.0"
        bars += (f'<div class="dcol"><div class="dbar" style="height:{hgt}px;background:{color};'
                 f'opacity:{1 if i >= 3 else .55}"></div>'
                 f'<div class="dlab">{lab}</div><div class="dval mono">{int(v):,}</div></div>')
    n3 = int(dist.loc[3:5].sum())
    return (f'<div class="card" style="padding:11px 13px"><div class="dist">{bars}</div>'
            f'<div class="dnote">3점 이상 <b>{n3:,}</b>종목 · 스크리너에서 조건을 좁혀 보세요</div></div>')


def sector_row_html(s) -> str:
    avg = s.get("avg")
    avg = 0 if avg is None or (isinstance(avg, float) and pd.isna(avg)) else float(avg)
    width = min(100, abs(avg) * 14)
    color = "var(--up)" if avg >= 0 else "var(--down)"
    hot = (' <span class="hotmark">▲ 단체 상승</span>' if bool(s.get("hot")) else "")
    return (
        f'<div class="rowcard" style="padding:8px 11px">'
        f'<div class="rl"><div class="rid"><b style="font-size:13px">{esc(s.get("n"))}{hot}</b>'
        f'<em>{int(s.get("k") or 0)}종목 · 상승 {int(s.get("up") or 0)}%</em></div>'
        f'<div class="rp"><b class="{cx(avg)}" style="font-size:13px">{f_pct(avg)}</b></div></div>'
        f'<div class="rr" style="padding-left:0;margin-top:4px">'
        f'<div class="bar-line"><i style="width:{width:.0f}%;background:{color}"></i></div></div></div>'
    )


def sector_rows_html(sec: pd.DataFrame, limit: int | None = 10) -> str:
    if sec.empty:
        return '<div class="empty">업종 시황 자료가 없습니다.</div>'
    show = sec if limit is None else sec.head(limit)
    return "".join(sector_row_html(r) for _, r in show.iterrows())


def news_html(items) -> str:
    rows = []
    for x in items:
        tags = ""
        if x.get("b"):
            tags += '<span class="tag big">대규모</span>'
        if x.get("g"):
            tags += '<span class="tag glob">해외</span>'
        dt = str(x.get("dt") or "")
        dtxt = f"{dt[4:6]}.{dt[6:8]} {dt[8:10]}:{dt[10:12]}" if len(dt) >= 12 else ""
        inner = (f'<div class="nt">{esc(x.get("t"))}</div>'
                 f'<div class="nm2"><span>{esc(x.get("o") or "")}</span>'
                 f'<span>{dtxt}</span>{tags}</div>')
        if x.get("u"):
            rows.append(f'<a href="{esc(x["u"])}" target="_blank" rel="noopener">{inner}</a>')
        else:
            rows.append(f'<div class="nitem">{inner}</div>')
    return '<div class="news">' + "".join(rows) + "</div>"


# ================================================================ 상단 바 · 탭
def topbar(bundle):
    ss = st.session_state
    asof = (bundle.get("asof") or "—").replace("-", ".")
    n = f_int(bundle.get("universe") or len(bundle["stocks"]))
    live_at = ss.get("live_at") or 0
    free_note = ""
    if live_at:
        free_note = f" · 실시간 {datetime.fromtimestamp(live_at, KST):%H:%M}"
    st.markdown(
        f'<div class="bar"><div class="seal">書</div>'
        f'<div class="brand">추세추종 서재'
        f'<em>전종목 스캔 {asof} · {n}종목{free_note}</em></div></div>',
        unsafe_allow_html=True)
    with st.container(key="refresh"):
        if st.button("↻ 실시간 갱신", key="btn_refresh", width="content"):
            do_live_refresh(bundle)


def nav_bar():
    ss = st.session_state
    with st.container(key="nav"):
        cols = st.columns(len(NAV), gap="small")
        for c, name in zip(cols, NAV):
            with c:
                active = ss.get("nav") == name
                if st.button(name, key=f"nav_{name}", width="stretch",
                             type="primary" if active else "secondary"):
                    if not active:
                        navigate(name)


def do_live_refresh(bundle):
    ss = st.session_state
    if time.time() - (ss.get("live_at") or 0) < REFRESH_MIN_GAP:
        flash("방금 새로고침했습니다. 20초 뒤에 다시 시도해 주세요.", "info")
        st.rerun()
        return
    df = bundle["stocks"]
    codes = [PIN_CODE] + [c for c in ss.get("watch", []) if c != PIN_CODE]
    codes += df.head(20)["code"].tolist()
    if ss.get("book_code"):
        codes.append(ss["book_code"])
    if ss.get("detail_code"):
        codes.append(ss["detail_code"])
    codes = list(dict.fromkeys([str(c) for c in codes if c]))[:70]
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
    elif not ss.get("flash"):
        flash("지금은 실시간 시세를 받을 수 없습니다. 잠시 뒤 다시 시도해 주세요.", "warn")
    st.rerun()


def scanbar(bundle) -> str:
    ss = st.session_state
    asof = (bundle.get("asof") or "—").replace("-", ".")
    n = f_int(bundle.get("universe") or len(bundle["stocks"]))
    gen = bundle.get("generated") or 0
    scan_txt = datetime.fromtimestamp(gen, KST).strftime("%m.%d %H:%M") if gen else asof
    live_at = ss.get("live_at") or 0
    live_txt = datetime.fromtimestamp(live_at, KST).strftime("%H:%M") if live_at else "—"
    return (f'<div class="scanbar">'
            f'<div class="sb"><b>전종목 스캔</b>{esc(scan_txt)}<span>{n}종목</span></div>'
            f'<div class="sb live"><b>실시간</b><span>{live_txt}</span>주요 종목만 시세 갱신</div>'
            f'</div>')


# ================================================================ 1. 시장
def page_market(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    live = ss.get("live") or {}

    st.markdown(scanbar(bundle), unsafe_allow_html=True)
    st.markdown(sec_h("시장 상황", "20EMA · 50 · 150선 위치, 분산일, 고점 낙폭으로 판정"),
                unsafe_allow_html=True)

    # 지수 카드 두 장 (누르면 아래 차트가 그 지수로 바뀐다)
    which_now = ss.get("m_which") or "코스피"
    with st.container(key="idxgrid"):
        for sym, kor in (("KOSPI", "코스피"), ("KOSDAQ", "코스닥")):
            if clickable(f"idx_{sym}", idx_card_html(bundle, sym, live.get(sym),
                                                     which_now == kor),
                         label="›"):
                ss["m_which"] = kor
                st.rerun()

    # 차트 카드
    with st.container(border=True, key="card_chart"):
        which = st.segmented_control("지수", ["코스피", "코스닥", "둘 다 비교"],
                                     key="m_which", label_visibility="collapsed")
        period = st.segmented_control("기간", ["3M", "6M", "1Y"],
                                      key="m_period", label_visibility="collapsed")
        compare = (which or "코스피") == "둘 다 비교"
        if compare:
            syms = ("KOSPI", "KOSDAQ")
        elif (which or "코스피") == "코스닥":
            syms = ("KOSDAQ",)
        else:
            syms = ("KOSPI",)
        st.plotly_chart(index_chart(bundle, syms, period or "1Y", compare),
                        width="stretch", config=PLOT_CFG, key="m_idx_chart")
        st.caption("20EMA(금) · 50일선(청록) · 150/200일선(점선). ‘둘 다 비교’는 기간 첫날을 100으로 맞춥니다.")

    # 점수 분포
    st.markdown(sec_h("차·수·재·시·실", "전 종목 점수 분포"), unsafe_allow_html=True)
    st.markdown(dist_html(df), unsafe_allow_html=True)
    with st.expander("점수는 이렇게 매깁니다 (0.0~5.0)", expanded=False):
        st.markdown(
            "- **차·수·재·시·실** 항목마다 0.00~1.00 점수를 매기고, 다섯 개를 더해 소수점 첫째 자리까지 보여 줍니다. "
            "같은 4개 조건이라도 돌파 강도·수급 규모·업종 탄력·실적 성장률에 따라 3.2, 3.8처럼 달라집니다.\n"
            "- **조건을 채운 항목**은 기본 0.60점에 강도 가산점(최대 +0.40)을 더하고, **못 채운 항목**은 조건에 "
            "얼마나 가까웠는지에 따라 0~0.30점입니다.\n"
            "- **차트** — 강한 돌파·신고가·정배열을 겹쳐 채울수록, 돌파가 최근일수록, 전고점에 가까울수록, "
            "200일선 위로 적당히 벌어질수록 높습니다.\n"
            "- **수급** — 외국인과 기관이 함께 순매수하고, 5일 순매수량이 상장주식수의 0.5~1%를 넘을 때 높습니다.\n"
            "- **재료** — 1조 이상 투자·수주와 해외 대기업 언급이 함께 있을 때 높습니다.\n"
            "- **시황** — 업종 등락률과 상승 비율이 높을수록, **실적** — 매출·영업이익 증가율이 클수록 높습니다.")

    # 업종 시황
    sec = bundle["sectors"]
    st.markdown(sec_h("업종 시황", f"오늘 업종별 등락 · 상승 비율 · 전체 {len(sec)}개"),
                unsafe_allow_html=True)
    if sec.empty:
        st.markdown('<div class="empty">업종 시황 자료가 없습니다.</div>', unsafe_allow_html=True)
        return
    show_all = bool(ss.get("sec_all"))
    rows = sec if show_all else sec.head(10)
    with st.container(key="list"):
        for _, r in rows.iterrows():
            name = str(r["n"])
            if clickable(f"sec_{abs(hash(name)) % 10**8}", sector_row_html(r), label="›"):
                F = dict(default_filters(), sec=[name], sort="점수 순")
                navigate("스크리너", filters=F)
    if len(sec) > 10:
        if st.button(("접기" if show_all else f"전체 {len(sec)}개 업종 보기"),
                     key="btn_secall", width="stretch"):
            ss["sec_all"] = not show_all
            st.rerun()

    with st.expander("국면 6단계는 이렇게 판정합니다", expanded=False):
        st.markdown(
            "- **강한 상승** — 20EMA·50·150선 위, 분산일 2일 이하, 1년 고점 대비 5% 이내\n"
            "- **상승 속 눌림** — 50·150선은 위, 단기 조정으로 20EMA 아래거나 분산일 증가\n"
            "- **조정** — 150선은 지키지만 50선 아래\n"
            "- **반등 시도** — 150선 아래지만 20EMA 회복 + 10일 저점에서 4% 이상 반등\n"
            "- **하락** — 50·150선 아래 + 1년 고점 대비 15% 이상 하락\n"
            "- **추세 이탈** — 150선 아래로 내려와 중기 추세가 꺾임\n\n"
            "분산일은 최근 15거래일 중 지수가 전일보다 0.2% 이상 빠지면서 거래량이 늘어난 날의 수입니다.")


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
    F["exh"] = bool(ss.get("f_exh"))
    F["rs_min"] = RS_FILTER if ss.get("f_rs") else 0
    F["nh"] = bool(ss.get("f_nh"))
    F["wl"] = bool(ss.get("f_wl"))
    F["sec"] = list(ss.get("f_sec") or [])
    F["q"] = ss.get("f_q", "")
    F["min"] = float(ss.get("f_min") or 0)
    F["min_tval"] = int(ss.get("f_min_tval") or 0)
    F["min_mcap"] = int(ss.get("f_min_mcap") or 0)
    F["sort"] = ss.get("f_sort") or "점수 순"
    ss["F"] = F
    return F


def filter_widgets(bundle):
    """차 → 수 → 재 → 시 → 실 조건 카드 (미니앱 필터와 같은 순서·모양)."""
    ss = st.session_state
    sec_names = bundle["sectors"]["n"].dropna().tolist() if not bundle["sectors"].empty else []

    with st.container(key="fgrid"):
        # 1) 차
        with st.container(border=True, key="card_fc"):
            st.markdown('<div class="fh"><span class="n">1</span><b>차</b><i>차트</i></div>',
                        unsafe_allow_html=True)
            st.pills("차트 조건", list(C_OPTS.keys()), selection_mode="multi", key="f_c",
                     label_visibility="collapsed")
            st.segmented_control("차트 조합", ["OR", "AND"], key="f_cm",
                                 label_visibility="collapsed",
                                 help="OR = 고른 조건 중 하나, AND = 모두")
            st.markdown('<div class="fnote">200일선 강한 돌파 · 200일선 위 신고가 · 정배열</div>',
                        unsafe_allow_html=True)
        # 2) 수
        with st.container(border=True, key="card_fs"):
            st.markdown('<div class="fh"><span class="n">2</span><b>수</b><i>수급</i></div>',
                        unsafe_allow_html=True)
            st.pills("수급 조건", list(S_OPTS.keys()), selection_mode="multi", key="f_s",
                     label_visibility="collapsed")
            st.segmented_control("수급 조합", ["OR", "AND"], key="f_sm",
                                 label_visibility="collapsed")
            st.markdown('<div class="fnote">최근 5거래일 누적 순매수이면서 3일 연속 또는 5일 중 4일</div>',
                        unsafe_allow_html=True)
        # 3) 재
        with st.container(border=True, key="card_fm"):
            st.markdown('<div class="fh"><span class="n">3</span><b>재</b><i>재료</i></div>',
                        unsafe_allow_html=True)
            st.pills("재료 조건", list(M_OPTS.keys()), selection_mode="multi", key="f_m",
                     label_visibility="collapsed")
            st.markdown('<div class="fnote">제목에 종목명이 있는 뉴스만 인정합니다</div>',
                        unsafe_allow_html=True)
        # 4) 시
        with st.container(border=True, key="card_fi"):
            st.markdown('<div class="fh"><span class="n">4</span><b>시</b><i>시황</i></div>',
                        unsafe_allow_html=True)
            st.toggle("상승 업종만", key="f_hot")
            st.multiselect("업종", sec_names, key="f_sec", label_visibility="collapsed",
                           placeholder="업종 직접 고르기 (비우면 전체)")
            st.markdown(f'<div class="fnote">전체 {len(sec_names)}개 업종</div>',
                        unsafe_allow_html=True)
        # 5) 실
        with st.container(border=True, key="card_fe"):
            st.markdown('<div class="fh"><span class="n">5</span><b>실</b><i>실적</i></div>',
                        unsafe_allow_html=True)
            st.pills("실적 조건", list(E_OPTS.keys()), selection_mode="multi", key="f_e",
                     label_visibility="collapsed")
            st.markdown('<div class="fnote">분기 매출·영업이익 YoY, 흑자전환</div>',
                        unsafe_allow_html=True)

    e1, e2, e3 = st.columns(3, gap="small")
    with e1:
        st.toggle("과열(20일선 +25%↑) 제외", key="f_exh",
                  help="부자회사원 기준 — 20일선에서 25% 넘게 뜬 종목은 추격매수하지 않습니다")
    with e2:
        st.toggle("RS 80 이상만 보기", key="f_rs",
                  help="RS(상대강도) 80 이상 = 전체 종목 중 최근 3~12개월 수익률 상위 20%")
    with e3:
        st.toggle("신고가 돌파만 보기", key="f_nh",
                  help="직전 250거래일 최고 종가를 오늘 처음 넘으면서 거래량 2배↑·종가 +2%↑·"
                       "200일선 위·20일선 이격 +25% 미만인 종목")
    q1, q2, q3 = st.columns([1.6, 1.1, 0.7], gap="small")
    with q1:
        st.text_input("검색", key="f_q", placeholder="종목명·코드 검색 (전 종목)",
                      label_visibility="collapsed")
    with q2:
        st.selectbox("최소 점수", [0, 2, 2.5, 3, 3.5, 4, 4.5], key="f_min",
                     format_func=lambda v: "점수 전체" if v == 0 else f"{v:.1f}점 이상",
                     label_visibility="collapsed")
    with q3:
        if st.button("초기화", key="btn_reset", width="stretch"):
            ss["F"] = default_filters()
            ss["_pending_filters"] = default_filters()
            st.rerun()
    m1, m2 = st.columns(2, gap="small")
    with m1:
        st.selectbox("최소 거래대금", [0, 50, 100, 300, 500, 1000], key="f_min_tval",
                     format_func=lambda v: "거래대금 전체" if v == 0 else f"거래대금 {v:,}억↑",
                     label_visibility="collapsed")
    with m2:
        st.selectbox("최소 시가총액", [0, 1000, 2000, 4000, 5000, 10000], key="f_min_mcap",
                     format_func=lambda v: "시총 전체" if v == 0 else f"시총 {v:,}억↑",
                     label_visibility="collapsed")


def page_screener(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    live = ss.get("live") or {}

    F0 = ss.get("F") or default_filters()
    if "f_c" not in ss:
        ss["f_c"] = [C_INV[k] for k in F0["c"] if k in C_INV]
        ss["f_s"] = [S_INV[k] for k in F0["s"] if k in S_INV]
        ss["f_m"] = [M_INV[k] for k in F0["mat"] if k in M_INV]
        ss["f_e"] = [E_INV[k] for k in F0["e"] if k in E_INV]
        ss["f_cm"] = "AND" if F0["cm"] == "and" else "OR"
        ss["f_sm"] = "AND" if F0["sm"] == "and" else "OR"
        ss["f_hot"] = bool(F0["hot"])
        ss["f_exh"] = bool(F0.get("exh"))
        ss["f_rs"] = bool(F0.get("rs_min"))
        ss["f_nh"] = bool(F0.get("nh"))
        ss["f_wl"] = bool(F0.get("wl"))
        ss["f_sec"] = list(F0["sec"])
        ss["f_q"] = F0["q"]
        ss["f_min"] = float(F0["min"])
        ss["f_min_tval"] = int(F0.get("min_tval", 100) or 0)
        ss["f_min_mcap"] = int(F0.get("min_mcap", 4000) or 0)
        ss["f_sort"] = F0["sort"]

    ss.setdefault("f_cm", "AND" if F0["cm"] == "and" else "OR")
    ss.setdefault("f_sm", "AND" if F0["sm"] == "and" else "OR")

    # ★ 추적관찰만 보기 — 조건을 펼치지 않아도 늘 보이는 자리에 둔다
    wl1, wl2 = st.columns([1.5, 1.5], gap="small", vertical_alignment="center")
    with wl1:
        st.toggle(f"★ 추적관찰만 보기 ({len(watch_codes())})", key="f_wl",
                  help="내가 담은 종목만 봅니다. 거래대금·시총 하한은 풀립니다")
    with wl2:
        st.markdown(f'<div class="fnote" style="margin:0">{len(watch_codes())}종목 담는 중</div>',
                    unsafe_allow_html=True)

    with st.expander("조건 고르기 — 차 · 수 · 재 · 시 · 실", expanded=False):
        filter_widgets(bundle)

    F = sync_filters_from_widgets()
    res, counts = apply_filters(df, F)

    st.markdown(
        f'<div class="sumline"><b>{esc(filter_summary(F))}</b> · '
        f'<b>{len(res):,}</b>종목 통과</div>', unsafe_allow_html=True)

    # 상세 패널이 열려 있으면 목록 대신 그 종목을 보여 준다
    detail = ss.get("detail_code")
    if detail and not ss.get("detail_dismissed"):
        render_detail(bundle, detail, key_prefix="scr", from_list=True)
        return

    sub = st.segmented_control("보기", ["오늘 종목", "백테스트", "조합 기록"],
                               default="오늘 종목", key="scr_sub", label_visibility="collapsed")
    if sub == "백테스트":
        render_backtest(bundle)
        return
    if sub == "조합 기록":
        render_combos(bundle, res, F)
        return

    # 목록 머리 — 총 몇 종목 중 몇 개, 정렬, CSV
    n_show = int(ss.get("n_show") or 50)
    show = res.head(n_show)
    st.markdown(
        f'<div class="listhead"><span class="cnt">총 <b>{len(res):,}</b> 종목 중 '
        f'<b>{len(show):,}</b>개 표시</span></div>', unsafe_allow_html=True)
    c1, c2 = st.columns([1.7, 1], gap="small")
    with c1:
        st.selectbox("정렬", list(SORTS.keys()), key="f_sort", label_visibility="collapsed")
    with c2:
        exp = export_frame(res)
        st.download_button("CSV", exp.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"추세추종_{bundle.get('asof') or ''}.csv",
                           mime="text/csv", width="stretch", key="dl_screen")

    if res.empty:
        st.markdown('<div class="empty">조건에 맞는 종목이 없습니다.<br>'
                    '조건을 하나씩 풀어 보세요.</div>', unsafe_allow_html=True)
        return

    with st.container(key="list"):
        for _, r in show.iterrows():
            code = str(r["code"])
            with st.container(key=f"rw_{code}"):
                if clickable(f"scr_{code}", row_html(r, live.get(code)), label="›"):
                    ss["detail_code"] = code
                    ss["detail_dismissed"] = False
                    st.rerun()
                if st.button("★" if is_watch(code) else "☆", key=f"wst_{code}"):
                    toggle_watch(code, r.get("name"))
                    st.rerun()

    if len(show) < len(res):
        if st.button(f"더 보기 ({len(show):,} / {len(res):,})", key="btn_more", width="stretch"):
            ss["n_show"] = n_show + 50
            st.rerun()
    else:
        st.markdown(f'<div class="listfoot">{len(res):,}종목 끝</div>', unsafe_allow_html=True)


def render_backtest(bundle):
    ss = st.session_state
    st.markdown(sec_h("차트 조건 백테스트", "저장된 일봉에서 조건 성립 뒤 N거래일 수익률"),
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
    body = ""
    for r in rows:
        avg_txt = f_pct(r["avg"]) if r["avg"] is not None else "—"
        win_txt = f"{r['win']:.0f}%" if r["win"] is not None else "—"
        med_txt = f_pct(r["med"]) if r["med"] is not None else "—"
        body += (f'<tr><td>{esc(r["l"])}</td><td>{r["n"]:,}</td>'
                 f'<td class="{cx(r["avg"])}">{avg_txt}</td>'
                 f'<td>{win_txt}</td>'
                 f'<td class="{cx(r["med"])}">{med_txt}</td></tr>')
    with st.container(border=True, key="card_bt"):
        st.markdown(
            '<table class="tbl"><thead><tr><th>조건</th><th>신호</th><th>평균</th>'
            '<th>승률</th><th>중간값</th></tr></thead><tbody>' + body + "</tbody></table>",
            unsafe_allow_html=True)
        st.caption(f"시가총액 상위 400종목의 저장된 일봉에서 각 조건이 성립했던 모든 날을 찾아, "
                   f"그 뒤 {h}거래일 수익률을 모은 값입니다. 대상 {bt['universe']}종목 · "
                   f"거래비용·세금 미반영. 수급·재료는 과거 자료가 짧아 넣지 못했습니다.")


def render_combos(bundle, res, F):
    ss = st.session_state
    combos = ss.get("combos") or []
    st.markdown(sec_h("조합 기록", "지금 조건과 결과를 저장해 두고 나중에 되살립니다"),
                unsafe_allow_html=True)
    c1, c2 = st.columns([1.2, 2], gap="small")
    with c1:
        if st.button("＋ 지금 조합 기록", key="btn_combo_save", width="stretch", type="primary"):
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
            ss["combos"] = ([rec] + combos)[:30]
            save_user_state()
            flash(f"조합을 기록했습니다 — {len(res):,}종목.", "ok")
            st.rerun()
    with c2:
        if combos:
            st.caption(f"기록 {len(combos)}개 · 최근 30개 보관 · 추적관찰·노트와 함께 저장됩니다.")

    if not combos:
        st.markdown('<div class="empty">아직 기록한 조합이 없습니다.<br>'
                    '조건을 고른 뒤 「지금 조합 기록」을 눌러 보세요.</div>',
                    unsafe_allow_html=True)
        return

    for i, c in enumerate(combos):
        perf = combo_perf(bundle, c)
        names = ", ".join(x[1] for x in (c.get("top") or [])[:4])
        cid = c.get("id") or f"x{i}"
        st.markdown(
            f'<div class="combo"><div class="ci">'
            f'<div class="cd">{esc(c.get("at"))} · 통과 {int(c.get("count") or 0):,}종목</div>'
            f'<div class="cf"><b>{esc(c.get("summary"))}</b><br>{esc(names)}</div></div>'
            f'<div class="cr"><b class="{cx(perf)}">{f_pct(perf) if perf is not None else "—"}</b>'
            f'<span>기록 후 평균</span></div></div>', unsafe_allow_html=True)
        b1, b2 = st.columns(2, gap="small")
        with b1:
            if st.button("불러오기", key=f"c_load_{cid}_{i}", width="stretch"):
                navigate("스크리너", filters=dict(c.get("f") or default_filters()))
        with b2:
            if st.button("삭제", key=f"c_del_{cid}_{i}", width="stretch"):
                ss["combos"] = [x for x in combos if (x.get("id") or f"x{combos.index(x)}") != cid]
                save_user_state()
                st.rerun()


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


def combo_perf(bundle, combo):
    """기록 시점 가격 대비 지금 가격 — 저장된 일봉이 있는 종목만."""
    top = combo.get("top") or []
    if not top:
        return None
    rets = []
    for code, _n, p0 in top:
        b = bundle["bars"].get(str(code))
        if b is None or b.empty or not p0:
            continue
        try:
            rets.append(b["c"].iloc[-1] / float(p0) - 1)
        except (TypeError, ValueError):
            continue
    if not rets:
        return None
    return round(sum(rets) / len(rets) * 100, 2)


# ================================================================ 종목 상세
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


def pills_html(row) -> str:
    pills = []
    pills.append(f'<span class="pill{" on" if row.get("c1") else ""}">200일선 돌파</span>')
    pills.append(f'<span class="pill{" on" if row.get("c2") else ""}">신고가 근접</span>')
    pills.append(f'<span class="pill{" on" if row.get("c3") else ""}">정배열</span>')
    if row.get("fok"):
        pills.append('<span class="pill on">외국인 순매수</span>')
    if row.get("ook"):
        pills.append('<span class="pill on">기관 순매수</span>')
    if row.get("turn"):
        pills.append('<span class="pill on">흑자전환</span>')
    return '<div class="pillrow">' + "".join(pills) + "</div>"


def render_detail(bundle, code, key_prefix="scr", from_list=False):
    """종목 상세 — 미니앱의 아래에서 올라오는 시트와 같은 구성."""
    ss = st.session_state
    code = str(code)
    row = bundle["by_code"].get(code)
    if not row:
        st.warning("이 종목의 스캔 자료가 없습니다.")
        return
    live = (ss.get("live") or {}).get(code) or {}
    price, pct = row.get("price"), row.get("pct")
    src = "스캔 기준"
    if live.get("price"):
        price, pct = live["price"], live.get("pct")
        src = "⚡ 실시간"

    with st.container(border=True, key=f"card_detail_{key_prefix}"):
        st.markdown('<div class="grab"></div>', unsafe_allow_html=True)
        sc = round(float(row.get("sc") or 0), 1)
        pts = row.get("pts") or []
        bar = ""
        if isinstance(pts, list) and len(pts) == 5:
            items = "".join(f'<span class="sci"><b>{ch}</b>{float(v):.2f}</span>'
                            for ch, v in zip(DOT_CHARS, pts))
            bar = (f'<div class="scbar"><span class="tot">{sc:.1f}</span>'
                   f'<span class="cap">/ 5.0</span><span class="items">{items}</span></div>')
        st.markdown(
            f'<div class="sh-h"><div class="t"><h3>{esc(row.get("name"))}</h3>'
            f'<div class="sub">{esc(row.get("sector"))} · {code} · {src}</div></div>'
            f'<div class="px"><b>{f_int(price)}</b>'
            f'<span class="{cx(pct)}">{f_pct(pct)}</span></div>'
            f'<div style="display:flex;align-items:center;gap:7px;margin-left:6px">'
            f'{dots_html(row, 4)}'
            f'<span style="font-size:11.5px;color:{BRASS};font-weight:700">{sc:.1f}점</span></div></div>'
            + bar,
            unsafe_allow_html=True)

        b1, b2, b3 = st.columns([1.1, 1, 0.7], gap="small")
        with b1:
            in_watch = is_watch(code)
            if st.button("★ 추적관찰 중" if in_watch else "☆ 추적관찰 추가",
                         key=f"{key_prefix}_watch_{code}", width="stretch"):
                toggle_watch(code, row.get("name"))
                st.rerun()
        with b2:
            if st.button("크게 보기", key=f"{key_prefix}_book_{code}", width="stretch"):
                navigate("차트북", code=code)
        with b3:
            if st.button("✕ 닫기", key=f"{key_prefix}_x_{code}", width="stretch"):
                ss["detail_code"] = None
                ss["detail_dismissed"] = True
                ss["book_open"] = False
                st.rerun()

        st.markdown(pills_html(row), unsafe_allow_html=True)

        bdf = bundle["bars"].get(code)
        if bdf is None or bdf.empty:
            bdf = (ss.get("bar_override") or {}).get(code)
        if bdf is None or bdf.empty:
            try:
                with st.spinner("차트를 받아오는 중…"):
                    bdf = fetch_bars_live(code, 300, ss.get("live_nonce", 0))
            except Exception:
                bdf = None
        if bdf is not None and not bdf.empty:
            st.plotly_chart(stock_chart(bdf, "6M"), width="stretch", config=PLOT_CFG,
                            key=f"{key_prefix}_chart_{code}")
        else:
            st.caption("일봉 자료를 받지 못했습니다. 잠시 뒤 ‘↻ 실시간 갱신’을 눌러 보세요.")

        # RS(상대강도) — 차트 아래 한 줄
        rsv = row.get("rs")
        if rsv is not None and not pd.isna(rsv):
            rsv = int(round(float(rsv)))
            top = max(1, 100 - rsv)
            st.markdown(
                f'<div class="rsline"><b>RS {rsv}</b><span>상대강도 · 전체 '
                f'{len(bundle["stocks"]):,}종목 중 최근 3~12개월 수익률 상위 {top}%</span></div>',
                unsafe_allow_html=True)

        # 신고가 돌파 — 직전 250거래일 고점·거래량 배수까지 근거를 같이 보여 준다
        nh_hi = row.get("nhp")
        nh_vr = row.get("nhv")
        nh_gap = row.get("nhd")
        nh_w = int(row.get("nhw") or 250)
        if (nh_hi is not None and not pd.isna(nh_hi)) or (nh_vr is not None and not pd.isna(nh_vr)):
            vrt = "" if (nh_vr is None or pd.isna(nh_vr)) else f"거래량 {float(nh_vr):.1f}배"
            hitxt = (f"{int(round(float(nh_hi))):,}원"
                     if (nh_hi is not None and not pd.isna(nh_hi)) else "전고점")
            if int(row.get("nh") or 0):
                hit = f"직전 {nh_w}거래일 최고 {hitxt}을 오늘 처음 넘었습니다"
                if nh_gap is not None and not pd.isna(nh_gap):
                    hit += f" (돌파 {float(nh_gap):+.2f}%)"
                if vrt:
                    hit += f" · {vrt}"
                st.markdown(f'<div class="nhline"><b>신고가 돌파</b><span>{esc(hit)}</span></div>',
                            unsafe_allow_html=True)
            else:
                why = []
                gapv = None if (nh_gap is None or pd.isna(nh_gap)) else float(nh_gap)
                vrv = None if (nh_vr is None or pd.isna(nh_vr)) else float(nh_vr)
                pctv = row.get("pct")
                m200 = row.get("ma200")
                pv = row.get("price")
                if gapv is not None and gapv <= 0:
                    why.append(f"고점까지 {gapv:+.2f}%")
                else:
                    # 고점은 넘었는데 다른 조건에서 걸린 경우 — 걸린 것을 짚어 준다
                    if m200 is not None and not pd.isna(m200) and pv and float(pv) <= float(m200):
                        why.append("200일선 아래")
                    if vrv is not None and vrv < 2.0:
                        why.append(f"거래량 {vrv:.1f}배(2배 미만)")
                    if pctv is not None and not pd.isna(pctv) and float(pctv) < 2.0:
                        why.append("당일 상승률 +2% 미만")
                    if row.get("bh_k") == "hot":
                        dp = row.get("disp")
                        why.append(f"20일선 이격 {float(dp):+.1f}% 과열"
                                   if dp is not None and not pd.isna(dp) else "20일선 과열")
                    if not why:
                        why.append("어제 이미 돌파(연속)")
                if not why:
                    if gapv is not None:
                        why.append(f"250일 고점 대비 {gapv:+.2f}%")
                    if vrv is not None:
                        why.append(f"거래량 {vrv:.1f}배")
                st.markdown(
                    f'<div class="nhline off"><b>신고가 돌파 아님</b>'
                    f'<span>{esc("직전 %d거래일 고점 %s · " % (nh_w, hitxt)
                               + (" · ".join(why) or "자료 부족"))}</span></div>',
                    unsafe_allow_html=True)

        # 부자회사원 매매 기준 — 차트 아래 안내
        p_now = price if price else row.get("price")
        ma20 = row.get("ma20")
        bhk = scoring.bh_point(p_now, ma20, row.get("c1"), row.get("c2"), row.get("c3"))
        plan = scoring.trade_plan(p_now, ma20)
        ma10 = None
        if bdf is not None and not bdf.empty and len(bdf) >= 10:
            ma10 = float(bdf["c"].tail(10).mean())
        d = bhk["d"]
        dtxt = "—" if d is None else f"{d:+.1f}%"
        if bhk["k"] == "hot":
            tip = (f"20일선 {dtxt} — 과열입니다. 이 자리에서는 추격매수하지 않고, "
                   "20일선으로 눌리기를 기다립니다.")
        elif bhk["k"] == "break":
            tip = f"20일선 {dtxt} — 돌파 타점입니다. 20일선 위에서 종가에 사는 자리입니다."
        elif bhk["k"] == "pull":
            tip = f"20일선 {dtxt} — 눌림 타점입니다. 20일선 지지를 확인하고 분할로 접근하는 자리입니다."
        elif d is not None and d < 0:
            tip = f"20일선 {dtxt} — 20일선 아래라 추세가 아직 서지 않았습니다. 대기합니다."
        else:
            tip = (f"20일선 {dtxt} — 20일선 위지만 이격이 커서 돌파·눌림 어느 쪽도 아닙니다. "
                   "대기합니다.")
        badge = (f'<span class="bh bh-{bhk["k"]}">{esc(bhk["t"])}'
                 f'{("" if d is None else f" <i>{dtxt}</i>")}</span>')
        warn_cls = " warn" if bhk["k"] == "hot" else ""
        st.markdown(
            sec_h("부자회사원 매매 기준", "직장인 종가매매 · 20일선 추세추종")
            + '<div class="bhrules">'
            f'<div class="br{warn_cls}"><b>지금 타점</b>'
            f'<div>{badge} {esc(tip)}</div></div>'
            f'<div class="br"><b>손절</b><div>매수가 −7% (지금 값이면 <i>{f_int(plan["stop7"])}원</i>) '
            f'또는 20일선 <i>{f_int(plan["ma20"])}원</i> 종가 이탈</div></div>'
            f'<div class="br"><b>익절</b><div>상한 없음 — <i>+15%</i>'
            f'(<i>{f_int(plan["half"])}원</i>)에서 절반 익절, 나머지는 10일선'
            f'({(f_int(ma10) + "원") if ma10 else "—"})·20일선 이탈까지 트레일링</div></div>'
            '<div class="fn">차트의 20선은 지수이동평균(EMA), 여기 매매 기준의 20일선은 '
            '단순이동평균(SMA)입니다.</div></div>',
            unsafe_allow_html=True)

        # 수급
        st.markdown(sec_h("수급", "외국인 · 기관 순매수(주)"), unsafe_allow_html=True)
        deal = bundle["deal"].get(code)
        if deal:
            body = ""
            for d in list(reversed(deal))[:5]:
                f_, o_ = d[1], d[2]
                body += (f'<tr><td>{esc(str(d[0])[5:])}</td>'
                         f'<td class="{cx(f_)}">{f_:+,.0f}</td>'
                         f'<td class="{cx(o_)}">{o_:+,.0f}</td></tr>')
            st.markdown('<table class="tbl"><thead><tr><th>일자</th><th>외국인</th>'
                        '<th>기관</th></tr></thead><tbody>' + body + "</tbody></table>",
                        unsafe_allow_html=True)
        else:
            st.markdown('<div class="empty">수급 자료가 없습니다.</div>', unsafe_allow_html=True)

        # 실적
        st.markdown(sec_h("실적", f"{row.get('sector') or ''} · 단위 억원"), unsafe_allow_html=True)
        fin = bundle["fin"].get(code)
        if not fin or not fin.get("rows"):
            try:
                fin = fetch_detail_live(code, ss.get("live_nonce", 0)).get("fin")
            except Exception:
                fin = None
        frame, labels = fin_frame(fin)
        if frame is not None:
            head = "".join(f"<th>{esc(l)}</th>" for l in labels)
            body = ""
            for _, r in frame.iterrows():
                cells = "".join(
                    f'<td>{("—" if v is None or (isinstance(v, float) and pd.isna(v)) else f"{v:,.1f}")}</td>'
                    for v in [r[l] for l in labels])
                body += f'<tr><td>{esc(r["항목"])}</td>{cells}</tr>'
            st.markdown('<div style="overflow-x:auto"><table class="tbl"><thead><tr>'
                        '<th>항목</th>' + head + '</tr></thead><tbody>' + body +
                        "</tbody></table></div>", unsafe_allow_html=True)
            yoy = []
            if row.get("rev") is not None and not pd.isna(row.get("rev")):
                yoy.append("매출 YoY " + f_yoy(row["rev"]))
            if row.get("op") is not None and not pd.isna(row.get("op")):
                yoy.append("영업이익 YoY " + f_yoy(row["op"]))
            if row.get("turn"):
                yoy.append("영업이익 흑자전환")
            if yoy:
                st.markdown(f'<div style="font-size:12px;color:{INK2}">{esc(" · ".join(yoy))}'
                            f'</div>', unsafe_allow_html=True)
            st.caption(f"최근 분기 {(fin or {}).get('p') or ''} 기준 · 단위 억원")
        else:
            st.markdown('<div class="empty">실적 자료가 없습니다.</div>', unsafe_allow_html=True)

        # 재료
        news, live_ok = collect_news(bundle, code, 15)
        st.markdown(sec_h("재료", f"최근 뉴스 {len(news)}건" + (" · 실시간" if live_ok else "")),
                    unsafe_allow_html=True)
        if news:
            st.markdown(news_html(news), unsafe_allow_html=True)
        else:
            st.markdown('<div class="empty">최근 뉴스가 없습니다.</div>', unsafe_allow_html=True)

        # 내 노트
        st.markdown(sec_h("내 노트", "이 브라우저에 저장"), unsafe_allow_html=True)
        notes = ss.get("notes") or {}
        cur = (notes.get(code) or {}).get("text", "")
        txt = st.text_area("종목 노트", value=cur, key=f"{key_prefix}_note_{code}", height=90,
                           placeholder="이 종목을 왜 보는지, 어디서 사고 어디서 팔지 적어 두세요.",
                           label_visibility="collapsed")
        n1, n2 = st.columns([1, 2.4], gap="small")
        with n1:
            if st.button("노트 저장", key=f"{key_prefix}_notesave_{code}", width="stretch"):
                notes[code] = {"text": txt, "updated": now_kst().strftime("%Y-%m-%d %H:%M")}
                ss["notes"] = notes
                save_user_state()
                flash("노트를 저장했습니다.")
                st.rerun()
        if (notes.get(code) or {}).get("updated"):
            with n2:
                st.caption(f"마지막 저장 {notes[code]['updated']}")


# ================================================================ 3. 차트북
def bk_summary(row) -> str:
    t = []
    if row.get("fok"):
        t.append("외 " + (f"{int(row.get('fs') or 0)}일 연속"
                          if int(row.get("fs") or 0) >= 3 else "5일 누적"))
    if row.get("ook"):
        t.append("기 " + (f"{int(row.get('os') or 0)}일 연속"
                          if int(row.get("os") or 0) >= 3 else "5일 누적"))
    if row.get("big"):
        t.append("대규모")
    if row.get("glob"):
        t.append("해외")
    if row.get("rev") is not None and not pd.isna(row.get("rev")):
        t.append("매출 " + f_yoy(row["rev"]))
    elif row.get("op") is not None and not pd.isna(row.get("op")):
        t.append("영업 " + f_yoy(row["op"]))
    if not t:
        t.append("업종 상승" if row.get("d3") else ("정배열" if row.get("c3") else "—"))
    return " · ".join(t[:3])


def bk_card_html(bundle, row) -> str:
    code = str(row["code"])
    bdf = bundle["bars"].get(code)
    vals = bdf["c"].tolist()[-40:] if bdf is not None and not bdf.empty else []
    color = UP if (row.get("pct") or 0) >= 0 else DOWN
    spark = sparkline(vals, color)
    ma_txt = ""
    for i, (lab, key) in enumerate((("20", "ma20"), ("50", "ma50"),
                                    ("150", "ma150"), ("200", "ma200"))):
        v = row.get(key)
        if v is None or pd.isna(v):
            ma_txt += f'<span style="color:{LINE}">{lab}</span> '
        else:
            col = UP if (row.get("price") or 0) >= v else MUTE
            ma_txt += f'<span style="color:{col}">{lab}</span> '
    return (
        f'<div class="card bk">'
        f'<div class="nm">{esc(row.get("name"))}<em>{esc(row.get("sector"))}</em></div>'
        f'{spark}'
        f'<div class="pv">{f_int(row.get("price"))}</div>'
        f'<div class="pc {cx(row.get("pct"))}">{f_pct(row.get("pct"))}'
        f'<span style="float:right;color:{MUTE};font-weight:400">{float(row.get("sc") or 0):.1f}/5</span></div>'
        f'<div class="mam">{ma_txt}</div>'
        f'<div class="bksum">{rs_text(row)} {bh_badge(row)} {esc(bk_summary(row))}</div></div>'
    )


def page_book(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    if ss.pop("_clear_add", False):
        ss["add_q"] = ""
    watch = [str(c) for c in ss.get("watch", []) if c]
    names = dict(zip(df["code"], df["name"]))

    if ss.get("book_open"):
        code = str(ss.get("book_code") or PIN_CODE)
        render_detail(bundle, code, key_prefix="bk")
        st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)

    st.markdown(sec_h("내 서재", f"★ 추적관찰 {len(watch)}종목 · 누르면 상세가 열립니다"),
                unsafe_allow_html=True)
    if watch:
        with st.container(key="bookgrid"):
            for code in watch[:40]:
                row = bundle["by_code"].get(code)
                if not row:
                    continue
                if clickable(f"bk_{code}", bk_card_html(bundle, row), label="›"):
                    ss["book_code"] = code
                    ss["book_open"] = True
                    st.rerun()
    else:
        st.markdown('<div class="empty">추적관찰 종목이 없습니다. 스크리너 목록의 ☆나 종목 상세의 '
                    '「☆ 추적관찰 추가」를 눌러 보세요.</div>', unsafe_allow_html=True)

    with st.form("add_watch", border=False):
        a1, a2 = st.columns([2, 1], gap="small")
        with a1:
            q = st.text_input("종목 추가", placeholder="종목명 또는 6자리 코드",
                              label_visibility="collapsed", key="add_q")
        with a2:
            submitted = st.form_submit_button("추적관찰 추가", width="stretch")
    if submitted and (q or "").strip():
        code = resolve_code(df, q.strip())
        if code and code not in watch:
            ss["watch"] = list(ss.get("watch") or []) + [code]
            ss["book_code"] = code
            ss["book_open"] = True
            ss["_clear_add"] = True
            save_user_state()
            flash(f"{names.get(code, code)} — 추적관찰에 담았습니다.")
            st.rerun()
        elif code:
            flash("이미 담겨 있는 종목입니다.", "info")
            st.rerun()
        else:
            flash(f"‘{q}’에 해당하는 종목을 찾지 못했습니다.", "warn")
            st.rerun()

    top = df.head(12)
    st.markdown(sec_h("스크리너 상위", "오늘 점수 상위 12종목"), unsafe_allow_html=True)
    if top.empty:
        st.markdown('<div class="empty">통과 종목이 없습니다.</div>', unsafe_allow_html=True)
        return
    with st.container(key="bookgrid2"):
        for _, r in top.iterrows():
            code = str(r["code"])
            if code in watch:
                continue
            if clickable(f"bkt_{code}", bk_card_html(bundle, r), label=f"{r['name']} 보기"):
                ss["book_code"] = code
                ss["book_open"] = True
                st.rerun()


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


# ================================================================ 4. 연구
def page_notes(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    names = dict(zip(df["code"], df["name"]))

    if ss.get("flash"):
        show_flash()

    st.markdown(sec_h("연구 노트", "이 브라우저에 저장 · 내려받아 보관"), unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown('<div class="fh"><b>나만의 조건 메모</b><i>'
                    + now_kst().strftime("%Y.%m.%d %H:%M") + '</i></div>',
                    unsafe_allow_html=True)
        memo = st.text_area(
            "조건 메모", value=ss.get("memo", ""), height=170, key="memo_area",
            label_visibility="collapsed",
            placeholder="예) 200일선 돌파 뒤 거래대금 500억 이상만 본다. 외국인 3일 연속이면 더 믿는다.")
        c1, c2 = st.columns([1, 1.4], gap="small")
        with c1:
            if st.button("메모 저장", type="primary", width="stretch", key="memo_save"):
                ss["memo"] = memo
                save_user_state()
                flash("조건 메모를 저장했습니다.")
                st.rerun()
        with c2:
            st.download_button("⬇ 메모 내려받기", memo.encode("utf-8"),
                               file_name=f"추세추종_메모_{now_kst():%Y%m%d}.md",
                               mime="text/markdown", width="stretch")

    # 종목 노트
    notes = ss.get("notes") or {}
    st.markdown(sec_h("종목 노트", f"{len(notes)}종목"), unsafe_allow_html=True)
    if not notes:
        st.markdown('<div class="empty">종목을 열어 적은 메모가 여기에 모입니다.</div>',
                    unsafe_allow_html=True)
    else:
        with st.container(key="list"):
            for code, v in list(notes.items())[:20]:
                nm = names.get(code) or bundle["by_code"].get(code, {}).get("name") or code
                snippet = (v.get("text") or "").strip().replace("\n", " ")[:90]
                html = (f'<div class="rowcard"><div class="rl">'
                        f'<div class="rid"><b>{esc(nm)}</b><em>{code} · '
                        f'{esc(v.get("updated") or "")}</em></div></div>'
                        f'<div class="rr" style="padding-left:0;margin-top:4px">'
                        f'<span class="rmeta">{esc(snippet)}</span></div></div>')
                if clickable(f"note_{code}", html, label="›"):
                    ss["book_code"] = code
                    ss["book_open"] = True
                    navigate("차트북", code=code)

    # 엑셀 내보내기
    st.markdown(sec_h("엑셀 내보내기", "엑셀에서 바로 열리는 UTF-8 CSV · 서식 있는 XLSX"),
                unsafe_allow_html=True)
    exp_all = export_frame(df)
    c1, c2 = st.columns(2, gap="small")
    with c1:
        st.download_button(f"전체 {len(df):,}종목 CSV",
                           exp_all.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"추세추종_전체_{bundle.get('asof') or ''}.csv",
                           mime="text/csv", width="stretch")
    with c2:
        if st.button("내보내기 화면 열기", width="stretch", key="go_export"):
            navigate("내보내기")

    # 조합 기록
    render_combos(bundle, df, ss.get("F") or default_filters())


# ================================================================ 5. 내보내기
def page_export(bundle):
    ss = st.session_state
    df = bundle["stocks"]
    F = ss.get("F") or default_filters()
    res, _ = apply_filters(df, F)

    if ss.get("flash"):
        show_flash()

    st.markdown(sec_h("내보내기", "스크리너 결과를 엑셀(.xlsx)이나 CSV로"),
                unsafe_allow_html=True)
    st.markdown(
        f'<div class="sumline">지금 조건 · <b>{esc(filter_summary(F))}</b> · '
        f'<b>{len(res):,}</b>종목</div>', unsafe_allow_html=True)

    scope = st.segmented_control("내보낼 범위", ["현재 조건", "전체 종목", "추적관찰"],
                                 default="현재 조건", key="exp_scope",
                                 label_visibility="collapsed")
    if scope == "전체 종목":
        target = df.copy().reset_index(drop=True)
    elif scope == "추적관찰":
        watch = watch_codes()
        target = df[df["code"].isin(watch)].copy().reset_index(drop=True)
    else:
        target = res

    if target.empty:
        st.markdown('<div class="empty">내보낼 종목이 없습니다.</div>', unsafe_allow_html=True)
        return

    expdf = export_frame(target)
    stamp = now_kst().strftime("%Y%m%d_%H%M")
    meta = {"기준일": bundle.get("asof"),
            "스캔 시각": datetime.fromtimestamp(bundle.get("generated") or 0, KST).strftime("%Y-%m-%d %H:%M"),
            "범위": scope, "조건": filter_summary(F) if scope == "현재 조건" else "—",
            "종목 수": len(expdf),
            "출처": "네이버 증권 공개 데이터 · 나만의 추세추종 서재"}

    with st.container(border=True):
        st.markdown(f'<div class="fnote" style="font-size:12px">{len(expdf):,}행 × '
                    f'{len(expdf.columns)}열</div>', unsafe_allow_html=True)
        c1, c2 = st.columns(2, gap="small")
        with c1:
            try:
                xls = to_xlsx(expdf, "스크리너", meta)
                st.download_button(f"⬇ 엑셀 (.xlsx · {len(xls) / 1024:,.0f} KB)", xls,
                                   file_name=f"추세추종_{stamp}.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                   type="primary", width="stretch")
            except Exception as e:  # noqa: BLE001
                st.warning(f"엑셀을 만들지 못했습니다({e}). CSV를 이용해 주세요.")
        with c2:
            st.download_button("⬇ CSV (UTF-8)", expdf.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"추세추종_{stamp}.csv", mime="text/csv",
                               width="stretch")

    st.markdown(sec_h("미리보기", "앞 30행"), unsafe_allow_html=True)
    st.dataframe(expdf.head(30), width="stretch", hide_index=True, height=340)

    with st.expander("데이터 갱신 방법", expanded=False):
        st.markdown(
            "- **자동 (권장)** — GitHub Actions가 평일 15:45(KST)에 `scanner.py`를 돌려 "
            "`data/market_snapshot.json.gz`를 저장소에 커밋합니다. Streamlit Cloud는 다음 새로고침에 반영합니다.\n"
            "- **수동** — 저장소를 받은 뒤 `python scanner.py`를 실행하고 바뀐 `data/`를 커밋하세요.\n"
            "- **기존 DB가 있을 때** — `python scanner.py --from-db <경로>/trendrec.sqlite3`로 "
            "네트워크 없이 스냅샷을 만들 수 있습니다.\n"
            "- 앱 안의 **↻ 실시간 갱신**은 지수·추적관찰·상위 종목의 현재가만 당겨옵니다.")


# ================================================================ 실행
def main():
    init_state()
    apply_pending()

    bundle = get_bundle()
    if bundle is None:
        st.markdown('<div class="bar"><div class="seal">書</div>'
                    '<div class="brand">추세추종 서재<em>전종목 스캔</em></div></div>',
                    unsafe_allow_html=True)
        st.error("스캔 데이터가 없습니다. 프로젝트 폴더의 `data/market_snapshot.json.gz`를 확인해 주세요.")
        st.markdown(
            "```bash\n"
            "# 처음 한 번 (네트워크로 전 종목 스캔)\n"
            "python scanner.py\n\n"
            "# 이미 스캔 DB가 있다면 (네트워크 없이 변환)\n"
            "python scanner.py --from-db ../trendrec.sqlite3\n"
            "```")
        st.stop()

    topbar(bundle)
    nav_bar()
    show_flash()

    nav = st.session_state.get("nav", "시장")
    if nav == "시장":
        page_market(bundle)
    elif nav == "스크리너":
        page_screener(bundle)
    elif nav == "차트북":
        page_book(bundle)
    elif nav == "연구":
        page_notes(bundle)
    elif nav == "내보내기":
        page_export(bundle)

    st.markdown(
        '<div class="foot">나만의 추세추종 서재 · 네이버 증권 공개 데이터 기준 · '
        '차트 조건은 참고 지표이며 투자 판단과 손익의 책임은 본인에게 있습니다.</div>',
        unsafe_allow_html=True)


main()
