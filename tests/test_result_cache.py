"""分析结果缓存：落盘、旧结果先用、代码改动作废、并发只算一次。"""
import threading
import time

import orjson
import pytest

from backend import config, result_cache as rc


@pytest.fixture()
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DB_PATH", tmp_path / "cache.db")
    n = []
    return n, lambda v: lambda: n.append(v) or {"v": v, "nan": float("nan")}


def test_persisted_and_recomputed_when_data_changes(calls):
    n, f = calls
    assert orjson.loads(rc.cached("k", "d1", f(1)).body) == {"v": 1, "nan": None}
    assert orjson.loads(rc.cached("k", "d1", f(2)).body)["v"] == 1 and n == [1]
    r = rc.cached("k", "d2", f(3), allow_stale=True)          # 数据更新：允许时先给旧结果
    assert r.stale and orjson.loads(r.body)["v"] == 1 and n == [1]
    r = rc.cached("k", "d2", f(4))                            # 不允许则重算，之后不再是旧结果
    assert not r.stale and orjson.loads(r.body)["v"] == 4
    assert not rc.cached("k", "d2", f(5), allow_stale=True).stale and n == [1, 4]


def test_code_change_invalidates_even_stale(calls, monkeypatch):
    n, f = calls
    rc.cached("k", "d1", f(1))
    monkeypatch.setattr(rc, "CODE_VERSION", "other")
    assert orjson.loads(rc.cached("k", "d1", f(2), allow_stale=True).body)["v"] == 2


def test_concurrent_requests_compute_once_and_errors_not_cached(calls):
    n, _ = calls

    def slow():
        time.sleep(0.2)
        n.append(1)
        return 1

    ts = [threading.Thread(target=rc.cached, args=("k", "d", slow)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert n == [1]
    with pytest.raises(ValueError):
        rc.cached("bad", "d", lambda: (_ for _ in ()).throw(ValueError("x")))
    assert orjson.loads(rc.cached("bad", "d", lambda: 7).body) == 7


def test_api_marks_stale_only_on_request(synth_db, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.api.main import app
    from backend.db.conn import log_etl
    monkeypatch.setattr(config, "CACHE_DB_PATH", tmp_path / "cache.db")
    from backend import analysis
    monkeypatch.setattr(analysis, "factor_scoreboard", lambda *a, **k: [{"x": time.time()}])
    c, ask = TestClient(app), lambda **h: c.post("/api/analysis/scoreboard", json={}, headers=h)
    a = ask()
    assert a.headers["x-result-stale"] == "0" and ask().json() == a.json()
    time.sleep(0.01)
    log_etl("factors", "ok", "test")                          # 因子表重建
    b = ask(**{"X-Allow-Stale": "1"})
    assert b.headers["x-result-stale"] == "1" and b.json() == a.json()
    d = ask()
    assert d.headers["x-result-stale"] == "0" and d.json() != a.json()
