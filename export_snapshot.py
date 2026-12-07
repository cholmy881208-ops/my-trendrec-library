#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""미니앱 SQLite → Streamlit 스냅샷 변환 + GitHub 푸시

평일 장 마감 뒤 `mini-apps/trendrec-library/full_scan.py`가 갱신한
`.mini-apps/072481de-617c-42dd-8719-6cd3b899df4d/trendrec.sqlite3`를 읽어
이 저장소의 `data/market_snapshot.json.gz`·`data/last_scan.json`을 만들고,
바뀐 자료를 GitHub(`cholmy881208-ops/my-trendrec-library`)에 커밋·푸시한다.

사용:
  python3 streamlit-trendrec/export_snapshot.py                # 변환 + 커밋·푸시
  python3 streamlit-trendrec/export_snapshot.py --no-push      # 파일만 생성
  python3 streamlit-trendrec/export_snapshot.py --no-fetch-bars # DB 일봉만 사용(빠름)
  python3 streamlit-trendrec/export_snapshot.py --force        # 기준일 같아도 다시 올림
  python3 streamlit-trendrec/export_snapshot.py --only 005930,445680

종료 코드: 0 = 반영 완료 또는 올릴 것 없음, 1 = 변환/검증 실패, 2 = 푸시 실패
"""
import argparse
import gzip
import json
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(HERE)
APP_ID = "072481de-617c-42dd-8719-6cd3b899df4d"
DEFAULT_DB = os.path.join(WORKSPACE, ".mini-apps", APP_ID, "trendrec.sqlite3")
REMOTE = "https://github.com/cholmy881208-ops/my-trendrec-library.git"
MIN_STOCKS = 2000
MAX_BYTES = 15 * 1e6

sys.path.insert(0, HERE)
import scanner  # noqa: E402


def sh(args, cwd=HERE, timeout=180):
    p = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def read_db_asof(db):
    """DB에 기록된 마지막 스캔 기준일 (YYYY-MM-DD)."""
    try:
        c = sqlite3.connect(db, timeout=20)
        row = c.execute("SELECT v FROM meta WHERE k='asof'").fetchone()
        if not row:
            row = c.execute("SELECT MAX(d) FROM bars").fetchone()
        c.close()
        v = str(row[0] or "")
        return "%s-%s-%s" % (v[:4], v[4:6], v[6:8]) if len(v) == 8 else v
    except Exception:
        return ""


def read_asof(path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return (json.load(f) or {}).get("asof") or ""
    except Exception:
        return ""


def ensure_repo(repo, push):
    """저장소 폴더가 비어 있으면 클론한다(예약 작업이 새 환경에서 도는 경우)."""
    if os.path.isdir(os.path.join(repo, ".git")):
        return True
    if os.listdir(repo) if os.path.isdir(repo) else []:
        print("[git] %s 가 git 저장소가 아닙니다 — 푸시를 건너뜁니다." % repo)
        return not push
    rc, out, err = sh(["git", "clone", REMOTE, repo], cwd=WORKSPACE, timeout=300)
    if rc != 0:
        print("[git] 클론 실패: %s" % (err or out))
        return False
    print("[git] 저장소를 새로 받았습니다: %s" % repo)
    return True


def refresh_bars(snap, count=420, keep=400, workers=12):
    """스냅샷에 담을 종목의 일봉을 네이버에서 더 길게 받아 온다(실패하면 DB 값 유지)."""
    stocks = snap.get("stocks") or []
    by_mcap = sorted(stocks, key=lambda x: -(x.get("mcap") or 0))[:600]
    codes = set(snap.get("bars") or {})
    codes |= {s["c"] for s in by_mcap}
    codes |= {s["c"] for s in stocks if (s.get("sc") or 0) >= 3}
    codes &= {s["c"] for s in stocks}
    codes = sorted(codes)
    if not codes:
        return 0
    print("[bars] %d종목 일봉 %d일 갱신 시도" % (len(codes), count), flush=True)
    t0 = time.time()
    done = ok = 0

    def one(code):
        _, rows = scanner.fetch_bars(code, count)
        return code, rows

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(one, c): c for c in codes}
        for f in as_completed(futs):
            done += 1
            try:
                code, rows = f.result()
            except Exception:
                continue
            if not rows:
                continue
            snap["bars"][code] = [
                [int(r[0]), round(r[1], 2), round(r[2], 2), round(r[3], 2), round(r[4], 2), int(r[5])]
                for r in rows[-keep:]
            ]
            ok += 1
            if done % 200 == 0:
                print("[bars] %d/%d · %ds" % (done, len(codes), time.time() - t0), flush=True)
    print("[bars] 성공 %d/%d · %.0fs" % (ok, len(codes), time.time() - t0), flush=True)
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description="미니앱 DB → 스냅샷 → GitHub 커밋·푸시")
    ap.add_argument("--db", default=DEFAULT_DB, help="미니앱 SQLite 경로")
    ap.add_argument("--repo", default=HERE, help="저장소 폴더 (기본: 이 스크립트가 있는 폴더)")
    ap.add_argument("--out", default="", help="스냅샷 경로 (기본: <repo>/data/market_snapshot.json.gz)")
    ap.add_argument("--sidecar", default="", help="스캔 요약 JSON 경로")
    ap.add_argument("--no-push", action="store_true", help="깃 커밋·푸시를 하지 않는다")
    ap.add_argument("--no-fetch-bars", action="store_true", help="DB에 있는 일봉만 사용")
    ap.add_argument("--no-enrich", action="store_true",
                    help="상장일·연간 실적 캐시를 새로 받지 않는다(기존 캐시 사용)")
    ap.add_argument("--bars", type=int, default=420, help="받아 올 일봉 수 (기본 420)")
    ap.add_argument("--force", action="store_true", help="기준일이 같아도 다시 생성·푸시")
    ap.add_argument("--message", default="", help="커밋 메시지")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    out = args.out or os.path.join(repo, "data", "market_snapshot.json.gz")
    sidecar = args.sidecar or os.path.join(repo, "data", "last_scan.json")
    push = not args.no_push

    if not os.path.exists(args.db):
        print("[stop] DB가 없습니다: %s" % args.db)
        print("       먼저 mini-apps/trendrec-library/full_scan.py 로 스캔해 주세요.")
        return 1

    prev_asof = read_asof(out)
    prev_bytes, prev_side, prev_snap = None, None, None
    try:
        with open(out, "rb") as f:
            prev_bytes = f.read()
        prev_snap = json.loads(gzip.decompress(prev_bytes).decode("utf-8"))
    except Exception:
        prev_snap = None
    try:
        with open(sidecar, "rb") as f:
            prev_side = f.read()
    except Exception:
        prev_side = None

    # 0) 확장 지표 캐시(상장일·연간 실적) — DB에는 없는 값이라 여기서 채운다.
    if not args.no_enrich:
        try:
            import metrics
            cc = sqlite3.connect(args.db, timeout=20)
            codes = [r[0] for r in cc.execute("SELECT code FROM scan")]
            cc.close()
            metrics.refresh_caches(codes)
        except Exception as e:  # noqa: BLE001
            print("[warn] 확장 지표 캐시를 새로 받지 못했습니다(기존 값 사용): %s" % e)

    # 1) DB → 스냅샷
    conv = ["--from-db", args.db, "--out", out, "--sidecar", sidecar]
    rc = scanner.main(conv)
    if rc != 0:
        print("[stop] 스냅샷 변환에 실패했습니다.")
        return 1

    with gzip.open(out, "rt", encoding="utf-8") as f:
        snap = json.load(f)

    # 1-1) 내용이 그대로면(휴장일 재실행 등) 파일을 되돌리고 아무것도 올리지 않는다.
    def _norm(d):
        d = dict(d or {})
        for k in ("generated", "scan_ms", "ok_bars"):
            d[k] = 0
        return json.dumps(d, sort_keys=True, ensure_ascii=False)

    if prev_snap and not args.force and _norm(snap) == _norm(prev_snap):
        try:
            if prev_bytes:
                with open(out, "wb") as f:
                    f.write(prev_bytes)
            if prev_side:
                with open(sidecar, "wb") as f:
                    f.write(prev_side)
        except Exception:
            pass
        print("[skip] 자료가 그대로입니다(%s) — 장이 열리지 않았거나 이미 반영된 스캔입니다." % (snap.get("asof") or ""))
        return 0

    # 2) 일봉 보강 (차트·백테스트용)
    if not args.no_fetch_bars:
        try:
            refresh_bars(snap, count=args.bars)
            scanner.write_snapshot(snap, out)
            scanner.write_sidecar(snap, sidecar)
        except Exception as e:  # noqa: BLE001
            print("[bars] 보강을 건너뜁니다: %s" % e)

    # 3) 검증
    n = len(snap.get("stocks") or [])
    asof = snap.get("asof") or ""
    size = os.path.getsize(out)
    ext_ok = sum(1 for s in (snap.get("stocks") or [])
                 if s.get("adr") is not None and s.get("mrk"))
    fin_ok = sum(1 for s in (snap.get("stocks") or [])
                 if s.get("qrev") is not None or s.get("qop") is not None)
    roe_ok = sum(1 for s in (snap.get("stocks") or []) if s.get("roe") is not None)
    print("[verify] 기준일 %s · %d종목 · 일봉 %d종목 · %.2f MB"
          % (asof, n, len(snap.get("bars") or {}), size / 1e6))
    print("[verify] 확장 지표 — 가격 %d · 분기실적 %d · ROE %d종목" % (ext_ok, fin_ok, roe_ok))
    if n and ext_ok < n * 0.8:
        print("[warn] 가격 확장 지표가 %d/%d종목만 있습니다. 일봉이 짧은 종목은 정상입니다."
              % (ext_ok, n))
    if n < MIN_STOCKS:
        print("[stop] 종목이 %d개뿐입니다(최소 %d). DB 스캔이 온전한지 확인하세요." % (n, MIN_STOCKS))
        return 1
    if not asof:
        print("[stop] 기준일이 비어 있습니다.")
        return 1
    if size > MAX_BYTES:
        print("[stop] 스냅샷이 15MB를 넘습니다(%.2f MB)." % (size / 1e6))
        return 1

    if not push:
        print("[done] 파일만 갱신했습니다: %s" % out)
        return 0

    # 4) 커밋·푸시
    if not ensure_repo(repo, push):
        return 2
    sh(["git", "fetch", "origin", "main"], cwd=repo, timeout=120)
    rc, out_s, err_s = sh(["git", "pull", "--ff-only", "origin", "main"], cwd=repo, timeout=120)
    if rc != 0 and "couldn't find remote ref" not in err_s and "no such ref" not in err_s.lower():
        print("[warn] 원격을 당겨오지 못했습니다(계속 진행): %s" % (err_s or out_s).splitlines()[-1])

    rc, out_s, err_s = sh(["git", "add", "data/market_snapshot.json.gz", "data/last_scan.json",
                          "data/listing.json.gz", "data/fin_annual.json.gz"],
                          cwd=repo)
    if rc != 0:
        print("[stop] git add 실패: %s" % (err_s or out_s))
        return 2
    diff = sh(["git", "diff", "--cached", "--quiet"], cwd=repo)
    if diff[0] == 0:
        print("[skip] 커밋할 변경이 없습니다.")
        return 0

    msg = args.message or "chore(scan): 전종목 스캔 %s" % asof
    rc, out_s, err_s = sh([
        "git", "-c", "user.name=최지욱",
        "-c", "user.email=cholmy881208-ops@users.noreply.github.com",
        "commit", "-m", msg], cwd=repo)
    if rc != 0:
        print("[stop] 커밋 실패: %s" % (err_s or out_s))
        return 2
    rc, out_s, err_s = sh(["git", "push", "origin", "HEAD:main"], cwd=repo, timeout=180)
    if rc != 0:
        print("[stop] 푸시 실패: %s" % (err_s or out_s))
        return 2
    short = sh(["git", "rev-parse", "--short", "HEAD"], cwd=repo)[1]
    print("[push] %s · 커밋 %s · %s" % (REMOTE, short, asof))
    print("[done] %d종목 · %.1f MB" % (n, size / 1e6))
    return 0


if __name__ == "__main__":
    sys.exit(main())
