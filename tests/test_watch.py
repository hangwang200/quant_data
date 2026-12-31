"""关注看板与公司笔记：打分口径、部分更新、检索。"""
import datetime as dt

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import config, user_store
from backend.watch_board import biz_scores, fair_value, peer_multiple, self_percentile

D = dt.date


@pytest.fixture()
def client(synth_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DB_PATH", tmp_path / "user.db")
    from backend.api.main import app
    return TestClient(app)


def _annual(code, roe, gm, profit, ocf, n=5):
    return [dict(code=code, report_date=D(2025 - i, 12, 31), roe=roe, gross_margin=gm, net_profit=profit, op_cash_net=ocf)
            for i in range(n)]


def test_biz_scores_ranking_and_exclusions():
    a = pd.DataFrame(_annual("good", 25, 60, 10, 12) + _annual("mid", 10, 30, 10, 8) + _annual("loss", -5, 10, -10, 5)
                     + _annual("bank", 12, 99, 10, 500) + _annual("new", 30, 70, 10, 10, n=2))
    ind = pd.Series({"good": "食品制造业", "mid": "医药制造业", "loss": "零售业", "bank": "货币金融服务", "new": "零售业"})
    s = biz_scores(a, ind)
    assert s.biz_auto["good"] == 100
    assert s.biz_auto["good"] > s.biz_auto["mid"] > s.biz_auto["loss"]
    # 五年合计亏损：现金流比率为正除负，必须排最低而不是被忽略
    assert s.cash_rank["loss"] == s.cash_rank.min()
    # 金融业不看毛利率和现金流；年报不足 3 份不打分
    assert np.isnan(s.gm_rank["bank"]) and np.isnan(s.cash_rank["bank"]) and s.biz_auto["bank"] > 0
    assert np.isnan(s.biz_auto["new"])
    # 只剩一项有数据时不打分
    only_gm = pd.DataFrame(_annual("x", np.nan, 60, np.nan, np.nan) + _annual("y", 10, 30, 10, 8))
    assert np.isnan(biz_scores(only_gm, pd.Series({"x": "零售业", "y": "零售业"})).biz_auto["x"])


def test_self_percentile_per_metric():
    days = pd.bdate_range("2020-01-01", periods=1000)
    h = pd.DataFrame({"date": days, "pe_ttm": np.r_[np.full(500, 1000.0), np.arange(1.0, 501)], "pb": np.arange(1000.0, 0, -1)})
    assert self_percentile(h, days[0].date(), "pe_ttm") == pytest.approx(49.9)
    assert self_percentile(h, days[500].date(), "pe_ttm") == pytest.approx(99.8)
    assert self_percentile(h, days[900].date(), "pe_ttm") is None  # 不足一年
    h.loc[999, "pe_ttm"] = np.nan  # 转亏：PE 无效，PB 不受影响（当前为最低）
    assert self_percentile(h, days[0].date(), "pe_ttm") is None
    assert self_percentile(h, days[0].date(), "pb") == 0


def _snap(rows):
    df = pd.DataFrame(rows, columns=["industry", "pe_ttm", "pb", "float_mv"])
    df["sector"] = None
    return df


def test_peer_multiple_is_cap_weighted_and_falls_back():
    # 行业整体 PE = 总市值 ÷ 总利润：大公司 100 亿 / PE 10，小公司各 1 亿 / PE 100 → 约 10.9，而中位数是 100
    rows = [("水泥", 10, 1, 100)] + [("水泥", 100, 5, 1)] * 9 + [("水泥", -5, 1, 50)]
    m, group, n = peer_multiple(_snap(rows), "pe_ttm", "水泥")
    assert (group, n) == ("水泥", 10) and m == pytest.approx(109 / 10.09)
    m, group, n = peer_multiple(_snap(rows[:5] + [("其他", 20, 2, 10)] * 6), "pe_ttm", "水泥")
    assert group == "全市场" and n == 11  # 同行业不足 10 家


def test_fair_value_parts():
    days = pd.bdate_range("2020-01-01", periods=300)
    h = pd.DataFrame({"date": days, "close": 10.0, "pe_ttm": np.linspace(10, 29.9, 300), "pb": np.linspace(1, 2.99, 300)})
    h.loc[299, ["pe_ttm", "pb"]] = [20.0, 2.0]  # 现价 10：每股收益 0.5，每股净资产 5
    snap = _snap([("x", 40, 4, 1)] * 10)
    f = fair_value(h, days[0].date(), snap, "x")
    pe, pb = f["parts"]["pe_ttm"], f["parts"]["pb"]
    assert f["close"] == 10 and pe["per_share"] == 0.5 and pb["per_share"] == 5
    assert (pe["peer_mult"], pb["peer_mult"]) == (40, 4)
    assert pe["floor_mult"] == pytest.approx(h.pe_ttm.quantile(0.1), abs=0.01)
    h.loc[299, "pe_ttm"] = np.nan  # 亏损：PE 无效
    assert fair_value(h, days[0].date(), snap, "x")["parts"]["pe_ttm"] is None
    assert fair_value(h, days[200].date(), snap, "x")["parts"]["pb"]["floor_mult"] is None  # 历史不足一年


def test_watch_partial_update_and_board(client):
    u = "/api/watch/sh.600001"
    assert client.put(u, json={"tags": [" 白酒 ", "白酒", "", "核心"]}).json()["tags"] == ["白酒", "核心"]
    client.put(u, json={"val_manual": 30})
    r = client.put(u, json={"biz_manual": 80}).json()
    assert (r["tags"], r["val_manual"], r["biz_manual"]) == (["白酒", "核心"], 30, 80)
    assert client.put(u, json={"val_manual": None}).json()["val_manual"] is None
    assert client.put(u, json={"val_manual": 101}).status_code == 422
    assert client.put("/api/watch/sh.999999", json={}).status_code == 404
    b = client.get("/api/watch/board?years=5").json()
    assert [x["name"] for x in b["rows"]] == ["稳涨"] and set(b["rows"][0]["val"]) == {"pe_ttm", "pb"}
    assert b["rows"][0]["val"]["pe_ttm"]["market"] is not None
    assert set(b["rows"][0]["fair"]["parts"]) == {"pe_ttm", "pb"} and b["fair_rule"]["gap_band"] == 20
    assert client.put(u, json={"fair_pe": 18.5}).json()["fair_pe"] == 18.5
    assert client.put(u, json={"fair_pb": 0}).status_code == 422
    assert client.put(u, json={"fair_pe": None}).json()["fair_pe"] is None
    client.delete(u)
    assert client.get("/api/watch").json() == []


def test_pe_and_pb_scores_kept_separately(client):
    u = "/api/watch/sh.600001"
    client.put(u, json={"val_manual": 30})
    client.put(u, json={"val_metric": "pb"})
    client.put(u, json={"val_manual_pb": 70})
    r = client.get("/api/watch/board").json()["rows"][0]
    assert (r["val_metric"], r["val_manual"], r["val_manual_pb"]) == ("pb", 30, 70)
    assert client.put(u, json={"val_metric": None}).json()["val_manual_pb"] == 70  # 改回跟随看板，分数保留
    assert client.put(u, json={"val_metric": "ps"}).status_code == 422


def test_old_user_db_is_upgraded_without_losing_scores(client):
    import sqlite3
    con = sqlite3.connect(config.USER_DB_PATH)
    con.execute("CREATE TABLE watch (code TEXT PRIMARY KEY, market TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]', "
                "val_manual REAL, biz_manual REAL, created_at TEXT NOT NULL)")
    con.execute("INSERT INTO watch VALUES ('sh.600001', 'cn', '[\"a\"]', 20, 84, '2026-12-25 14:18:46')")
    con.commit()
    con.close()
    r = user_store.list_watch("cn")[0]
    assert (r["tags"], r["val_manual"], r["biz_manual"], r["val_manual_pb"], r["val_metric"]) == (["a"], 20, 84, None, None)


def test_market_isolated(client):
    user_store.save_watch("AAPL", {})
    user_store.save_watch("sh.600001", {})
    assert [w["code"] for w in client.get("/api/watch").json()] == ["sh.600001"]
    assert [w["code"] for w in client.get("/api/watch", headers={"X-Market": "us"}).json()] == ["AAPL"]


def test_notes_search_and_edit(client):
    add = lambda c, t: client.post("/api/notes", json={"code": c, "content": t}).json()  # noqa: E731
    a = add("sh.600001", "毛利率提升，FCF 100%_ 覆盖分红")
    add("sh.600002", "渠道库存偏高")
    find = lambda **p: [n["code"] for n in client.get("/api/notes", params=p).json()]  # noqa: E731
    assert find() == ["sh.600002", "sh.600001"]  # 新的在前
    assert find(q="fcf 毛利率") == ["sh.600001"]
    assert find(q="毛利率 库存") == []
    assert find(q="持平") == ["sh.600002"]  # 公司名
    assert find(q="100%_") == ["sh.600001"]  # % 和 _ 按字面匹配
    client.put("/api/watch/sh.600002", json={"tags": ["周期"]})
    assert find(q="周期") == ["sh.600002"]
    assert find(start="2999-01-01") == []
    dt.datetime.strptime(a["created_at"], "%Y-%m-%d %H:%M:%S")
    e = client.patch(f"/api/notes/{a['id']}", json={"content": "改"}).json()
    assert e["created_at"] == a["created_at"] and e["updated_at"]
    assert client.post("/api/notes", json={"code": "sh.600001", "content": "  "}).status_code == 422
    client.delete("/api/watch/sh.600002")  # 取消关注不删笔记
    assert find(code="sh.600002") == ["sh.600002"]
    assert client.delete(f"/api/notes/{a['id']}").status_code == 200
    assert client.delete(f"/api/notes/{a['id']}").status_code == 404


def test_pools_live_in_user_db_and_migrate_once(client, synth_db):
    from backend.db.conn import connect
    # 旧版存在行情库里的股票池：首次访问时导入一次
    with connect(read_only=False) as con:
        con.execute("DELETE FROM stock_pool")
        con.execute("INSERT INTO stock_pool (pool_id, name, rules) VALUES ('old1', '旧池', ?)",
                    ['{"rules": [], "industries": ["B"], "exclude_st": true}'])
    pools = client.get("/api/pools").json()
    assert [p["name"] for p in pools] == ["旧池"] and pools[0]["rules"]["industries"] == ["B"]

    pid = client.post("/api/pools", json={"name": "新池", "rules": [{"field": "roe_ann", "min": 5, "max": None}],
                                          "order": [{"field": "pe_ttm", "desc": False}], "limit": 20}).json()["pool_id"]
    p = user_store.get_pool(pid)
    assert p["market"] == "cn" and p["rules"]["limit"] == 20
    # 删掉旧池后，即使行情库里还有它（比如重新下载了行情库），也不会再导入
    client.delete("/api/pools/old1")
    assert [x["name"] for x in client.get("/api/pools").json()] == ["新池"]
    # 回测按 pool_id 读 user.db 里的规则
    from backend.api.main import _pool_filters
    assert _pool_filters(pid, [], [], None)[0] == [{"field": "roe_ann", "min": 5, "max": None}]
