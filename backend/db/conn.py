"""DuckDB 连接。

DuckDB 同一时刻只允许一个进程写入，且写入进程持有文件锁时其它进程无法打开；同一进程内也不能同时以读、写两种方式打开。
打开一次文件约 25 毫秒，还会丢掉已缓存的数据块，所以：
- 读：进程内共用一个只读连接，每次查询用它的 cursor；空闲 IDLE 秒后关闭，把文件让给别的进程。
- 写：等本进程的读结束、关掉共用连接，再单独打开，用完即关。
- 别的进程（如命令行 ETL）正在写时，会在临时目录留下标记；看到标记后每次读完立即关闭，不让对方干等。
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import os
import tempfile
import threading
import time

import duckdb
import numpy as np

from backend import market
from backend.config import DB_PATH, HK_DB_PATH, US_DB_PATH

SCHEMA = Path(__file__).with_name("schema.sql")
_initialized: set = set()
_init_lock = threading.Lock()
IDLE = 5.0               # 共用只读连接空闲多久后关闭（秒）
WAIT = 60.0              # 等待本进程其他读写结束的上限（秒）
WRITER_TTL = 30.0        # 外部写入标记的有效期（秒）
READ_CONFIG = {"memory_limit": "4GB"}   # 默认会用到物理内存的 80%


def db_path() -> Path:
    return {"us": US_DB_PATH, "hk": HK_DB_PATH}.get(market.current(), DB_PATH)


def _marker(path: Path) -> Path:
    return Path(tempfile.gettempdir()) / f"quantdb_{hashlib.md5(str(path).encode()).hexdigest()[:12]}.writer"


def _open(read_only: bool, path: Path | None = None, retries: int = 1200):
    path = path or db_path()
    if not read_only:
        try:
            _marker(path).write_text(str(os.getpid()))   # 先留标记，占着文件的进程才会让出
        except OSError:
            pass   # 标记只影响等待时间，写不了也不要紧
    last = None
    for _ in range(retries):
        try:
            return duckdb.connect(str(path), read_only=read_only, config=READ_CONFIG if read_only else {})
        # IOException：文件被其他进程锁住；ConnectionException：本进程另一个线程正以不同模式（读/写）打开
        except (duckdb.IOException, duckdb.ConnectionException) as e:
            last = e
            time.sleep(0.05)   # 间隔要短：对方持续查询时，空档只有几十毫秒
    raise last


def init_db():
    path = db_path()
    if path in _initialized:
        return
    # 加锁：服务刚启动时多个请求并发进来，一个在读写建表时另一个以只读打开同一个库会报错
    with _init_lock:
        if path in _initialized:
            return
        con = _open(read_only=False)
        try:
            con.execute(SCHEMA.read_text(encoding="utf-8"))
            if market.current() != "cn":
                con.execute(SCHEMA.with_name(f"{market.current()}_schema.sql").read_text(encoding="utf-8"))
        finally:
            con.close()
        _initialized.add(path)


class _Shared:
    """一个数据库文件在本进程内的读写协调。"""

    def __init__(self, path: Path):
        self.path = path
        self.cond = threading.Condition()
        self.base = None          # 共用的只读连接
        self.active = 0           # 正在使用它的读者数
        self.writing = False
        self.waiting = 0          # 等待写入的线程数；有人等时新读者先让路
        self.last = 0.0
        self.timer = None
        self.local = threading.local()   # 本线程的嵌套层数，允许读中再读、写中再读写
        self.marker = _marker(path)

    def _external_writer(self) -> bool:
        try:
            return (time.time() - self.marker.stat().st_mtime < WRITER_TTL
                    and self.marker.read_text() != str(os.getpid()))
        except OSError:
            return False

    def _close_base(self):
        if self.base is not None:
            self.base.close()
            self.base = None

    def _on_idle(self):
        with self.cond:
            self.timer = None
            if self.base is None or self.active:
                return
            left = IDLE - (time.monotonic() - self.last)
            if left <= 0:
                self._close_base()
            else:
                self._schedule(left)

    def _schedule(self, delay: float):
        if self.timer is None:
            self.timer = threading.Timer(delay, self._on_idle)
            self.timer.daemon = True
            self.timer.start()

    def _wait(self, ready, what: str):
        if not self.cond.wait_for(ready, WAIT):
            raise duckdb.IOException(f"等待数据库{what}超时：{self.path.name}")

    @contextmanager
    def read(self):
        depth = getattr(self.local, "reads", 0)
        with self.cond:
            if not depth:
                self._wait(lambda: not self.writing and not self.waiting, "写入结束")
            if self.base is None:
                self.base = _open(True, self.path)
            self.active += 1
            cur = self.base.cursor()
        self.local.reads = depth + 1
        try:
            yield cur
        finally:
            self.local.reads = depth
            cur.close()
            with self.cond:
                self.active -= 1
                self.last = time.monotonic()
                if not self.active:
                    if self.waiting or self._external_writer():
                        self._close_base()
                    else:
                        self._schedule(IDLE)
                self.cond.notify_all()

    @contextmanager
    def write(self):
        if getattr(self.local, "reads", 0):
            raise RuntimeError("不能在读取数据库的同时于同一线程写入：请先结束 connect() 读取")
        with self.cond:
            self.waiting += 1
            try:
                self._wait(lambda: not self.active and not self.writing, "读取结束")
                self._close_base()
                self.writing = True
            finally:
                self.waiting -= 1
                self.cond.notify_all()
        self.local.writing = True
        try:
            con = _open(False, self.path)
            try:
                yield con
            finally:
                con.close()
        finally:
            self.local.writing = False
            with self.cond:
                self.writing = False
                self.cond.notify_all()


_shared: dict[Path, _Shared] = {}
_shared_lock = threading.Lock()


def _state() -> _Shared:
    path = db_path()
    with _shared_lock:
        return _shared.setdefault(path, _Shared(path))


@contextmanager
def connect(read_only: bool = True):
    init_db()
    st = _state()
    if getattr(st.local, "writing", False):   # 写事务里再读或再写：另开一个同类型连接
        con = _open(False, st.path)
        try:
            yield con
        finally:
            con.close()
        return
    with (st.read() if read_only else st.write()) as con:
        yield con


def widen(df):
    """FLOAT 列转回 float64，并按 7 位有效数字取整：否则 32.53 会变成 32.529998…，"大于等于 32.53"之类的条件会漏掉它。"""
    for i, t in enumerate(df.dtypes):
        if t == np.float32:
            x = df.iloc[:, i].to_numpy(dtype=np.float64)
            with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
                k = 10.0 ** (6 - np.floor(np.log10(np.abs(x))))
                y = np.round(x * k) / k
            df.isetitem(i, np.where(np.isfinite(y), y, x))
    return df


def query_df(sql: str, params=None):
    with connect() as con:
        return widen(con.execute(sql, params or []).df())


def data_version(*tables: str) -> tuple:
    """这些表最近一次更新的时间，用作结果缓存的键。factor_daily 由整表重建，看 etl_log；其余由 upsert_df 记录。"""
    with connect() as con:
        rows = con.execute("SELECT name, updated_at::VARCHAR FROM table_version WHERE name IN (SELECT unnest(?::VARCHAR[])) "
                           "UNION ALL SELECT 'factor_daily', updated_at::VARCHAR FROM etl_log WHERE task = 'factors' "
                           "ORDER BY 1", [list(tables)]).fetchall()
    return str(db_path()), *(r for r in rows if r[0] in tables)


def upsert_df(table: str, df, key_cols: list[str]):
    """按主键覆盖写入（先删后插，保证重复执行幂等）。"""
    if df is None or len(df) == 0:
        return 0
    with connect(read_only=False) as con:
        con.register("_incoming", df)
        cols = ", ".join(df.columns)
        on = " AND ".join(f"t.{k} = s.{k}" for k in key_cols)
        con.execute("BEGIN")
        con.execute(f"DELETE FROM {table} t USING _incoming s WHERE {on}")
        con.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM _incoming")
        con.execute("INSERT OR REPLACE INTO table_version VALUES (?, now()::TIMESTAMP)", [table])
        con.execute("COMMIT")
        con.unregister("_incoming")
    return len(df)


def log_etl(task: str, status: str, message: str = ""):
    with connect(read_only=False) as con:
        con.execute(
            "INSERT OR REPLACE INTO etl_log VALUES (?, ?, ?, current_timestamp)",
            [task, status, message[:1000]],
        )
