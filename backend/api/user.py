"""关注列表与公司笔记接口。"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints

from backend import user_store, watch_board
from backend.db.conn import query_df
from backend.market import current, use_market

router = APIRouter()
Score = Annotated[float, Field(ge=0, le=100)]
Multiple = Annotated[float, Field(gt=0, le=10000)]
Tag = Annotated[str, StringConstraints(max_length=20)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]


def _check_code(code: str) -> None:
    with use_market(user_store.market_of(code)):
        if query_df("SELECT 1 FROM stock_basic WHERE code = ?", [code]).empty:
            raise HTTPException(404, "股票不存在")


class WatchReq(BaseModel):
    tags: list[Tag] | None = Field(None, max_length=20)
    val_manual: Score | None = None
    val_manual_pb: Score | None = None
    val_metric: Literal["pe_ttm", "pb"] | None = None
    biz_manual: Score | None = None
    fair_pe: Multiple | None = None
    fair_pb: Multiple | None = None


@router.get("/api/watch")
def watch_list():
    return user_store.list_watch(current())


@router.get("/api/watch/board")
def watch_board_view(years: int = Query(5, ge=1, le=15)):
    return watch_board.board(years)


@router.get("/api/watch/risk")
def watch_risk():
    """关注公司的风险警示（仅 A 股）。"""
    if current() != "cn":
        return {"date": None, "rows": [], "cats": [], "fetched": {}, "unsupported": True}
    from backend import risk_alerts
    return risk_alerts.board()


@router.post("/api/watch/risk/refresh")
def watch_risk_refresh():
    """拉取关注公司的近期公告、质押比例、审计意见（关注几十家约半分钟）。"""
    if current() != "cn":
        return {"errors": []}
    from backend import risk_alerts
    return risk_alerts.refresh()


@router.put("/api/watch/{code}")
def watch_save(code: str, req: WatchReq):
    """加关注 / 修改。只更新请求里出现的字段；手动分传 null 表示恢复自动分。"""
    _check_code(code)
    return user_store.save_watch(code, req.model_dump(exclude_unset=True))


@router.delete("/api/watch/{code}")
def watch_delete(code: str):
    user_store.delete_watch(code)
    return {"ok": True}


class NoteReq(BaseModel):
    code: str
    content: Content


class NoteEdit(BaseModel):
    content: Content


@router.get("/api/notes")
def notes(q: str = "", code: str | None = None, start: str | None = None, end: str | None = None,
          all_markets: bool = False):
    # 指定了公司就按公司所属市场查
    market = None if all_markets or code else current()
    return watch_board.search_notes(q, market, code, start, end)


@router.post("/api/notes")
def note_add(req: NoteReq):
    _check_code(req.code)
    return user_store.add_note(req.code, req.content)


@router.patch("/api/notes/{note_id}")
def note_edit(note_id: int, req: NoteEdit):
    r = user_store.update_note(note_id, req.content)
    if r is None:
        raise HTTPException(404, "笔记不存在")
    return r


@router.delete("/api/notes/{note_id}")
def note_delete(note_id: int):
    if not user_store.delete_note(note_id):
        raise HTTPException(404, "笔记不存在")
    return {"ok": True}
