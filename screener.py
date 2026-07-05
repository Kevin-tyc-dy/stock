"""
選股邏輯（FinMind 免費方案版）：掃描一份「觀察清單」，逐檔做技術面 + 基本面篩選。

為什麼是觀察清單而不是全市場？
  FinMind 免費帳號不允許「一次抓全市場」，且每小時請求數有上限。
  台股一千八百多檔若逐檔全抓會爆額度，因此改成掃一份清單（預設為台灣 50／
  中大型權值股），對每檔完整分析。清單可自訂（見 WATCHLIST 說明）。

基本面條件：殖利率 >= 門檻、本益比在區間內、月營收年增率 >= 門檻。
技術面條件：站上季線、量能放大、KD 黃金交叉。
所有門檻與清單都能用環境變數調整，不必改程式。
"""
import os
from datetime import datetime, timedelta

import pandas as pd

from finmind_client import FinMindClient

# 預設觀察清單（台灣 50 + 常見中大型權值股）。可用環境變數 WATCHLIST 或 watchlist.txt 覆寫。
DEFAULT_WATCHLIST = [
    "2330", "2317", "2454", "2308", "2382", "2412", "2303", "3711", "2357", "2379",
    "3034", "2395", "3008", "2327", "2474", "4938", "2377", "2356", "3231", "6669",
    "3037", "2385", "2049", "3661", "8046", "2881", "2882", "2891", "2886", "2884",
    "2801", "2880", "2883", "2892", "5880", "2887", "2885", "1301", "1303", "1326",
    "6505", "2002", "1101", "1102", "1216", "2207", "2603", "2609", "2615", "2618",
    "2610", "9910", "2105", "2408", "2371", "2324", "2409", "1590", "9904", "2912",
]

EXCLUDE_INDUSTRY = {"ETF", "ETN", "大盤", "存託憑證", "受益證券"}


def _cfg():
    return {
        "min_dividend_yield": float(os.getenv("MIN_DIVIDEND_YIELD", "2.0")),
        "min_per": float(os.getenv("MIN_PER", "0")),
        "max_per": float(os.getenv("MAX_PER", "30")),
        "min_revenue_yoy": float(os.getenv("MIN_REVENUE_YOY", "0")),
        "ma_period": int(os.getenv("MA_PERIOD", "60")),
        "vol_ma_period": int(os.getenv("VOL_MA_PERIOD", "20")),
        "vol_multiplier": float(os.getenv("VOL_MULTIPLIER", "1.2")),
        "kd_period": int(os.getenv("KD_PERIOD", "9")),
        "require_kd_golden_cross": os.getenv("REQUIRE_KD_GOLDEN_CROSS", "true").lower() == "true",
    }


def _watchlist():
    """來源優先序：環境變數 WATCHLIST > watchlist.txt > 內建預設清單。"""
    env = os.getenv("WATCHLIST", "").strip()
    if env:
        return [s.strip() for s in env.replace("\n", ",").split(",") if s.strip()]
    if os.path.exists("watchlist.txt"):
        with open("watchlist.txt", encoding="utf-8") as f:
            ids = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        if ids:
            return ids
    return DEFAULT_WATCHLIST


def compute_kd(df: pd.DataFrame, n: int = 9) -> pd.DataFrame:
    """標準 9 日 KD：RSV -> K(2/3 前值 + 1/3 RSV) -> D(2/3 前值 + 1/3 K)。"""
    df = df.copy()
    low_min = df["min"].rolling(n, min_periods=1).min()
    high_max = df["max"].rolling(n, min_periods=1).max()
    denom = (high_max - low_min).replace(0, pd.NA)
    rsv = ((df["close"] - low_min) / denom * 100).fillna(50.0)

    k_vals, d_vals = [], []
    k_prev, d_prev = 50.0, 50.0
    for r in rsv:
        k_prev = k_prev * 2 / 3 + float(r) * 1 / 3
        d_prev = d_prev * 2 / 3 + k_prev * 1 / 3
        k_vals.append(k_prev)
        d_vals.append(d_prev)
    df["K"] = k_vals
    df["D"] = d_vals
    return df


def _latest_per(client, sid):
    """回傳 (殖利率, 本益比, 股價淨值比) 最新一筆；抓不到回 (None, None, None)。"""
    start = (datetime.now() - timedelta(days=15)).strftime("%Y-%m-%d")
    df = client.per_pbr(sid, start_date=start)
    if df.empty:
        return None, None, None
    row = df.sort_values("date").iloc[-1]
    dy, pe, pbr = row.get("dividend_yield"), row.get("PER"), row.get("PBR")
    try:
        return (float(dy) if dy is not None else None,
                float(pe) if pe is not None else None,
                float(pbr) if pbr is not None else None)
    except (TypeError, ValueError):
        return None, None, None


def _revenue_yoy(client, sid):
    """最新月營收年增率(%)；抓不到回 None。"""
    start = (datetime.now() - timedelta(days=430)).strftime("%Y-%m-%d")
    df = client.month_revenue(sid, start_date=start)
    if df.empty:
        return None
    df = df.dropna(subset=["revenue"]).sort_values(["revenue_year", "revenue_month"])
    if df.empty:
        return None
    latest = df.iloc[-1]
    prior = df[(df["revenue_year"] == latest["revenue_year"] - 1)
               & (df["revenue_month"] == latest["revenue_month"])]
    if prior.empty:
        return None
    prev = prior.iloc[-1]["revenue"]
    if not prev:
        return None
    return round((latest["revenue"] - prev) / abs(prev) * 100, 2)


def run_screen() -> dict:
    cfg = _cfg()
    client = FinMindClient(token=os.getenv("FINMIND_TOKEN", ""))
    watchlist = _watchlist()

    # 個股名稱／產業對照（一次抓，這支 API 免費可用）
    info = client.stock_info()
    name_map, ind_map = {}, {}
    if not info.empty:
        name_map = dict(zip(info["stock_id"], info["stock_name"]))
        ind_map = dict(zip(info["stock_id"], info["industry_category"]))

    price_start = (datetime.now() - timedelta(days=160)).strftime("%Y-%m-%d")
    results, scanned, errors = [], 0, 0

    for sid in watchlist:
        try:
            scanned += 1
            if ind_map.get(sid, "") in EXCLUDE_INDUSTRY:
                continue

            # ---- 基本面 ----
            dy, pe, pbr = _latest_per(client, sid)
            if dy is None or pe is None:
                continue
            if dy < cfg["min_dividend_yield"]:
                continue
            if not (cfg["min_per"] < pe <= cfg["max_per"]):
                continue
            yoy = _revenue_yoy(client, sid)
            if yoy is None or yoy < cfg["min_revenue_yoy"]:
                continue

            # ---- 技術面 ----
            px = client.price(sid, start_date=price_start)
            if px.empty or len(px) < cfg["ma_period"] + 2:
                continue
            px = px.sort_values("date").reset_index(drop=True)
            px["ma"] = px["close"].rolling(cfg["ma_period"]).mean()
            px["vol_ma"] = px["Trading_Volume"].rolling(cfg["vol_ma_period"]).mean()
            px = compute_kd(px, cfg["kd_period"])
            last, prev = px.iloc[-1], px.iloc[-2]
            if pd.isna(last["ma"]):
                continue

            reasons = []
            if last["close"] > last["ma"]:
                reasons.append(f"站上{cfg['ma_period']}日均線")
            else:
                continue
            if not pd.isna(last["vol_ma"]) and last["Trading_Volume"] > last["vol_ma"] * cfg["vol_multiplier"]:
                reasons.append("量能放大")
            golden = prev["K"] <= prev["D"] and last["K"] > last["D"]
            if cfg["require_kd_golden_cross"]:
                if golden:
                    reasons.append("KD黃金交叉")
                else:
                    continue
            elif last["K"] > last["D"]:
                reasons.append("KD多方")

            results.append({
                "stock_id": sid,
                "stock_name": name_map.get(sid, sid),
                "industry": ind_map.get(sid, ""),
                "close": round(float(last["close"]), 2),
                "ma": round(float(last["ma"]), 2),
                "k": round(float(last["K"]), 1),
                "d": round(float(last["D"]), 1),
                "dividend_yield": round(dy, 2),
                "per": round(pe, 2),
                "revenue_yoy": yoy,
                "reasons": reasons,
            })
        except Exception:
            errors += 1
            continue

    results.sort(key=lambda r: r["revenue_yoy"], reverse=True)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(results),
        "scanned": scanned,
        "errors": errors,
        "criteria": cfg,
        "results": results,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_screen(), ensure_ascii=False, indent=2))
