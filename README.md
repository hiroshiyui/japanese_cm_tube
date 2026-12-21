# Japanese CM Tube

## 為什麼想要做這個？

1. 日本電視廣告的製作非常精緻，很多地方值得取法。
1. 雖然我家裝了 BS 衛星電視，但是 BS 衛星上面的頻道播的廣告，沒有「數位地上波」（相當於我們的 DVB-T 無線數位電視）那麼多元、有趣。
1. 雖然有很多「灰色、黑色途徑」可以收看地上波頻道，但是我想與其把錢花在這類「二房東」，更應該把錢直接花在頻道業者才合理。不過這條路截至目前是行不通的。
1. 轉個念頭，日本廣告主很有可能把廣告也上架到 YouTube，所以如果想要走正規途徑，觀賞這些廣告作品，YouTube 是個很現成的管道。
1. 只是如果在 YouTube 搜尋「日本 CM」、「テレビ CM」也很有機會找出一堆「二創」、「盜轉」的影片，我希望過濾掉這些不夠「原汁原味」，只要「公式（官方）」的。

## 環境需求與安裝

本專案使用 Python 3.13 與專案目錄下的 `./virtualenv`。

```bash
make install
```

（實際執行 `./virtualenv/bin/pip install -r requirements.txt`，安裝 `google-api-python-client`、`google-auth-oauthlib`、`google-genai`、`pydantic`。）

## 設定（`.env_yt_api`）

從範本複製並填入 API 金鑰與 OAuth 憑證（`.env_yt_api` 已列入 `.gitignore`）：

```bash
cp .env_yt_api.example .env_yt_api
```

| 環境變數 | 用途 |
| :--- | :--- |
| `YT_API_KEY` | YouTube Data API v3 金鑰（搜尋、讀取影片與頻道資訊） |
| `YT_CLIENT_ID` | Google OAuth 2.0 Client ID（建立／寫入私人播放清單） |
| `YT_CLIENT_SECRET` | Google OAuth 2.0 Client Secret |
| `YT_REFRESH_TOKEN` | 選填；無頭／排程環境可直接使用 refresh token，免互動授權 |
| `GEMINI_API_KEY` | Gemini API 金鑰（以文字與頻道中繼資料分類非白名單候選影片） |
| `GEMINI_MODEL` | 選填；預設 `gemini-2.5-flash` |

## 使用方式

### 1. 一次性 YouTube OAuth 授權（本機）

```bash
make auth_youtube
```

透過本機 `http://127.0.0.1:5566/` 完成授權並將憑證存入 `.yt_token.json`（權限 `0600`，已列入 `.gitignore`）。

### 2. 月度官方 CM 管線

預設鎖定**上一個日曆月（JST）**，依序執行：

1. 透過 YouTube Data API v3 `search.list`（`relevanceLanguage=ja`、`regionCode=JP`、`videoDuration=short`、`±1` 天緩衝）與白名單頻道 `uploads` 清單抓取候選影片。
2. 批次補齊 `videos.list` / `channels.list`，精確過濾目標月份與片長（預設 `5–240` 秒），並以 SQLite（`data/state.db`）去重，套用白名單、黑名單與標題關鍵字初篩。
3. 僅對未命中上述規則的新候選呼叫 Gemini API，依頻道與影片文字中繼資料進行結構化 JSON 判別；低信心影片標記為 `review` 供人工複核（不以縮圖進行自動過濾）。
4. 輸出驗證用 Markdown 文件與 CSV，並將 `approved` 影片冪等加入**私人**播放清單（預設標題 `Japanese CM YYYY-MM`）。

常用 `Makefile` 指令：

```bash
# 試跑（抓資料、過濾、輸出檔案，不建立或修改播放清單）
make run_monthly_pipeline_dry_run

# 執行上個月完整管線並同步至私人播放清單
make run_monthly_pipeline

# 指定年月執行
make run_year_month_pipeline YEAR=2026 MONTH=11
```

直接執行 [scripts/monthly_cm_pipeline.py](scripts/monthly_cm_pipeline.py) 可使用更多選項（完整列表見 `./virtualenv/bin/python scripts/monthly_cm_pipeline.py --help`）：

* `--output-format {both,md,csv}`：預設 `both`（同時輸出 `outputs/japanese_cm_YYYY-MM.md` 與 `.csv`）。
* `--embed-style {iframe,thumbnail,both}`：預設 `iframe`（內嵌 YouTube 播放器）；若要在 GitHub 等會移除 `<iframe>` 的環境預覽，可改用 `thumbnail`。
* 成本護欄：`--max-pages`（預設 `10`）、`--max-ai-calls`（預設 `300`）、`--skip-ai`。

### 3. 將既有 CSV 轉為 Markdown 驗證文件

```bash
make csv_to_markdown CSV=archives/2018-06-original.csv
make csv_to_markdown CSV=archives/2018-06-original.csv OUT=outputs/2018-06.md EMBED=thumbnail
```

### 4. 獨立腳本

```bash
# 單純抓取影片清單並存為 CSV（預設今天，另支援 this_month / last_month / YEAR-MONTH）
make save_japanese_cm_videos
make save_this_month_japanese_cm_videos
make save_last_month_japanese_cm_videos
make save_year_month_japanese_cm_videos YEAR=2026 MONTH=11

# 互動式選擇 CSV 匯入 YouTube 播放清單
make import_csv_to_youtube_playlist

# 載入 .env_yt_api 並開啟 virtualenv Python REPL
make python
```

## 資料與狀態檔

| 路徑 | 說明 | Git 追蹤 |
| :--- | :--- | :--- |
| `data/channel_allowlist.json` | 已知官方頻道白名單（支援字串 ID 或 `{ "channel_id", "name", "note" }`） | 是 |
| `data/channel_denylist.json` | 已知側錄／搬運頻道黑名單 | 是 |
| `data/state.db` | SQLite 增量狀態與快取（避免重複呼叫 Gemini） | 否 |
| `outputs/` | 月度管線輸出的 Markdown 與 CSV | 否 |
| `.yt_token.json` | 本機 OAuth Token 快取 | 否 |
| `archives/*.csv` | 歷史封存 CSV | 是 |

## 文件

* 設計思路、API 過濾策略與相關研究：[docs/notes.md](docs/notes.md)
