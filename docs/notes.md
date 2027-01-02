# Japanese CM Tube — 設計筆記

## 問題背景與思路

### Pattern

* SPAM filtering（從高雜訊的搜尋結果中篩出官方日本 CM）

### 整體步驟

1. 建立 "CM" 候選影片清單。
1. 根據候選清單整理「頻道」清單。
1. 建立「頻道 × 影片」的判斷模型，區分官方品牌與側錄／搬運。
1. 進行初步資料清理與快取去重。
1. 累積「公式（官方）」頻道白名單，後續優先追蹤官方頻道上傳清單。
1. 僅將確認為官方的 CM 影片依季節（或月份）建立 YouTube **私人**播放清單。
1. （後續延伸）依品牌或主題進一步分類。

### 判斷「公式（官方）」頻道的核心訊號

* **頻道身分（權重最高）**：是否在已知官方白名單、頻道名稱／簡介與企業網域（如 `.co.jp`）是否一致。
* **影片內容與時長**：上傳影片相關性、標題／說明是否包含側錄或合輯特徵、片長是否符合常見 CM 規格（15s / 30s / 60s 或短篇 WebCM）。
* **人工複核**：曖昧或低信心案件標記為 `review`，輸出至 Markdown 驗證文件由人工判斷，**不使用預覽縮圖進行自動過濾**。

## 目前實作架構

### 元件對照

| 元件 | 檔案 | 職責 |
| :--- | :--- | :--- |
| 月度管線 | [scripts/monthly_cm_pipeline.py](../scripts/monthly_cm_pipeline.py) | 串接三段式抓取、批次補齊、過濾、輸出報表與同步私人播放清單（`privacyStatus: "private"`） |
| LLM 分類 | [scripts/helper_llm_filter.py](../scripts/helper_llm_filter.py) | 透過本機 `llama-server`（Gemma 4 12B，關閉 thinking）執行結構化 JSON 文字判別（不進行縮圖過濾） |
| 狀態與清單 | [scripts/helper_state.py](../scripts/helper_state.py) | 管理 `data/state.db` SQLite 增量快取與 `data/channel_allowlist.json` / `data/channel_denylist.json` |
| API 錯誤處理 | [scripts/helper_youtube.py](../scripts/helper_youtube.py) | 區分每日配額、每分鐘限制與暫時性錯誤，並決定是否等待重試 |
| OAuth 授權 | [scripts/helper_auth.py](../scripts/helper_auth.py) | 支援 `YT_REFRESH_TOKEN`、`.yt_token.json`（權限 `0600`）與本機 `127.0.0.1:5566` 互動授權 |
| Markdown 輸出 | [scripts/helper_markdown.py](../scripts/helper_markdown.py) | 輸出含內嵌 YouTube 播放器／縮圖連結的驗證文件，並支援既有 CSV 轉檔 |
| 獨立工具 | [scripts/save_japanese_cm_videos.py](../scripts/save_japanese_cm_videos.py)、[scripts/import_csv_to_youtube_playlist.py](../scripts/import_csv_to_youtube_playlist.py) | 分離式抓取 CSV 與互動式匯入播放清單 |

### 三段式過濾管線與預設參數

以下為內建預設值，可由 [config.toml](../config.toml) 或命令列選項覆寫。

1. **Stage 1 — 粗篩抓取（YouTube Data API v3）**
    * 目標區間預設為**上一個日曆月（JST）**，可透過 `--month YYYY-MM` 指定。
    * `search.list` 預設查詢 `--query "CM|TVCM|WebCM -総集編 -まとめ -CM集"`，帶入 `relevanceLanguage=ja`、`regionCode=JP`、`type=video`、`videoDuration=short`、`order=date`、`maxResults=50`，並加 `--buffer-days 1` 緩衝；目標區間以 `--window-days 4` 切成多段分別搜尋，每段最多抓取 `--max-pages 10` 頁。
    * 每秒最多搜尋一次，以避開每分鐘的次數限制。完成的時段存入 `data/state.db` 的 `search_windows` 資料表，7 天內重跑時沿用；尚未結束的時段不儲存，因為之後還會有新影片。每日搜尋配額用盡時，先處理已找到的影片，下次執行再接續其餘時段。
    * 同時透過低配額的 `channels.list` + `playlistItems.list` 追蹤白名單頻道的 `uploads` 播放清單（每頻道最多 2 頁、約 100 支最新影片），並以 `video_id` 合併去重。
2. **Stage 2 — 批次補齊與前置篩選**
    * 以每批 50 筆呼叫 `videos.list`（`snippet,statistics,contentDetails`）與 `channels.list`（`snippet`）。
    * 精確篩回目標月份，並限定片長 `--min-duration 5` 至 `--max-duration 240` 秒。
    * 依序套用零 AI 成本的前置規則：
        1. `data/state.db` 已有判定結果 → 直接沿用快取。
        2. 命中 `data/channel_denylist.json` → `rejected`（`source="denylist"`）。
        3. 命中 `data/channel_allowlist.json` → `approved`（`source="allowlist"`，`confidence=1.0`）。
        4. 標題命中側錄／合輯關鍵字（`REUPLOAD_KEYWORDS`：`総集編`、`まとめ`、`cm集`、`完全保存版`、`保存版`、`切り抜き`、`翻拍`、`テレビ録画`、`懐かしcm`、`懐かしのcm`）→ `rejected`（`source="heuristic"`）。
        5. 標題中的「cm」全部是長度單位（例如 `6.5cm`、`何cm`）→ `rejected`（`source="heuristic"`）。YouTube 搜尋不分大小寫，搜尋 `CM` 也會找到公分；標題另有 `CM`、`TVCM` 等字樣，或含有「広告」「コマーシャル」時不適用。
3. **Stage 3 — 本機 LLM 結構化文字分類**
    * 文字分類輸入頻道資訊（名稱、自訂網址、國家、簡介前 1500 字）與影片資訊（標題、說明前 1500 字、片長、發布時間），以 Pydantic schema 輸出 JSON：
        * `is_jp_brand_official`（`bool`）
        * `is_reupload_or_compilation`（`bool`）
        * `confidence`（`0.0–1.0`）
        * `reason`（`str`）
    * 判定結果以 `source="llm_text"` 寫入 `data/state.db`；早期由 Gemini 判定的紀錄為 `gemini_text`，仍會沿用。
    * 非日文說明扣分（`apply_language_penalty`）：判定為官方時，若影片說明的非日文比例超過 50%（`--max-non-japanese-share`），`confidence` 會乘以 `1 - (比例 - 0.5)`，例如 80% 時為 `×0.7`、100% 時為 `×0.5`，並在 `reason` 註明。以預設門檻而言，比例超過約 80% 的影片會落入 `review`。
        * 計算時忽略網址、數字與符號；日文每字、其他語言每詞各計 1 單位，少於 10 單位則不扣分；沒有假名的漢字視為中文。
        * 判定為非官方的影片不扣分，以免明確的 `rejected` 被改列為 `review`。
    * 判定規則（`decide_classification`）：
        * `approved`：`is_jp_brand_official` 且非 `is_reupload_or_compilation`，且 `confidence` 達到核准門檻（`--approve-threshold`，內建預設 `0.7`，`config.toml` 設為 `0.95`）。模型常給出 `1.0`，主要仍靠提示詞規則把關；改用日文提示詞後較常給出 `0.9`，`0.95` 的門檻因此能把這些影片轉入 `review`。
        * `rejected`：`非官方且疑似側錄/合輯，且 confidence >= 0.7`，或 `非官方且 confidence >= 0.85`。
        * `review`：其餘曖昧案件（`be_excluded=1`，不自動加入播放清單）。
    * 啟用 `--auto-allowlist`（預設關閉）時，僅會將 `approved`、`is_jp_brand_official` 且 `confidence >= 0.92` 的頻道加入白名單。
    * LLM 呼叫遇連線或伺服器錯誤時預設最多重試 `2` 次（指數退避 `2**attempt` 秒）；輸出無法解析時標記為 `review`。
4. **輸出與私人播放清單同步**
    * 預設 `--output-format both`，輸出 `outputs/japanese_cm_YYYY-MM.md` 與相容舊版欄位的 `.csv`（12 個基礎欄位加上 `duration_seconds`、`decision`、`confidence`、`source`、`is_jp_brand_official`、`is_reupload_or_compilation`、`reason`）。
    * Markdown 驗證文件依 `Approved`、`Needs Review`、`Rejected`（預設收合於 `<details>`）分組，預設使用 `--embed-style iframe` 內嵌播放器，另支援 `thumbnail`（GitHub 相容顯示連結）與 `both`。
    * YouTube 會拒絕播放沒有 HTTP referrer 的內嵌影片（錯誤 153），因此以 `make preview_markdown` 將 Markdown 轉為 HTML，並由本機網頁伺服器提供預覽。
    * 播放清單預設以季節為單位（`--playlist-period season`），標題如 `日本の公式CM集 2026年秋`；冬季跨年，標題為 `日本の公式CM集 2026〜2027年冬`。同季各月份依標題找到同一份清單後只補上新影片。可改用 `--playlist-period month` 或以 `--playlist-title` 覆寫，建立時明確設定 `privacyStatus: "private"`，並比對既有 `playlistItems` 以確保重跑冪等。

### 成本與配額護欄

* **增量快取**：`data/state.db` 記錄已評估的 `video_id`，同月或跨月重跑不會重複呼叫 LLM。`search.list` 每次回傳的結果會略有不同，因此管線會從快取補回同月已核准、但這次沒搜尋到的影片，再與搜尋結果一起查詢與篩選。
* **呼叫上限**：`--max-pages 10`（每段搜尋的頁數，控制 `search.list` 配額）、`--max-ai-calls 3000`（控制文字分類的執行時間）。
* **播放清單寫入配額**：`playlistItems.insert` 每次 50 單位，預設每日 10,000 單位（`search.list` 另計，每日 100 次），因此一天最多約可加入 190 支影片，較多時需分日重跑同一月份。
* **降級開關**：支援 `--skip-ai`（僅跑白黑名單與關鍵字規則）與 `--dry-run`（不更動播放清單）。

## 搜尋與過濾策略（研究整理）

> 整理自 [Gemini 討論紀錄](https://gemini.google.com/app/c55a6d9e6c2209ce)。

### 手動檢索與反查方法

YouTube 原生搜尋沒有「僅限官方頻道」或「依上傳者國家篩選」的一鍵開關，手動驗證時可組合下列手法：

* **關鍵字與排除語法**：核心詞彙包含 `CM`、`TVCM`、`WebCM`、`公式チャンネル`、`ブランドムービー`；在 Google 站內搜尋可使用 `site:youtube.com "CM" "公式" -総集編 -まとめ -高画質 -CM集`，針對特定品牌可加上 `公式` 與年份（如 `サントリー 公式 CM 2026`、`資生堂 公式 WebCM`）。
* **先確認頻道、再看影片**：透過 YouTube 篩選器切到「頻道」確認 `.co.jp`／品牌主網域與官方認證標記，再配合片長避開 10–20 分鐘的側錄合輯。
* **Google 廣告透明度中心（Ads Transparency Center）**：於 `adstransparency.google.com` 以品牌網域或已驗證法人搜尋，地區設「日本」、平台選「YouTube」、格式選「影片」，可反查官方實際投放素材。
* **地區與語系設定**：將介面地區設為日本、語言設為日文可提高日文官方結果權重，但仍無法 100% 排除海外側錄號。

### 為何需組合 YouTube Data API v3 與本機 LLM？

* API **沒有**官方認證布林值，無法直接判斷 `channelId` 是否為廠商原廠。
* 頻道的 `country` 欄位不一定齊全或準確，不能單靠國碼過濾。
* `search.list` 配額成本固定且較高，因此應先以白名單追蹤已知原廠的 `uploads` 清單，只將新出現的非白名單影片送進 LLM 判斷。

### 改用本機 LLM 的決定

專案原先以 Gemini API（`gemini-2.5-flash`）分類，2026 年 12 月改為本機 `llama-server` 執行 Gemma 4 12B（QAT Q4 量化）：

* 不需 API 金鑰，也沒有按量計費；影片中繼資料不會送往外部 LLM 服務。
* 以 17 支 Gemini 判定過的影片比對，兩者有 14 支一致；其餘 3 支 Gemini 核准、Gemma 拒絕（1 支電視劇宣傳影片、2 支 Laurier Indonesia 廣告）。
* 在 RTX 3060（12 GB）上關閉 thinking 時，每支影片約 3 秒，占用約 8 GB VRAM。開啟 thinking 會明顯變慢，因此預設關閉。
* `llama-server` 不會把 JSON schema 告知模型，也不限制數值範圍，因此提示詞需說明各欄位，`confidence` 則以列舉值限制在 `0.0–1.0`。

### 不採用縮圖字卡過濾的決定

專案先前曾評估以多模態模型分析預覽縮圖字卡作為輔助扣分訊號，但目前已決定**不採用**：

* 官方大型活動、聯名企劃、Shorts 或限時 campaign 也常使用宣傳字卡，容易造成誤殺。
* 部分搬運帳號會直接截圖模仿乾淨構圖，視覺訊號本身並不可靠。
* 下載與多模態呼叫增加 Token 成本與複雜度，實際價值不如優先維護白名單與人工複核。

（註：Markdown 報表的 `--embed-style thumbnail` 僅用於**顯示**可點擊的 YouTube 預覽連結，與篩選邏輯無關。）

### 月度排程成本風險

每月僅執行一次的頻率本身不會造成高額費用；真正可能拉高成本的風險如下：

| 環節 | 正常月跑成本感 | 容易失控的觸發點 |
| :--- | :--- | :--- |
| YouTube Data API v3 | 以配額控管為主 | 關鍵字過寬、分頁無上限 |
| 本機 LLM 文字初篩 | 無 API 費用，成本為執行時間與 VRAM | 未去重重複送測、輸出過長 |
| 播放清單寫入／儲存 | 低 | 每次重建整份清單而非增量補寫 |

此外應避免為了繞過搜尋限制而導入第三方爬蟲或住宅代理服務，並留意 YouTube API 服務條款對快取與展示的規範。

### 時間窗篩選的注意事項

* **減少的是下游 AI 呼叫量**：加上 `publishedAfter` / `publishedBefore` 可自然裁掉歷史長尾，大幅減少需送進 LLM 的影片數；但 `search.list` 每次呼叫的固定配額不會因時間窗變短而降低，遇上大型檔期仍可能跑滿多頁，必須設 `--max-pages` 上限。
* **邊界緩衝**：跨月切點若只用本機時間且不留緩衝，容易漏掉剛跨月上傳或剛轉正的影片。實作上將搜尋區間前後各多抓 1 天（`--buffer-days 1`），再依 JST 目標月份精確篩選並搭配 `video_id` 去重。
* **`pageInfo.totalResults` 僅供參考**：實際分頁一律以 `nextPageToken` 為準。

## GCP 與憑證設定

1. 在 Google Cloud Console 建立 Japanese CM Tube 專案。
1. 建立並設定對應憑證至 `.env_yt_api`（見 [.env_yt_api.example](../.env_yt_api.example)）：
    * `YT_API_KEY`、`YT_CLIENT_ID`、`YT_CLIENT_SECRET`、選填 `YT_REFRESH_TOKEN`
    * 選填 `LLM_BASE_URL`（預設 `http://127.0.0.1:8080`，與 GCP 無關）
1. 目前使用中的 APIs：
    * YouTube Data API v3
1. 早期評估項目（目前未使用／未採用）：
    * Knowledge Graph Search API
    * Google Cloud Machine Learning Engine（已淘汰）
    * Prediction API（已淘汰）
    * Google Cloud Natural Language API

## 已知限制與待解問題

* 類似[這支沒有標註 CM 的影片](https://www.youtube.com/watch?v=eJSeWRqbXlY)這類標題／說明完全沒寫「CM 動画」、頻道也沒有相關描述的作品，在純關鍵字搜尋階段就會成為漏網之魚（除非該頻道已加入白名單，改由 `uploads` 清單直接追蹤）。
* 早期觀察到使用「CM 動画」會匹配同時出現兩者的影片，而單用 `"CM"` 有時反而不會列出含「動画」的結果，可能是搜尋排序限制或結果截斷。
* **搜尋上限與分段**：`search.list` 以 `order=date` 由新到舊回傳，早期版本整月只搜尋一次，10 頁（約 500 筆）用完即停止，導致 2026 年 11 月 1–15 日完全沒有涵蓋。改為分段搜尋後，實測 7 天一段仍會達到上限（11 月上旬每日約 50–100 支），因此預設為 4 天。若仍有時段達到上限，紀錄檔會有警告，報表的 `Truncated search windows` 也會大於 `0`。2026 年 12 月中旬起每日增至約 140 支，4 天一段時 9 段中有 6 段達到上限，因此 `config.toml` 改為 2 天一段、不加緩衝，並新增排除詞。2027 年 1 月 2 日實測時，完成的 12 段中仍有 2 段達到上限，因此再改為 1 天一段（尚未實測）。分析見[研究報告](paper.md)。
* 提示詞使用日文：2026 年 12 月以 146 支人工或 Claude 複核過的 11 月影片（76 支應排除、70 支應核准，門檻 `0.95`）比較相同規則的英文版與日文版。日文版擋下 73 支不當影片（英文版 62 支），核准 66 支真正的廣告（英文版 69 支），總錯誤 7 對 15，每支影片同為約 2.6 秒。代價是略多真正的廣告落入 `review`。此為單次測試，且樣本偏重難以判斷的影片。
* Gemma 的 `confidence` 鑑別度很低（以下為英文提示詞時的數據）：2026 年 11 月實際判定的 396 支影片中，381 支（96%）為 `1.0`，只有 1 支落入 `review`。因此 `--auto-allowlist` 的 `0.92` 門檻也幾乎沒有篩選作用。同步播放清單前應人工檢查 `approved` 清單。
* 快取優先於白名單與黑名單：更新名單或更換模型後，`data/state.db` 中已有判定的影片（包含 `review`）不會重新評估，需先刪除對應紀錄。
* 若要進一步自動化為每月無人值守排程，尚需決定執行平台（例如本機 cron/systemd 或 GitHub Actions）與 `YT_REFRESH_TOKEN` 的秘密管理方式；執行環境也需能連上本機 `llama-server`。
* 若批次長期保存資料，需留意 YouTube API 服務條款對快取效期與著作權的邊界。

## 早期探索紀錄

以下為專案初期以 `curl` 手動測試 API 的紀錄（現已由 Python 管線與本機 LLM 取代）：

1. 搜尋測試：`curl -i -G -d "q=CM&relevanceLanguage=ja&regionCode=JP&order=date&maxResults=25&type=video&part=snippet&key=YOUR_YOUTUBE_DATA_API_KEY" https://www.googleapis.com/youtube/v3/search`
1. 語系偵測測試（早期評估 Translation API v2，未採用）：`curl -X POST -H "Authorization: Bearer $(gcloud auth application-default print-access-token)" -H "Content-Type: application/json; charset=utf-8" --data '{"q": "自動車CM 2003年 ニッサン リバティ 超低排出ガス車になりました M12 （後期型） TV commercial adverts Car Commercial film AD"}' "https://translation.googleapis.com/language/translate/v2/detect"`

## 參考資料

* [Gemini 討論紀錄：搜尋日本官方廣告](https://gemini.google.com/app/c55a6d9e6c2209ce)
* [Overview - Japanese Text Analysis - Guides at Penn Libraries](https://guides.library.upenn.edu/japanesetext)
* [YouTube 廣告資料庫：如何查看任何品牌的YouTube 廣告 | Hermoso](https://hermoso.ai/zht/blog/youtube-ads-library/)
* [進階搜尋(篩選器) - Android 手機和平板電腦 - YouTube 說明](https://support.google.com/youtube/answer/111997?hl=zh-hk&co=GENIE.Platform%3DAndroid)
* [[Python爬蟲實例] YouTube-使用YouTube Data API - IT 空間](https://blog.jiatool.com/posts/youtube_spider_api/)
* [Searching for videos on YouTube using Data API v3: a complete guide](https://techblog.sdstudio.top/en/searching-for-videos-on-youtube-using-data-api-v3-a-complete-guide)
* [YouTube API Pricing and Quota 2026: Is It Free? - Outstand](https://www.outstand.so/blog/youtube-api-pricing-quota)
