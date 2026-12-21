# 如何做：思路篇

## Pattern

* SPAM filtering

## Steps

1. 建立 "CM" 清單
1. 根據 "CM" 清單，建立「頻道」清單
1. 根據「頻道」與其「影片」關聯性，建立一種判斷模型
1. 初步資料清理
1. 根據資料清理結果，得出「公式（官方）」頻道列表
1. "CM" 影片只要出自「公式（官方）」頻道，照理說應該就是「原汁原味」的版本
1. 將這些「原汁原味」的 CM 影片依日期建立 YouTube 播放列表
1. 進一步可以將這些影片依主題分類

## 如何判斷是「公式（官方）」頻道？

* 上傳影片的相關性
* 所列外部連結的一致性

# 如何做：實作篇

## 資料清理

1. 獲取資料： `curl -i -G -d "q=CM&relevanceLanguage=ja-JP&order=date&maxResults=25&type=video&part=snippet&key=THE_KEY_OF_Knowledge_Graph_Search_API" https://www.googleapis.com/youtube/v3/search`
1. 判斷 title, description 是否為日本語： `curl -X POST -H "Authorization: Bearer "$(gcloud auth application-default print-access-token) -H "Content-Type: application/json; charset=utf-8" --data "{ 'q': '自動車CM 2003年 ニッサン リバティ 超低排出ガス車になりました M12 （後期型） TV commercial adverts Car Commercial film AD' }" "https://translation.googleapis.com/language/translate/v2/detect"`

## 燒腦

* 類似 https://www.youtube.com/watch?v=eJSeWRqbXlY 這樣沒有描述自己是「CM 動画」的廣告影片、所屬頻道又沒相關描述，在只針對文字描述處理的限制下，只能成為漏網之魚。要不就針對每部日本語 (`relevanceLanguage=ja-JP`) 的影片做視覺內容分析，要不就放棄。（SEO 對於放棄自我宣傳的朋友是愛莫能助、鞭長莫及）
* Query terms 採用「CM 動画」會找到標題與描述出現兩者的影片，只使用 "CM" 則不會列出含有「動画」的影片，不曉得是不是撞到 rate limit 或是搜尋的限制。

## GCP
1. 開 Google Developers console
1. 開 Japanese CM Tube 專案
1. 建立 API 金鑰
1. 啟用 Google APIs
    * Knowledge Graph Search API
    * YouTube Data API v3
    * （未定）Google Cloud Machine Learning Engine
    * （未定）Prediction API
    * （未定）Google Cloud Natural Language API


## References

* [Overview - Japanese Text Analysis - Guides at Penn Libraries](https://guides.library.upenn.edu/japanesetext)

---

# 搜尋日本官方廣告

Source: [https://gemini.google.com/app/c55a6d9e6c2209ce](https://gemini.google.com/app/c55a6d9e6c2209ce)

## 如何搜尋與篩選日本官方頻道發布的廣告？

YouTube 原生搜尋**沒有**「只顯示官方頻道」或「依上傳者國家篩選」的一鍵開關，因此想精準抓出日本廠商官方發布的 CM／廣告，通常需要把**關鍵字語法、YouTube 篩選器、Google 搜尋運算子**與**官方廣告庫**組合使用。

### 一、 最直接的做法：用關鍵字與排除語法鎖定「官方 CM」

日本廠商官方上傳的廣告，標題與說明欄通常具備固定特徵，可直接在 YouTube 搜尋框輸入：

* **核心日文詞彙**：`CM`、`TVCM`、`WebCM`、`公式チャンネル`、`ブランドムービー`（品牌形象片）。
* **排除側錄／合輯帳號（在 Google 站內搜尋特別好用）**：`site:youtube.com "CM" "公式" -総集編 -まとめ -高画質 -CM集`
* **針對特定品牌時**：直接加上 `公式` 與年份，例如：`サントリー 公式 CM 2026` 或 `資生堂 公式 WebCM`。

提醒：側錄頻道常在標題塞滿 `CM集`、`まとめ`、`保存版`、`HD` 或年份合輯字樣，用負號排除能清掉大半雜訊。

### 二、 善用 YouTube 篩選器與「頻道分頁」縮小範圍

1. 在 YouTube 搜尋後開啟**篩選器**（依裝置在搜尋列旁或「更多」選單）。
2. **先找頻道、再看影片**：若想確認是否為原廠，先切到**頻道**篩選結果，核對頻道簡介中的官方網站連結（`.co.jp` 或品牌主網域）與官方認證標記，再進該頻道的「影片」或「Shorts」分頁看 CM。
3. **用「影片長度」過濾合輯**：一般電視 CM 多為 15 秒、30 秒或 60 秒；若要避開動輒 10～20 分鐘的側錄合輯，可搭配長度篩選或直接觀察片長。

### 三、 進階反查：用 Google 廣告透明中心找「真正官方投放」

如果你要的是**品牌正在投或投過的日本 YouTube 影片廣告**，而不只是靠關鍵字猜測，可搭配 **Google 廣告透明度中心（Ads Transparency Center）**：

1. 開啟 `adstransparency.google.com`。
2. 以品牌網域（如 `xxx.co.jp`）或已驗證的廣告主法人名稱搜尋。
3. 將地區設為**日本**，平台選 **YouTube**，格式選**影片**，即可對照廣告主身分與素材。

### 四、 降低跨區干擾：介面語系與地區設定

* 將 YouTube 的**位置／地區**改為日本、語言設為日文，有助於提高日文官方頻道與區域相關內容的權重（但仍無法 100% 阻擋海外側錄頻道，仍需搭配頻道驗證）。
* 若你想做自動化或批次整理（例如建立自己的官方 CM 清單），實務上多半是先維護一份「已知日本品牌官方頻道清單」，再用 RSS／API 或書籤資料夾追蹤，而不是依賴單次關鍵字搜尋。

**Sources**

1. [YouTube 廣告資料庫：如何查看任何品牌的YouTube 廣告 | Hermoso](https://hermoso.ai/zht/blog/youtube-ads-library/)
2. [進階搜尋(篩選器) - Android 手機和平板電腦 - YouTube 說明](https://support.google.com/youtube/answer/111997?hl=zh-hk&co=GENIE.Platform%3DAndroid)
3. [【全程高能】日本创意洗脑广告合集 - Bilibili](https://www.bilibili.com/video/BV1jJ41197XV/)

## 透過 YouTube Data API v3 + Gemini API 組合過濾

**可以，但重點在於分工**：YouTube Data API v3 **沒有**直接的「官方頻道／廣告主驗證」篩選欄位，因此不能只靠 API 參數一鍵過濾；正確做法是用 **YouTube Data API v3 抓候選清單與中繼資料**，再用 **Gemini API 做語意與側錄風險判別**，最後保留白名單或人工抽查。

### 一、 為什麼不能只靠 API 參數過濾？

* **沒有「官方認證」布林值**：API 無法直接保證某個 `channelId` 是「廠商原廠」而非高仿或側錄號。
* **國籍欄位不完整**：頻道設定的國家不一定齊全或準確，不能單靠地區碼排除海外搬運號。
* **配額限制**：`search.list` 消耗配額較高，若對每支影片都做深層檢查，容易撞上每日上限。

### 二、 建議的三段式管線（Data API v3 + Gemini API）

1. **粗篩（YouTube Data API v3 `search.list`）**
    * 帶入日文關鍵字（如 `CM`、`公式`、`WebCM`）、`relevanceLanguage=ja`、`regionCode=JP`、`type=video`、`videoDuration` 依需求縮小範圍。
    * 先抓出 `videoId`、`channelId`、標題、簡介、發布時間與片長。
2. **補齊頻道背景（`channels.list`）**
    * 依 `channelId` 批次查詢頻道標題、描述、自訂網址／簡介線索與上傳清單，合併去重（同一頻道先算一次，省下 AI 呼叫）。
3. **精篩（Gemini API 結構化分類）**
    * 將「頻道名稱＋簡介＋影片標題＋說明＋片長」送入 Gemini（輸出 JSON），讓模型判斷：
        * `is_jp_brand_official`（是否高度疑似日本企業官方頻道）
        * `is_reupload_or_compilation`（是否含側錄、合輯、高畫質重製、非官方剪輯訊號）
        * `confidence` 與 `reason`（保留低信心案件進人工審核，不要全自動丟棄）。

### 三、 提升準確率的實務守則

* **白名單優先於純靠 AI**：一旦 AI 判定某頻道為可信原廠，把 `channelId` 寫入白名單；後續改用 `channels.list` / `playlistItems.list` 追蹤該頻道新片，成本與誤殺率都會大幅下降。
* **側錄特徵權重**：標題出現合輯／保存版／電視翻拍字眼、說明欄缺少企業網域（如 `.co.jp`）或導向個人社群／ Affiliate 連結，應直接降權。
* **合規與條款**：若要批次儲存或對外提供服務，需留意 YouTube API 服務條款對快取效期、轉載與展示的規範，以及著作權邊界。

**Sources**

1. [[Python爬蟲實例] YouTube-使用YouTube Data API - IT 空間](https://blog.jiatool.com/posts/youtube_spider_api/)
2. [Searching for videos on YouTube using Data API v3: a complete guide](https://techblog.sdstudio.top/en/searching-for-videos-on-youtube-using-data-api-v3-a-complete-guide)

## 縮圖字卡／圖卡能否作為篩選依據？

**可以當作「輔助降權／人工複核」訊號，但不能當作單一淘汰依據。** 在實務上，縮圖字卡（例如大字報、紅框箭頭、誇張年份、合輯標示）確實與非官方側錄／搬運高度相關，但日本官方頻道也會在特定情境下使用類似設計，直接一刀切會造成誤殺。

### 一、 為什麼不能單靠「縮圖有字卡」直接淘汰？

* **官方例外情境**：日本品牌在推**大型活動、聯名企劃、Shorts 或限時 campaign** 時，偶爾也會在縮圖加上活動名稱、聲優／代言人名字或「限定」「第○彈」字卡，方便在首頁吸睛。
* **非官方偽裝**：部分搬運號會刻意模仿原廠乾淨構圖（直接截影片畫面、不加字卡），只靠縮圖視覺完全抓不出來。
* **API 層面沒有「字卡標籤」**：YouTube Data API v3 不會直接回傳「是否有字卡」，必須自己抓縮圖網址（如 `maxresdefault.jpg` / `hqdefault.jpg`）再交給多模態模型（如 Gemini API）看圖判定。

### 二、 怎麼把縮圖字卡變成「有用的訊號」？（加權而非一票否決）

建議在先前的三段式管線中，把縮圖檢查改成**扣分項（penalty）**，並與頻道訊號交叉：

| 縮圖特徵 | 常見來源 | 建議處理方式 |
| :--- | :--- | :--- |
| **合輯／情緒化字卡**（如 完全保存版、神CM、炎上、衝撃、多格拼貼） | 側錄／二次剪輯帳號高機率 | 提高非官方風險分數，優先進人工抽查 |
| **乾淨品牌構圖**（僅產品、Logo 或代言人劇照） | 官方較常見，但也有無字卡搬運 | 中性偏正，仍需核對 `channelId` 白名單 |
| **跨語系字幕條／平台浮水印** | 搬運或重製機率高 | 強烈降權，除非已確認為海外官方分站 |

### 三、 實務上更穩的組合順序

1. **先看身分（權重最高）**：`channelId` 是否在已知原廠白名單、頻道簡介是否有官方網域線索。
2. **再看文字與時長**：標題／說明是否含合輯關鍵字、片長是否符合 15s / 30s / 60s 或完整 WebCM 結構。
3. **最後看縮圖多模態（權重輔助）**：只對「不在白名單、且文字訊號曖昧」的候選影片抓縮圖丟給 Gemini 做視覺判別，把省下的配額留給真正難分的案件。

## 每月固定排程的成本風險與護欄

若是「每月固定某日跑一次、彙整為單月播放清單」，因為執行頻率很低，**正常情況下通常不會產生高額費用**——真正會把帳單拉高的，幾乎都是**設計失誤或誤踩高成本環節**，而不是單月排程本身。

### 一、 最容易爆費的 4 個環節

1. **對每支影片都送「多模態縮圖／影片」給大型模型（最常見）**
    * 文字分類很便宜，但一旦把數千支候選影片的縮圖（甚至誤把整段影片／影格）全丟給高階模型做判別，Token 量會呈倍數跳升。
    * 若再加上重試迴圈（例如 JSON 格式錯誤重跑、逾時重送），單月一次批次也可能瞬間燒掉預算。
2. **「全量重抓」而不是「增量比對」**
    * 每次跑都把所有頻道歷史影片、分頁全部拉過一遍，再全部重新送 AI 評分；頻道數一多，不僅容易撞上 API 速率或配額上限，也會讓 AI 浪費在已判定過的舊片上。
3. **改用第三方抓取／爬蟲或代理服務（非官方帳單地雷）**
    * YouTube Data API v3 本身是以配額（quota）控管、沒有按次收費的公開費率表；但若因為搜尋量不夠而改接第三方資料 API、住宅代理 IP 或雲端無頭瀏覽器去抓縮圖／頁面，月費往往遠高於 AI Token。
4. **忘記清掉中繼素材與日誌（隱形雲端帳單）**
    * 批次下載縮圖、截圖或除錯記錄若寫入物件儲存／資料庫且沒設生命週期，加上跨區流量或常駐運算實例沒關機，久了會變成穩定的固定支出。

### 二、 風險對照表（每月跑一次的視角）

| 環節 | 正常月跑成本感 | 容易變貴的觸發點 |
| :--- | :--- | :--- |
| **YouTube Data API v3** | 以配額控管為主 | 關鍵字過寬、分頁無上限、或需擴充配額前的替代方案 |
| **LLM 文字初篩** | 低 | 對未去重影片重複送測、輸出過長推理內容 |
| **多模態縮圖／視覺複核** | 中低（僅抽樣／曖昧件） | 全量看圖、高解析重傳、失敗重試風暴 |
| **播放清單寫入／儲存** | 低 | 每次重建整份清單而非只補新項目、寫入頻率過高 |

### 三、 3 個低成本護欄（適合每月固定跑一次）

* **先做去重與增量游標**：記錄上次成功跑到的 `publishedAt` 與已處理 `videoId`／`channelId`，只對新片與白名單外的新頻道做判別。
* **視覺只做「漏斗底層」**：文字與片長能排除的先擋掉，縮圖檢查設上限（例如只看前 N 筆曖昧候選），並設定最大重試次數與預算告警。
* **採「先建草稿／待審清單」再批次寫入**：避免程式寫錯迴圈時把幾千支錯判影片一次塞進公開播放清單，事後還要逐筆清理。

**Sources**

1. [YouTube API Pricing and Quota 2026: Is It Free? - Outstand](https://www.outstand.so/blog/youtube-api-pricing-quota)

## 搭配時間範圍搜尋的效果與注意事項

**是的，單次查詢的候選筆數通常會明顯下降，但「低多少」取決於你搭配的關鍵字寬度與分頁上限，而且在 YouTube API 實務上還有兩個常見的反直覺狀況。**

### 一、 為什麼通常會少很多？

* **自然裁掉長尾累積**：日本廠商的官方 CM 與 WebCM 已經累積很多年；加上 `publishedAfter` / `publishedBefore`（例如只抓近 30 天或上個自然月）後，不會把歷史合輯、舊年度影片一併撈進候選池。
* **對下游 AI 最有感**：你真正省下的往往不是 API 呼叫次數（只要有結果就仍會分頁），而是**每個月要送進 LLM／多模態複核的 `videoId` 數量**。

### 二、 兩個容易踩坑的例外

1. **「時間窗縮短」不一定等於「配額變少」**
    * 在 YouTube Data API v3，`search.list` 每次呼叫的固定配額成本不會因為時間窗變短而變便宜；如果某個月份剛好碰上日本大型檔期（如決算期、新年、夏冬促銷或熱門聯名），單月命中數仍可能塞滿多頁。
2. **邊界漏抓（時區與發布延遲）**
    * 跨月切點若只用本機時間或沒有留緩衝（例如 `publishedAfter` 往前多抓 1 天、`publishedBefore` 往後多抓 1 天），再搭配 `videoId` 去重，容易把剛跨月上傳或剛轉正的影片漏掉；反之，若抓太寬又會多出重複比對。

### 三、 怎麼讓「時間窗」發揮最大效益？

* **時間窗＋片長／關鍵字一起收斂**：只靠時間窗仍會抓到非 CM（如直播存檔、訪談、幕後花絮）；搭配合理的關鍵字與片長門檻，候選池才會真正變小。
* **用「已見清單」做二次保險**：即使限定單月區間，仍建議用資料庫記住已入選或已排除的 `videoId`，避免跨月重疊抓取時重複送 AI。
* **先看 `pageInfo.totalResults` 只是參考**：搜尋結果總數常為估算值，實際分頁仍以 `nextPageToken` 為準，程式裡務必設 `max_pages` 上限。
