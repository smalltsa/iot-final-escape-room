"""CampusCore —— 投影上的 pygame 主畫面，也是一個 IoTtalk 裝置。

它保存整局狀態（進度、計時），把「每個校區目前的規則」送進 IoTtalk（RuleX-I），
從 IoTtalk 收 join 的判定結果（ResultX-O、Gate-O），再把每個校區該看到的畫面送回去（ViewX-I）。
規則判斷本身在 IoTtalk 的 join function（見 wiring.py），這裡只負責記錄和畫面。

台下駭客：全班掃投影上的 QR code（relay.py 的 /h），集氣攻擊台上；攻擊經過 IoTtalk 的 Join_Hack 判定。
主持人按鍵：空白鍵 開始/下一局   1 2 3 給交大/陽明/台南提示   S 防火牆（被鎖定後 4 秒內按；之後換 HoloLens）
            R 回到大廳   F 全螢幕   Esc 離開
用法：python core.py            （預設連本機假 IoTtalk http://127.0.0.1:9999）
      set IOTTALK=https://class.iottalk.tw && python core.py   （正式伺服器）
"""
import json, math, os, queue, sys, threading, time

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
P = json.load(open(os.path.join(ROOT, "web", "puzzle.json"), encoding="utf-8"))
ENDPOINT = os.environ.get("IOTTALK", "http://127.0.0.1:9999").rstrip("/")
MAC = os.environ.get("CORE_ID", "nycu_escape_core")
ROOMS = P["rooms"]
NAME, SHORT, DOWN, UP = P["name"], P["short"], P["helps"], P["helped_by"]
IDFS = [f"Rule{x}-I" for x in ROOMS] + [f"View{x}-I" for x in ROOMS] + ["Window-I", "HackRule-I", "HackView-I"]
ODFS = [f"Result{x}-O" for x in ROOMS] + ["Gate-O", "Attack-O"]
PUBLIC_URL = os.environ.get("PUBLIC_URL", "")      # 台下手機要開的網址（tunnel 網址）；沒設就用筆電區網 IP

# 台下駭客的招式：名稱、持續秒數（偷時間是立刻生效）。假提示已刪除（會破壞三人互信）
ATTACKS = {1: ("畫面倒轉", 6), 2: ("雜訊干擾", 6), 3: ("禁言", 6), 5: ("偷時間", 0)}
WARN = float(os.environ.get("HACK_WARN", 4))           # 鎖定後幾秒才打中（資安中心在這段時間按 S 擋下）
COOLDOWN = int(os.environ.get("HACK_COOLDOWN", 25))    # 從鎖定起算，下一次攻擊至少間隔幾秒
FIRST_QUIET = int(os.environ.get("HACK_QUIET", 20))    # 開局幾秒內不能攻擊
MAX_ATTACKS = int(os.environ.get("HACK_MAX", 6))       # 一局最多被鎖定幾次
SHIELDS = 3            # 資安中心一局有幾次防火牆
STEAL_SEC = 15

RETRY = {
    1: "這顆不對：再對一次你的出貨外型，和{down}喊的針腳數",
    2: "{down}的線路圖還沒打開（他要先收到晶片），或他已經修好了",
    3: "你的線路圖還沒打開",
    4: "訊號剛剛移動了，看清楚再按一次「接通」",
    5: "訊號還沒打在目標上，告訴{up}要往哪調",
    6: "日誌還沒解鎖",
    7: "答案不對，再跟大家對一次順序",
    8: "未知的動作",
}


# ------------------------------------------------------------------ IoTtalk 連線（和課程 csmapi 相同的 HTTP 介面）
class Link:
    def __init__(self):
        self.s = requests.Session()
        self.pw = None
        self.inbox = queue.Queue()      # (odf, data)
        self.outbox = queue.Queue()     # (idf, data)，照順序送
        self.ok = False
        self.err = ""
        threading.Thread(target=self._run, daemon=True).start()

    def _register(self):
        prof = {"d_name": "CampusCore", "dm_name": "CampusCore", "u_name": "yb", "is_sim": False,
                "df_list": IDFS + ODFS}
        r = self.s.post(f"{ENDPOINT}/{MAC}", json={"profile": prof}, timeout=5)
        r.raise_for_status()
        self.pw = r.json().get("password")
        self.ok = True

    def push(self, idf, data):
        self.outbox.put((idf, data))

    def _run(self):
        last = {}
        while True:
            try:
                if not self.ok:
                    self._register()
                    last = {}
                while not self.outbox.empty():
                    idf, data = self.outbox.get()
                    self.s.put(f"{ENDPOINT}/{MAC}/{idf}", json={"data": data},
                               headers={"password-key": self.pw}, timeout=5).raise_for_status()
                for odf in ODFS:
                    r = self.s.get(f"{ENDPOINT}/{MAC}/{odf}", headers={"password-key": self.pw}, timeout=5)
                    if r.status_code == 404:
                        self.ok = False
                        break
                    smp = r.json().get("samples") or []
                    if smp and smp[0][0] != last.get(odf):
                        last[odf] = smp[0][0]
                        self.inbox.put((odf, smp[0][1]))
                self.err = ""
                time.sleep(0.04)
            except Exception as e:
                self.ok, self.err = False, str(e)[:80]
                time.sleep(1)


# ------------------------------------------------------------------ 遊戲狀態
class Room:
    def __init__(self, x):
        self.x = x
        self.chip_sent = self.chip_recv = self.ready = False
        self.st = 0                 # 已接通的站數 0..2
        self.beam_cell, self.beam_id = -1, 0
        self.ack = 0
        self.msg = ""
        self.last_prog = time.time()
        self.boost = 0              # 主持人手動提示
        self.att_kind, self.att_until = 0, 0.0     # 正在被台下攻擊的招式、到幾點
        self.att_id = 0                            # 這次攻擊的編號（搖 iPad 要對得上才能解除）

    def attacked(self, now=None):
        return bool(self.att_kind) and (now or time.time()) < self.att_until


class Game:
    def __init__(self, link):
        self.link = link
        self.phase = "lobby"        # lobby / play / unlock / win
        self.r = 0
        self.rooms = {x: Room(x) for x in ROOMS}
        self.t0 = None
        self.t_end = None
        self.w = 0
        self.win_open = False
        self.deadline = 0
        self.missing = 7
        self.reopen_at = None
        self.events = []
        self.anims = []             # (kind, from, to, t_start)
        self.fx = []                # 畫面特效 (kind, 校區, t_start, 顏色)：burst 光圈 / wrong 晃動 / flash 閃光
        self.rev = 0
        self.dirty = True
        self.last_view_push = 0
        self.reset_hack()

    def reset_hack(self):
        self.cool_until = 0.0
        self.shields = SHIELDS
        self.last_hseq = 0
        self.n_attacks = 0
        self.warn = None            # 被鎖定、還沒打中：dict(hseq, kind, target, until)
        self.last_target = None
        self.last_attack = None     # dict(hseq, kind, target, res, t)  res 1 打中 2 擋下
        self.hits = {x: 0 for x in ROOMS}
        self.blocked = 0
        self.banner = None          # (文字, 顏色, 開始時間)
        self.was_cool = None

    # ---- 局的控制
    def new_round(self):
        self.r = max(self.r + 1, int(time.time()) % 100000000)   # 同一秒連開兩局也不會撞號
        self.rooms = {x: Room(x) for x in ROOMS}
        self.phase, self.t0, self.t_end = "play", time.time(), None
        self.w, self.win_open, self.missing, self.reopen_at = 0, False, 7, None
        self.events, self.anims, self.fx = [], [], []
        self.reset_hack()
        self.cool_until = time.time() + FIRST_QUIET       # 開局先讓玩家熟悉，台下暫時不能攻擊
        self.event("新的一局開始！")
        self.link.push("Window-I", [self.r, 0, 0])
        self.push_rules()
        self.dirty = True

    def to_lobby(self):
        self.phase = "lobby"
        self.warn = None                               # 回大廳：取消還沒打中的鎖定和正在進行的攻擊
        for R in self.rooms.values():
            R.att_kind, R.att_until = 0, 0.0
        self.win_open = False
        self.link.push("Window-I", [self.r, self.w, 0])
        self.dirty = True

    def event(self, s):
        t = self.elapsed()
        self.events.append(f"{int(t // 60)}:{int(t % 60):02d}  {s}")
        self.events = self.events[-7:]

    def elapsed(self):
        if not self.t0:
            return 0
        return (self.t_end or time.time()) - self.t0

    # ---- 規則 → IoTtalk
    def rule(self, x):
        R = self.rooms[x]
        d = self.rooms[DOWN[x]]
        can_signal = d.chip_recv and d.st < 2
        target = P["targets"][x][R.st] if R.chip_recv and R.st < 2 else -1
        log_open = R.st == 2 and not R.ready
        return [self.r, P["chip_ok"][x], int(R.chip_sent), int(can_signal), int(R.chip_recv),
                target, R.beam_cell, R.beam_id, int(log_open), P["answer"][x],
                R.att_id if R.attacked() and R.att_kind != 5 else 0]

    def can_attack(self):
        return (self.phase == "play" and time.time() >= self.cool_until and not self.warn
                and self.n_attacks < MAX_ATTACKS and self.eligible() != 0)

    def eligible(self):
        """可以被鎖定的校區（位元 1 交大 2 陽明 4 台南）：剛被打過的休息一次，已答完的不再被打。"""
        m = 0
        for i, x in enumerate(ROOMS):
            if not self.rooms[x].ready and x != self.last_target:
                m |= 1 << i
        return m

    def push_rules(self):
        for x in ROOMS:
            self.link.push(f"Rule{x}-I", self.rule(x))
        self.link.push("HackRule-I", [self.r, int(self.can_attack()), self.eligible()])

    # ---- 台下駭客
    def on_attack(self, a):
        """Join_Hack 判定「可以鎖定」→ 先預警 WARN 秒，資安中心沒擋就打中。"""
        r, hseq, kind, ti, res = [int(v) for v in a[:5]]
        if (r != self.r or hseq <= self.last_hseq or res != 1 or kind not in ATTACKS
                or not self.can_attack() or not 0 <= ti < len(ROOMS) or not self.eligible() >> ti & 1):
            return
        self.last_hseq = hseq
        x = ROOMS[ti]
        now = time.time()
        self.n_attacks += 1
        self.last_target = x
        self.cool_until = now + COOLDOWN
        self.warn = dict(hseq=hseq, kind=kind, target=x, until=now + WARN)
        name = ATTACKS[kind][0]
        self.event(f"台下鎖定{SHORT[x]}：{name}（{WARN:.0f} 秒後打中）")
        self.banner = (f"台下駭客鎖定{SHORT[x]}：{name}！資安中心快擋！", (255, 200, 80), now)
        self.fx.append(("ping", x, now, (255, 200, 80)))
        self.push_rules()
        self.dirty = True

    def resolve_attack(self, blocked):
        w, self.warn = self.warn, None
        x, kind = w["target"], w["kind"]
        R = self.rooms[x]
        name, dur = ATTACKS[kind]
        now = time.time()
        self.last_attack = dict(hseq=w["hseq"], kind=kind, target=x, res=2 if blocked else 1, t=now)
        if blocked:                                     # 資安中心的防火牆擋下
            self.shields = max(0, self.shields - 1)
            self.blocked += 1
            self.event(f"防火牆擋下台下對{SHORT[x]}的「{name}」！")
            self.banner = (f"擋下了！台下想對{SHORT[x]}「{name}」", (120, 200, 255), now)
            self.fx.append(("burst", x, now, (120, 200, 255)))
        else:
            self.hits[x] += 1
            if kind == 5:
                if self.t0:
                    self.t0 -= STEAL_SEC
                R.att_kind, R.att_until = kind, now + 2.5        # 只顯示一下，不用解除
            else:
                R.att_kind, R.att_until = kind, now + dur
            R.att_id = w["hseq"]
            self.event(f"台下駭客打中{SHORT[x]}：{name}！")
            self.banner = (f"台下駭客 → {SHORT[x]}：{name}！", (255, 90, 90), now)
            self.fx.append(("wrong", x, now, (255, 60, 60)))
            self.fx.append(("flash", None, now, (255, 40, 40)))
        self.push_rules()
        self.dirty = True

    def clear_attack(self, R, why):
        if R.att_kind:
            R.att_kind, R.att_until = 0, 0.0
            if why:
                self.event(why)
            self.dirty = True

    def press_shield(self):
        """資安中心按防火牆：只在「被鎖定、還沒打中」的 WARN 秒內有用。"""
        if self.phase != "play":
            return
        if self.warn and self.shields > 0:
            self.resolve_attack(blocked=True)
        elif self.warn:
            self.event("防火牆用完了！")
        else:
            self.event("現在沒有攻擊，防火牆沒用掉")
        self.dirty = True

    # ---- IoTtalk → 判定結果
    def on_result(self, x, res):
        r, seq, code, val = [int(v) for v in res[:4]]
        R = self.rooms[x]
        if r != self.r or seq <= R.ack or self.phase not in ("play", "unlock"):
            return
        R.ack = seq
        d, u = DOWN[x], UP[x]
        D = self.rooms[d]
        now = time.time()
        if code == 1:
            R.chip_sent, D.chip_recv = True, True
            R.last_prog = D.last_prog = now
            name = "".join(map(str, P["chips"][x][val]))
            R.msg = f"晶片「{name}針」已送到{SHORT[d]}！接下來用右邊的開關幫{SHORT[d]}接線路"
            D.msg = f"收到{SHORT[x]}送來的晶片，你的線路圖打開了"
            self.event(f"{SHORT[x]} → {SHORT[d]}  送出門禁晶片")
            self.anims.append(("chip", x, d, now))
            self.fx.append(("burst", d, now + 0.9, (255, 230, 120)))   # 晶片飛到時炸開
        elif code == 2:
            D.beam_cell, D.beam_id = val, D.beam_id + 1
            D.last_prog = now
            R.msg = f"訊號已送出。只有{SHORT[d]}看得到落點，問他打到哪"
            icon = P["map_icons"][d][val]
            D.msg = f"{SHORT[x]}的訊號打到了「{P['cell_names'][val]}」的{icon}"
            self.event(f"{SHORT[x]} → {SHORT[d]}  訊號打在{P['cell_names'][val]}")
            self.anims.append(("beam", x, d, now))
            self.fx.append(("ping", d, now + 0.3, (255, 255, 180)))
        elif code == 3:
            R.st += 1
            R.last_prog = now
            R.msg = f"第 {R.st} 站接通！" + ("線路修好了，系統日誌已解鎖" if R.st == 2 else "繼續指揮下一站")
            self.event(f"{SHORT[x]}  接通第 {R.st} 站")
            self.fx.append(("burst", x, now, (255, 255, 255)))
        elif code == 4:
            R.ready = True
            R.last_prog = now
            R.msg = "答對了！等其他校區完成，或去幫他們"
            self.event(f"{SHORT[x]}  解鎖密碼答對")
            self.fx.append(("burst", x, now, (120, 255, 160)))
        elif code == 6:
            name = ATTACKS.get(R.att_kind, ("攻擊", 0))[0]
            if val != R.att_id:
                return                                  # 舊的搖晃，不能解除新的攻擊
            self.clear_attack(R, f"{SHORT[x]}搖掉了台下的「{name}」")
            R.msg = "甩掉攻擊了！繼續"
            self.fx.append(("burst", x, now, (120, 200, 255)))
        elif code == 9:
            R.msg = "晶片已經送過了"
        elif code == 0 and val == 9:
            pass                                    # 沒被攻擊卻搖了，不用理
        elif code == 0:
            R.msg = RETRY.get(val, "再試一次").format(down=SHORT[d], up=SHORT[u])
            self.fx.append(("wrong", x, now, (255, 60, 60)))
        self.push_rules()
        self.dirty = True
        if self.phase == "play" and all(self.rooms[y].ready for y in ROOMS):
            self.open_window()

    def open_window(self):
        for R in self.rooms.values():                  # 進入三人解鎖：停止台下攻擊
            R.att_kind, R.att_until = 0, 0.0
        self.warn = None
        self.phase = "unlock"
        self.w += 1
        self.win_open, self.deadline, self.missing, self.reopen_at = True, time.time() + P["unlock_window"], 7, None
        self.link.push("Window-I", [self.r, self.w, 1])
        self.event(f"解鎖窗口 #{self.w} 開啟：三人一起按！")
        self.fx.append(("flash", None, time.time(), (255, 240, 150)))
        self.dirty = True

    def on_gate(self, g):
        r, w, ok, missing = [int(v) for v in g[:4]]
        if r != self.r or w != self.w or not self.win_open:
            return
        self.missing = missing
        if ok and time.time() <= self.deadline + 0.3:
            self.win_open = False
            self.phase, self.t_end = "win", time.time()
            self.link.push("Window-I", [self.r, self.w, 0])
            self.event("三校區同時解鎖，逃脫成功！")
            self.fx.append(("flash", None, self.t_end, (200, 255, 220)))
            self.fx += [("burst", y, self.t_end, (120, 255, 160)) for y in ROOMS]
        self.dirty = True

    # ---- 每幀
    def tick(self):
        now = time.time()
        if self.phase == "unlock":
            if self.win_open and now > self.deadline:
                self.win_open = False
                self.link.push("Window-I", [self.r, self.w, 0])
                miss = "、".join(SHORT[x] for i, x in enumerate(ROOMS) if self.missing >> i & 1)
                self.event(f"沒有同時按到（還差：{miss or '—'}），再來一次")
                self.reopen_at = now + 2.0
                self.dirty = True
            elif not self.win_open and self.reopen_at and now > self.reopen_at:
                self.open_window()
        changed = False
        if self.phase in ("play", "unlock") and self.elapsed() >= P["time_limit"]:   # 時間到：駭客勝
            self.phase, self.t_end, self.win_open, self.warn = "lose", now, False, None
            for R in self.rooms.values():
                R.att_kind, R.att_until = 0, 0.0
            self.link.push("Window-I", [self.r, self.w, 0])
            self.event("時間到！台下駭客獲勝")
            self.fx.append(("flash", None, now, (255, 40, 40)))
            changed = True
        if self.warn and now >= self.warn["until"]:         # 預警時間到，資安中心沒擋 → 打中
            self.resolve_attack(blocked=False)
        for R in self.rooms.values():                       # 攻擊時間到，自動解除
            if R.att_kind and now >= R.att_until:
                R.att_kind, R.att_until = 0, 0.0
                changed = True
        cool = self.can_attack()
        if cool != self.was_cool:                           # 冷卻結束 / 開始 → 告訴 join
            self.was_cool, changed = cool, True
        if changed:
            self.push_rules()
            self.dirty = True
        if self.dirty or now - self.last_view_push > 0.5:
            self.push_views()

    # ---- 提示
    def hint(self, x):
        R = self.rooms[x]
        d, u = DOWN[x], UP[x]
        if self.phase != "play":
            return ""
        lv = (time.time() - R.last_prog) / 20 + R.boost
        lv = 0 if lv < 1 else (1 if lv < 2 else (2 if lv < 3 else 3))
        if R.ready:
            return "你完成了！去幫還沒完成的校區" if lv else ""
        if lv == 0:
            return ""
        if not R.chip_sent:
            chip = "".join(map(str, P["chips"][x][P["chip_ok"][x]]))
            return [f"問{SHORT[d]}：『你缺幾隻針腳的晶片？』再從你的出貨外型裡挑",
                    f"你的出貨外型是「{P['ship_shape'][x]}」，{SHORT[d]}缺 {P['need_pins'][d]} 隻針腳",
                    f"直接把「{chip}針」送給{SHORT[d]}"][lv - 1]
        if not R.chip_recv:
            return f"大聲跟{SHORT[u]}說：『我缺 {P['need_pins'][x]} 隻針腳的晶片！』"
        if R.st < 2:
            cell = P["targets"][x][R.st]
            icon = P["map_icons"][x][cell]
            port, pw = ("左" if cell < 2 else "右"), ("上" if cell % 2 == 0 else "下")
            return [f"看你的線路圖，告訴{SHORT[u]}：目標「{icon}」在哪一格",
                    f"請說：『{SHORT[u]}，{icon}在{P['cell_names'][cell]}』，訊號到了就按「接通」",
                    f"請說：『{SHORT[u]}，切{port}埠、電源{pw}』，然後按「接通」"][lv - 1]
        pos = P["ask_pos"][x]
        ans = P["order_icons"][P["answer"][x]]
        return ["把你的日誌念給另外兩人聽，一起排出四個圖示的順序",
                f"你負責回答第 {pos} 個圖示，先聽完三個人的日誌",
                f"第 {pos} 個是「{ans}」"][lv - 1]

    def push_views(self):
        self.rev += 1
        left = max(0, P["time_limit"] - self.elapsed())
        for x in ROOMS:
            R = self.rooms[x]
            D = self.rooms[DOWN[x]]
            v = dict(r=self.r, rev=self.rev, ack=R.ack, phase=self.phase, left=int(left),
                     elapsed=int(self.elapsed()),
                     chip_sent=R.chip_sent, chip_recv=R.chip_recv, st=R.st, beam_cell=R.beam_cell,
                     beam_id=R.beam_id, ready=R.ready, log_open=R.st == 2,
                     can_signal=D.chip_recv and D.st < 2, down_st=D.st, down_recv=D.chip_recv,
                     msg=R.msg, hint=self.hint(x),
                     attack=dict(kind=R.att_kind if R.attacked() else 0, id=R.att_id,
                                 name=ATTACKS.get(R.att_kind, ("", 0))[0],
                                 left=round(max(0, R.att_until - time.time()), 1)),
                     warned=bool(self.warn and self.warn["target"] == x),
                     win=dict(w=self.w, open=self.win_open,
                              left=round(max(0, self.deadline - time.time()), 1),
                              missing=self.missing))
            self.link.push(f"View{x}-I", [json.dumps(v, ensure_ascii=False)])
        now = time.time()
        la = self.last_attack
        wn = self.warn
        hv = dict(r=self.r, rev=self.rev, phase=self.phase, cd=int(math.ceil(max(0, self.cool_until - now))),
                  can=int(self.can_attack()), eligible=self.eligible(), shields=self.shields,
                  left_attacks=MAX_ATTACKS - self.n_attacks, left=int(max(0, P["time_limit"] - self.elapsed())),
                  warn=dict(hseq=wn["hseq"], target=wn["target"], name=ATTACKS[wn["kind"]][0],
                            left=round(max(0, wn["until"] - now), 1)) if wn else None,
                  last=dict(hseq=la["hseq"], kind=la["kind"], name=ATTACKS[la["kind"]][0], target=la["target"],
                            res=la["res"], ago=int(now - la["t"])) if la else None,
                  attacks={x: ATTACKS[R.att_kind][0] for x, R in self.rooms.items() if R.attacked()},
                  hits=self.hits, blocked=self.blocked)
        self.link.push("HackView-I", [json.dumps(hv, ensure_ascii=False)])
        self.dirty = False
        self.last_view_push = time.time()


# ------------------------------------------------------------------ 畫面
def main():
    import pygame
    pygame.init()
    screen = pygame.display.set_mode((1280, 720), pygame.SCALED | pygame.RESIZABLE)   # 自動縮放到視窗/投影
    pygame.key.stop_text_input()      # 關掉文字輸入，避免注音輸入法把空白鍵吃掉（主畫面只用快捷鍵）
    pygame.display.set_caption(P["title"] + "｜CampusCore")
    font_path = "C:/Windows/Fonts/msjh.ttc"
    bold_path = "C:/Windows/Fonts/msjhbd.ttc"
    F = lambda n, b=False: pygame.font.Font(bold_path if b else font_path, n)
    f_title, f_big, f_mid, f_sm, f_xs, f_huge = F(34, True), F(30, True), F(24), F(20), F(16), F(80, True)
    clock = pygame.time.Clock()
    link = Link()
    g = Game(link)
    W, H = 1280, 720
    COL = {"A": (66, 133, 244), "B": (52, 168, 83), "C": (251, 140, 0)}
    POS = {"A": (380, 270), "B": (900, 270), "C": (640, 520)}
    BG, INK, DIM, LINE = (14, 20, 36), (235, 238, 245), (140, 150, 170), (60, 70, 95)

    def text(s, f, color, pos, anchor="topleft"):
        img = f.render(s, True, color)
        rect = img.get_rect(**{anchor: pos})
        screen.blit(img, rect)
        return rect

    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    def edge_pts(a, b, r=134):     # 箭頭停在進度環外
        (x1, y1), (x2, y2) = POS[a], POS[b]
        L = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        return (x1 + ux * r, y1 + uy * r), (x2 - ux * r, y2 - uy * r)

    def arrow(p, q, color, width=4):
        pygame.draw.line(screen, color, p, q, width)
        ang = math.atan2(q[1] - p[1], q[0] - p[0])
        for s in (-1, 1):
            e = (q[0] - 16 * math.cos(ang + s * 0.45), q[1] - 16 * math.sin(ang + s * 0.45))
            pygame.draw.line(screen, color, q, e, width)

    import random
    rng = random.Random(7)
    dust = [[rng.uniform(0, W), rng.uniform(0, H), rng.uniform(-14, 14), rng.uniform(-10, 10), rng.uniform(1, 2.6)]
            for _ in range(70)]                  # 背景飄動的資料點
    confetti = []                                # 逃脫成功的彩帶
    shown = {x: 0.0 for x in ROOMS}              # 進度環目前畫到哪（平滑追上真實進度）
    pip_t = {}                                   # (校區, 第幾格) -> 亮起的時間，做彈跳
    last_ev, ev_t = None, 0.0
    prev_phase = g.phase
    dt = 1 / 60
    TAU = 2 * math.pi

    def glow(center, radius, color, a, width=0):
        """半透明圓（光暈、光圈）。"""
        radius = max(1, int(radius))
        s = pygame.Surface((radius * 2 + 4, radius * 2 + 4), pygame.SRCALPHA)
        pygame.draw.circle(s, (*color, max(0, min(255, int(a)))), (radius + 2, radius + 2), radius, width)
        screen.blit(s, (center[0] - radius - 2, center[1] - radius - 2))

    def text_fx(s, f, color, pos, anchor="center", scale=1.0, a=255):
        """可縮放、可半透明的文字。"""
        img = f.render(s, True, color)
        if scale != 1.0:
            img = pygame.transform.smoothscale(
                img, (max(1, int(img.get_width() * scale)), max(1, int(img.get_height() * scale))))
        if a < 255:
            img.set_alpha(max(0, int(a)))
        rect = img.get_rect(**{anchor: pos})
        screen.blit(img, rect)
        return rect

    def overlay(rgba):
        s = pygame.Surface((W, H), pygame.SRCALPHA)
        s.fill(rgba)
        screen.blit(s, (0, 0))

    def border_glow(color, a):
        s = pygame.Surface((W, H), pygame.SRCALPHA)
        for k in range(6):
            pygame.draw.rect(s, (*color, max(0, min(255, int(a * (1 - k / 6))))), (k * 6, k * 6, W - k * 12, H - k * 12), 6)
        screen.blit(s, (0, 0))

    def ease_back(t):
        c1 = 1.70158
        return 1 + (c1 + 1) * (t - 1) ** 3 + c1 * (t - 1) ** 2

    def progress(R):
        return (R.chip_recv + (R.st >= 1) + (R.st >= 2) + R.ready) / 4

    # 台下掃的 QR code
    import qrcode, socket
    url = PUBLIC_URL
    if not url:
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.connect(("8.8.8.8", 80))
            url = f"http://{sk.getsockname()[0]}:8000"
            sk.close()
        except OSError:
            url = "http://127.0.0.1:8000"
    url = url.rstrip("/") + "/h"
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(url)
    qr.make()
    qm = qr.get_matrix()
    qr_img = pygame.Surface((len(qm), len(qm)))
    qr_img.fill((255, 255, 255))
    for yy, row in enumerate(qm):
        for xx, on in enumerate(row):
            if on:
                qr_img.set_at((xx, yy), (0, 0, 0))

    def draw_hacker_panel(now):
        size = 150 if g.phase == "play" else 210
        img = pygame.transform.scale(qr_img, (size, size))
        x0, y0 = W - size - 30, H - size - 46
        pygame.draw.rect(screen, (255, 255, 255), (x0 - 6, y0 - 6, size + 12, size + 12), border_radius=8)
        screen.blit(img, (x0, y0))
        text("掃我當駭客", f_sm, (255, 120, 120), (x0 + size // 2, y0 - 34), "center")
        text(url.replace("https://", "").replace("http://", ""), f_xs, DIM, (x0 + size // 2, y0 + size + 18), "center")
        if g.phase != "play":
            return
        cd = max(0, g.cool_until - now)                       # 冷卻條 + 防火牆
        bx, by = x0 - 250, y0 + 10
        text("台下駭客", f_sm, (255, 120, 120), (bx, by))
        bar = pygame.Rect(bx, by + 34, 210, 12)
        pygame.draw.rect(screen, LINE, bar, border_radius=6)
        if g.n_attacks >= MAX_ATTACKS:
            text("攻擊次數用完了", f_xs, DIM, (bx, by + 52))
        elif g.warn:
            pygame.draw.rect(screen, (255, 200, 80), bar, border_radius=6)
            text_fx(f"鎖定{SHORT[g.warn['target']]}！按 S 擋下", f_xs, (255, 200, 80), (bx, by + 52), "topleft",
                    a=150 + 105 * math.sin(now * 10))
        elif cd > 0:
            frac = 1 - cd / max(COOLDOWN, FIRST_QUIET)
            pygame.draw.rect(screen, (150, 70, 70), (bar.x, bar.y, int(bar.w * max(0, frac)), bar.h), border_radius=6)
            text(f"冷卻中 {int(math.ceil(cd))} 秒（剩 {MAX_ATTACKS - g.n_attacks} 次）", f_xs, DIM, (bx, by + 52))
        else:
            pygame.draw.rect(screen, (255, 80, 80), bar, border_radius=6)
            text_fx("可以攻擊了！", f_xs, (255, 120, 120), (bx, by + 52), "topleft", a=150 + 105 * math.sin(now * 8))
        text("防火牆", f_sm, (120, 200, 255), (bx, by + 84))
        for k in range(SHIELDS):
            c = (120, 200, 255) if k < g.shields else LINE
            pygame.draw.polygon(screen, c, [(bx + 90 + k * 34, by + 88), (bx + 112 + k * 34, by + 88),
                                            (bx + 112 + k * 34, by + 102), (bx + 101 + k * 34, by + 114),
                                            (bx + 90 + k * 34, by + 102)], 0 if k < g.shields else 2)

    running = True
    while running:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.key == pygame.K_SPACE and g.phase in ("lobby", "win", "lose"):
                    g.new_round()
                elif ev.key == pygame.K_r:
                    g.to_lobby()
                elif ev.key == pygame.K_s:
                    g.press_shield()
                elif ev.key == pygame.K_f:
                    pygame.display.toggle_fullscreen()
                elif ev.key in (pygame.K_1, pygame.K_2, pygame.K_3) and g.phase == "play":
                    x = ROOMS[ev.key - pygame.K_1]
                    g.rooms[x].boost += 1
                    g.event(f"資安中心送出提示給{SHORT[x]}")
                    g.dirty = True
        if os.environ.get("AUTOSTART") and g.phase == "lobby" and link.ok and not g.r:
            g.new_round()                     # 自動測試用：連上就開局
        while not link.inbox.empty():
            odf, data = link.inbox.get()
            if odf == "Gate-O":
                g.on_gate(data)
            elif odf == "Attack-O":
                g.on_attack(data)
            else:
                g.on_result(odf[6], data)
        g.tick()
        now = time.time()

        if g.phase != prev_phase:             # 切換畫面時的特效
            if g.phase == "win":
                colors = list(COL.values()) + [(255, 230, 120), (120, 255, 160), (255, 255, 255)]
                confetti = [[rng.uniform(0, W), rng.uniform(-H * 0.8, -10), rng.uniform(-60, 60), rng.uniform(80, 240),
                             rng.choice(colors), rng.uniform(0, TAU), rng.uniform(-7, 7)] for _ in range(220)]
            else:
                confetti = []
            prev_phase = g.phase

        # ---- draw（固定 1280x720，SCALED 會自動縮放）
        screen.fill(BG)
        off = (now * 12) % 40                  # 背景：慢慢往下捲的格線 + 飄動的資料點
        for yy in range(-40, H + 40, 40):
            pygame.draw.line(screen, (20, 28, 48), (0, yy + off), (W, yy + off))
        for xx in range(0, W, 40):
            pygame.draw.line(screen, (18, 25, 43), (xx, 0), (xx, H))
        for d in dust:
            d[0] = (d[0] + d[2] * dt) % W
            d[1] = (d[1] + d[3] * dt) % H
            tw = 0.5 + 0.5 * math.sin(now * 2 + d[0] * 0.05)
            pygame.draw.circle(screen, (40 + int(40 * tw), 60 + int(60 * tw), 100 + int(70 * tw)),
                               (int(d[0]), int(d[1])), int(d[4]))

        left = max(0, P["time_limit"] - g.elapsed())
        hurry = g.phase == "play" and left < 60
        if hurry:                              # 最後一分鐘：畫面邊緣紅光脈動
            border_glow((255, 40, 40), 30 + 40 * (0.5 + 0.5 * math.sin(now * 6)))

        text(P["title"], f_title, INK, (30, 20))
        text("所有傳送、接線、判定都經過 IoTtalk", f_xs, DIM, (32, 66))
        if g.phase in ("play", "unlock", "win"):
            tstr = f"{int(left // 60)}:{int(left % 60):02d}"
            if hurry:
                jx = rng.uniform(-3, 3) if left < 10 else 0
                text_fx(tstr, f_huge, (255, 90, 90), (W - 30 + jx, 6), "topright", 1 + 0.06 * abs(math.sin(now * math.pi)))
            else:
                text(tstr, f_huge, INK, (W - 30, 6), "topright")
        status = "IoTtalk 已連線" if link.ok else f"IoTtalk 連線中… {link.err}"
        scol = (120, 200, 140) if link.ok else (255, 120, 120)
        srect = text(status, f_xs, scol, (W - 30, 100), "topright")
        blink = 0.5 + 0.5 * math.sin(now * 4)
        glow((srect.left - 12, srect.centery), 5, scol, 120 + 135 * blink if link.ok else 255 * (blink > 0.5))

        # 校區之間的箭頭：送過晶片的會有資料點流動，還沒送的是往前爬的虛線
        for x in ROOMS:
            p, q = edge_pts(x, DOWN[x])
            if g.rooms[x].chip_sent:
                arrow(p, q, COL[x], 5)
                for k in range(5):
                    c = lerp(p, q, (now * 0.7 + k / 5) % 1)
                    glow(c, 9, COL[x], 80)
                    pygame.draw.circle(screen, (255, 255, 255), (int(c[0]), int(c[1])), 3)
            else:
                n = max(1, int(math.hypot(q[0] - p[0], q[1] - p[1]) // 16))
                ph = (now * 1.5) % 1
                for k in range(n):
                    a0, a1 = (k + ph) / n, (k + ph + 0.5) / n
                    if a1 <= 1:
                        pygame.draw.line(screen, LINE, lerp(p, q, a0), lerp(p, q, a1), 3)
                arrow(lerp(p, q, 0.97), q, LINE, 3)
            mid = lerp(p, q, 0.5)
            nx, ny = q[1] - p[1], p[0] - q[0]                     # 垂直方向，把文字移到箭頭外側
            nl = math.hypot(nx, ny) or 1
            text(f"{SHORT[x]}幫{SHORT[DOWN[x]]}", f_xs, DIM, (mid[0] + nx / nl * 24, mid[1] + ny / nl * 24), "center")
        for kind, a, b, t0 in list(g.anims):
            p, q = edge_pts(a, b)
            t = (now - t0) / (0.9 if kind == "chip" else 0.5)
            if t > 1:
                g.anims.remove((kind, a, b, t0))
                continue
            if kind == "chip":                 # 晶片飛過去（減速 + 拖尾）
                e = 1 - (1 - t) ** 3
                for k in range(6, 0, -1):
                    glow(lerp(p, q, max(0, e - k * 0.035)), 12 - k, (255, 230, 120), 130 - k * 18)
                c = lerp(p, q, e)
                glow(c, 26, (255, 230, 120), 70)
                pygame.draw.rect(screen, (255, 230, 120), (c[0] - 12, c[1] - 12, 24, 24), border_radius=4)
            else:                              # 訊號：一道光掃過去
                pygame.draw.line(screen, (255, 255, 160), p, q, max(1, int(10 * (1 - t))))
                glow(lerp(p, q, min(1, t * 1.6)), 16, (255, 255, 180), 220 * (1 - t))

        for i, x in enumerate(ROOMS):
            R = g.rooms[x]
            bx, cy = POS[x]
            dx, wrong_a = 0, 0
            for kind, fx_x, ft, _col in g.fx:                     # 答錯：左右晃 + 紅圈
                if kind == "wrong" and fx_x == x and 0 <= now - ft < 0.5:
                    k = 1 - (now - ft) / 0.5
                    dx, wrong_a = math.sin((now - ft) * 55) * 12 * k, 220 * k
            cx = int(bx + dx)
            done = R.ready
            br = 0.5 + 0.5 * math.sin(now * 2.2 + i * 2.1)       # 呼吸光暈
            glow((cx, cy), 122 + 8 * br, COL[x], 30 + 30 * br + (50 if done else 0))
            pygame.draw.circle(screen, BG, (cx, cy), 108)
            pygame.draw.circle(screen, COL[x], (cx, cy), 108, 0 if done else 6)
            if wrong_a:
                glow((cx, cy), 112, (255, 60, 60), wrong_a, 8)
            shown[x] += (progress(R) - shown[x]) * min(1, dt * 5)   # 進度環慢慢長出來
            ring = pygame.Rect(0, 0, 252, 252)
            ring.center = (cx, cy)
            pygame.draw.circle(screen, LINE, (cx, cy), 126, 3)
            if shown[x] > 0.005:
                pygame.draw.arc(screen, (255, 255, 255), ring, math.pi / 2, math.pi / 2 + shown[x] * TAU, 6)
            if done:                                              # 完成：三顆光點繞圈
                for k in range(3):
                    ang = now * 1.8 + k * TAU / 3
                    glow((cx + 126 * math.cos(ang), cy - 126 * math.sin(ang)), 8, (255, 255, 255), 230)
            text(NAME[x], f_big, (255, 255, 255) if done else INK, (cx, cy - 18), "center")
            pips = [("晶片", R.chip_recv), ("第1站", R.st >= 1), ("第2站", R.st >= 2), ("密碼", R.ready)]
            for k, (lab, ok) in enumerate(pips):
                px = cx - 63 + k * 42
                rad = 9
                if ok:
                    pip_t.setdefault((x, k), now)
                    age = now - pip_t[(x, k)]
                    if age < 0.45:                                # 剛亮起：彈一下 + 擴散圈
                        rad = 9 + 8 * math.sin(age / 0.45 * math.pi)
                        glow((px, cy + 28), 9 + age * 70, (255, 255, 255), 220 * (1 - age / 0.45), 2)
                else:
                    pip_t.pop((x, k), None)
                pygame.draw.circle(screen, (255, 255, 255) if ok else LINE, (px, cy + 28), int(rad))
                text(lab, f_xs, DIM if not done else (240, 240, 240), (px, cy + 50), "center")
            if g.phase == "play" and g.warn and g.warn["target"] == x:     # 被鎖定：黃色準心縮小
                k = max(0.0, g.warn["until"] - now) / WARN
                glow((cx, cy), 120 + 60 * k, (255, 200, 80), 230, 5)
                text_fx(f"被鎖定！{max(0.0, g.warn['until'] - now):.1f}", f_sm, (255, 200, 80), (cx, cy + 150),
                        scale=1 + 0.08 * abs(math.sin(now * 10)))
            if g.phase == "play" and g.hint(x):
                text_fx("提示中", f_xs, (255, 210, 90), (cx, cy - 146), a=150 + 105 * math.sin(now * 5))
            if g.phase == "play" and R.attacked():                    # 被台下攻擊：紅色閃爍外圈 + 招式名
                glow((cx, cy), 132, (255, 60, 60), 120 + 100 * math.sin(now * 12), 6)
                left_a = max(0.0, R.att_until - now)
                tag = ATTACKS[R.att_kind][0] + ("" if R.att_kind == 5 else f" {left_a:.0f}s  快搖 iPad！")
                text_fx(tag, f_sm, (255, 110, 110), (cx, cy + 150), scale=1 + 0.05 * abs(math.sin(now * 8)))
            if g.phase == "unlock":
                pressed = not (g.missing >> i & 1)
                if pressed:
                    glow((cx, cy - 156), 30 + 6 * math.sin(now * 10), (255, 240, 120), 110)
                pygame.draw.circle(screen, (255, 240, 120) if pressed else (70, 70, 80), (cx, cy - 156), 20)

        for kind, fx_x, ft, col in g.fx:       # 光圈和閃光
            age = now - ft
            if kind in ("burst", "ping") and 0 <= age < 0.9:
                cx, cy = POS[fx_x]
                k = age / 0.9
                big = kind == "burst"
                glow((cx, cy), 110 + (100 if big else 50) * k, col, 230 * (1 - k), 5 if big else 3)
                if big:
                    rr = 112 + 150 * (1 - (1 - k) ** 2)
                    for j in range(16):
                        ang = j * TAU / 16 + ft
                        glow((cx + rr * math.cos(ang), cy + rr * math.sin(ang)), 6 * (1 - k) + 1, col, 255 * (1 - k))
            elif kind == "flash" and 0 <= age < 0.6:
                overlay((*col, int(110 * (1 - age / 0.6))))
        g.fx = [f for f in g.fx if now - f[2] < 1.0]

        # 事件紀錄：最新一筆從左邊滑進來、黃底慢慢退掉
        text("最近發生", f_sm, DIM, (30, 470))
        newest = g.events[-1] if g.events else None
        if newest != last_ev:
            last_ev, ev_t = newest, now
        for k, e in enumerate(g.events[::-1]):
            if k == 0:
                a = min(1, (now - ev_t) / 0.35)
                if now - ev_t < 1.5:
                    hl = pygame.Surface((470, 22), pygame.SRCALPHA)
                    hl.fill((255, 220, 120, int(70 * (1 - (now - ev_t) / 1.5))))
                    screen.blit(hl, (24, 500))
                text_fx(e, f_xs, INK, (30 - 60 * (1 - a) ** 2, 500), "topleft", a=255 * a)
            else:
                text(e, f_xs, DIM, (30, 500 + k * 24))

        if g.phase == "play" and g.banner and now - g.banner[2] < 2.8:     # 攻擊 / 擋下的大字
            age = now - g.banner[2]
            sc = 0.4 + 0.6 * ease_back(min(1, age / 0.4))
            a = 255 if age < 2.2 else 255 * (2.8 - age) / 0.6
            band = pygame.Surface((W, 76), pygame.SRCALPHA)
            band.fill((20, 0, 0, int(min(200, a))))
            screen.blit(band, (0, 112))
            text_fx(g.banner[0], f_big, g.banner[1], (W // 2, 150), scale=sc, a=a)
        if g.phase == "play":
            draw_hacker_panel(now)

        if g.phase == "lobby":
            overlay((0, 0, 0, 190))
            title = "校園系統被駭了！"
            if rng.random() < 0.12:            # 故障感：偶爾紅藍錯位
                text_fx(title, f_huge, (0, 220, 255), (W // 2 + rng.randint(-9, 9), 200 + rng.randint(-3, 3)), a=170)
                text_fx(title, f_huge, (255, 0, 80), (W // 2 + rng.randint(-9, 9), 200), a=170)
            text_fx(title, f_huge, (255, 110, 110), (W // 2, 200), a=255 if rng.random() > 0.04 else 90)
            sy = int((now * 160) % H)
            pygame.draw.line(screen, (90, 40, 50), (0, sy), (W, sy), 2)
            lines = ["你們各在一個校區。先看平板上你是哪個校區，把你缺的東西喊給對方聽。",
                     "注意：你的開關控制的是「下一個」校區。",
                     "三個校區都修好，最後聽倒數一起按解鎖。"]
            for k, l in enumerate(lines):
                text(l, f_mid, INK, (W // 2, 320 + k * 44), "center")
            text_fx("主持人按空白鍵開始", f_big, (255, 220, 120), (W // 2, 520), a=150 + 105 * math.sin(now * 3.5))
            draw_hacker_panel(now)
        elif g.phase == "unlock":
            if g.win_open:
                frac = max(0.0, min(1.0, (g.deadline - now) / P["unlock_window"]))
                border_glow((255, 240, 120), 40 + 50 * (0.5 + 0.5 * math.sin(now * 10)))
                text_fx(f"解鎖窗口：{max(0, g.deadline - now):.1f} 秒", f_title, (255, 240, 120), (W // 2, 120),
                        scale=1 + 0.05 * abs(math.sin(now * 8)))
                bar = pygame.Rect(W // 2 - 220, 148, 440, 10)
                pygame.draw.rect(screen, LINE, bar, border_radius=5)
                pygame.draw.rect(screen, (255, int(60 + 180 * frac), int(120 * frac)),
                                 (bar.x, bar.y, int(bar.w * frac), bar.h), border_radius=5)
            else:
                text_fx("準備下一次解鎖…", f_title, (255, 240, 120), (W // 2, 120), a=140 + 115 * math.sin(now * 6))
        elif g.phase == "lose":
            overlay((40, 0, 0, 170))
            age = now - (g.t_end or now)
            sc = 0.3 + 0.7 * ease_back(min(1, age / 0.6))
            text_fx("時間到！台下駭客獲勝", f_huge, (255, 90, 90), (W // 2, 300), scale=max(0.05, sc))
            text(f"台下打中 {sum(g.hits.values())} 次｜資安中心擋下 {g.blocked} 次", f_big, INK, (W // 2, 400), "center")
            text("空白鍵：下一局", f_mid, DIM, (W // 2, 470), "center")
        elif g.phase == "win":
            overlay((0, 0, 0, 150))
            for c in confetti:
                c[0] += c[2] * dt
                c[1] += c[3] * dt
                c[5] += c[6] * dt
                if c[1] > H + 20:
                    c[0], c[1] = rng.uniform(0, W), -20
                pygame.draw.rect(screen, c[4], (c[0], c[1], 2 + 10 * abs(math.cos(c[5])), 6))
            panel = pygame.Surface((620, 270), pygame.SRCALPHA)   # 深色底板，字才不會壓在台南校區上
            pygame.draw.rect(panel, (8, 12, 24, 215), panel.get_rect(), border_radius=24)
            screen.blit(panel, panel.get_rect(center=(W // 2, 380)))
            age = now - (g.t_end or now)
            sc = 0.3 + 0.7 * ease_back(min(1, age / 0.6))
            text_fx("逃脫成功！", f_huge, (120, 255, 160), (W // 2, 300), scale=max(0.05, sc))
            t = g.elapsed()
            text(f"用時 {int(t // 60)} 分 {int(t % 60)} 秒｜被打中 {sum(g.hits.values())} 次、擋下 {g.blocked} 次",
                 f_big, INK, (W // 2, 400), "center")
            text("空白鍵：下一局", f_mid, DIM, (W // 2, 470), "center")
        text("空白鍵 開始｜1 2 3 提示｜S 防火牆｜R 大廳｜F 全螢幕", f_xs, DIM, (30, H - 30))
        pygame.display.flip()
        if os.environ.get("SHOT") and pygame.time.get_ticks() % 1000 < 20:
            pygame.image.save(screen, os.environ["SHOT"].replace("%d", str(int(now))))     # 測試用截圖
        dt = min(0.1, clock.tick(60) / 1000)
    pygame.quit()


if __name__ == "__main__":
    main()
