"""本機假 IoTtalk —— 只用來在電腦上開發、測試。

實作課程 csmapi 的同一套 HTTP 介面（和 Dummy/csmapi.py、js/csmapi.js 一樣）：
  POST   /<mac>          註冊   body {"profile": {...}}  → {"d_name", "password"}
  PUT    /<mac>/<df>     push   body {"data": [...]}
  GET    /<mac>/<df>     pull   → {"samples": [[timestamp, data]]}
  DELETE /<mac>          註銷
連線與 join 照 wiring.py（= GUI 上的線）。另外：
  /web/...   提供 iPad 網頁（web 資料夾）
  /tree      狀態頁：每條線最後一次的輸入輸出（像簡化版的 GUI）
正式 demo 換成 class.iottalk.tw：iPad 網頁加 ?server=https://class.iottalk.tw ，pygame 設 IOTTALK 環境變數。
用法：python mock_iottalk.py [port]   （預設 9999）
"""
import html, json, mimetypes, os, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import wiring

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
lock = threading.Lock()
mac2dm = {}       # mac -> dm_name
latest = {}       # (dm, df) -> [timestamp, data]
fired = {}        # link name -> (time, inputs, output)
events = []       # 最近的事件（/tree 顯示）


def ts():
    return time.strftime("%Y-%m-%d %H:%M:%S.") + f"{time.time() % 1:.6f}"[2:]


def note(s):
    events.append(time.strftime("%H:%M:%S ") + s)
    del events[:-60]


def fire(dm, df):
    """某個 IDF 有新資料 → 重算所有用到它的線（輸入都到齊才算，和 IoTtalk 一樣）。"""
    for L in wiring.LINKS:
        if (dm, df) not in L["ins"]:
            continue
        vals = [latest.get(k) for k in L["ins"]]
        if any(v is None for v in vals):
            continue
        args = [v[1] for v in vals]
        try:
            out = L["fn"](*args) if L["fn"] else args[0]
        except Exception as e:  # join 寫錯時不要讓伺服器掛掉
            note(f"{L['name']} 錯誤：{e!r}  輸入={args}")
            continue
        fired[L["name"]] = (time.strftime("%H:%M:%S"), args, out)
        if out is None:
            continue
        if not isinstance(out, list):
            out = [out]
        for k in L["outs"]:
            latest[k] = [ts(), out]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _parts(self):
        p = [p for p in self.path.split("?")[0].split("/") if p]
        return p[1:] if p[:1] == ["api"] else p      # 網頁一律打 /api/...（和 relay.py 相同）

    def do_OPTIONS(self):
        self._send(200, "")

    def do_GET(self):
        p = self._parts()
        if not p:
            return self._redirect("/web/index.html")
        if p[0] == "web":
            f = os.path.normpath(os.path.join(WEB, *p[1:]))
            if not f.startswith(WEB) or not os.path.isfile(f):
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(f)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript") or ctype.endswith("json"):
                ctype += "; charset=utf-8"
            return self._send(200, open(f, "rb").read(), ctype)
        if p[0] == "tree":
            return self._send(200, tree_page(), "text/html; charset=utf-8")
        if len(p) == 2:
            with lock:
                dm = mac2dm.get(p[0])
                if dm is None:
                    return self._send(404, {"error": "device not registered"})
                s = latest.get((dm, p[1]))
            return self._send(200, {"samples": [s] if s else []})
        self._send(404, {"error": "bad path"})

    def _redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.end_headers()

    def do_POST(self):
        p = self._parts()
        if len(p) != 1:
            return self._send(404, {"error": "bad path"})
        prof = self._body().get("profile", {})
        dm = prof.get("dm_name")
        with lock:
            mac2dm[p[0]] = dm
        note(f"註冊 {dm}（{prof.get('d_name')}）")
        self._send(200, {"d_name": prof.get("d_name") or dm, "password": uuid.uuid4().hex})

    def do_PUT(self):
        p = self._parts()
        if len(p) != 2:
            return self._send(404, {"error": "bad path"})
        data = self._body().get("data")
        with lock:
            dm = mac2dm.get(p[0])
            if dm is None:
                return self._send(404, {"error": "device not registered"})
            latest[(dm, p[1])] = [ts(), data]
            fire(dm, p[1])
        self._send(200, {"ok": True})

    def do_DELETE(self):
        p = self._parts()
        with lock:
            dm = mac2dm.pop(p[0], None) if p else None
        note(f"註銷 {dm}")
        self._send(200, {"ok": True})


def short(v, n=140):
    s = json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def tree_page():
    with lock:
        rows = []
        for L in wiring.LINKS:
            t, a, o = fired.get(L["name"], ("—", None, None))
            ins = "<br>".join(f"{d}.{f}" for d, f in L["ins"])
            outs = "<br>".join(f"{d}.{f}" for d, f in L["outs"])
            rows.append(f"<tr><td>{html.escape(L['name'])}</td><td>{ins}</td><td>{outs}</td><td>{t}</td>"
                        f"<td><code>{html.escape(short(a))}</code></td><td><code>{html.escape(short(o))}</code></td></tr>")
        devs = ", ".join(sorted(set(mac2dm.values()))) or "（無）"
        ev = "<br>".join(html.escape(e) for e in events[-15:][::-1])
    return f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=1>
<title>假 IoTtalk 狀態</title><style>body{{font:14px 'Microsoft JhengHei',sans-serif;margin:16px}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 8px;vertical-align:top}}code{{font-size:12px}}</style>
<h2>本機假 IoTtalk（開發用）</h2><p>已註冊裝置：{devs}</p>
<table><tr><th>連線 / join</th><th>輸入</th><th>輸出</th><th>最後觸發</th><th>最後輸入</th><th>最後輸出</th></tr>{''.join(rows)}</table>
<h3>事件</h3><p>{ev}</p>"""


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9999
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    print(f"假 IoTtalk 啟動：http://127.0.0.1:{port}   狀態頁 /tree   iPad 頁 /web/campus.html?room=A", flush=True)
    srv.serve_forever()
