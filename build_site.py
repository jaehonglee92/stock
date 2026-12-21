"""모바일 버전(정적 웹페이지)용 데이터 만들기.

KRX 전 종목을 분석해서 site/ 폴더에 다음을 만든다.
  site/index.json        검색·목록용 요약 (종목코드, 이름, 시장, 단계, 현재가, 등락률, 점수)
  site/s/<코드>.json      종목별 타점 계획과 차트용 일봉
  site/meta.json         기준일, 만든 시각, 성공/실패 개수
그리고 web/ 의 화면 파일(index.html 등)을 site/ 로 복사한다.

GitHub Actions가 평일 장 마감 뒤 이 스크립트를 돌리고 site/ 를 GitHub Pages로 올린다.

  python build_site.py                  # 전 종목
  python build_site.py --limit 30       # 시가총액 상위 30개만 (빠른 확인용)
  python build_site.py --codes 005930 0015S0
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

import data
from levels import STAGES, build_plan
from pattern import Params

ROOT = Path(__file__).parent
OUT = ROOT / "site"
WEB = ROOT / "web"
LISTING_CACHE = ROOT / "listing_snapshot.csv"  # KRX 목록을 못 받을 때 쓰는 예비 목록
CHART_BARS = 250  # 차트에 싣는 일봉 수 (약 1년)


def num(x, nd: int = 0):
    """JSON에 넣을 숫자. NaN/None은 null."""
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd) if nd else int(round(f))


def day(ts) -> str | None:
    return None if ts is None else pd.Timestamp(ts).strftime("%Y-%m-%d")


def get_listing() -> pd.DataFrame:
    try:
        listing = data.load_listing()
        listing = listing[listing["Market"].isin(["KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"])]
        listing.to_csv(LISTING_CACHE, index=False, encoding="utf-8")
        return listing
    except Exception as e:  # noqa: BLE001
        if LISTING_CACHE.exists():
            print(f"[경고] KRX 목록 실패({e}), 예비 목록 사용", file=sys.stderr)
            return pd.read_csv(LISTING_CACHE, dtype={"Code": str})
        raise


def analyze(code: str, name: str, market: str, p: Params) -> dict:
    df = data.load_daily(code, market)
    if len(df) < 120:
        raise data.DataError("상장 120거래일 미만")
    plan = build_plan(df, p)
    hourly_note = ""
    if plan.signal is not None:  # 신호가 살아 있으면 60분봉으로 나무 지지선을 다시 잡는다
        hourly, hourly_note = data.load_hourly(code, market)
        if hourly is not None:
            plan = build_plan(df, p, hourly)

    prev = float(df["Close"].iloc[-2]) if len(df) > 1 else plan.current_price
    chg = (plan.current_price / prev - 1) * 100 if prev else 0.0
    sig, db = plan.signal, plan.bottom
    start = max(0, len(df) - CHART_BARS)
    if sig is not None:  # 신호가 오래전이면 신호일부터 보이게
        start = max(0, min(start, sig.idx - 60))
    if db is not None:
        start = max(0, min(start, db.i1 - 20))
    tail = df.iloc[start:]

    detail = {
        "code": code, "name": name, "market": market,
        "date": day(plan.current_date),
        "price": num(plan.current_price), "chg": num(chg, 2),
        "stage": plan.stage, "stage_name": STAGES[plan.stage],
        "score": num(sig.score) if sig else None,
        "score_detail": {k: num(v) for k, v in (sig.score_detail if sig else {}).items()},
        "entry1": num(plan.entry1),
        "zone": [num(plan.zone_low), num(plan.zone_high)] if plan.zone_low else None,
        "support": num(plan.support), "support_source": plan.support_source,
        "support_touches": plan.support_touches,
        "stop": num(plan.stop), "ref_stop": num(plan.ref_stop),
        "targets": [num(t) for t in plan.targets],
        "rr": num(plan.rr, 2),
        "signal": None if sig is None else {
            "date": day(sig.date), "open": num(sig.open), "close": num(sig.close),
            "volume_ratio": num(sig.volume_ratio, 1), "change_pct": num(sig.change_pct, 1),
        },
        "bottom": None if db is None else {
            "d1": day(df.index[db.i1]), "low1": num(db.low1),
            "d2": day(df.index[db.i2]), "low2": num(db.low2), "neckline": num(db.neckline),
        },
        "accumulation": [day(d) for d in plan.accumulation_dates],
        "reasons": plan.reasons, "warnings": plan.warnings, "missing": plan.missing,
        "history": [{"date": day(s.date), "open": num(s.open), "close": num(s.close),
                     "volume_ratio": num(s.volume_ratio, 1), "score": num(s.score)}
                    for s in plan.history[-8:]],
        "hourly_note": hourly_note,
        "bars": [[day(i), num(r.Open), num(r.High), num(r.Low), num(r.Close), num(r.Volume)]
                 for i, r in tail.iterrows()],
    }
    return detail


def summary(d: dict) -> list:
    """index.json 한 줄: [코드, 이름, 시장, 단계, 현재가, 등락률, 점수, 신호일]"""
    return [d["code"], d["name"], d["market"], d["stage"], d["price"], d["chg"], d["score"],
            d["signal"]["date"] if d["signal"] else None]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="시가총액 상위 N개만")
    ap.add_argument("--codes", nargs="*", help="이 종목코드만")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--min-ok", type=int, default=0, help="성공 종목이 이보다 적으면 실패로 끝냄(망가진 페이지 배포 방지)")
    args = ap.parse_args()

    listing = get_listing().sort_values("Marcap", ascending=False)
    if args.limit or args.codes:  # 상위 N개 + 지정 종목
        keep = set(listing["Code"].head(args.limit)) | {c.upper() for c in args.codes or []}
        listing = listing[listing["Code"].isin(keep)]

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "s").mkdir(parents=True)
    p = Params()
    rows, failed, dates = [], [], []
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(analyze, r.Code, r.Name, r.Market, p): (r.Code, r.Name, r.Market)
                for r in listing.itertuples()}
        for i, fut in enumerate(as_completed(futs), 1):
            code, name, market = futs[fut]
            try:
                d = fut.result()
            except Exception as e:  # noqa: BLE001
                failed.append([code, name, str(e)[:120]])
                continue
            (OUT / "s" / f"{code}.json").write_text(
                json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            rows.append(summary(d))
            dates.append(d["date"])
            if i % 200 == 0:
                print(f"{i}/{len(futs)} ({time.time() - t0:.0f}초)", flush=True)

    # 시가총액 큰 순 (목록의 시가총액이 비어 있는 시간대가 있어 상장주식수 × 현재가로 계산)
    shares = dict(zip(listing["Code"], listing.get("Stocks", listing["Marcap"])))
    rows.sort(key=lambda r: -(shares.get(r[0]) or 0) * (r[4] or 0))
    (OUT / "index.json").write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {
        "base_date": max(dates) if dates else None,  # 대형주들의 마지막 일봉 날짜
        "built_at": dt.datetime.now(data.KST).strftime("%Y-%m-%d %H:%M KST"),
        "ok": len(rows), "failed": len(failed),
        "stages": {str(k): v for k, v in STAGES.items()},
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (OUT / "failed.json").write_text(json.dumps(failed, ensure_ascii=False), encoding="utf-8")
    for f in WEB.iterdir():
        shutil.copy2(f, OUT / f.name)
    (OUT / ".nojekyll").write_text("")
    print(f"완료: 성공 {len(rows)}, 실패 {len(failed)}, {time.time() - t0:.0f}초")
    if failed:
        print("실패 예:", failed[:5])
    if len(rows) < args.min_ok:
        sys.exit(f"성공 종목 {len(rows)}개 < 기준 {args.min_ok}개: 배포하지 않습니다.")


if __name__ == "__main__":
    main()
