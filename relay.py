"""筆電上的小伺服器：手機和 iPad 都只連這一台（同一個網址，方便開 tunnel，也沒有跨網域問題）。

  /h  或 /web/hacker.html   台下手機的駭客頁（投影上的 QR code 指到這裡）
  /web/campus.html?room=A   iPad 校區頁
  /api/...                  原封不動轉送到 IoTtalk（本機假 IoTtalk 或 class.iottalk.tw）
  /hub/tap  /hub/state      台下手機送點擊、拿狀態（只到這台筆電，不會每支手機都變成 IoTtalk 裝置）

另外它本身是一個 IoTtalk 裝置「Hackers」：把全班的點擊集滿氣後，送一筆 Hack-I 進 IoTtalk，
由 join（wiring.hack_join）判斷打不打得中，結果送到 CampusCore。
用法：python relay.py [port]        （預設 8000；IOTTALK 環境變數 = IoTtalk 位址，預設 http://127.0.0.1:9999）
"""
import json, mimetypes, os, random, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
IOTTALK = os.environ.get("IOTTALK", "http://127.0.0.1:9999").rstrip("/")
MAC = os.environ.get("HACKER_ID", "nycu_escape_hackers")

KINDS = {1: "畫面倒轉", 2: "雜訊干擾", 3: "禁言", 5: "偷時間"}
KIND_WEIGHT = {1: 3, 2: 3, 3: 2, 5: 1}      # 偷時間是比較少出現的大招
TARGETS = "ABC"
MAX_TAPS_PER_SEC = 6           # 一支手機每秒最多算 6 下（狂點有用，但擋連點程式）
ACTIVE_SEC = 10                # 最近 10 秒有送過點擊的手機才算「在線上」


def threshold(n_active):
    """集滿一次氣要幾下：人越多門檻越高。每人平均每秒點 2–3 下，約 8–10 秒集滿。"""
    return max(30, 20 * n_active)


class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.energy = 0
        self.ballot = {}            # cid -> 這一輪投給哪個校區（每人一票，以最後一次為準）
        self.kind = self._pick()
        self.clients = {}           # cid -> 上次送點擊的時間
        self.view = {}              # 從 IoTtalk 收到的 HackView（局號、冷卻、鎖定、防火牆、上一次攻擊）
        self.hseq = 0
        self.pending = None         # 已送出、還沒看到 pygame 確認的攻擊編號
        self.pending_t = 0
        self.ok, self.err = False, ""

    def _pick(self):
        ks = list(KIND_WEIGHT)
        return random.choices(ks, weights=[KIND_WEIGHT[k] for k in ks])[0]

    def votes(self):
        v = {t: 0 for t in TARGETS}
        for t in self.ballot.values():
            v[t] += 1
        return v

    def tap(self, cid, target, n):
        now = time.time()
        with self.lock:
            last = self.clients.get(cid, now - 1)
            budget = int(MAX_TAPS_PER_SEC * min(3, max(0.25, now - last))) + 2
            self.clients[cid] = now
            if self.view.get("phase") == "play" and target in TARGETS:
                self.ballot[cid] = target
                try:
                    n = int(n or 0)
                except (TypeError, ValueError):
                    n = 0
                self.energy += max(0, min(n, budget))
            return self.state_locked(cid)

    def active(self):
        now = time.time()
        return sum(1 for t in self.clients.values() if now - t < ACTIVE_SEC)

    def state_locked(self, cid=None):
        need = threshold(self.active())
        v = self.view
        return dict(phase=v.get("phase", "lobby"), cd=v.get("cd", 0), can=v.get("can", 0),
                    eligible=v.get("eligible", 7), shields=v.get("shields", 3), left=v.get("left", 0),
                    left_attacks=v.get("left_attacks", 0), warn=v.get("warn"), last=v.get("last"),
                    attacks=v.get("attacks", {}), hits=v.get("hits", {}), blocked=v.get("blocked", 0),
                    energy=min(self.energy, need), need=need, votes=self.votes(), my=self.ballot.get(cid),
                    kind=self.kind, kind_name=KINDS[self.kind], players=self.active())

    def state(self, cid=None):
        with self.lock:
            return self.state_locked(cid)

    def _choose(self, eligible):
        votes = self.votes()
        ok = [t for i, t in enumerate(TARGETS) if eligible >> i & 1]
        if not ok:
            return None
        top = max(votes[t] for t in ok)
        return random.choice([t for t in ok if votes[t] == top])

    # ---- IoTtalk 裝置 Hackers
    def run(self):
        s = requests.Session()
        pw, last_ts = None, None
        while True:
            try:
                if not self.ok:
                    prof = {"d_name": "Hackers", "dm_name": "Hackers", "u_name": "yb", "is_sim": False,
                            "df_list": ["Hack-I", "HackView-O"]}
                    r = s.post(f"{IOTTALK}/{MAC}", json={"profile": prof}, timeout=5)
                    r.raise_for_status()
                    pw, last_ts, self.ok = r.json().get("password"), None, True
                r = s.get(f"{IOTTALK}/{MAC}/HackView-O", headers={"password-key": pw}, timeout=5)
                if r.status_code == 404:
                    self.ok = False
                    continue
                smp = r.json().get("samples") or []
                if smp and smp[0][0] != last_ts:
                    last_ts = smp[0][0]
                    v = json.loads(smp[0][1][0])
                    with self.lock:
                        if v.get("r") != self.view.get("r") or v.get("phase") != "play":   # 新的一局 / 不在遊戲中：氣歸零
                            self.energy, self.ballot, self.pending = 0, {}, None
                        self.view = v
                        seen = {(v.get("warn") or {}).get("hseq"), (v.get("last") or {}).get("hseq")}
                        if self.pending in seen:                   # pygame 已經收到這次鎖定
                            self.pending = None
                fire = None
                with self.lock:
                    v = self.view
                    if self.pending and time.time() - self.pending_t > 3:
                        self.pending = None                        # 3 秒沒確認（被 join 擋掉），放掉，下一次重來
                    if (v.get("phase") == "play" and v.get("can") and not self.pending
                            and self.energy >= threshold(self.active())):
                        target = self._choose(v.get("eligible", 0))
                        if target:
                            self.hseq = max(self.hseq + 1, int(time.time() * 10) % 100000000)
                            fire = [v["r"], self.hseq, self.kind, TARGETS.index(target)]
                            self.pending, self.pending_t = self.hseq, time.time()
                            self.energy, self.ballot, self.kind = 0, {}, self._pick()
                if fire:
                    s.put(f"{IOTTALK}/{MAC}/Hack-I", json={"data": fire},
                          headers={"password-key": pw}, timeout=5).raise_for_status()
                    print(f"[{time.strftime('%H:%M:%S')}] 送出鎖定 {fire}", flush=True)
                self.err = ""
                time.sleep(0.3)
            except Exception as e:
                self.ok, self.err = False, str(e)[:80]
                time.sleep(1)


hub = Hub()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _proxy(self, method):
        """/api/... → IoTtalk，照原樣轉送（同源，iPad Safari 不會遇到跨網域限制）。"""
        path = self.path[len("/api"):] or "/"
        headers = {k: v for k, v in self.headers.items() if k.lower() in ("content-type", "password-key")}
        try:
            r = requests.request(method, IOTTALK + path, data=self._body() or None, headers=headers, timeout=8)
            self._send(r.status_code, r.content, r.headers.get("Content-Type", "application/json"))
        except Exception as e:
            self._send(502, {"error": f"IoTtalk 連不上：{e}"})

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/api/"):
            return self._proxy("GET")
        if path in ("/", "/h", "/hack"):
            path = "/web/hacker.html" if path != "/" else "/web/index.html"
        if path == "/hub/state":
            cid = self.path.split("cid=")[-1][:40] if "cid=" in self.path else None
            return self._send(200, hub.state(cid))
        if path.startswith("/web/"):
            f = os.path.normpath(os.path.join(WEB, *path[5:].split("/")))
            if not f.startswith(WEB) or not os.path.isfile(f):
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(f)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
                ctype += "; charset=utf-8"
            return self._send(200, open(f, "rb").read(), ctype)
        self._send(404, {"error": "bad path"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path.startswith("/api/"):
            return self._proxy("POST")
        if path == "/hub/tap":
            try:
                b = json.loads(self._body() or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            cid = str(b.get("cid", ""))[:40] or self.client_address[0]
            return self._send(200, hub.tap(cid, b.get("target"), b.get("n", 0)))
        self._send(404, {"error": "bad path"})

    def do_PUT(self):
        if self.path.startswith("/api/"):
            return self._proxy("PUT")
        self._send(404, {"error": "bad path"})

    def do_DELETE(self):
        if self.path.startswith("/api/"):
            return self._proxy("DELETE")
        self._send(404, {"error": "bad path"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    threading.Thread(target=hub.run, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    print(f"relay 啟動：http://127.0.0.1:{port}   駭客頁 /h   iPad /web/campus.html?room=A   IoTtalk={IOTTALK}",
          flush=True)
    srv.serve_forever()
