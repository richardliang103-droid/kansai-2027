# 2027 關西行程網站

把 Obsidian 的行程筆記變成一個圖文並茂的網頁。**Obsidian 筆記是唯一資料來源**，網站只是輸出。

- 筆記：`~/Library/CloudStorage/SynologyDrive-HermesAgent/Obsidian/Travel/2027關西_5天4夜_完整版.md`
- 網站：`~/Sites/kansai-2027/index.html`（所有圖片在 `assets/img/`）

## 日常更新流程

改完 Obsidian 筆記後，任選一種：

1. **雙擊 `同步網站.command`** — 重建一次後自動開啟網頁。
2. **終端機**：`cd ~/Sites/kansai-2027 && python3 build_site.py`
3. **常駐監看**（邊改邊看）：`python3 build_site.py --watch`
   筆記一存檔，2 秒內自動重建；重新整理瀏覽器即可看到。

建置前會驗證天數、日期、行程列、餐點與美食卡；資料為空會直接失敗，不再產生空網站。
執行 `python3 -B -m unittest discover -s tests -v` 可檢查解析器、餐廳捷徑與網站輸出。測試需要 Python 3 與 Node.js，無須安裝前端套件。沒有 Obsidian 原稿時，測試會沿用 `index.html` 的公開行程與已渲染的美食區段，確認其餘版型和建置腳本一致。

> `refs/site/index.html` 只會在 `KANSAI_USE_SNAPSHOT=1` 時當作來源；預設一律讀 Obsidian Markdown，避免舊 snapshot 蓋掉新內容。

本機預覽：雙擊 `啟動預覽.command`，會開 `http://localhost:8787`。

## 撰寫規則（parser 依賴的格式）

腳本用固定標題抓資料，請保持這些寫法：

- 每日標題：`### Day 1｜2027-02-02（二）行程標題`
- 行程節點（2026-12 起主格式）：`- **10:25** 行程文字（[連結](url)）[📍](maps-url)`，下面緊接收合 callout
  ```
  - **10:25** KIX T1 抵達（[動線](url)） [📍](https://www.google.com/maps/...)
  
  > [!note]- 徒步 3–5 分
  > 這一行會變成節點的「移動方式」說明；其餘 `> ` 行進「細節（n）」收合清單
  ```
  callout 標題＝時間軸上的移動方式；`> ` 之後每一行都是收合內容，`> - ` 會渲染成項目符號。callout 要頂格、前後各留一個空行（縮排會讓 Obsidian Live Preview 壞掉，網站也會漏抓）。
- 舊格式仍相容：四欄表 `| 時間 | 交通方式 | 行程 | 備註 |`，以及 `**Plan A：…**`＋表格（目前筆記已不用）
- 用餐：`- **Day 1 午餐｜區域**：**店名**（細節）[官方](url)；…`，放表格下方或節點 callout 內（`> **Day 1 午餐｜…**：…`）都可
- 行前清單：`## 7. 行前重查清單` 下的 `- [ ]`
- 待確認：`## 8. 待確認` 下的 `- [x]` / `- [ ]`
- 日語對照：`## 附錄：常用日語對照` 的兩欄表

標題層級或欄位順序改了，parser 會抓不到；改格式時同步改 `build_site.py`。

## 關西旅行手帖

- 封面的五站對應五天行程。滑鼠移到站名或用 `Tab` 聚焦時，電車會靠站。點選、輕觸或按 `Enter` 可直接前往當日。系統設定減少動態效果時，電車直接定位。
- 總覽列出航班、住宿與出發提醒。每日行程依時間排列，附照片、可展開的行程細節和用餐候選。筆記有多個方案時可切換 Plan A/B。
- 桌面版把地圖放在時間軸旁，手機版可點「本日地圖」。捲動到附近才下載 Leaflet 與 OpenStreetMap 圖磚，載入失敗時仍列出地點和 Google 地圖連結。
- 可從餐廳標籤跳到美食清單，也能按城市、類型與關鍵字交叉篩選。手機版以系統選單挑選餐點類型。`Esc` 可清除搜尋或收起頁首選單。
- 交通票價表在手機上改為分段顯示。另有門票、退稅、行前清單、待確認事項和日語對照。
- 列印使用白底黑字，自動展開行程與餐廳細節，結束後恢復原狀。美食區只列印目前符合篩選條件的店家。

## 餐點說明（meal_desc.json）

行程用餐卡的每家店都有一句「主打什麼、適合誰」的說明，存在 `meal_desc.json`（店名 → 說明），建置時注入；新增店家時補一行即可。價位、營業時間仍在 Obsidian 的用餐行裡，兩邊不重複。說明句由 agy 上網查證官方頁／店家頁後寫入（36 家，全部來源 200），對應來源記在 `meal_desc_sources.json`；未經查證的店不寫說明。

## 圖片

`fetch_images.py` 會從 Wikimedia Commons 抓圖並寫入 `assets/img/credits.json`（作者、授權、原始頁）。
要換圖：把同名 `.jpg` 覆蓋進 `assets/img/`，或改 `site_meta.json` 的 `days.*.gallery` 與 `captions`。
分享連結的預覽圖沿用 `assets/img/hero.jpg`。封面風景為使用 OpenAI ImageGen 製作的關西插畫，依螢幕選用 `assets/img/kansai-1200.webp` 或 `assets/img/kansai.webp`。`assets/rail.svg` 是站徽，`assets/express.svg` 是兩節電車。

## 部署（已上線）

- 網址：https://richardliang103-droid.github.io/kansai-2027/
- Repo：https://github.com/richardliang103-droid/kansai-2027（public，GitHub Pages）
- 發布：雙擊 `發布網站.command`，或 `python3 build_site.py && git add -A && git commit -m update && git push`
- Pages 約 1 分鐘後更新；頁面已設 `noindex`，不會被搜尋引擎索引，但仍可用連結分享。

### 分享前的隱私處理

`site_meta.json` 的 `privacy` 區塊會在**建置時**移除／替換內容（不是只藏在畫面裡）：

- `hide_hotel_rows`：不輸出訂房金額、內部研究連結
- `replacements`：把「Agoda」改成「訂房平台」

目前公開頁面不含房價（NT$23,800）與內部筆記連結；Obsidian 原稿不受影響。

## 已知限制

- 解析依賴 Markdown 格式，不是通用 parser。
- 倒數以臺灣時間的出發日為準，當天顯示「今天出發」，之後顯示行程天數。
- 勾選狀態只存在單一瀏覽器，不會同步回 Obsidian。
- 每日景點照片來自 Wikimedia Commons，與 2027 年現場樣貌可能有落差。

## 版型與字型

- `build_site.py` 包含 HTML 版型與原生 JavaScript。改版後請重建並一併提交 `index.html`。預覽或分享時請保留相鄰的 `assets/` 目錄。
- 紙色、墨色、朱紅與間距設定在 `assets/guide.css` 的 `:root`，每日時間軸的節點色取自 `site_meta.json` 的 `day_colors`。
- 首次瀏覽跟隨系統深淺色。手動選擇的主題與行前勾選狀態分別存於 `localStorage` 的 `kansai-theme` 和 `kansai2027-check`。
- 標題使用 [Noto Serif CJK TC Bold](https://github.com/notofonts/noto-cjk/tree/main/Serif) 的本機字型子集 `assets/fonts/kansai-serif.woff2`，授權見 [SIL OFL 1.1](assets/fonts/OFL.txt)。新增標題用字時，未收錄的字會使用系統明體。內文與數字使用系統字型。
