"""IoTtalk GUI 上的連線與 join function（本機假 IoTtalk 會照這個檔案運作）。

每個 join 都寫成之後可以直接貼進 IoTtalk GUI 的樣子：不 import、不用全域變數、不存狀態，
只根據「這一次」收到的參數算出結果。回傳 None 代表不輸出。
（正式上 class.iottalk.tw 時，GUI 的 join 寫法是 def run(*args)，參數順序依 GUI 上的連線順序，
 數字可能變成 float，所以這裡一律先 int()。）

訊息格式（都是數字 list）
  Action-I  （iPad → ）     [局號 r, 動作編號 seq, 動作 op, a, b]
               op 1 送晶片(a=晶片編號)  2 送訊號(a=埠 0左/1右, b=電源 0上/1下)
                  3 確認接通(a=我看到的訊號編號)  4 答題(a=圖示編號)  5 打招呼  6 搖 iPad 解除攻擊(a=攻擊編號)
  RuleX-I   （pygame → ）   [r, 正確晶片, 已送晶片, 可以送訊號, 線路圖已開, 目前目標格, 訊號落點格, 訊號編號, 日誌已開, 正確答案, 目前攻擊編號(0=沒被攻擊)]
  ResultX-O （→ pygame）    [r, seq, 結果碼, 值]   結果碼 1 送達 2 訊號落點 3 接通 4 答對 5 打招呼 6 解除攻擊 0 再試(值=原因) 9 重複
  Window-I  （pygame → ）   [r, 窗口編號 w, 是否開啟]
  Unlock-I  （iPad → ）     [r, w, 有沒有按]
  Gate-O    （→ pygame）    [r, w, 是否成功, 還沒按的校區(位元 1=交大 2=陽明 4=台南)]
  ViewX-I → View-O          [JSON 字串]  只是轉送畫面狀態，不經過函式

台下駭客（全班手機 → 筆電上的 relay.py 收集點擊 → 一個 Hackers 裝置）
  Hack-I    （Hackers → ）  [r, 攻擊編號 hseq, 招式 kind, 目標校區 0交大/1陽明/2台南]
               kind 1 畫面倒轉  2 雜訊干擾  3 禁言  5 偷時間
  HackRule-I（pygame → ）   [r, 可以攻擊(不在冷卻中、次數沒用完), 可被鎖定的校區(位元 1=交大 2=陽明 4=台南)]
  Attack-O  （→ pygame）    [r, hseq, kind, target, 1]  = 鎖定成功；pygame 預警 4 秒，資安中心沒擋才打中
  HackView-I → HackView-O   [JSON 字串]  台下手機要看的狀態（冷卻、鎖定、防火牆、上一次攻擊）
"""


def room_join(action, rule):
    """判斷某個校區「這一次」的動作對不對。三個校區共用同一份程式。"""
    r, seq, op, a, b = [int(x) for x in action[:5]]
    (rr, chip_ok, chip_sent, can_signal, map_open,
     target, beam_cell, beam_id, log_open, answer, attacked) = [int(x) for x in rule[:11]]
    if r != rr:
        return None                      # 舊局的動作，忽略
    if op == 1:                          # 送晶片給下一個校區
        if chip_sent:
            return [r, seq, 9, 0]
        if a == chip_ok:
            return [r, seq, 1, a]
        return [r, seq, 0, 1]
    if op == 2:                          # 用我的開關控制下一個校區的訊號
        if not can_signal:
            return [r, seq, 0, 2]
        return [r, seq, 2, a * 2 + b]
    if op == 3:                          # 確認我自己線路圖上的訊號打中目標
        if not map_open or target < 0:
            return [r, seq, 0, 3]
        if a != beam_id:
            return [r, seq, 0, 4]
        if beam_cell == target:
            return [r, seq, 3, target]
        return [r, seq, 0, 5]
    if op == 4:                          # 回答日誌題
        if not log_open:
            return [r, seq, 0, 6]
        if a == answer:
            return [r, seq, 4, a]
        return [r, seq, 0, 7]
    if op == 5:
        return [r, seq, 5, 0]
    if op == 6:                          # 搖 iPad，甩掉台下的攻擊（要是「這一次」的攻擊才算）
        if not attacked or a != attacked:
            return [r, seq, 0, 9]
        return [r, seq, 6, a]
    return [r, seq, 0, 8]


def hack_join(hack, rule):
    """台下駭客能不能鎖定這個校區：同一局、不在冷卻中、目標是可以被打的校區。"""
    r, hseq, kind, target = [int(x) for x in hack[:4]]
    rr, can_attack, eligible = [int(x) for x in rule[:3]]
    if r != rr or not can_attack or kind not in (1, 2, 3, 5) or not 0 <= target <= 2:
        return None
    if not eligible >> target & 1:       # 剛被打過、或已經答完的校區不能再被鎖定
        return None
    return [r, hseq, kind, target, 1]


def final_join(win, ua, ub, uc):
    """三校區是否都在同一個解鎖窗口裡按下。"""
    r, w, is_open = [int(x) for x in win[:3]]
    if not is_open:
        return None
    missing = 0
    for i, u in enumerate((ua, ub, uc)):
        if not (int(u[0]) == r and int(u[1]) == w and int(u[2]) == 1):
            missing = missing | (1 << i)
    return [r, w, 1 if missing == 0 else 0, missing]


# GUI 上的每一條線：in = [(Device Model, Feature)]，fn = join function（None = 直接轉送）
LINKS = []
for X in "ABC":
    LINKS.append(dict(name=f"Join_{X}（{X} 的動作判定）",
                      ins=[(f"Campus{X}", "Action-I"), ("CampusCore", f"Rule{X}-I")],
                      fn=room_join, outs=[("CampusCore", f"Result{X}-O")]))
    LINKS.append(dict(name=f"View_{X}（畫面轉送）",
                      ins=[("CampusCore", f"View{X}-I")], fn=None,
                      outs=[(f"Campus{X}", "View-O")]))
LINKS.append(dict(name="Join_Final（三校區同時解鎖）",
                  ins=[("CampusCore", "Window-I"), ("CampusA", "Unlock-I"),
                       ("CampusB", "Unlock-I"), ("CampusC", "Unlock-I")],
                  fn=final_join, outs=[("CampusCore", "Gate-O")]))
LINKS.append(dict(name="Join_Hack（台下攻擊判定）",
                  ins=[("Hackers", "Hack-I"), ("CampusCore", "HackRule-I")],
                  fn=hack_join, outs=[("CampusCore", "Attack-O")]))
LINKS.append(dict(name="HackView（台下手機畫面轉送）",
                  ins=[("CampusCore", "HackView-I")], fn=None,
                  outs=[("Hackers", "HackView-O")]))
