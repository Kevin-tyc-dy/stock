"""
選股邏輯：兩段式篩選（技術面 + 基本面混合）

第一段（基本面，全市場一次抓，便宜）：
  - 殖利率 >= MIN_DIVIDEND_YIELD
  - MIN_PER < 本益比 <= MAX_PER
  - 最新月營收年增率 >= MIN_REVENUE_YOY (%)
  取交集得到「體質池」。

第二段（技術面，只對池子逐檔抓股價）：
  - 收盤價站上 N 日均線（季線）
  - 量能放大（今日量 > VOL_MA_PERIOD 日均量 * VOL_MULTIPLIER）
  - KD 黃金交叉（可用 REQUIRE_KD_GOLDEN_CROSS 開關）

所有門檻都可用環境變數覆寫，方便在 Zeabur 直接調參數、不必改程式。
"""
import os
from datetime import datetime, timedelta

import pandas as pd

from finmind_client import FinMindClient


def _cfg():
    return {
        "min_dividend_yield": float(os.getenv("MIN_DIVIDEND_YIELD", "2.0")),
        "min_per": float(os.getenv("MIN_PER", "0")),
        "max_per": float(os.getenv("MAX_PER", "20")),
        "min_revenue_yoy": float(os.getenv("MIN_REVENUE_YOY", "0")),  # 百分比
        "ma_period": int(os.getenv("MA_PERIOD", "60")),
        "vol_ma_period": int(os.getenv("VOL_MA_PERIOD", "20")),
        "vol_multiplier": float(os.getenv("VOL_MULTIPLIER", "1.2")),
        "kd_period": int(os.getenv("KD_PERIOD", "9")),
        "max_pool": int(os.getenv("MAX_POOL", "150")),
        "require_kd_golden_cross": os.getenv("REQUIRE_KD_GOLDEN_CROSS", "true").lower() == "true",
    }


# 排除的產業別（ETF、權證、大盤指數等非個股）
EXCLUDE_INDUSTRY = {"ETF", "ETN", "大盤", "存託憑證", "受益證券"}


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


def per_pool(client: FinMindClient, cfg) -> dict:
    """全市場 PER/PBR/殖利率，取每檔最新一筆，套殖利率與本益比門檻。"""
    start = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")
    per = client.per_pbr_all(start_date=start)
    if per.empty:
        return {}
    per = per.sort_values("date").groupby("stock_id").tail(1)

    out = {}
    for _, row in per.iterrows():
        dy = row.get("dividend_yield")
        pe = row.get("PER")
        if dy is None or pe is None:
            continue
        try:
            dy, pe = float(dy), float(pe)
        except (TypeError, ValueError):
            continue
        if dy >= cfg["min_dividend_yield"] and cfg["min_per"] < pe <= cfg["max_per"]:
            pbr = row.get("PBR")
            out[row["stock_id"]] = {
                "dividend_yield": round(dy, 2),
                "per": round(pe, 2),
                "pbr": round(float(pbr), 2) if pbr is not None else None,
            }
    return out


def revenue_yoy_pool(client: FinMindClient) -> dict:
    """全市場月營收，計算每檔最新月份的年增率(%)。"""
    start = (datetime.now() - timedelta(days=430)).strftime("%Y-%m-%d")
    rev = client.month_revenue_all(start_date=start)
    if rev.empty:
        return {}
    rev = rev.dropna(subset=["revenue"])

    result = {}
    for sid, g in rev.groupby("stock_id"):
        g = g.sort_values(["revenue_year", "revenue_month"])
        latest = g.iloc[-1]
        prior = g[
            (g["revenue_year"] == latest["revenue_year"] - 1)
            & (g["revenue_month"] == latest["revenue_month"])
        ]
        if prior.empty:
            continue
        prev_rev = prior.iloc[-1]["revenue"]
        if prev_rev and prev_rev != 0:
            yoy = (latest["revenue"] - prev_rev) / abs(prev_rev) * 100
            result[sid] = round(float(yoy), 2)
    return result


def run_screen() -> dict:
    cfg = _cfg()
    token = os.getenv("FINMIND_TOKEN", "")
    client = FinMindClient(token=token)

    # 個股基本資料（過濾成 4 碼一般個股）
    info = client.stock_info()
    if not info.empty:
        info = info[info["stock_id"].str.len() == 4]
    name_map = dict(zip(info["stock_id"], info["stock_name"])) if not info.empty else {}
    ind_map = dict(zip(info["stock_id"], info["industry_category"])) if not info.empty else {}
    valid_ids = set(info["stock_id"]) if not info.empty else set()

    # 第一段：基本面
    per = per_pool(client, cfg)
    yoy = revenue_yoy_pool(client)

    pool = []
    for sid, fundamentals in per.items():
        if valid_ids and sid not in valid_ids:
            continue
        if sid not in yoy or yoy[sid] < cfg["min_revenue_yoy"]:
            continue
        if ind_map.get(sid, "") in EXCLUDE_INDUSTRY:
            continue
        pool.append(sid)
    pool = pool[: cfg["max_pool"]]

    # 第二段：技術面（逐檔）
    price_start = (datetime.now() - timedelta(days=160)).strftime("%Y-%m-%d")
    results = []
    for sid in pool:
        try:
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
            # 站上季線（不符合就直接淘汰）
            if last["close"] > last["ma"]:
                reasons.append(f"站上{cfg['ma_period']}日均線")
            else:
                continue
            # 量能放大
            if not pd.isna(last["vol_ma"]) and last["Trading_Volume"] > last["vol_ma"] * cfg["vol_multiplier"]:
                reasons.append("量能放大")
            # KD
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
                "dividend_yield": per[sid]["dividend_yield"],
                "per": per[sid]["per"],
                "revenue_yoy": yoy[sid],
                "reasons": reasons,
            })
        except Exception:
            # 單檔失敗不影響整批
            continue

    results.sort(key=lambda r: r["revenue_yoy"], reverse=True)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(results),
        "criteria": cfg,
        "results": results,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_screen(), ensure_ascii=False, indent=2))
