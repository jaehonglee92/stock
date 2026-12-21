"""종목 검색과 시세 불러오기. 캐시는 app.py에서 st.cache_data로 건다."""
from __future__ import annotations

import datetime as dt
import logging
import re
from zoneinfo import ZoneInfo

import pandas as pd

try:  # 회사망처럼 HTTPS 검사용 인증서가 Windows에만 등록된 환경에서도 동작하게 (검증은 그대로 유지)
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # '상장폐지 가능성' 같은 시끄러운 로그 숨김

KST = ZoneInfo("Asia/Seoul")
NAVER_MAX_ROWS = 3000  # FinanceDataReader(네이버)는 최근 3,000거래일까지만 준다
COLS = ["Open", "High", "Low", "Close", "Volume"]


class DataError(Exception):
    """사용자에게 그대로 보여줄 수 있는 오류."""


def load_listing() -> pd.DataFrame:
    """KRX 전 종목 목록: Code, Name, Market."""
    try:
        import FinanceDataReader as fdr
        df = fdr.StockListing("KRX")
        df = df.rename(columns={"Symbol": "Code"})
        # 검색 정렬용 크기: 시가총액, 장 시작 전처럼 비어 있으면 상장주식수
        size = pd.to_numeric(df.get("Marcap"), errors="coerce") if "Marcap" in df else None
        if size is None or size.isna().all():
            size = pd.to_numeric(df.get("Stocks", 0), errors="coerce")
        df["Marcap"] = size.fillna(0)
        df["Stocks"] = pd.to_numeric(df.get("Stocks", 0), errors="coerce").fillna(0)
        out = df[["Code", "Name", "Market", "Marcap", "Stocks"]].dropna(subset=["Code", "Name"])
        if not out.empty:
            return out.reset_index(drop=True)
    except Exception:
        pass
    try:
        from pykrx import stock
        rows = []
        for m in ("KOSPI", "KOSDAQ"):
            for t in stock.get_market_ticker_list(market=m):
                rows.append((t, stock.get_market_ticker_name(t), m))
        if rows:
            out = pd.DataFrame(rows, columns=["Code", "Name", "Market"])
            out["Marcap"] = 0
            return out
    except Exception:
        pass
    raise DataError("종목 목록을 불러오지 못했습니다. 인터넷 연결을 확인하거나 잠시 후 다시 시도하세요.")


def search(query: str, listing: pd.DataFrame) -> pd.DataFrame:
    """종목명(부분 일치) 또는 6자리 코드로 후보를 찾는다. 정확히 일치하는 이름, 그다음 시가총액 큰 순."""
    q = query.strip()
    if not q:
        return listing.iloc[0:0]
    if re.fullmatch(r"[0-9A-Za-z]{6}", q) and (listing["Code"] == q.upper()).any():
        return listing[listing["Code"] == q.upper()]
    if re.fullmatch(r"\d{6}", q):  # 목록에 없어도 코드로 시도해 볼 수 있게
        return pd.DataFrame([{"Code": q, "Name": q, "Market": "", "Marcap": 0}])
    names = listing["Name"].str.lower()
    hit = listing[names.str.contains(re.escape(q.lower()), na=False)].copy()
    hit["_exact"] = hit["Name"].str.lower() != q.lower()
    return hit.sort_values(["_exact", "Marcap"], ascending=[True, False]).drop(columns=["_exact"])


def load_daily(code: str, market: str = "") -> pd.DataFrame:
    """상장 이후 전체 일봉. 인덱스는 날짜."""
    df = None
    try:
        import FinanceDataReader as fdr
        df = fdr.DataReader(code, "1990-01-01")
    except Exception:
        df = None
    if df is None or df.empty:
        try:
            from pykrx import stock
            raw = stock.get_market_ohlcv_by_date("19900101", dt.date.today().strftime("%Y%m%d"), code)
            df = raw.rename(columns={"시가": "Open", "고가": "High", "저가": "Low", "종가": "Close", "거래량": "Volume"})
        except Exception:
            df = None
    if df is None or df.empty or not set(COLS) <= set(df.columns):
        raise DataError(f"'{code}' 시세를 불러오지 못했습니다. 종목코드를 확인하거나 잠시 후 다시 시도하세요.")
    df = df[COLS].astype(float)
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if len(df) >= NAVER_MAX_ROWS - 5:
        df = _extend_with_yahoo(code, market, df)
    # 시가가 0인 날(거래정지 등)은 종가로 채워 캔들이 깨지지 않게
    for c in ("Open", "High", "Low"):
        df.loc[df[c] <= 0, c] = df["Close"]
    return df[df["Close"] > 0]


def _yahoo(code: str, market: str, **kw) -> pd.DataFrame | None:
    try:
        import yfinance as yf
    except Exception:
        return None
    suffixes = [".KQ", ".KS"] if "KOSDAQ" in (market or "").upper() else [".KS", ".KQ"]
    for suf in suffixes:
        try:
            h = yf.Ticker(code + suf).history(auto_adjust=False, **kw)
        except Exception:
            continue
        if h is not None and not h.empty and set(COLS) <= set(h.columns):
            h = h[COLS].astype(float)
            idx = pd.to_datetime(h.index)
            h.index = (idx.tz_convert(KST) if idx.tz is not None else idx).tz_localize(None)
            return h[h["Close"] > 0]
    return None


def _extend_with_yahoo(code: str, market: str, df: pd.DataFrame) -> pd.DataFrame:
    """네이버 3,000일보다 앞선 기간을 야후 일봉으로 이어 붙인다(겹치는 날 종가로 가격 수준을 맞춤)."""
    y = _yahoo(code, market, period="max", interval="1d")
    if y is None:
        return df
    y.index = y.index.normalize()
    first = df.index[0]
    if first not in y.index or y.loc[first, "Close"] <= 0:
        return df
    older = y[y.index < first].copy()
    if older.empty:
        return df
    scale = df.loc[first, "Close"] / y.loc[first, "Close"]
    older[["Open", "High", "Low", "Close"]] *= scale
    return pd.concat([older, df])


def load_hourly(code: str, market: str = "") -> tuple[pd.DataFrame | None, str]:
    """yfinance 60분봉(최근 약 2년). 실패하면 (None, 안내 문구)."""
    h = _yahoo(code, market, period="730d", interval="60m")
    if h is None:
        return None, "60분봉을 받아오지 못해 최근 일봉으로 단기 고점을 대신 계산했습니다."
    return h, ""


def market_is_open(now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now(KST)
    return now.weekday() < 5 and dt.time(9, 0) <= now.time() <= dt.time(15, 30)


def data_warnings(df: pd.DataFrame, now: dt.datetime | None = None) -> list[str]:
    now = now or dt.datetime.now(KST)
    msgs = []
    if df["Volume"].iloc[-1] == 0:
        msgs.append("마지막 거래일 거래량이 0입니다. 거래정지 종목일 수 있습니다.")
    if market_is_open(now) and df.index[-1].date() == now.date():
        msgs.append("장중입니다. 오늘 봉은 아직 완성되지 않아 판정이 바뀔 수 있습니다.")
    stale = (now.date() - df.index[-1].date()).days
    if stale > 10:
        msgs.append(f"마지막 시세가 {df.index[-1]:%Y-%m-%d}입니다({stale}일 전). 거래정지·상장폐지 여부를 확인하세요.")
    return msgs
