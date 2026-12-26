"""当前市场上下文。A 股、美股、港股各用一个 DuckDB 文件，表结构一致，回测引擎共用。"""
from contextlib import contextmanager
from contextvars import ContextVar

_market: ContextVar[str] = ContextVar("market", default="cn")

# 交易日历与 Beta 基准使用的指数代码
CALENDAR_INDEX = {"cn": "sh.000300", "us": "us.NDX", "hk": "hk.HSI"}
# 恐慌指数在 index_daily 里的代码
VIX_CODE = {"cn": "cn.QVIX", "us": "us.VIX", "hk": "hk.VHSI"}


def market_of(code: str) -> str:
    """股票代码属于哪个市场：sh./sz./bj. 为 A 股，hk. 为港股，其余为美股。"""
    return "cn" if code.startswith(("sh.", "sz.", "bj.")) else "hk" if code.startswith("hk.") else "us"


def current() -> str:
    return _market.get()


@contextmanager
def use_market(name: str):
    token = _market.set(name)
    try:
        yield
    finally:
        _market.reset(token)


class MarketMiddleware:
    """按请求头 X-Market 选择市场（纯 ASGI 实现，上下文能传到同步接口的线程里）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        name = dict(scope["headers"]).get(b"x-market", b"").decode() if scope["type"] == "http" else ""
        if name in ("us", "hk"):
            with use_market(name):
                return await self.app(scope, receive, send)
        return await self.app(scope, receive, send)
