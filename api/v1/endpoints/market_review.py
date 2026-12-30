# -*- coding: utf-8 -*-
"""开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）API。

- GET  /market-review/latest             最近一次综合研判报告
- GET  /market-review/history            历史报告列表
- GET  /market-review/industry-heatmap   全行业分类热力图（行业等权涨跌幅）
- POST /market-review/run                手动触发/强制刷新当日综合研判
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from src.services.industry_flow_service import build_industry_flow_graph, note_user_access
from src.services.industry_heatmap_service import build_industry_heatmap
from src.services.industry_hierarchy_service import build_industry_force_graph
from src.services.market_force_map_service import (
    build_snapshot_background,
    latest_trade_date,
    load_snapshot,
    load_snapshot_payloads,
    peek_payloads,
    peek_snapshot,
    pick_stock_metrics,
    pick_top_stock_metrics,
)
from src.services.market_review_service import MarketReviewAsOfError, MarketReviewService
from src.utils.http_compression import pick_encoding

router = APIRouter()


def get_market_review_service() -> MarketReviewService:
    return MarketReviewService()


class RunMarketReviewRequest(BaseModel):
    record_date: Optional[date] = None
    force: bool = False
    # 指定时点生成研判，如 "2026-09-26 09:19"；今日时点即时生成不落库，历史时点回放落库记录
    as_of: Optional[str] = None
    # 复盘时点：pre_open=开盘前研判 / post_close=收盘后复盘（可覆盖同日盘前记录）
    session: Optional[str] = None


@router.get("/latest")
async def get_latest_market_review(
    service: MarketReviewService = Depends(get_market_review_service),
):
    return await run_in_threadpool(_get_latest_market_review_sync, service)


def _get_latest_market_review_sync(service: MarketReviewService):
    rows = service.get_latest(limit=1)
    if not rows:
        return {"success": True, "data": None, "message": "今日尚无综合研判报告，可手动触发"}
    return {"success": True, "data": rows[0]}


@router.get("/history")
async def get_market_review_history(
    limit: int = 7,
    service: MarketReviewService = Depends(get_market_review_service),
):
    return await run_in_threadpool(_get_market_review_history_sync, limit, service)


def _get_market_review_history_sync(limit: int, service: MarketReviewService):
    limit = max(1, min(int(limit), 30))
    return {"success": True, "data": service.get_latest(limit=limit)}


@router.get("/industry-heatmap")
async def get_industry_heatmap(
    trade_date: Optional[date] = None,
    min_members: int = 3,
    code: str = "",
):
    """全行业分类热力图：仓库日线全市场逐票行情按 ``stock_basic`` 行业等权聚合。

    ``min_members`` 过滤成分股过少的行业（默认 3），``trade_date`` 缺省取仓库最新交易日。
    ``code`` 可选：顺带回传该股所属行业（供控制台「行业板块」维度使用，纯读同一份词典）。
    仓库被盘后写入占用 / 词典不可用时返回 ``success=False`` 而不抛错，前端渲染提示文案。
    """
    return await build_industry_heatmap(
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
        stock_code=code or "",
    )


@router.get("/industry-force-graph")
async def get_industry_force_graph(
    trade_date: Optional[date] = None,
    min_members: int = 3,
):
    """行业势力图：申万一级 -> 二级行业层级 x 仓库日线当日行情。

    与 ``industry-heatmap`` 的口径（等权涨跌幅 / 成交额 / 涨跌家数 / 领涨领跌）一致，
    只是改走具备父子层级的申万分类；层级词典缺失或仓库不可用时返回 ``success=False``。
    """
    return await build_industry_force_graph(
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
    )


@router.get("/industry-capital-flow")
async def get_industry_capital_flow(
    trade_date: Optional[date] = None,
    min_members: int = 3,
    period: str = "1d",
):
    """行业资金流向（动态势力图）：节点权重 + 迁移矩阵 + 周期切换。

    口径见 ``src/services/industry_flow_service.py``：
    ``net_flow_yi = amount_yi × change_pct / 100``（推导值，非逐笔主力资金）。
    """
    note_user_access()
    return await build_industry_flow_graph(
        period=period,
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
    )


@router.get("/market-force-map")
async def get_market_force_map(request: Request, include_stocks: int = 1):
    """全维市场势力图：参与主体/交易行为/异动/基本面 -> 行业 -> 个股。

    快照 4MB，这里是纯 IO + 序列化：放到线程池执行，避免阻塞事件循环；
    响应体用 service 里按 mtime 缓存的预序列化 + 预压缩字节。压缩放在服务端
    做一次并缓存，比让 GZipMiddleware 每个请求现压 4MB 省下数百毫秒 CPU，
    慢链路上 br 也比 gzip 少传 15%~20%，是势力图偶发超时的主要收敛手段。

    ``include_stocks=0`` 时不下发个股明细（占整包 ~89%），展开某个二级行业时
    再调 ``/market-force-map/stocks`` 按成员代码补齐。

    同时瘦包不下发**一级行业的 ``members``**：它恒等于该行业 ``children[].members``
    的并集，前端只用 ``children[].members``，去掉可再省 6.1KB brotli；需要时
    由 ``children`` 自行合并即可。全量包（``include_stocks=1``）保持原样。

    性能：进程内已缓存过预压缩字节时直接在事件循环里返回（<1ms），只有
    「进程刚启动 / 快照刚重建」这一种冷路径才进线程池读文件；否则会和批量
    分析等重接口一起排队（线上实测排队 5-8s，而缓存命中本身几乎无耗时）。

    缓存：快照一个交易日只变一次，所以返回 ETag（按文件 mtime）+ 允许
    ``stale-while-revalidate``。浏览器在 60s 内直接命中本地副本，60s~11min
    先拿旧副本渲染再后台重验证（内容未变时 304 只有头部，没有 39KB 正文）；
    这在 10~40KB/s 的链路上把「重复打开行业势力图」从 2~3s 压到接近 0。
    """
    want_stocks = bool(include_stocks)
    payloads = peek_payloads(want_stocks)
    if payloads is None:
        payloads = await run_in_threadpool(load_snapshot_payloads, want_stocks)
    if payloads is None:
        return {
            "success": False,
            "data": None,
            "message": "市场势力图快照尚未生成，请先触发刷新",
        }
    etag, raw, gz, br = payloads
    headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=60, stale-while-revalidate=600",
        "Vary": "Accept-Encoding",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    encoding = pick_encoding(request.headers.get("accept-encoding"))
    if encoding == "br" and br is not None:
        body = br
    elif encoding == "gzip":
        body = gz
    else:
        encoding, body = None, raw
    if encoding is not None:
        headers["Content-Encoding"] = encoding
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/market-force-map/stocks")
async def get_market_force_map_stocks(codes: str = "", limit: int = 0):
    """按股票代码取势力图个股明细（行业展开时按需拉取，最多 500 只）。

    ``codes`` 为空而传 ``limit`` 时，按成交额返回全市场前 N 只（因子图谱这类
    需要全市场视图，最多 1000 只）。
    """
    code_list = [item.strip() for item in codes.split(",") if item.strip()]
    # 与 /market-force-map 一样：内存快照命中就同步返回，不占用线程池槽位
    snapshot = peek_snapshot()
    if not code_list:
        if limit > 0:
            if snapshot is None:
                snapshot = await run_in_threadpool(load_snapshot)
            data = pick_top_stock_metrics(snapshot or {}, limit)
            return {"success": True, "data": {"stocks": data}}
        raise HTTPException(
            status_code=400,
            detail={"error": "bad_request", "message": "codes 不能为空，请传入逗号分隔的股票代码"},
        )
    code_list = list(dict.fromkeys(code_list))[:500]
    if snapshot is None:
        snapshot = await run_in_threadpool(load_snapshot)
    data = pick_stock_metrics(snapshot or {}, code_list)
    return {"success": True, "data": {"stocks": data}}


@router.get("/stock-valuation/{stock_code}")
async def get_stock_valuation(stock_code: str):
    """单只 A 股的估值快照（市盈率 TTM / 动态 / 市净率），供中控台资金画像页眉展示。

    势力图快照只覆盖重点股（约 69 只），正在浏览的普通个股拿不到 PE；
    这里按需查东财单股行情（进程内缓存 5 分钟），接口失败返回空字段而不是 500。
    """
    from src.services.stock_valuation_service import fetch_valuation

    data = await run_in_threadpool(fetch_valuation, stock_code)
    if data is None:
        return {
            "success": False,
            "data": None,
            "message": "暂不支持该市场或代码格式",
        }
    return {"success": True, "data": data}


@router.post("/market-force-map/refresh", status_code=202)
async def refresh_market_force_map(background_tasks: BackgroundTasks):
    """后台重建快照；外部数据抓取较慢，不阻塞当前请求。"""
    return await run_in_threadpool(_refresh_market_force_map_sync, background_tasks)


def _refresh_market_force_map_sync(background_tasks: BackgroundTasks):
    snapshot = load_snapshot() or {}
    trade_date = snapshot.get("trade_date") or latest_trade_date()
    background_tasks.add_task(build_snapshot_background, str(trade_date))
    return {
        "success": True,
        "message": "市场势力图刷新已启动",
        "trade_date": str(trade_date),
    }


@router.post("/run")
async def run_market_review(
    req: RunMarketReviewRequest,
    service: MarketReviewService = Depends(get_market_review_service),
):
    try:
        import asyncio

        result = await asyncio.to_thread(
            service.run_analysis,
            record_date=req.record_date,
            force=req.force,
            as_of=req.as_of,
            session=req.session,
        )
        return {"success": True, "data": result}
    except MarketReviewAsOfError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc))
