"""数据库连接：复用、空闲释放、读写互斥、给其他进程让路。"""
import os
import subprocess
import sys
import threading
import time

import numpy as np
import pandas as pd
import pytest

from backend.db import conn
from backend.db.conn import connect, data_version, query_df, upsert_df, widen


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(conn, "DB_PATH", tmp_path / "t.duckdb")
    return tmp_path / "t.duckdb"


def _bar(close):
    return pd.DataFrame({"code": ["a"], "date": [pd.Timestamp("2020-01-01").date()], "close": [close]})


def test_reads_share_one_connection_and_close_when_idle(db, monkeypatch):
    monkeypatch.setattr(conn, "IDLE", 0.2)
    query_df("SELECT 1")
    opened = []
    real = conn._open
    monkeypatch.setattr(conn, "_open", lambda ro, *a: opened.append(ro) or real(ro, *a))
    st = conn._state()
    with st.cond:
        st._close_base()
    for _ in range(5):
        query_df("SELECT 1")
    assert opened == [True]
    time.sleep(0.7)
    assert st.base is None


def test_write_is_visible_to_next_read_and_nested_use_works(db):
    for v in (1.0, 2.0):
        upsert_df("daily_bar", _bar(v), ["code", "date"])
        assert query_df("SELECT close FROM daily_bar").close.tolist() == [v]
    with connect() as a, connect() as b:      # 读中再读
        assert a.execute("SELECT 1").fetchone() == b.execute("SELECT 1").fetchone()
    with connect(read_only=False) as w:       # 写中再读
        w.execute("DELETE FROM daily_bar")
        assert len(query_df("SELECT * FROM daily_bar")) == 0
    with connect(), pytest.raises(RuntimeError):
        with connect(read_only=False):
            pass
    assert len(query_df("SELECT * FROM daily_bar")) == 0   # 出错后没有卡死


def test_concurrent_reads_and_writes(db):
    upsert_df("daily_bar", _bar(0.0), ["code", "date"])
    errors, seen = [], []

    def run(f, n):
        try:
            for i in range(n):
                f(i)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=run, args=(lambda i: seen.append(len(query_df("SELECT * FROM daily_bar"))), 40)) for _ in range(6)]
    ts += [threading.Thread(target=run, args=(lambda i: upsert_df("daily_bar", _bar(float(i)), ["code", "date"]), 8)) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert not errors and set(seen) == {1} and len(seen) == 240


def test_other_process_can_write_while_reads_continue(db):
    """网站持续查询时，命令行更新必须能写进去。"""
    upsert_df("daily_bar", _bar(0.0), ["code", "date"])
    code = ("import pandas as pd,time\nfrom backend.db.conn import upsert_df\nt=time.time()\n"
            "for i in range(5): upsert_df('daily_bar', pd.DataFrame({'code':['b'],'date':[pd.Timestamp('2020-01-01').date()],'close':[float(i)]}), ['code','date'])\n"
            "print(time.time()-t)")
    p = subprocess.Popen([sys.executable, "-c", code], env=os.environ | {"QUANT_DB": str(db), "PYTHONPATH": os.getcwd()},
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    while p.poll() is None:
        query_df("SELECT count(*) FROM daily_bar")
        time.sleep(0.01)
    out, err = p.communicate()
    assert p.returncode == 0, err
    assert float(out) < 20
    assert query_df("SELECT close FROM daily_bar WHERE code = 'b'").close.tolist() == [4.0]


def test_data_version_only_changes_for_listed_tables(db):
    upsert_df("daily_bar", _bar(1.0), ["code", "date"])
    a = data_version("cb_live", "daily_bar")
    upsert_df("adj_factor", pd.DataFrame({"code": ["a"], "date": ["2020-01-01"], "back_factor": [1.0]}), ["code", "date"])
    assert data_version("cb_live", "daily_bar") == a
    upsert_df("daily_bar", _bar(2.0), ["code", "date"])
    assert data_version("cb_live", "daily_bar") != a


def test_widen_restores_short_decimals():
    v = [32.53, 12.3, 0.7, -5.05, 0.0, np.nan, np.inf, 1234.56, 1e-7]
    out = widen(pd.DataFrame({"x": np.array(v, dtype=np.float32), "s": "a"}))
    assert out.x.dtype == np.float64
    np.testing.assert_array_equal(out.x.to_numpy(), v)
