# Japanese CM Tube

## 為什麼想要做這個？

1. 日本電視廣告的製作非常精緻，很多地方值得取法。
1. 雖然我家裝了 BS 衛星電視，但是 BS 衛星上面的頻道播的廣告，沒有「數位地上波」（相當於我們的 DVB-T 無線數位電視）那麼多元、有趣。
1. 雖然有很多「灰色、黑色途徑」可以收看地上波頻道，但是我想與其把錢花在這類「二房東」，更應該把錢直接花在頻道業者才合理。不過這條路截至目前是行不通的。
1. 轉個念頭，日本廣告主很有可能把廣告也上架到 YouTube，所以如果想要走正規途徑，觀賞這些廣告作品，YouTube 是個很現成的管道。
1. 只是如果在 YouTube 搜尋「日本 CM」、「テレビ CM」也很有機會找出一堆「二創」、「盜轉」的影片，我希望過濾掉這些不夠「原汁原味」，只要「公式（官方）」的。

## 環境需求與安裝

本專案使用 Python 3.13 與專案目錄下的 `./virtualenv`。首次使用請先建立虛擬環境，再安裝相依套件：

```bash
python3.13 -m venv virtualenv
make install
```

（實際執行 `./virtualenv/bin/pip install -r requirements.txt`，安裝 `google-api-python-client`、`google-auth-oauthlib`、`pydantic`。）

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
| `LLM_BASE_URL` | 選填；本機 `llama-server` 位址，預設 `http://127.0.0.1:8080` |

## 使用方式

### 1. 一次性 YouTube OAuth 授權（本機）

```bash
make auth_youtube
```

透過本機 `http://127.0.0.1:5566/` 完成授權並將憑證存入 `.yt_token.json`（權限 `0600`，已列入 `.gitignore`）。

### 2. 啟動本機 LLM

影片分類使用本機 `llama-server`（llama.cpp）與 Gemma 4 12B，不需 API 金鑰。預設沿用 `~/MyProjects/ShioRamen` 的執行檔與模型，約需 8 GB VRAM。請在另一個終端機執行並保持開啟：

```bash
make start_llm_server
```

可用 `SHIORAMEN_DIR`、`LLM_SERVER`、`LLM_MODEL`、`LLM_PORT` 覆寫路徑與連接埠；更改連接埠時請同步設定 `LLM_BASE_URL`。

### 3. 月度官方 CM 管線

預設鎖定**上一個日曆月（JST）**，依序執行：

1. 透過 YouTube Data API v3 `search.list`（`relevanceLanguage=ja`、`regionCode=JP`、`videoDuration=short`、預設 `±1` 天緩衝、每 4 天一段分別搜尋；`config.toml` 目前設為無緩衝、每 1 天一段）與白名單頻道 `uploads` 清單抓取候選影片。
2. 批次補齊 `videos.list` / `channels.list`，精確過濾目標月份與片長（預設 `5–240` 秒），並以 SQLite（`data/state.db`）去重，套用白名單、黑名單與標題關鍵字初篩。
3. 僅對未命中上述規則的新候選呼叫本機 LLM，依頻道與影片文字中繼資料進行結構化 JSON 判別；判定為官方但影片說明多為非日文時會調降信心分數，低信心影片標記為 `review` 供人工複核（不以縮圖進行自動過濾）。
4. 輸出驗證用 Markdown 文件與 CSV，並將 `approved` 影片冪等加入**私人**的**季節**播放清單（例如 `日本の公式CM集 2026年秋`）；同一季各月份的執行結果會陸續加入同一份清單。

常用 `Makefile` 指令：

```bash
# 試跑（抓資料、過濾、輸出檔案，不建立或修改播放清單）
make run_monthly_pipeline_dry_run

# 執行上個月完整管線並同步至私人播放清單
make run_monthly_pipeline

# 指定年月執行
make run_year_month_pipeline YEAR=2026 MONTH=11
```

#### 偏好設定（`config.toml`）

常用選項可寫在專案根目錄的 [config.toml](config.toml)，所有月度管線的 `make` 指令都會套用：

```toml
playlist_period = "month"
embed_style = "thumbnail"
```

* 優先順序：命令列選項 > `config.toml` > 內建預設值。鍵名為選項名稱，並將 `-` 改為 `_`（`--max-pages` → `max_pages`）。
* 名稱、型別或選項值有誤時，會顯示錯誤並停止執行。
* `month`、`dry_run`、`interactive_auth`、`playlist_title` 只能在命令列指定；金鑰請放在 `.env_yt_api`。
* 可用 `--config 檔案路徑` 改用其他設定檔；開關類選項可用 `--no-skip-ai`、`--no-auto-allowlist` 暫時關閉。

#### 命令列選項

直接執行 [scripts/monthly_cm_pipeline.py](scripts/monthly_cm_pipeline.py) 可使用更多選項（完整列表見 `./virtualenv/bin/python scripts/monthly_cm_pipeline.py --help`）：

* `--output-format {both,md,csv}`：預設 `both`（同時輸出 `outputs/japanese_cm_YYYY-MM.md` 與 `.csv`）。
* `--embed-style {iframe,thumbnail,both}`：預設 `iframe`（內嵌 YouTube 播放器）；若要在 GitHub 等會移除 `<iframe>` 的環境預覽，可改用 `thumbnail`。
* `--playlist-period {season,month}`：預設 `season`（春 3–5 月、夏 6–8 月、秋 9–11 月、冬 12–2 月）；`month` 則每月建立一份（例如 `日本の公式CM集 2026年11月`）。
* 成本護欄：`--max-pages`（每段搜尋的頁數上限，預設 `10`）、`--window-days`（每段天數，預設 `4`）、`--max-ai-calls`（預設 `3000`）、`--skip-ai`。超過 `--max-ai-calls` 的影片會暫列 `review`，重跑同月份即可接續判定。

執行摘要的 `Truncated windows` 應為 `0`；若大於 `0`，表示有搜尋時段達到頁數上限而漏抓影片，可縮短 `--window-days` 後重跑。

每日搜尋配額為 100 次（於美國太平洋時間午夜重置），試跑也會計入。以每 4 天一段搜尋時，2026 年 11 月用了 57 次，12 月用了 82 次（其中 6 段達到頁數上限）；改為每 2 天一段後，光是 12 月 1 日至 24 日就用了 93 次，且仍有 2 段達到上限。因此 `config.toml` 目前設為每 1 天一段，粗估整個月需要 150–180 次（尚未實測），必須分兩天完成：

* 每完成一段搜尋，結果就會存入 `data/state.db`，7 天內以相同的查詢與分段重跑時直接沿用，不再消耗配額。更改 `query` 或 `window_days` 後會重新搜尋。
* 搜尋配額用盡時，管線會先處理已找到的影片，並在執行摘要以 `Unfinished windows` 顯示尚未完成的段數。等配額重置後重跑同一個月份，即可繼續搜尋其餘時段，直到該值為 `0`。
* YouTube 另有每分鐘的搜尋次數限制，因此管線每秒最多搜尋一次；若仍遭拒絕，會等待約一分鐘後再試。

影片較多的月份，LLM 判定可能超過一小時。

> **注意：影片較多的月份需要分幾天才能全部加入播放清單。** YouTube API 預設每日配額為 10,000 單位，每加入一支影片需 50 單位，因此一天最多約可加入 190 支。達到上限時，管線會停止加入影片，照常輸出報表，並在執行摘要顯示 `Adding stopped: daily quota reached` 與剩餘數量 `left=…`，這是正常現象。
>
> * 等配額重置後（台灣時間 16:00，美國日光節約時間期間為 15:00），每天重跑同一個月份一次，直到摘要顯示 `Unfinished windows: 0`、`Not judged: 0`、`failed=0` 與 `left=0` 為止。
> * 已判定的影片不會重新判定，已加入的影片也不會重複加入，所以後續執行會快很多。
> * YouTube 每次搜尋的結果會略有不同。先前已核准、但這次沒搜尋到的同月影片會自動補回，不會漏加。

#### 錯誤處理

* YouTube 或網路發生暫時性錯誤時，會自動重試。
* 個別影片無法加入播放清單時會略過（計入 `failed`），下次執行再試；連續失敗 5 次則停止加入。
* 本機 LLM 無法判定某支影片時，該影片暫列 `review`，下次執行再判定；連續失敗 5 次則停止判定，但仍會加入已核准的影片。未判定的數量顯示於 `Not judged`。
* 開始搜尋前會先確認 YouTube 登入是否有效（試跑除外）。同一時間只能執行一個月度管線。
* 播放清單以 ID 記錄，因此可在 YouTube 上自由更改名稱。
* 每天第一次執行前，`data/state.db` 會備份到 `data/backups/`，保留最新 7 份。還原時，請先確認管線沒有在執行，再以備份檔取代 `data/state.db`。

### 4. 將既有 CSV 轉為 Markdown 驗證文件

```bash
make csv_to_markdown CSV=outputs/japanese_cm_2026-11.csv OUT=outputs/2026-11-thumbnails.md EMBED=thumbnail
```

未指定 `OUT` 時，會輸出至與 CSV 相同路徑的 `.md` 檔，並覆寫同名檔案（例如月度管線產生的報表）。

直接開啟檔案或使用編輯器的 Markdown 預覽時，YouTube 會因缺少 HTTP referrer 而拒絕播放內嵌影片（錯誤 153）。請改由本機網頁伺服器預覽（需安裝 `pandoc`；連接埠可用 `PREVIEW_PORT` 覆寫）：

```bash
make preview_markdown MD=outputs/japanese_cm_2026-11.md
```

### 5. 獨立腳本

```bash
# 單純抓取影片清單並存為 CSV（預設今天，另支援 this_month / last_month / YEAR-MONTH）
make save_japanese_cm_videos
make save_this_month_japanese_cm_videos
make save_last_month_japanese_cm_videos
make save_year_month_japanese_cm_videos YEAR=2026 MONTH=11

# 互動式選擇 CSV 匯入 YouTube 播放清單
make import_csv_to_youtube_playlist

# 執行測試（使用模擬的 YouTube 與 LLM 回應，不需要金鑰，也不消耗配額）
make test

# 載入 .env_yt_api 並開啟 virtualenv Python REPL
make python
```

* 抓取腳本最多搜尋 10 頁（約 500 支最新影片），並與月度管線共用每日 100 次的搜尋配額。
* 抓取腳本的時間區間以 **UTC** 計算（月度管線則為 JST），結果存為專案根目錄下的 `<Unix 時間戳>.csv`。
* 匯入腳本只會列出專案根目錄下的 `*.csv`，且每次執行都需重新授權（不使用 `.yt_token.json`）；新建播放清單時不會指定隱私狀態，請自行確認。

## 資料與狀態檔

| 路徑 | 說明 | Git 追蹤 |
| :--- | :--- | :--- |
| `config.toml` | 月度管線的偏好設定 | 是 |
| `data/channel_allowlist.json` | 已知官方頻道白名單（支援字串 ID 或 `{ "channel_id", "name", "note" }`） | 是 |
| `data/channel_denylist.json` | 已知側錄／搬運頻道黑名單 | 是 |
| `data/state.db` | SQLite 增量狀態與快取（避免重複呼叫 LLM） | 否 |
| `data/backups/` | `data/state.db` 的每日備份 | 否 |
| `outputs/` | 月度管線輸出的 Markdown 與 CSV | 否 |
| `.yt_token.json` | 本機 OAuth Token 快取 | 否 |
| `japanese_cm_tube.log` | 各腳本共用的執行紀錄 | 否 |

## 文件

* 設計思路、API 過濾策略與相關研究：[docs/notes.md](docs/notes.md)
* 研究報告（搜尋涵蓋率、雜訊來源與分類準確度）：[docs/paper.md](docs/paper.md)
