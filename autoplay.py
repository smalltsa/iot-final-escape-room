"""自動測試：用程式扮演三個校區（和 iPad 網頁一樣的 IoTtalk 訊息），從頭玩到逃脫成功。
會故意做錯幾步（送錯晶片、訊號打歪、答錯），確認 join 判定與畫面回饋都正確。
用法：先開 mock_iottalk.py 和 core.py，主持人按空白鍵開始後執行  python autoplay.py
（或加 --start：本程式不按鍵，等 core 進入 play）
"""
import json, os, sys, threading, time
import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
P = json.load(open(os.path.join(ROOT, "web", "puzzle.json"), encoding="utf-8"))
EP = os.environ.get("IOTTALK", "http://127.0.0.1:9999").rstrip("/")
log_lock = threading.Lock()


def say(x, s):
    with log_lock:
        print(f"[{time.strftime('%H:%M:%S')}] {P['short'][x]}: {s}", flush=True)


class Bot:
    def __init__(self, x):
        self.x, self.s, self.mac = x, requests.Session(), f"nycu_escape_{x}"
        prof = {"d_name": f"Campus{x}", "dm_name": f"Campus{x}", "u_name": "yb", "is_sim": False,
                "df_list": ["Action-I", "Unlock-I", "View-O"]}
        self.pw = self.s.post(f"{EP}/{self.mac}", json={"profile": prof}).json()["password"]
        self.v, self.ts, self.seq, self.r = None, None, 0, 0

    def push(self, df, data):
        self.s.put(f"{EP}/{self.mac}/{df}", json={"data": data}, headers={"password-key": self.pw})

    def view(self):
        smp = self.s.get(f"{EP}/{self.mac}/View-O", headers={"password-key": self.pw}).json()["samples"]
        if smp and smp[0][0] != self.ts:
            self.ts = smp[0][0]
            self.v = json.loads(smp[0][1][0])
            if self.v["r"] != self.r:
                self.r, self.seq = self.v["r"], self.v["ack"]
                self.push("Unlock-I", [self.r, 0, 0])
        return self.v

    def act(self, op, a=0, b=0, timeout=5):
        """送出動作並等到 ack，回傳回饋訊息。"""
        self.seq += 1
        data = [self.r, self.seq, op, a, b]
        self.push("Action-I", data)
        t0, last = time.time(), time.time()
        while time.time() - t0 < timeout:
            v = self.view()
            if v and v["ack"] >= self.seq:
                return v["msg"]
            if time.time() - last > 1:
                self.push("Action-I", data)
                last = time.time()
            time.sleep(0.05)
        raise RuntimeError(f"{self.x} 動作 {data} 沒有回應")

    def wait(self, cond, what, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            v = self.view()
            if v and cond(v):
                return v
            time.sleep(0.05)
        raise RuntimeError(f"{self.x} 等不到：{what}")


def play(bots, wrong=True):
    A = bots
    for x in "ABC":
        A[x].wait(lambda v: v["phase"] == "play", "開始")
    t0 = time.time()
    # 第 1 關：送晶片（交大先故意送錯一次）
    for x in "ABC":
        ok = P["chip_ok"][x]
        if wrong and x == "A":
            say(x, "送錯晶片 → " + A[x].act(1, (ok + 1) % 4))
        say(x, "送晶片 → " + A[x].act(1, ok))
    for x in "ABC":
        A[x].wait(lambda v: v["chip_recv"], "收到晶片")
    # 第 2 關：上游控制下游的訊號，下游確認
    for st in range(2):
        for x in "ABC":
            u = P["helped_by"][x]
            cell = P["targets"][x][st]
            if wrong and x == "B" and st == 0:
                say(u, f"訊號打歪 → " + A[u].act(2, 1 - cell // 2, cell % 2))
                v = A[x].wait(lambda v: v["beam_cell"] >= 0, "訊號落點")
                say(x, "接通（不是目標）→ " + A[x].act(3, v["beam_id"]))
            say(u, f"送訊號到 {P['short'][x]} {P['cell_names'][cell]} → " + A[u].act(2, cell // 2, cell % 2))
            v = A[x].wait(lambda v, c=cell: v["beam_cell"] == c, "訊號到目標")
            say(x, "接通 → " + A[x].act(3, v["beam_id"]))
    # 第 3 關：答題（台南先答錯一次）
    for x in "ABC":
        A[x].wait(lambda v: v["log_open"], "日誌解鎖")
        if wrong and x == "C":
            say(x, "答錯 → " + A[x].act(4, (P["answer"][x] + 1) % 4))
        say(x, "答題 → " + A[x].act(4, P["answer"][x]))
    # 結局：第一次窗口只有兩人按（應失敗），第二次三人都按
    v = A["A"].wait(lambda v: v["phase"] == "unlock" and v["win"]["open"], "解鎖窗口")
    w = v["win"]["w"]
    if wrong:
        for x in "AB":
            A[x].push("Unlock-I", [A[x].r, w, 1])
        say("A", f"窗口 #{w} 只有交大、陽明按")
        A["A"].wait(lambda v: v["win"]["w"] > w and v["win"]["open"], "下一個窗口", timeout=15)
        w = A["A"].v["win"]["w"]
    for x in "ABC":
        A[x].push("Unlock-I", [A[x].r, w, 1])
    say("A", f"窗口 #{w} 三人都按")
    v = A["A"].wait(lambda v: v["phase"] == "win", "逃脫成功", timeout=10)
    print(f"\n=== 逃脫成功：遊戲內用時 {v['elapsed']} 秒（自動測試實際 {time.time() - t0:.1f} 秒）===", flush=True)


if __name__ == "__main__":
    bots = {x: Bot(x) for x in "ABC"}
    play(bots, wrong="--clean" not in sys.argv)
