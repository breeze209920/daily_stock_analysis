# -*- coding: utf-8 -*-
"""爬虫（Crawl4AI / 页面采集）后端：状态、个股 OHLC 产物、页面快照落库。

背景：前端 `apps/dsa-web/src/api/crawler.ts` 一直调用 `/api/v1/crawler/*`，但后端没有
对应路由，导致「蜘蛛 / 全页采集」在线上是 404、采到的页面数据无处落库。

本模块先落地一个**无外部浏览器依赖**的最小闭环：
  · ``GET  /status``                      引擎/缓存/最近运行状态
  · ``GET  /latest/{code}``               读取最近一次产出的 OHLC 载荷（带 TTL）
  · ``POST /run``                         用本地数据源组装同一份载荷并落盘缓存
  · ``POST /page-snapshot``               前端全页采集结果落库（按 run 幂等覆盖）
  · ``GET  /page-snapshot/latest/{code}`` 读取该股最近一次页面快照

产物结构与前端契约一致（schemaVersion=1），后续接入真正的 Crawl4AI 渲染器时只需替换
``build_ohlc_payload`` 的取数实现，响应结构与缓存/落库路径不用动。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.deps import require_platform_user
from src.services.crawler import (
    build_live_snapshot,
    quote_channel_urls,
    render_page,
    renderer_status,
)

logger = logging.getLogger(__name__)

router = APIRouter()

SCHEMA_VERSION = 1
CACHE_TTL_SECONDS = int(os.getenv("DSA_CRAWLER_CACHE_TTL_SECONDS", "300") or 300)
# WS 自动采集的复用窗口：中控台每次聚焦个股都会订阅一次，5 分钟一刷等于每 5 分钟
# 在 2 核机器上启一次 Chromium（30%+ CPU），把整页其它请求拖慢。自动链路放宽到 30 分钟，
# 显式 /run 仍按 CACHE_TTL_SECONDS 判断新鲜度。
AUTO_TTL_SECONDS = int(os.getenv("DSA_CRAWLER_AUTO_TTL_SECONDS", "1800") or 1800)
DOM_ARTIFACT_KEEP = int(os.getenv("DSA_CRAWLER_DOM_ARTIFACT_KEEP", "3") or 3)
DOM_ARTIFACT_MAX_BYTES = int(os.getenv("DSA_CRAWLER_DOM_ARTIFACT_MAX_BYTES", "4000000") or 4000000)
# 页面采集账本的边界：单页条目、单 run 页面数、单条目字段长度。
# 这些上限只用于拒绝异常/恶意载荷，正常多页采集（数十页、每页数千节点）不会触发。
MAX_PAGE_ITEMS = max(100, int(os.getenv("DSA_CRAWLER_MAX_PAGE_ITEMS", "20000") or 20000))
MAX_SITE_PAGES = max(1, int(os.getenv("DSA_CRAWLER_MAX_SITE_PAGES", "200") or 200))
MAX_PAGE_LINKS = 200
MAX_ITEM_TEXT = 2000
MAX_ITEM_ATTRIBUTES = 16
MAX_ITEM_CLASSES = 16
MAX_JSON_STRING = 4000
_LOCK = threading.Lock()
# 采集闸门：同一时刻只允许一次「取数 + 渲染」。拿不到闸门就复用缓存，绝不排队占线程。
_BUILD_SLOT = threading.BoundedSemaphore(
    max(1, int(os.getenv("DSA_CRAWLER_BUILD_CONCURRENCY", "1") or 1))
)


def acquire_build_slot() -> bool:
    """非阻塞获取采集闸门；False 表示已有采集在跑。"""
    return _BUILD_SLOT.acquire(blocking=False)


def release_build_slot() -> None:
    _BUILD_SLOT.release()


def cached_age_seconds(payload: Optional[Dict[str, Any]]) -> Optional[float]:
    """缓存产物的年龄（秒）；无缓存/无时间戳返回 None。"""
    return _cached_age_seconds(payload)


def _data_dir() -> Path:
    here = Path(__file__).resolve()
    return here.parents[3] / "data"


def _cache_dir() -> Path:
    override = os.getenv("DSA_CRAWLER_CACHE_DIR")
    path = Path(override) if override else _data_dir() / "crawler_ohlc_cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _snapshot_dir() -> Path:
    override = os.getenv("DSA_CRAWLER_SNAPSHOT_DIR")
    path = Path(override) if override else _data_dir() / "crawler_page_snapshots"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_code(code: str) -> str:
    from data_provider.base import normalize_stock_code

    return normalize_stock_code(str(code or "").strip())


def _cache_path(code: str) -> Path:
    return _cache_dir() / f"{_normalize_code(code)}.json"


def _dom_artifact_dir() -> Path:
    override = os.getenv("DSA_CRAWLER_DOM_ARTIFACT_DIR")
    path = Path(override) if override else _data_dir() / "crawler_dom_artifacts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _page_url(code: str) -> str:
    """被渲染的行情页。默认新浪个股页（服务器出口可达），可用环境变量覆盖。"""
    bare = _normalize_code(code).split(".")[0]
    if not bare:
        return ""
    head = bare[:1]
    prefix = "sh" if head in {"6", "5", "9"} else ("bj" if head in {"4", "8"} else "sz")
    template = (os.getenv("DSA_CRAWLER_PAGE_URL_TEMPLATE") or "").strip()
    if template:
        try:
            return template.format(code=bare, prefix=prefix)
        except (KeyError, IndexError):
            return template
    return f"https://finance.sina.com.cn/realstock/company/{prefix}{bare}/nc.shtml"


def _prune_dom_artifacts(code: str) -> None:
    """按时间戳倒序只保留最近 N 份快照，避免磁盘被 HTML 快照堆满。"""
    if DOM_ARTIFACT_KEEP <= 0:
        return
    files = sorted(_dom_artifact_dir().glob(f"{code}-*.html"), key=lambda item: item.name, reverse=True)
    for stale in files[DOM_ARTIFACT_KEEP:]:
        try:
            stale.unlink()
        except OSError:
            pass


def _save_dom_artifact(code: str, html: str) -> Optional[Dict[str, Any]]:
    if not html:
        return None
    raw = html.encode("utf-8")
    if len(raw) > DOM_ARTIFACT_MAX_BYTES:
        logger.info("[crawler] %s DOM 快照过大(%dB)，跳过落盘", code, len(raw))
        return None
    path = _dom_artifact_dir() / f"{code}-{datetime.now().strftime('%Y%m%d%H%M%S')}.html"
    try:
        path.write_bytes(raw)
    except OSError as exc:
        logger.warning("[crawler] %s DOM 快照写入失败: %s", code, exc)
        return None
    _prune_dom_artifacts(code)
    try:
        display = str(path.relative_to(_data_dir().parent))
    except ValueError:
        display = str(path)
    return {"path": display, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _build_dynamic_channels(code: str, render, live_snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把「整页渲染 + XHR 监听 + 实时行情源」组装成前端 dynamicChannels 契约。"""
    channels: List[Dict[str, Any]] = [
        {
            "kind": "page-dom",
            "url": render.url,
            "rendered": bool(render.rendered),
            "contentLength": render.content_length,
            "dom": {
                "nodeCount": render.node_count,
                "keyNodeCount": render.key_node_count,
                "textNodeCount": render.text_node_count,
                "asyncRequestCount": render.async_request_count,
                "scanFullPage": bool(render.rendered),
                "scrollSteps": render.scroll_steps,
            },
        }
    ]
    for url in render.async_urls[:8]:
        channels.append(
            {"kind": "xhr", "url": url, "rendered": bool(render.rendered), "contentLength": None}
        )
    endpoints = quote_channel_urls(code)
    for source in live_snapshot.get("sources") or []:
        url = endpoints.get(source)
        if url:
            channels.append(
                {"kind": f"quote-{source}", "url": url, "rendered": False, "contentLength": None}
            )
    return channels


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    """读取 JSON；缺失返回 None，损坏文件隔离为 ``.corrupt-*`` 后返回 None。

    隔离而不是直接删除：保留现场便于排查，同时避免损坏内容被下一次写入覆盖。
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001 - 任何解析失败都视为损坏
        logger.warning("[crawler] 检测到损坏快照，已隔离: %s", path)
        try:
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            path.replace(path.with_name(f"{path.name}.corrupt-{stamp}"))
        except OSError:
            pass
        return None


def _write_json_atomic(path: Path, payload: Dict[str, Any]) -> None:
    """临时文件 + fsync + 原子替换；失败时清理临时文件，旧文件保持不变。"""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _cached_age_seconds(payload: Optional[Dict[str, Any]]) -> Optional[float]:
    if not payload:
        return None
    try:
        fetched = datetime.fromisoformat(str(payload.get("fetchedAt") or ""))
    except Exception:  # noqa: BLE001
        return None
    return max(0.0, (datetime.now(fetched.tzinfo or None) - fetched).total_seconds())


def _num(value: Any, digits: int = 4) -> Optional[float]:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric != numeric:
        return None
    return round(numeric, digits)


def _tail(values: Any, index: int = -1) -> Optional[float]:
    try:
        return _num(values[index])
    except Exception:  # noqa: BLE001
        return None


def _rsi(closes: List[float], period: int = 14) -> Optional[float]:
    """RSI(period) 简化版：用最近 period 个涨跌幅的均值算 RS。

    日线指标里没有现成 RSI 列，这里按常用口径（简单平均而非 Wilder 平滑）补一份，
    只用于爬虫面板展示与前端 status 派生，不参与任何选股/交易决策。
    """
    values = [float(value) for value in closes if value is not None and value == value]
    if len(values) <= period:
        return None
    window = values[-(period + 1):]
    gains = 0.0
    losses = 0.0
    for previous, current in zip(window, window[1:]):
        delta = current - previous
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    if gains == 0.0 and losses == 0.0:
        return None  # 区间内完全无波动，RS 无定义
    if losses == 0:
        return 100.0
    rs = gains / losses
    return round(100.0 - 100.0 / (1.0 + rs), 2)


def _ma_alignment(ma5: Optional[float], ma10: Optional[float], ma20: Optional[float]) -> Optional[str]:
    if ma5 is None or ma10 is None or ma20 is None:
        return None
    if ma5 > ma10 > ma20:
        return "多排"
    if ma5 < ma10 < ma20:
        return "空排"
    return "纠缠"


def _macd_status(dif: Optional[float], dea: Optional[float], hist: Optional[float]) -> Optional[str]:
    if dif is None or dea is None or hist is None:
        return None
    if dif > dea and hist > 0:
        return "多头"
    if dif < dea and hist < 0:
        return "空头"
    return "震荡"


def _rsi_status(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    if value >= 70:
        return "超买"
    if value <= 30:
        return "超卖"
    return "中性"


def _kdj_status(k: Optional[float], d: Optional[float]) -> Optional[str]:
    if k is None or d is None:
        return None
    if k >= 80 and d >= 80:
        return "超买"
    if k <= 20 and d <= 20:
        return "超卖"
    return "多头" if k > d else "空头"


def build_ohlc_payload(
    stock_code: str, *, days: int = 180, max_bars: int = 120, allow_browser: bool = True
) -> Dict[str, Any]:
    """用本地数据源组装一份与前端契约一致的 OHLC 载荷。

    ``allow_browser=False`` 时页面采集只走 HTTP：中控台的自动订阅用它，
    避免每切一只股票就在 2 核机器上启一次 Chromium（约占满一个核 20s）。
    """
    code = _normalize_code(stock_code)
    if not code:
        raise HTTPException(status_code=400, detail="stock_code 不能为空")

    from data_provider.base import DataFetcherManager

    manager = DataFetcherManager()
    try:
        df, source = manager.get_daily_data(code, days=days, min_rows=30)
    except Exception as exc:  # noqa: BLE001 - 取数失败按 502 返回，前端显示为空
        raise HTTPException(status_code=502, detail=f"行情获取失败: {exc}") from exc
    if df is None or getattr(df, "empty", True):
        raise HTTPException(status_code=404, detail=f"{code} 暂无可用日线")

    df = df.copy()
    if "timestamps" not in df.columns and "date" in df.columns:
        df = df.rename(columns={"date": "timestamps"})
    df = df.sort_values("timestamps").reset_index(drop=True)
    for column in ("open", "high", "low", "close"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")

    indicator_map: Dict[str, Any] = {}
    try:
        from src.core.kline_predictor import KLinePredictor

        if len(df) >= 20:
            indicator_map = KLinePredictor()._indicator_columns(df)
    except Exception:  # noqa: BLE001 - 指标失败不影响 OHLC 主产物
        indicator_map = {}

    bars: List[Dict[str, Any]] = []
    tail = df.tail(max_bars)
    volume_series = tail["volume"].tolist() if "volume" in tail.columns else [0.0] * len(tail)
    for (ts, open_value, high_value, low_value, close_value), volume_value in zip(
        tail[["timestamps", "open", "high", "low", "close"]].itertuples(index=False, name=None),
        volume_series,
        strict=True,
    ):
        bars.append(
            {
                "date": str(ts)[:10],
                "open": _num(open_value),
                "high": _num(high_value),
                "low": _num(low_value),
                "close": _num(close_value),
                "volume": _num(volume_value, 2),
            }
        )
    if not bars:
        raise HTTPException(status_code=404, detail=f"{code} 暂无可用日线")

    latest = bars[-1]
    ma5 = _tail(indicator_map.get("ma5"))
    ma10 = _tail(indicator_map.get("ma10"))
    ma20 = _tail(indicator_map.get("ma20"))
    boll_upper = _tail(indicator_map.get("boll_upper"))
    boll_lower = _tail(indicator_map.get("boll_lower"))
    macd_dif = _tail(indicator_map.get("macd_dif"))
    macd_dea = _tail(indicator_map.get("macd_dea"))
    macd_hist = _tail(indicator_map.get("macd_hist"))
    kdj_k = _tail(indicator_map.get("kdj_k"))
    kdj_d = _tail(indicator_map.get("kdj_d"))
    # RSI 与 BOLL 宽度日线指标里没有现成列，这里用原始收盘序列补算，
    # 让前端 MACD / RSI / BOLL 三格不再恒为 "--"。
    rsi_value = _rsi(df["close"].tolist())
    boll_width = None
    if ma20 and boll_upper is not None and boll_lower is not None:
        boll_width = _num((boll_upper - boll_lower) / ma20 * 100.0, 3)
    indicators = {
        "ma": {
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "alignment": _ma_alignment(ma5, ma10, ma20),
        },
        "macd": {
            "dif": macd_dif,
            "dea": macd_dea,
            "hist": macd_hist,
            "status": _macd_status(macd_dif, macd_dea, macd_hist),
        },
        "rsi": {"value": rsi_value, "status": _rsi_status(rsi_value)},
        "kdj": {
            "k": kdj_k,
            "d": kdj_d,
            "j": _tail(indicator_map.get("kdj_j")),
            "status": _kdj_status(kdj_k, kdj_d),
        },
        "boll": {
            "middle": ma20,
            "upper": boll_upper,
            "lower": boll_lower,
            "widthPct": boll_width,
        },
        "atr": _tail(indicator_map.get("atr14")),
    }
    close = latest.get("close")
    if close:
        indicators["atrPct"] = _num((indicators.get("atr") or 0.0) / close * 100.0, 3)
    if len(bars) >= 2 and bars[-2].get("close"):
        indicators["changePct"] = _num((close - bars[-2]["close"]) / bars[-2]["close"] * 100.0, 3)

    checksum = hashlib.sha256(
        json.dumps(bars, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    # 方案 1：渲染型采集。页面渲染 + 多源实时快照都在这里补齐，
    # 任一环节失败都降级为空产物，不阻断 OHLC 主链路。
    render = None
    live_snapshot: Dict[str, Any] = {}
    dynamic_channels: List[Dict[str, Any]] = []
    dom_artifact: Optional[Dict[str, Any]] = None
    render_ms = 0
    try:
        page_url = _page_url(code)
        started = time.perf_counter()
        render = render_page(page_url, allow_browser=allow_browser)
        render_ms = int((time.perf_counter() - started) * 1000)
        live_snapshot = build_live_snapshot(code, rendered_dom=bool(render.rendered))
        dynamic_channels = _build_dynamic_channels(code, render, live_snapshot)
        dom_artifact = _save_dom_artifact(code, render.html)
        if render.error:
            logger.info("[crawler] %s 采集降级(rendered=%s): %s", code, render.rendered, render.error)
    except Exception as exc:  # noqa: BLE001 - 采集增强失败不能影响 OHLC 产物
        logger.warning("[crawler] %s 渲染型采集失败: %s", code, exc)
        live_snapshot = live_snapshot or {
            "available": False,
            "tradeDate": None,
            "fetchedAt": _now_iso(),
            "sourceCount": 0,
            "open": None,
            "high": None,
            "low": None,
            "price": None,
            "close": None,
            "prevClose": None,
            "changePct": None,
            "renderedDom": False,
            "conflicts": [],
            "sources": [],
        }

    rendered = bool(render and render.rendered)
    if rendered:
        crawl_engine = "playwright"
    elif render is not None and render.ok:
        crawl_engine = "builtin-http"
    else:
        crawl_engine = "builtin-local"

    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "stockCode": code,
        "tradeDate": latest.get("date"),
        "source": source or "local",
        "crawlEngine": crawl_engine,
        "runtimeMode": "server",
        "fetchedAt": _now_iso(),
        "bars": bars,
        "latestBar": latest,
        "liveSnapshot": live_snapshot,
        "dynamicChannels": dynamic_channels,
        "domArtifact": dom_artifact,
        "indicators": indicators,
        "systemParams": {
            "days": days,
            "maxBars": max_bars,
            "pageUrl": render.url if render is not None else None,
            "renderEngine": crawl_engine,
            "renderMs": render_ms,
            "renderError": render.error if render is not None else None,
        },
        "dataQuality": {
            "ok": len(bars) >= 30,
            "bars": len(bars),
            "checks": [
                f"rows={len(bars)}",
                f"source={source or 'local'}",
                "indicators=" + ("ok" if indicator_map else "skipped"),
                f"render={'playwright' if rendered else 'http' if crawl_engine == 'builtin-http' else 'none'}",
                f"channels={len(dynamic_channels)}",
                "live=" + ("ok" if live_snapshot.get("available") else "unavailable"),
            ],
            "dynamicChannels": len(dynamic_channels),
            "rendered": rendered,
            "domNodes": render.node_count if render is not None else 0,
            "asyncRequests": render.async_request_count if render is not None else 0,
            "sourceConflicts": len(live_snapshot.get("conflicts") or []),
        },
        "checksum": checksum,
    }
    _write_json_atomic(_cache_path(code), payload)
    return payload


def cached_payload(stock_code: str, *, allow_stale: bool = True) -> Optional[Dict[str, Any]]:
    payload = _read_json(_cache_path(stock_code))
    if payload is None:
        return None
    age = _cached_age_seconds(payload)
    if not allow_stale and age is not None and age > CACHE_TTL_SECONDS:
        return None
    return payload


# ── 页面快照落库 ──────────────────────────────────────────────────────────────


class PageSnapshotUpload(BaseModel):
    stock_code: str = Field(..., min_length=1, max_length=32)
    run_id: str = Field(..., min_length=1, max_length=64)
    page_url: str = Field("", max_length=2048)
    page_title: Optional[str] = Field(None, max_length=512)
    round: int = 0
    progress: float = 0.0
    complete: bool = False
    candidate_count: int = 0
    visited_segments: int = 0
    total_segments: int = 0
    coverage: Dict[str, Any] = Field(default_factory=dict)
    # 单次请求最多 5000 条；前端按 500 条分片，避免大页面一次性打满网关。
    items: List[Dict[str, Any]] = Field(default_factory=list, max_length=5000)
    # 全站遍历扩展字段（缺省时退化为原来的单页行为）：
    page_key: str = Field("", max_length=1024)
    depth: int = Field(0, ge=0, le=16)
    link_count: int = Field(0, ge=0)
    links: List[str] = Field(default_factory=list, max_length=MAX_PAGE_LINKS)
    status: Literal["ok", "error", "skipped"] = "ok"
    error: Optional[str] = Field(None, max_length=512)
    chunk_index: int = Field(0, ge=0)
    total_chunks: int = Field(1, ge=1)
    final_chunk: bool = True


def _snapshot_path(stock_code: str, run_id: str) -> Path:
    safe_code = "".join(ch for ch in _normalize_code(stock_code) if ch.isalnum()) or "unknown"
    safe_run = "".join(ch for ch in str(run_id) if ch.isalnum() or ch in "-_") or "run"
    return _snapshot_dir() / f"{safe_code}__{safe_run}.json"


def _bounded_text(value: Any, limit: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, (str, int, float, bool)):
        return None
    return str(value)[:limit]


def _sanitize_json(value: Any, *, depth: int = 0) -> Any:
    """把不可控的采集载荷压到可序列化、可存储的边界内。

    只保留 JSON 原生类型；超长字符串截断、超深/超大容器裁剪、NaN/Inf 归零，
    避免异常载荷写坏账本或把文件无限放大。
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value[:MAX_JSON_STRING]
    if depth >= 5:
        return None
    if isinstance(value, list):
        return [_sanitize_json(item, depth=depth + 1) for item in value[:MAX_PAGE_LINKS]]
    if isinstance(value, dict):
        bounded: Dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 80 or not isinstance(key, str):
                break
            bounded[key[:120]] = _sanitize_json(item, depth=depth + 1)
        return bounded
    return None


def _item_key(item: Dict[str, Any]) -> str:
    for field in ("itemKey", "item_key", "id", "key"):
        value = item.get(field)
        text = _bounded_text(value, 512)
        if text and text.strip():
            return text.strip()
    point = item.get("point")
    if isinstance(point, dict):
        x = point.get("x")
        y = point.get("y")
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            return f"point:{round(x)}:{round(y)}"
    return ""


def _sanitize_item(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    item = _sanitize_json(raw)
    if not isinstance(item, dict):
        return None
    key = _item_key(item)
    if not key:
        return None
    item["itemKey"] = key
    element = item.get("element")
    if isinstance(element, dict):
        if "text" in element:
            element["text"] = _bounded_text(element.get("text"), MAX_ITEM_TEXT) or ""
        class_names = element.get("classNames")
        if isinstance(class_names, list):
            element["classNames"] = [
                text for text in (_bounded_text(name, 120) for name in class_names[:MAX_ITEM_CLASSES])
                if text
            ]
        attributes = element.get("attributes")
        if isinstance(attributes, dict):
            bounded_attributes: Dict[str, str] = {}
            for name, value in list(attributes.items())[:MAX_ITEM_ATTRIBUTES]:
                text = _bounded_text(value, 240)
                if text:
                    bounded_attributes[str(name)[:120]] = text
            element["attributes"] = bounded_attributes
    return item


def _merge_page_items(
    existing: Any,
    incoming: List[Dict[str, Any]],
) -> tuple[List[Dict[str, Any]], int, int, bool]:
    """按 itemKey 合并条目：分片/重试幂等，已落库条目永远不会被后续分片覆盖丢失。"""
    merged: List[Dict[str, Any]] = []
    index_by_key: Dict[str, int] = {}
    rejected = 0
    for position, raw in enumerate(existing if isinstance(existing, list) else []):
        if not isinstance(raw, dict):
            rejected += 1
            continue
        key = _item_key(raw)
        if not key:
            # 旧版快照可能缺少 itemKey：按位置补稳定 key，迁移时保留而不是丢弃。
            key = f"legacy:{position}"
        if key in index_by_key:
            continue
        index_by_key[key] = len(merged)
        merged.append(raw)
    added = 0
    for raw in incoming:
        item = _sanitize_item(raw)
        if item is None:
            rejected += 1
            continue
        key = _item_key(item)
        if key in index_by_key:
            merged[index_by_key[key]] = item
        elif len(merged) < MAX_PAGE_ITEMS:
            index_by_key[key] = len(merged)
            merged.append(item)
            added += 1
        else:
            rejected += 1
    return merged, added, rejected, len(merged) >= MAX_PAGE_ITEMS


def _page_key_of(upload: PageSnapshotUpload) -> str:
    raw = upload.page_key or upload.page_url or "__page__"
    return raw.strip()[:1024] or "__page__"


def _legacy_pages(previous: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    pages = previous.get("pages")
    if isinstance(pages, dict) and pages:
        return {
            str(key): value
            for key, value in pages.items()
            if isinstance(value, dict)
        }
    # 迁移旧格式（items 平铺在顶层）为单页账本，避免升级后历史数据不可见。
    if previous.get("items"):
        key = str(previous.get("pageUrl") or "__page__")[:1024]
        pages = {
            key: {
                "pageKey": key,
                "pageUrl": previous.get("pageUrl") or "",
                "pageTitle": previous.get("pageTitle"),
                "depth": 0,
                "status": "ok",
                "items": previous.get("items") or [],
                "scanRound": previous.get("scanRound", 0),
                "progress": previous.get("progress", 0.0),
                "complete": previous.get("complete", False),
                "candidateCount": previous.get("candidateCount", 0),
                "visitedSegments": previous.get("visitedSegments", 0),
                "totalSegments": previous.get("totalSegments", 0),
                "coverage": previous.get("coverage") or {},
                "startedAt": previous.get("startedAt") or previous.get("updatedAt"),
                "updatedAt": previous.get("updatedAt"),
            }
        }
        return pages
    return {}


def _pages_summary(pages: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for key, page in pages.items():
        items = page.get("items") if isinstance(page.get("items"), list) else []
        rows.append({
            "pageKey": page.get("pageKey") or key,
            "pageUrl": page.get("pageUrl") or "",
            "pageTitle": page.get("pageTitle") or "",
            "depth": int(page.get("depth") or 0),
            "status": page.get("status") or "ok",
            "error": page.get("error"),
            "itemCount": len(items),
            "progress": page.get("progress") or 0.0,
            "complete": bool(page.get("complete")),
            "updatedAt": page.get("updatedAt"),
        })
    rows.sort(key=lambda row: (row["depth"], row["pageUrl"]))
    return rows


def save_page_snapshot(upload: PageSnapshotUpload) -> Dict[str, Any]:
    path = _snapshot_path(upload.stock_code, upload.run_id)
    now = _now_iso()
    previous = _read_json(path) or {}
    started_at = previous.get("startedAt") or now
    pages = _legacy_pages(previous)
    page_key = _page_key_of(upload)
    page = dict(pages.get(page_key) or {})
    merged_items, added, rejected, truncated = _merge_page_items(page.get("items"), upload.items)
    page.update(
        {
            "pageKey": page_key,
            "pageUrl": upload.page_url,
            "pageTitle": upload.page_title or "",
            "depth": int(upload.depth),
            "status": upload.status,
            "error": upload.error or None,
            "scanRound": int(upload.round),
            "progress": round(float(upload.progress or 0.0), 4),
            "complete": bool(upload.complete),
            "candidateCount": int(upload.candidate_count or 0),
            "visitedSegments": int(upload.visited_segments or 0),
            "totalSegments": int(upload.total_segments or 0),
            "coverage": _sanitize_json(upload.coverage or {}),
            "links": [text for text in (_bounded_text(url, 2048) for url in upload.links) if text][
                :MAX_PAGE_LINKS
            ],
            "linkCount": max(int(upload.link_count or 0), len(upload.links)),
            "chunkIndex": int(upload.chunk_index),
            "totalChunks": int(upload.total_chunks),
            "finalChunk": bool(upload.final_chunk),
            "items": merged_items,
            "itemCount": len(merged_items),
            "itemsRejected": int(page.get("itemsRejected") or 0) + rejected,
            "itemsTruncated": truncated,
            "startedAt": page.get("startedAt") or now,
            "updatedAt": now,
        }
    )
    pruned = 0
    if page_key in pages or len(pages) < MAX_SITE_PAGES:
        pages[page_key] = page
    else:
        # 超过 run 的页面上限：优先淘汰最早更新的已完成页，保留当前页。
        finished = sorted(
            (
                (str(value.get("updatedAt") or ""), key)
                for key, value in pages.items()
                if bool(value.get("complete"))
            ),
        )
        if finished:
            pages.pop(finished[0][1], None)
            pages[page_key] = page
            pruned += 1
        else:
            pages[page_key] = page
            pruned = 1

    total_items = sum(
        len(value.get("items") or []) for value in pages.values() if isinstance(value, dict)
    )
    stored = {
        # 顶层字段保持旧契约（最新页），供既有前端与导出脚本继续读取。
        "runId": upload.run_id,
        "stockCode": _normalize_code(upload.stock_code),
        "pageKey": page_key,
        "pageUrl": page["pageUrl"],
        "pageTitle": page["pageTitle"],
        "scanRound": page["scanRound"],
        "progress": page["progress"],
        "complete": page["complete"],
        "candidateCount": page["candidateCount"],
        "visitedSegments": page["visitedSegments"],
        "totalSegments": page["totalSegments"],
        "coverage": page["coverage"],
        "links": page["links"],
        "linkCount": page["linkCount"],
        "status": page["status"],
        "error": page["error"],
        "startedAt": started_at,
        "updatedAt": now,
        "items": merged_items,
        "pages": pages,
        "pageCount": len(pages),
        "itemCount": total_items,
        "pagesPruned": pruned,
    }
    _write_json_atomic(path, stored)
    return {
        "runId": upload.run_id,
        "storedItems": added,
        "pageItemCount": len(merged_items),
        "itemCount": total_items,
        "pageCount": len(pages),
        "itemsRejected": rejected,
        "itemsTruncated": truncated,
        "progress": stored["progress"],
        "complete": stored["complete"],
        "updatedAt": now,
    }


def latest_page_snapshot(stock_code: str, *, max_items: int = 500) -> Optional[Dict[str, Any]]:
    code = "".join(ch for ch in _normalize_code(stock_code) if ch.isalnum()) or "unknown"
    candidates = sorted(
        _snapshot_dir().glob(f"{code}__*.json"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for candidate in candidates:
        stored = _read_json(candidate)
        if stored is None:
            continue
        pages = _legacy_pages(stored)
        items = stored.get("items")
        if not isinstance(items, list):
            items = pages.get(str(stored.get("pageKey") or ""), {}).get("items") or []
        total_items = sum(
            len(value.get("items") or []) for value in pages.values() if isinstance(value, dict)
        )
        return {
            **{key: value for key, value in stored.items() if key != "items"},
            "itemCount": max(total_items, len(items)),
            "items": items[:max_items],
            "itemsTruncated": len(items) > max_items,
            "pages": _pages_summary(pages),
            "pageCount": len(pages),
        }
    return None


def _enabled() -> bool:
    return str(os.getenv("DSA_CRAWLER_ENABLED", "1")).strip().lower() not in {"0", "false", "no", "off"}


def crawler_status() -> Dict[str, Any]:
    cache_entries: List[Dict[str, Any]] = []
    for path in _cache_dir().glob("*.json"):
        payload = _read_json(path) or {}
        age = _cached_age_seconds(payload)
        cache_entries.append(
            {
                "stockCode": payload.get("stockCode") or path.stem,
                "ageSeconds": round(age) if age is not None else None,
            }
        )
    cache_entries.sort(key=lambda item: item.get("ageSeconds") or 0)
    enabled = _enabled()
    renderer = renderer_status()
    return {
        "enabled": enabled,
        "available": True,
        "engine": renderer["engine"],
        "runtimeMode": "server",
        "modulePathConfigured": renderer["modulePathConfigured"],
        "browserPathConfigured": renderer["browserPathConfigured"],
        "cacheEntries": len(cache_entries),
        "cacheTtlSeconds": CACHE_TTL_SECONDS,
        "lastRuns": cache_entries[:10],
        "cachedCodes": cache_entries[:50],
        "targetRules": {"days": 180, "maxBars": 120, "schemaVersion": SCHEMA_VERSION},
        "renderer": renderer,
    }


# ── 路由 ─────────────────────────────────────────────────────────────────────


class CrawlerRunRequest(BaseModel):
    stock_code: str = Field(..., min_length=1, max_length=32)
    force: bool = True


@router.get("/status", summary="爬虫引擎与缓存状态")
def get_status(actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return {"success": True, "data": crawler_status()}


@router.get("/latest/{stock_code}", summary="最近一次 OHLC 抓取产物")
def get_latest(stock_code: str, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    payload = cached_payload(stock_code)
    return {"success": True, "data": payload}


@router.post("/run", summary="组装（或复用缓存）个股 OHLC 抓取产物")
async def run_crawler(body: CrawlerRunRequest, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    if not _enabled():
        raise HTTPException(status_code=503, detail="爬虫功能已关闭（DSA_CRAWLER_ENABLED=0）")
    if not body.force:
        hit = cached_payload(body.stock_code, allow_stale=False)
        if hit is not None:
            return {"success": True, "data": hit}
    if not acquire_build_slot():
        # 已有采集在跑：立刻返回现有产物（可过期），不排队占线程把整页拖死
        hit = cached_payload(body.stock_code)
        if hit is not None:
            return {"success": True, "data": hit, "busy": True}
        raise HTTPException(status_code=409, detail="采集任务进行中，请稍后重试")
    try:
        payload = await run_in_threadpool(build_ohlc_payload, body.stock_code)
    except Exception as exc:
        # 订阅了该股的客户端要立刻看到失败，而不是等下一次轮询
        try:
            from src.nodes.web.websocket import manager as ws_manager

            await ws_manager.broadcast_crawler_error(body.stock_code, str(exc))
        except Exception:  # noqa: BLE001 - 推送失败不影响 HTTP 响应
            pass
        raise
    finally:
        release_build_slot()
    # 前端 CrawlerSpiderController 订阅的是 crawler_ohlc 通道，REST 产物同步推一份
    try:
        from src.nodes.web.websocket import manager as ws_manager

        await ws_manager.broadcast_crawler_ohlc(
            str(payload.get("stockCode") or body.stock_code), payload
        )
    except Exception:  # noqa: BLE001 - WS 推送失败不影响 HTTP 响应
        pass
    return {"success": True, "data": payload}


@router.post("/page-snapshot", summary="全页采集结果落库（分片幂等合并 / 多页账本）")
def post_page_snapshot(body: PageSnapshotUpload, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    try:
        with _LOCK:
            result = save_page_snapshot(body)
    except Exception as exc:  # noqa: BLE001 - 落库失败要明确回传，不能静默丢数据
        logger.exception("[crawler] %s 页面快照落库失败", body.stock_code)
        raise HTTPException(status_code=500, detail=f"页面快照落库失败: {exc}") from exc
    return {"success": True, "data": result}


@router.get("/page-snapshot/latest/{stock_code}", summary="最近一次全页采集快照")
def get_latest_page_snapshot(stock_code: str, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return {"success": True, "data": latest_page_snapshot(stock_code)}
