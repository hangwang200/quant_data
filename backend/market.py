"""当前市场上下文。A 股与美股各用一个 DuckDB 文件，表结构一致，回测引擎共用。"""
from contextlib import contextmanager
from contextvars import ContextVar

_market: ContextVar[str] = ContextVar("market", default="cn")

# 交易日历与 Beta 基准使用的指数代码
CALENDAR_INDEX = {"cn": "sh.000300", "us": "us.NDX"}
# 恐慌指数在 index_daily 里的代码
VIX_CODE = {"cn": "cn.QVIX", "us": "us.VIX"}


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
        if scope["type"] == "http" and dict(scope["headers"]).get(b"x-market") == b"us":
            with use_market("us"):
                return await self.app(scope, receive, send)
        return await self.app(scope, receive, send)
