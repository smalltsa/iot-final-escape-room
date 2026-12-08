# 陽明交大三校區逃脫（IoT 期末原型）

三位玩家各拿一台 iPad（= 一個校區），互相傳送晶片、遠端幫彼此接線路、一起推理密碼，最後三人同時解鎖。
投影上是 pygame 主畫面。所有動作的對錯都由 IoTtalk 的 join function 判斷。

## 檔案
| 檔案 | 是什麼 | IoTtalk 角色 |
|---|---|---|
| `web/campus.html` | 校區頁面（iPad 用；`?room=A/B/C`） | 裝置 CampusA/B/C：Action-I、Unlock-I → ；→ View-O |
| `core.py` | pygame 投影主畫面，保存整局狀態 | 裝置 CampusCore：RuleX-I、ViewX-I、Window-I → ；→ ResultX-O、Gate-O |
| `wiring.py` | GUI 上的連線和 join function（room_join、final_join） | 之後直接貼進 IoTtalk GUI |
| `mock_iottalk.py` | 本機假 IoTtalk（開發用，介面和課程 csmapi 相同） | 正式 demo 換成 class.iottalk.tw |
| `web/puzzle.json` | 謎題資料（晶片、線路圖、日誌、答案） | — |
| `autoplay.py` | 自動測試：程式扮演三個校區玩完一局（含故意做錯） | — |

## 台下駭客（12/02 新增）
台下全班掃投影右下角的 QR code 當駭客：點校區＝投票＋集氣，氣滿就**鎖定**票數最高的校區。
鎖定後 4 秒內資安中心（目前是 pygame 按 **S**，之後換 HoloLens）可以擋下；沒擋就打中：畫面倒轉 / 雜訊 / 禁言（6 秒）或偷 15 秒。
被打中的人**狂搖 iPad** 可以提早解除（電腦測試：在校區視窗按 S，或網址加 `&debug=1` 出現測試按鈕）。
時間到還沒逃出 = 台下駭客獲勝。平衡：開局 20 秒保護、鎖定間隔 25 秒、一局最多 6 次、防火牆 3 次、剛被鎖定的校區休息一次、答完題的校區不會被打。
數字都在 `core.py` 開頭（也可用環境變數 HACK_WARN / HACK_COOLDOWN / HACK_QUIET / HACK_MAX 調）。

| 檔案 | 是什麼 |
|---|---|
| `relay.py` | 筆電上的小伺服器（預設 8000）：提供網頁、把 `/api/...` 轉送到 IoTtalk（iPad 不會遇到跨網域問題）、收集台下點擊；本身是 IoTtalk 裝置 **Hackers**（Hack-I → / → HackView-O） |
| `web/hacker.html` | 台下手機頁（`/h`）：每 2 秒才送一批點擊，省 tunnel 請求數 |
| `test_hack.py` | `unit` = 遊戲邏輯測試；`live` = 走完整條 IoTtalk 路徑的整合測試 |

新增的 IoTtalk 線：`Join_Hack`（Hackers.Hack-I + CampusCore.HackRule-I → CampusCore.Attack-O）、`HackView`（CampusCore.HackView-I → Hackers.HackView-O）；
`Action-I` 多了 op 6（搖晃，a = 攻擊編號），`RuleX-I` 第 11 欄 = 目前攻擊編號。

**還沒做**：HoloLens 防火牆頁（SecurityCenter 裝置）、tunnel（讓台下手機從外網連進來 + iPad 要 HTTPS 才能用搖晃感應）、真 iPad 搖晃門檻實測（網址 `&shake=14` 可調）。

## 在電腦上試玩
1. 雙擊 `啟動_電腦測試.cmd`：會開假 IoTtalk、pygame 視窗、三個校區視窗和狀態頁。
2. 在 pygame 視窗按 **空白鍵** 開始。
3. 三個瀏覽器視窗分別當交大、陽明、台南來玩；另一個視窗是台下駭客頁。狀態頁 `/tree` 可以看到每條 join 的輸入輸出。

主持人按鍵（pygame 視窗）：空白鍵 開始／下一局、1 2 3 給交大／陽明／台南提示、R 回大廳、F 全螢幕、Esc 離開。

自動測試：開好假 IoTtalk 後，`set AUTOSTART=1` 再開 core.py，然後執行 `python autoplay.py`。

## 用 iPad 連（同一個 Wi-Fi）
iPad 開 `http://<筆電IP>:9999/web/campus.html?room=A`（B、C 同理）。筆電防火牆要允許 9999 埠。

## 換成正式 IoTtalk（下一步）
1. 在 class.iottalk.tw 建 Device Model：CampusA/B/C（Action-I、Unlock-I、View-O）、CampusCore（RuleA-I…View C-I、Window-I、ResultA-O…、Gate-O）。
2. GUI 專案照 `wiring.py` 的 LINKS 拉線，把 room_join / final_join 改寫成 `def run(*args)` 貼上。
3. 校區頁加 `&server=https://class.iottalk.tw`；core.py 前 `set IOTTALK=https://class.iottalk.tw`。
4. 先測：多欄位資料進 join 的格式、數字是否變 float、回傳 None 是否代表不輸出。
