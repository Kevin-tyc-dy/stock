# 台股每日選股系統（Zeabur + n8n）

一套跑在 Zeabur 上的自動化選股系統。Python 服務負責抓 FinMind 資料、跑技術面＋基本面篩選；n8n 負責每天定時觸發並發通知。

## 架構

```
┌─────────────┐   每天 14:30    ┌──────────────────┐   HTTP    ┌─────────────────┐
│ n8n         │ ───排程觸發───▶ │ FastAPI 選股服務  │ ◀──────── │ FinMind API      │
│ (Zeabur)    │                 │ (Zeabur)          │           │ 全市場資料       │
│             │ ◀──JSON 結果─── │ /run              │           └─────────────────┘
│ 發 Telegram │                 └──────────────────┘
└─────────────┘                          │
                                          ▼  瀏覽器直接看
                                   /  結果 dashboard
```

兩個服務都放在同一個 Zeabur 專案，用內部網路互打，Python 服務不必對外曝露。

## 檔案說明

| 檔案 | 用途 |
|------|------|
| `finmind_client.py` | FinMind 資料存取封裝 |
| `screener.py` | 選股邏輯（兩段式：基本面池 → 技術面篩選）|
| `main.py` | FastAPI 服務（`/run`、`/latest`、`/health`、`/` dashboard）|
| `Dockerfile` | Zeabur 部署用（已設台北時區）|
| `requirements.txt` | Python 套件 |
| `.env.example` | 環境變數範本 |
| `n8n-workflow.json` | 可匯入 n8n 的排程通知流程 |

## 選股邏輯

第一段（基本面，全市場一次抓，成本低）：殖利率 ≥ 門檻、本益比在區間內、月營收年增率 ≥ 門檻，取交集成為「體質池」。

第二段（技術面，只對池子逐檔抓股價）：收盤站上季線、量能放大、KD 黃金交叉。

所有門檻都能用環境變數調整（見 `.env.example`），不用改程式。

## 本機測試（可選）

```bash
pip install -r requirements.txt
export FINMIND_TOKEN=你的token
python screener.py            # 直接看選股 JSON 結果
# 或啟動服務
uvicorn main:app --reload --port 8080
# 瀏覽器開 http://localhost:8080 ，或呼叫 http://localhost:8080/run
```

## 部署到 Zeabur

### 步驟 1：把這個資料夾推到 GitHub

```bash
git init && git add . && git commit -m "init screener"
git remote add origin <你的 repo 網址>
git push -u origin main
```

### 步驟 2：在 Zeabur 建立選股服務

1. Zeabur 主控台 → 建立專案 → Add Service → Git → 選這個 repo。
2. Zeabur 會偵測到 `Dockerfile` 自動建置。
3. 進服務的 **Environment Variables**，依 `.env.example` 填入：
   - `FINMIND_TOKEN`（必填）
   - `RUN_TOKEN`（建議填一段隨機字串，保護 `/run`）
   - 其餘門檻參數可先用預設。
4. 建置完成後，服務會有一個 Zeabur 給的網址。用瀏覽器開 `https://你的網址/health` 確認回 `{"status":"ok"}`。
5. 記下這個服務的**內部網址**（Zeabur 專案內服務可用私有網域互打，形如 `http://<服務名>.zeabur.internal:8080`）。若一時找不到內部網址，也可先用對外網址，但記得 `RUN_TOKEN` 要設好。

### 步驟 3：在同一個專案加 n8n

Zeabur 的 Marketplace/Template 有 n8n 可一鍵部署；或自己用 Docker 映像 `n8nio/n8n`。部署後設定好登入帳密與對外網址即可進入 n8n 介面。

### 步驟 4：匯入並接好 workflow

1. n8n 介面 → 右上 **⋯ → Import from File** → 選 `n8n-workflow.json`。
2. 打開「呼叫選股服務 /run」節點，把 URL 換成步驟 2 記下的選股服務網址（結尾 `/run`）。
   - workflow 裡用 `{{ $env.RUN_TOKEN }}` 帶 token，記得在 n8n 服務也設一個同值的 `RUN_TOKEN` 環境變數，或直接把 token 寫進節點。
3. 打開「發送 Telegram 通知」節點：
   - 建立 Telegram credential（先用 BotFather 開一個 bot 拿 token）。
   - 把 `chatId` 換成你的 Telegram chat id。
   - 不想用 Telegram 就換成 **Email / Discord / Slack** 節點，前面的「整理成通知訊息」照樣可用。
4. 確認「每日 14:30」排程節點時間符合需求（預設週一到五 14:30），右上把 workflow 存檔並 **Active** 打開。

### 時間設定提醒

- Dockerfile 已設 `TZ=Asia/Taipei`，n8n workflow 也帶了 `Asia/Taipei` 時區，排程時間就是台灣時間。
- 台股約 13:30 收盤，FinMind 資料稍後才更新完，排 14:30 之後較保險；若想更保守可排 15:00。

## 調整參數

想改選股條件，不用動程式，直接改 Zeabur 選股服務的環境變數再重啟即可，例如：

- 想找高殖利率存股：`MIN_DIVIDEND_YIELD=4`、`MAX_PER=15`
- 想放寬技術面、只看趨勢：`REQUIRE_KD_GOLDEN_CROSS=false`
- 想擴大掃描範圍：把 `MAX_POOL` 調高（會多花一些 FinMind request）

要新增條件（例如三大法人買超、外資持股增加），在 `screener.py` 依樣加一段 FinMind 資料源與過濾即可，這也是後續交給 Claude Code 擴充的好切點。

## 重要提醒

這個工具產出的是「符合設定條件的清單」，屬於資訊整理，**不是投資建議**，也不保證獲利。實際使用前強烈建議自己補上**歷史回測**驗證這組條件過去的表現，再決定要不要參考。投資決策與風險請自行評估。
