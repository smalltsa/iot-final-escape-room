# AGENTS.md — 給 AI agent（Codex、Claude Code）和組員的交接

先讀這份，再讀 `README.md`（怎麼跑、檔案用途、台下駭客規則）。

## 專案一句話

NYCU 物聯網課程（IoTtalk v1，課程伺服器 `https://class.iottalk.tw`）的期末專題，4 人一組，期末要上台報告 + 現場 demo。
題目「陽明交大三校區逃脫」：台上 3 位隨機觀眾各拿一台 iPad 扮演交大／陽明／台南校區，互相傳晶片、遠端幫彼此接線、
一起推理密碼，最後 3 人在 4 秒內同時按下解鎖。台下全班可以用手機當駭客干擾台上。投影是筆電上的 pygame 主畫面。
**每個動作的對錯都由 IoTtalk 的 join function 判斷**（這是課程重點：系統要真的走 IoTtalk）。

提案（12/01）：`docs/proposal/IoT期末提案_陽明交大三校區逃脫.pdf`。

## 架構

| 角色 | 檔案 | IoTtalk 裝置 |
|---|---|---|
| 投影主畫面，保存整局狀態（關卡、提示、計時、攻擊） | `core.py`（pygame） | CampusCore |
| 校區頁（iPad，`?room=A/B/C`） | `web/campus.html` | CampusA / CampusB / CampusC |
| 台下駭客頁（手機） | `web/hacker.html` | 經由 `relay.py` 匯總成 Hackers |
| 筆電小伺服器：提供網頁、轉送 `/api` 到 IoTtalk、收集台下點擊 | `relay.py`（預設 port 8000） | Hackers |
| GUI 連線和 join function（之後貼進 IoTtalk GUI） | `wiring.py` | — |
| 本機假 IoTtalk（和課程 csmapi 相同的 HTTP API） | `mock_iottalk.py` | — |
| 謎題資料 | `web/puzzle.json` | — |
| 資安中心（主持人：開局、送提示、擋攻擊） | 目前 pygame 按鍵；計畫改成 HoloLens 2 網頁 | SecurityCenter（未做） |

設計原則：join function 不保存狀態（只驗證）；狀態都在 CampusCore；每則訊息帶 round id + 動作序號；頁面重新整理會拿快照。

## 怎麼跑和測

- 電腦上試玩：雙擊 `啟動_電腦測試.cmd`，在 pygame 視窗按空白鍵開始（細節見 README）。
- 單元測試：`python test_hack.py unit`（遊戲邏輯；12/08 從乾淨 clone 跑過，全部通過）。
- 整合測試：`python test_hack.py live`（走完整條 IoTtalk 路徑，需要先開 mock_iottalk / relay）。
- 自動玩一局：開好假 IoTtalk → `set AUTOSTART=1` 開 `core.py` → `python autoplay.py`（約 13 秒，含故意做錯）。
- 需要：Python 3 + `pygame`、`requests`；投影上的 QR code 用 `qrcode`（`pip install pygame requests qrcode`）。

## 進度（12/08）

- ✅ 電腦端完整原型：三關謎題 + 三人同時解鎖 + 提示、台下駭客模式（投票集氣、鎖定、防火牆、狂搖 iPad 解除）、視覺特效。
- ❌ **還沒接到真正的 class.iottalk.tw**：Device Model、GUI 拉線、真實 join 參數格式都還沒做（步驟見 README「換成正式 IoTtalk」）。
- ❌ HoloLens 2 資安中心頁（SecurityCenter 裝置）。
- ❌ tunnel：台下手機要從外網連進來；iPad 要 HTTPS 才能用搖晃感應（候選：cloudflared quick tunnel、ngrok）。
- ❌ 真 iPad 搖晃門檻實測（網址 `&shake=14` 可調）。
- ⚠ 未測風險：iPad 頁面直接連 class.iottalk.tw 的 CORS（`relay.py` 的 `/api` 轉送就是為了避開它）。

## 已知問題（12/02 Codex 審查找到，12/08 確認程式碼裡還在）

1. `core.py` 的 `on_result` code 3：直接 `R.st += 1`，沒有檢查這個確認是不是針對**目前**這一發訊號（舊的確認晚到可能讓關卡多跳一站）。
2. `core.py` 的 `Link._run`：先從 outbox 取出再 PUT，PUT 失敗時那一筆資料就遺失了。
3. `core.py` 的 `open_window`：4 秒解鎖窗口從**排進佇列**就開始算，不是從 iPad 真的看到才開始。

## 規則

1. 不要把學號、帳號密碼、LINE / ngrok token、組員個資放進 repo（IoTtalk 的 `password-key` 是執行時向伺服器註冊拿到的，不要寫死）。
2. 改遊戲邏輯要跑 `python test_hack.py unit`；改到 IoTtalk 路徑要跑 `live`。
3. join function 要能直接貼進 IoTtalk GUI（`def run(*args)`），只能用 GUI 提供的環境（課程伺服器上的 join 看不到 `idf_df_name_`）。
4. 大改之前先在 `notes/` 寫計畫，或開 issue / PR 讓組員看。

## Claude + Codex 分工

Codex 負責讀程式、規劃、審查（寫到 `notes/codex_<主題>_<日期>.md`）；Claude 負責執行、修改、驗證 Codex 說的內容，並更新這份文件。
引用的行號和測試結果要能在 repo 裡找到。
