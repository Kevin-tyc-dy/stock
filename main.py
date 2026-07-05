"""
FastAPI 服務入口。

端點：
  GET  /health   健康檢查（Zeabur 用）
  GET/POST /run  執行選股，回傳 JSON 並快取（n8n 每日呼叫這個）
  GET  /latest   取得最近一次結果（給 dashboard / 通知讀）
  GET  /         簡易結果頁，直接用瀏覽器就能看

若設了環境變數 RUN_TOKEN，/run 需帶 ?token=... 或 header X-Run-Token 才能觸發，
避免服務公開在網路上被隨意打。n8n 呼叫時帶上同一個 token 即可。
"""
import json
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from screener import run_screen

app = FastAPI(title="TW Stock Screener")

RESULT_FILE = os.getenv("RESULT_FILE", "latest_result.json")
RUN_TOKEN = os.getenv("RUN_TOKEN", "")
_cache = {"data": None}


def _load():
    if _cache["data"] is None and os.path.exists(RESULT_FILE):
        try:
            with open(RESULT_FILE, encoding="utf-8") as f:
                _cache["data"] = json.load(f)
        except Exception:
            pass
    return _cache["data"]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.api_route("/run", methods=["GET", "POST"])
def run(request: Request):
    if RUN_TOKEN:
        supplied = request.query_params.get("token") or request.headers.get("x-run-token")
        if supplied != RUN_TOKEN:
            raise HTTPException(status_code=401, detail="unauthorized")

    data = run_screen()
    _cache["data"] = data
    try:
        with open(RESULT_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return JSONResponse(data)


@app.get("/latest")
def latest():
    data = _load()
    if not data:
        return JSONResponse({"count": 0, "results": [], "note": "尚未執行過，請先呼叫 /run"})
    return JSONResponse(data)


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PAGE


HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>台股每日選股</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: -apple-system, "PingFang TC", "Microsoft JhengHei", sans-serif;
         margin: 0; padding: 20px; background: #0f1216; color: #e8eaed; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .meta { color: #9aa0a6; font-size: 13px; margin-bottom: 16px; }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  th, td { padding: 8px 10px; text-align: right; border-bottom: 1px solid #2a2f36; white-space: nowrap; }
  th:first-child, td:first-child, th.l, td.l { text-align: left; }
  th { color: #9aa0a6; font-weight: 600; position: sticky; top: 0; background: #0f1216; }
  tr:hover td { background: #171b21; }
  .tag { display: inline-block; background: #1f2a3a; color: #8ab4f8; border-radius: 4px;
         padding: 1px 6px; font-size: 12px; margin-right: 4px; }
  .up { color: #ff6b6b; } .empty { color: #9aa0a6; padding: 24px 0; }
  button { background: #1f2a3a; color: #8ab4f8; border: 1px solid #2a3a52; border-radius: 6px;
           padding: 6px 12px; cursor: pointer; font-size: 13px; }
</style>
</head>
<body>
  <h1>台股每日選股</h1>
  <div class="meta"><span id="meta">載入中…</span> &nbsp;·&nbsp; <button onclick="load()">重新整理</button></div>
  <div id="content"></div>
<script>
async function load() {
  document.getElementById('meta').textContent = '載入中…';
  try {
    const r = await fetch('/latest');
    const d = await r.json();
    render(d);
  } catch (e) {
    document.getElementById('content').innerHTML = '<div class="empty">讀取失敗</div>';
  }
}
function render(d) {
  const rows = d.results || [];
  document.getElementById('meta').textContent =
    (d.generated_at ? d.generated_at + ' 更新' : (d.note || '')) + ' · 共 ' + (d.count || 0) + ' 檔';
  if (!rows.length) {
    document.getElementById('content').innerHTML =
      '<div class="empty">' + (d.note || '今日無符合條件標的') + '</div>';
    return;
  }
  let html = '<table><thead><tr>' +
    '<th class="l">代碼</th><th class="l">名稱</th><th class="l">產業</th>' +
    '<th>收盤</th><th>殖利率%</th><th>本益比</th><th>營收YoY%</th><th>K</th><th>D</th>' +
    '<th class="l">訊號</th></tr></thead><tbody>';
  for (const s of rows) {
    html += '<tr>' +
      '<td class="l">' + s.stock_id + '</td>' +
      '<td class="l">' + s.stock_name + '</td>' +
      '<td class="l">' + (s.industry || '') + '</td>' +
      '<td>' + s.close + '</td>' +
      '<td>' + s.dividend_yield + '</td>' +
      '<td>' + s.per + '</td>' +
      '<td class="up">' + s.revenue_yoy + '</td>' +
      '<td>' + s.k + '</td>' +
      '<td>' + s.d + '</td>' +
      '<td class="l">' + (s.reasons || []).map(x => '<span class="tag">' + x + '</span>').join('') + '</td>' +
      '</tr>';
  }
  html += '</tbody></table>';
  document.getElementById('content').innerHTML = html;
}
load();
</script>
</body>
</html>"""
