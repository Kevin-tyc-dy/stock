"""
FinMind 資料存取封裝。
使用官方 v4 REST 端點，省略 data_id 即可一次取得全市場資料，
只有「技術面逐檔股價」才需要帶 data_id 逐檔抓，藉此把 request 數壓到最低。
"""
import time
import requests
import pandas as pd

FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"


class FinMindClient:
    def __init__(self, token: str = "", sleep: float = 0.3, timeout: int = 60):
        self.token = token
        self.sleep = sleep
        self.timeout = timeout
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def _get(self, dataset, data_id=None, start_date=None, end_date=None) -> pd.DataFrame:
        params = {"dataset": dataset}
        if data_id:
            params["data_id"] = data_id
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date

        resp = requests.get(FINMIND_URL, headers=self.headers, params=params, timeout=self.timeout)
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data", [])
        if self.sleep:
            time.sleep(self.sleep)  # 尊重 rate limit（token 後上限約 1500/hr）
        return pd.DataFrame(data)

    # ---- 全市場（不帶 data_id，一次抓完，成本 1 個 request）----
    def stock_info(self) -> pd.DataFrame:
        return self._get("TaiwanStockInfo")

    def per_pbr_all(self, start_date, end_date=None) -> pd.DataFrame:
        return self._get("TaiwanStockPER", start_date=start_date, end_date=end_date)

    def month_revenue_all(self, start_date, end_date=None) -> pd.DataFrame:
        return self._get("TaiwanStockMonthRevenue", start_date=start_date, end_date=end_date)

    # ---- 逐檔（免費方案只能帶 data_id 逐檔抓）----
    def price(self, stock_id, start_date, end_date=None) -> pd.DataFrame:
        return self._get("TaiwanStockPrice", data_id=stock_id, start_date=start_date, end_date=end_date)

    def per_pbr(self, stock_id, start_date, end_date=None) -> pd.DataFrame:
        return self._get("TaiwanStockPER", data_id=stock_id, start_date=start_date, end_date=end_date)

    def month_revenue(self, stock_id, start_date, end_date=None) -> pd.DataFrame:
        return self._get("TaiwanStockMonthRevenue", data_id=stock_id, start_date=start_date, end_date=end_date)
