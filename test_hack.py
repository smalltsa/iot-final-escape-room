"""台下駭客的測試。

1) 邏輯單元測試（不用開任何程式）：python test_hack.py unit
   直接操作 core.Game：鎖定 → 預警 → 防火牆擋下 / 打中、搖晃對不上編號不能解除、防止圍毆、時間到駭客勝。
2) 整合測試（走完整條 IoTtalk 路徑）：python test_hack.py live
   要先開：假 IoTtalk、relay.py、core.py（AUTOSTART=1，建議 HACK_QUIET=2 HACK_COOLDOWN=6 HACK_WARN=2）
   本程式扮演台下手機（POST /hub/tap）和三台 iPad（IoTtalk 裝置），確認：
   集氣 → Hack-I → Join_Hack → Attack-O → 鎖定 → 打中 → iPad 畫面收到攻擊 → 舊編號搖不掉 → 對的編號搖掉，
   以及剛被打過的校區下一次不會被鎖定。
"""
import json, os, sys, time

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)


class FakeLink:
    def __init__(self):
        self.sent = []

    def push(self, idf, data):
        self.sent.append((idf, data))


def unit():
    import core, wiring
    g = core.Game(FakeLink())
    g.new_round()
    now = time.time()
    g.cool_until = now - 1                       # 跳過開局保護
    assert g.can_attack(), "開局保護結束後應該可以攻擊"
    g.push_rules()
    hr = [x for x in g.link.sent if x[0] == "HackRule-I"][-1][1]
    assert wiring.hack_join([g.r, 11, 1, 1], hr) == [g.r, 11, 1, 1, 1], "join 應允許鎖定陽明"

    # 鎖定陽明 → 預警中按防火牆 → 擋下
    g.on_attack([g.r, 11, 1, 1, 1])
    assert g.warn and g.warn["target"] == "B"
    assert not g.can_attack(), "預警中不能再鎖定"
    g.press_shield()
    assert g.warn is None and g.shields == core.SHIELDS - 1 and g.blocked == 1
    assert not g.rooms["B"].attacked(), "被擋下就不該打中"
    print("ok  防火牆在預警內擋下")

    # 剛被打過（鎖定過）的陽明休息：join 不允許再鎖定陽明
    g.cool_until = time.time() - 1
    g.push_rules()
    hr = [x for x in g.link.sent if x[0] == "HackRule-I"][-1][1]
    assert wiring.hack_join([g.r, 12, 2, 1], hr) is None, "陽明剛被鎖定過，應該休息"
    assert wiring.hack_join([g.r, 12, 2, 0], hr) is not None, "交大應該可以被鎖定"
    print("ok  防止圍毆：剛被鎖定的校區休息一次")

    # 鎖定交大 → 沒擋 → 預警時間到打中
    g.on_attack([g.r, 12, 2, 0, 1])
    g.warn["until"] = time.time() - 0.01
    g.tick()
    A = g.rooms["A"]
    assert A.attacked() and A.att_kind == 2 and A.att_id == 12, "預警時間到應該打中"
    rule = g.rule("A")
    assert rule[10] == 12
    # 搖晃：舊編號不能解除，對的編號可以
    assert wiring.room_join([g.r, 1, 6, 99, 0], rule)[2] == 0, "編號不對不能解除"
    res = wiring.room_join([g.r, 1, 6, 12, 0], rule)
    assert res == [g.r, 1, 6, 12]
    g.on_result("A", res)
    assert not A.attacked(), "搖對了應該解除"
    print("ok  打中 → 舊編號搖不掉 → 對的編號搖掉")

    # 重複的 Attack-O（IoTtalk 因規則更新重算舊輸入）只算一次
    n = g.n_attacks
    g.cool_until = time.time() - 1
    g.on_attack([g.r, 12, 2, 0, 1])
    assert g.n_attacks == n and g.warn is None, "同一個攻擊編號不能算兩次"
    print("ok  重複的攻擊結果只算一次")

    # 次數上限
    g.n_attacks = core.MAX_ATTACKS
    assert not g.can_attack()
    print("ok  一局攻擊次數上限")

    # 時間到 → 駭客勝
    g.t0 = time.time() - core.P["time_limit"] - 1
    g.tick()
    assert g.phase == "lose", g.phase
    print("ok  時間到，台下駭客獲勝")

    # 原本的三關判定沒有被影響（room_join 舊動作）
    g2 = core.Game(FakeLink())
    g2.new_round()
    rule = g2.rule("A")
    assert wiring.room_join([g2.r, 1, 1, core.P["chip_ok"]["A"], 0], rule)[2] == 1
    print("ok  原本的晶片判定照常")

    # 鎖定中按 R 回大廳：鎖定取消，大廳裡不會「打中」
    g3 = core.Game(FakeLink())
    g3.new_round()
    g3.cool_until = time.time() - 1
    g3.on_attack([g3.r, 5, 1, 0, 1])
    g3.to_lobby()
    g3.tick()
    assert g3.warn is None and not any(R.att_kind for R in g3.rooms.values()) and g3.last_attack is None
    print("ok  鎖定中回大廳會取消攻擊")

    # 同一秒內連開兩局，局號不能一樣
    r1 = g3.r
    g3.new_round()
    assert g3.r != r1, (r1, g3.r)
    print("ok  連開兩局局號不同")
    print("\n=== 單元測試全部通過 ===")


def live():
    os.environ.setdefault("IOTTALK", "http://127.0.0.1:9998")
    import autoplay
    autoplay.EP = os.environ["IOTTALK"]
    relay = os.environ.get("RELAY", "http://127.0.0.1:8010")
    bots = {x: autoplay.Bot(x) for x in "ABC"}
    for x in "ABC":
        bots[x].wait(lambda v: v["phase"] == "play", "開始")
    print("遊戲開始")
    s = requests.Session()

    def mob(cid, target, n):
        return s.post(f"{relay}/hub/tap", json={"cid": cid, "target": target, "n": n}).json()

    def charge(target, timeout=40, prev=None):
        """三支手機一直點 target，直到某個校區被鎖定，回傳被鎖定的校區。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            for c in ("p1", "p2", "p3"):
                st = mob(c, target, 6)
            if st.get("warn") and st["warn"]["hseq"] != prev:      # 要是「新的」鎖定（relay 的狀態可能還是上一次的）
                return st["warn"]["target"], st
            time.sleep(0.5)
        raise RuntimeError(f"集氣 {timeout} 秒還沒鎖定：{st}")

    # 第一次：全班點陽明
    tgt, st = charge("B")
    assert tgt == "B", tgt
    print(f"鎖定 {tgt}（{st['warn']['name']}），等預警結束…")
    v = bots["B"].wait(lambda v: v.get("warned"), "陽明 iPad 收到被鎖定", timeout=5)
    v = bots["B"].wait(lambda v: v["attack"]["kind"] > 0, "陽明 iPad 收到攻擊", timeout=15)
    aid = v["attack"]["id"]
    print(f"陽明中招：{v['attack']['name']}（編號 {aid}）")
    if v["attack"]["kind"] != 5:
        bots["B"].act(6, aid + 1)                                  # 編號不對
        assert bots["B"].view()["attack"]["kind"] > 0, "錯的編號不該解除"
        print("錯的攻擊編號搖不掉 ✓")
        bots["B"].act(6, aid)
        v = bots["B"].wait(lambda v: v["attack"]["kind"] == 0, "搖掉攻擊", timeout=5)
        print("對的編號搖掉了 ✓  訊息：" + v["msg"])

    # 第二次：全班還是點陽明，但陽明剛被鎖定過要休息 → 應該鎖定別的校區
    tgt2, st = charge("B", prev=aid)
    assert tgt2 != "B", "陽明剛被鎖定過，不該連續被打"
    print(f"第二次鎖定 {tgt2}（陽明休息中）✓")
    st = s.get(f"{relay}/hub/state").json()
    print(f"\n=== 整合測試通過：打中 {st['hits']}，台下 {st['players']} 人在線 ===")


if __name__ == "__main__":
    {"unit": unit, "live": live}[sys.argv[1] if len(sys.argv) > 1 else "unit"]()
