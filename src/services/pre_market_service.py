# -*- coding: utf-8 -*-
"""开盘前市场分析服务 (Pre-Market Analysis Service)

职责：
1. 每个交易日开盘前，收集隔夜美股、韩国股市与全球主要市场指数表现；
2. 采集风险偏好代理指标（VIX / 美债收益率 / 美元 / 原油 / 黄金）与美股量能；
3. 汇总 A 股行业 / 概念 / 地域板块涨跌数据；
4. 用透明、可解释的规则模型研判当日 A 股板块的可能涨跌方向；
5. 生成多章节标准化报告（市场态势 / 全球市场 / 策略建议 / 风险提示）；
6. 结果按交易日持久化（同一交易日只保留一份），并提供背景定时调度。

研判口径（科学、客观、可复核）：
- 全球综合分 global_score = Σ(分组权重 × 该组指数平均涨跌幅)。
  权重：美股 0.40、韩国 0.20、港股 0.15、日股 0.15、欧洲 0.10；
  某组数据缺失时按剩余权重归一化（缺失范围在 data_status 中明确标注）。
- 风险姿态：global_score ≥ +0.5 → 偏多(risk_on)；≤ -0.5 → 偏空(risk_off)；否则中性。
- 板块预期分 = 板块自身涨跌幅 × 0.6 + global_score × 0.4（板块趋势为主、外围影响为辅）。
- 板块方向：预期分 ≥ +0.3 → 看涨；≤ -0.3 → 看跌；否则中性观望。
- 配置建议：偏多 核心40/卫星35/主题25；中性 45/35/20；偏空 55/30/15。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime
from datetime import time as dtime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.storage import DatabaseManager, PreMarketAnalysis

logger = logging.getLogger(__name__)

CN_TZ = ZoneInfo("Asia/Shanghai")

# 指数分组：label 展示名 / weight 权重 / indices 组内指数代码
INDEX_GROUPS: Dict[str, Dict[str, Any]] = {
    "us": {"label": "隔夜美股", "weight": 0.40, "indices": ["SPX", "IXIC", "DJI"]},
    "kr": {"label": "韩国股市", "weight": 0.20, "indices": ["KS11", "KQ11"]},
    "hk": {"label": "港股", "weight": 0.15, "indices": ["HSI", "HSTECH", "HSCEI"]},
    "jp": {"label": "日股", "weight": 0.15, "indices": ["N225", "TOPX"]},
    "eu": {"label": "欧洲股市", "weight": 0.10, "indices": ["GDAXI", "FTSE", "STOXX50"]},
}

# 欧洲指数 Yahoo Finance 符号
EU_INDEX_SYMBOLS: Dict[str, Tuple[str, str]] = {
    "GDAXI": ("^GDAXI", "德国DAX"),
    "FTSE": ("^FTSE", "英国富时100"),
    "STOXX50": ("^STOXX50E", "欧洲斯托克50"),
}

# 风险偏好 / 宏观代理指标（Yahoo Finance 符号）
MACRO_SYMBOLS: Dict[str, Dict[str, str]] = {
    "VIX": {"symbol": "^VIX", "name": "恐慌指数VIX"},
    "TNX": {"symbol": "^TNX", "name": "美债10Y收益率"},
    "DXY": {"symbol": "DX-Y.NYB", "name": "美元指数"},
    "WTI": {"symbol": "CL=F", "name": "WTI原油"},
    "GOLD": {"symbol": "GC=F", "name": "COMEX黄金"},
}

# 美股三大指数量能补充（Yahoo Finance 符号）
US_VOLUME_SYMBOLS: Dict[str, Tuple[str, str]] = {
    "SPX": ("^GSPC", "标普500"),
    "IXIC": ("^IXIC", "纳斯达克"),
    "DJI": ("^DJI", "道琼斯"),
}

RISK_ON_THRESHOLD = 0.5
RISK_OFF_THRESHOLD = -0.5
SECTOR_UP_THRESHOLD = 0.3
SECTOR_DOWN_THRESHOLD = -0.3
SECTOR_MOMENTUM_WEIGHT = 0.6
GLOBAL_FACTOR_WEIGHT = 0.4

POSTURE_LABELS = {
    "risk_on": "偏多",
    "neutral": "中性",
    "risk_off": "偏空",
}

DIRECTION_LABELS = {
    "up": "看涨",
    "down": "看跌",
    "flat": "中性",
}

# 不同风险姿态下的资产配置比例（核心 / 卫星 / 主题）
ALLOCATION_BY_POSTURE: Dict[str, Dict[str, int]] = {
    "risk_on": {"core": 40, "satellite": 35, "theme": 25},
    "neutral": {"core": 45, "satellite": 35, "theme": 20},
    "risk_off": {"core": 55, "satellite": 30, "theme": 15},
}

# 风险提示章节（监测指标 + 应对预案，结合当日数据动态填充）
RISK_ITEMS = [
    {
        "key": "macro",
        "name": "宏观经济风险",
        "monitor": "美债10Y收益率、美元指数、CPI/PMI 等宏观数据发布日历",
        "plan": "经济数据不及预期时主动降仓，回避高估值成长方向，转向现金流稳定的核心资产",
    },
    {
        "key": "policy",
        "name": "政策变动风险",
        "monitor": "国内重要会议与监管新规发布、行业政策窗口",
        "plan": "优先配置政策明确支持方向（如新质生产力、设备更新等），避免博弈未落地政策",
    },
    {
        "key": "liquidity",
        "name": "市场流动性风险",
        "monitor": "沪深京三市成交额、北向资金（陆股通）流向、SHIBOR 短端利率",
        "plan": "成交额连续萎缩时控制单日加仓节奏，保留 2-3 成现金缓冲应对波动",
    },
    {
        "key": "international",
        "name": "国际市场波动风险",
        "monitor": "VIX 恐慌指数、美股盘前期货、美元/人民币汇率",
        "plan": "VIX 快速上行或隔夜外围大幅波动时，推迟追高并设置更严格止损",
    },
]


def today_cn() -> date:
    """按北京时间取今日日期，避免服务器时区偏差。"""
    return datetime.now(CN_TZ).date()


def _cn_now() -> datetime:
    return datetime.now(CN_TZ)


def _normalize_window(value: str, default: str) -> dtime:
    try:
        hour, minute = (value or default).strip().split(":")
        return dtime(int(hour), int(minute))
    except (TypeError, ValueError):
        try:
            hour, minute = default.strip().split(":")
            return dtime(int(hour), int(minute))
        except (TypeError, ValueError):
            return dtime(8, 0)


def _is_in_window(now: datetime, start: dtime, end: dtime) -> bool:
    current = now.time()
    if start <= end:
        return start <= current <= end
    # 跨午夜窗口（如 23:00-01:00）
    return current >= start or current <= end


def _yf_snapshot(symbol: str, name: str) -> Optional[Dict[str, Any]]:
    """从 Yahoo Finance 取最近两个有效交易日的收盘快照（fail-open，防同日 0.00% 假象）。"""
    import yfinance as yf

    symbols = [symbol] if isinstance(symbol, str) else list(symbol)

    for sym in symbols:
        try:
            ticker = yf.Ticker(sym)
            hist = ticker.history(period="10d")
            if hist is None or hist.empty:
                continue
            # 剔除交易日为空的最后一行（期货等非交易日快照）
            hist = hist.dropna(subset=["Close"])
            if hist.empty:
                continue

            today_row = hist.iloc[-1]
            price = float(today_row["Close"])
            prev_close = None

            if len(hist) >= 2:
                prev_row = hist.iloc[-2]
                prev_close = float(prev_row["Close"])
            else:
                try:
                    fast_pc = getattr(ticker, "fast_info", None)
                    if fast_pc and getattr(fast_pc, "previous_close", None):
                        prev_close = float(fast_pc.previous_close)
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("前收盘获取失败（后续判空处理）")
                    pass
                if prev_close is None:
                    hist_mo = ticker.history(period="1mo")
                    if hist_mo is not None and not hist_mo.empty:
                        hist_mo = hist_mo.dropna(subset=["Close"])
                        if len(hist_mo) >= 2:
                            prev_close = float(hist_mo.iloc[-2]["Close"])

            if prev_close is None or prev_close <= 0:
                prev_close = price

            change = round(price - prev_close, 4)
            change_pct = round(change / prev_close * 100, 2) if prev_close else 0.0
            try:
                last_index = hist.index[-1]
                as_of = (
                    last_index.strftime("%Y-%m-%d")
                    if hasattr(last_index, "strftime")
                    else str(last_index)[:10]
                )
            except Exception:  # noqa: BLE001 - 日期元数据缺失不阻塞快照
                as_of = ""
            return {
                "name": name,
                "current": round(price, 2),
                "change": change,
                "change_pct": change_pct,
                "prev_close": round(prev_close, 2),
                "as_of": as_of,
                "source": "yfinance",
            }
        except Exception as exc:  # noqa: BLE001 - 单指标失败不阻塞整体
            logger.debug("[PreMarket] 获取 %s(%s) 失败: %s", name, sym, exc)
            continue

    logger.warning("[PreMarket] 所有符号尝试均失败: %s(%s)", name, symbol)
    return None


class PreMarketAnalysisService:
    """开盘前市场分析服务：数据收集 + 规则研判 + 报告生成 + 持久化。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()
        # 开盘前预拉：每个交易日只预热一次全市场快照（缓存供分析高峰复用）
        self._warmed_date: Optional[str] = None

    # ------------------------------------------------------------------
    # 数据收集
    # ------------------------------------------------------------------
    def _collect_indices(self) -> Dict[str, List[Dict[str, Any]]]:
        """按分组收集指数行情（fail-open：单组失败不影响整体）。"""
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        collected: Dict[str, List[Dict[str, Any]]] = {}

        def _fetch(region: str) -> List[Dict[str, Any]]:
            try:
                return manager.get_main_indices(region=region) or []
            except Exception as exc:  # noqa: BLE001 - fail-open
                logger.warning("[PreMarket] 获取 %s 指数失败: %s", region, exc)
                return []

        for region, meta in INDEX_GROUPS.items():
            if region == "eu":
                rows = self._fetch_european_indices()
            else:
                rows = _fetch(region)
            # 按分组白名单过滤：数据源的 us 区域会额外带出 VIX 恐慌指数等非成分行，
            # 若不按 INDEX_GROUPS[region]["indices"] 过滤就会被等权平均进「隔夜美股」，
            # 把组均值符号拉反（实测三大指数 -0.64/-0.82/-1.04 全跌，混入 VIX +4.20 后
            # 组均值变成 +0.52，global_score 与风险姿态随之反转）。顺带固定输出顺序。
            allow = meta.get("indices") or []
            if allow:
                picked = {str(r.get("code") or "").upper(): r for r in rows}
                rows = [picked[c] for c in allow if c in picked]
            collected[region] = self._stamp_index_rows(rows)
        return collected

    @staticmethod
    def _stamp_index_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """给每条指数行补来源与抓取时间，便于评估层判断新鲜度/是否走了旧快照。"""
        stamped_at = _cn_now().isoformat(timespec="seconds")
        result: List[Dict[str, Any]] = []
        for row in rows or []:
            item = dict(row)
            item.setdefault("source", "live")
            item.setdefault("fetched_at", stamped_at)
            result.append(item)
        return result

    def _fetch_european_indices(self) -> List[Dict[str, Any]]:
        """欧洲主要指数（yfinance 直连，失败软降级）。"""
        try:
            results = []
            for code, (symbol, name) in EU_INDEX_SYMBOLS.items():
                snapshot = _yf_snapshot(symbol, name)
                if snapshot is None:
                    continue
                results.append({
                    "code": code,
                    "name": name,
                    "current": snapshot["current"],
                    "change": snapshot["change"],
                    "change_pct": snapshot["change_pct"],
                    "prev_close": snapshot["prev_close"],
                    "as_of": snapshot.get("as_of", ""),
                    "source": snapshot.get("source", "yfinance"),
                    "fetched_at": _cn_now().isoformat(timespec="seconds"),
                })
            return results
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PreMarket] yfinance 不可用，跳过欧洲指数: %s", exc)
            return []

    def _collect_macro(self) -> Dict[str, Any]:
        """采集风险偏好 / 宏观代理指标（VIX、美债、美元、原油、黄金）。"""
        items: List[Dict[str, Any]] = []
        for code, meta in MACRO_SYMBOLS.items():
            snapshot = _yf_snapshot(meta["symbol"], meta["name"])
            if snapshot is None:
                continue
            items.append({"code": code, **snapshot})
        return {"items": items, "collected_at": _cn_now().isoformat(timespec="seconds")}

    def _collect_us_volume(self) -> Dict[str, Any]:
        """美股三大指数最近交易日量能（对比前一交易日，标注放量/缩量）。"""
        import yfinance as yf

        result: Dict[str, Any] = {"items": {}, "collected_at": _cn_now().isoformat(timespec="seconds")}
        for code, (symbol, name) in US_VOLUME_SYMBOLS.items():
            try:
                hist = yf.Ticker(symbol).history(period="10d")
                if hist is None or hist.empty:
                    continue
                hist = hist.dropna(subset=["Close"])
                if hist.empty:
                    continue
                volume = float(hist.iloc[-1].get("Volume") or 0)
                prev_volume = float(hist.iloc[-2].get("Volume") or 0) if len(hist) > 1 else 0
                ratio = volume / prev_volume if prev_volume else None
                result["items"][code] = {
                    "name": name,
                    "volume": int(volume),
                    "prev_volume": int(prev_volume),
                    "ratio": round(ratio, 2) if ratio else None,
                }
            except Exception as exc:  # noqa: BLE001 - 单指数量能失败不影响整体
                logger.warning("[PreMarket] 获取 %s 量能失败: %s", name, exc)
        return result

    def _collect_sectors(self) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """A 股行业 / 概念 / 地域板块涨跌榜（fail-open）。"""
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        result: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}

        collectors = {
            "industry": ("行业板块", manager.get_sector_rankings),
            "concept": ("概念板块", manager.get_concept_rankings),
            "region": ("地域板块", manager.get_region_rankings),
        }
        for key, (label, fn) in collectors.items():
            top: List[Dict[str, Any]] = []
            bottom: List[Dict[str, Any]] = []
            try:
                top, bottom = fn(n=10)
            except Exception as exc:  # noqa: BLE001 - fail-open
                logger.warning("[PreMarket] 获取 %s 排行失败: %s", label, exc)
            result[key] = {"label": label, "top": top or [], "bottom": bottom or []}
        return result

    # ------------------------------------------------------------------
    # 规则研判
    # ------------------------------------------------------------------
    def _analyze(
        self,
        indices: Dict[str, List[Dict]],
        sectors: Dict[str, Dict],
        macro: Optional[Dict[str, Any]] = None,
        us_volume: Optional[Dict[str, Any]] = None,
        cross_border: Optional[Dict[str, Any]] = None,
        record_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        macro = macro or {"items": [], "collected_at": None}
        us_volume = us_volume or {"items": {}, "collected_at": None}
        cross_border = cross_border or {"northbound": None, "southbound": None}
        collected_at = _cn_now().isoformat(timespec="seconds")

        groups: List[Dict[str, Any]] = []
        weighted_total = 0.0
        weight_sum = 0.0

        for region, meta in INDEX_GROUPS.items():
            items = indices.get(region) or []
            change_pcts = [
                float(item.get("change_pct", 0.0))
                for item in items
                if item.get("change_pct") is not None
            ]
            if not change_pcts:
                continue
            avg = sum(change_pcts) / len(change_pcts)
            groups.append({
                "region": region,
                "label": meta["label"],
                "weight": meta["weight"],
                "indices": items,
                "avg_change_pct": round(avg, 2),
            })
            weighted_total += meta["weight"] * avg
            weight_sum += meta["weight"]

        if weight_sum > 0:
            global_score = weighted_total / weight_sum
        else:
            global_score = 0.0

        if global_score >= RISK_ON_THRESHOLD:
            posture = "risk_on"
        elif global_score <= RISK_OFF_THRESHOLD:
            posture = "risk_off"
        else:
            posture = "neutral"

        # 构建全球指数与宏观映射供板块共振计算
        global_map: Dict[str, float] = {}
        for region_items in indices.values():
            for it in region_items:
                c = it.get("code")
                p = it.get("change_pct")
                if c and p is not None:
                    global_map[c] = float(p)

        macro_map: Dict[str, float] = {}
        for it in macro.get("items", []):
            c = it.get("code")
            p = it.get("change_pct")
            if c and p is not None:
                macro_map[c] = float(p)

        from src.services.sector_standardization_service import get_sector_standardization_service
        sec_service = get_sector_standardization_service()

        sector_groups: List[Dict[str, Any]] = []
        for key in ("industry", "concept", "region"):
            meta = sectors.get(key) or {}
            top_raw = meta.get("top") or []
            bottom_raw = meta.get("bottom") or []
            boards = top_raw + bottom_raw
            judged = []
            for idx, board in enumerate(boards):
                change_pct = float(board.get("change_pct", 0.0) or 0.0)
                expected = SECTOR_MOMENTUM_WEIGHT * change_pct + GLOBAL_FACTOR_WEIGHT * global_score
                if expected >= SECTOR_UP_THRESHOLD:
                    direction = "up"
                elif expected <= SECTOR_DOWN_THRESHOLD:
                    direction = "down"
                else:
                    direction = "flat"
                in_top = idx < len(top_raw)

                # 测算标准化加权综合指标（上涨综合指标/下跌综合指标/全球共振）
                comp_indicators = sec_service.calculate_composite_indicators(
                    board=board,
                    global_score=global_score,
                    global_indices_map=global_map,
                    macro_map=macro_map,
                )

                drivers = self._build_drivers(
                    key=key,
                    name=board.get("name", ""),
                    change_pct=change_pct,
                    expected=expected,
                    direction=direction,
                    global_score=global_score,
                    rank=(idx + 1) if in_top else (idx - len(top_raw) + 1),
                    in_top=in_top,
                )

                judged.append({
                    "name": board.get("name", ""),
                    "standard_name": comp_indicators.get("standard_name", board.get("name", "")),
                    "style_name": comp_indicators.get("style_name", "通用"),
                    "change_pct": round(change_pct, 2),
                    "expected_score": round(expected, 2),
                    "direction": direction,
                    "direction_label": DIRECTION_LABELS[direction],
                    "bullish_composite_index": comp_indicators.get("bullish_composite_index", 50.0),
                    "bearish_composite_index": comp_indicators.get("bearish_composite_index", 50.0),
                    "composite_grade": comp_indicators.get("composite_grade", "均衡震荡"),
                    "volume_ratio": comp_indicators.get("volume_ratio", 1.0),
                    "resonance_score": comp_indicators.get("resonance_score", 0.0),
                    "drivers": drivers,
                })
            sector_groups.append({
                "key": key,
                "label": meta.get("label", key),
                "top": judged[: len(top_raw)],
                "bottom": judged[len(top_raw):],
            })

        coverage = round(weight_sum, 2)
        data_status = self._build_data_status(groups, indices, collected_at)
        summary = self._build_summary(posture, global_score, groups, data_status, macro)

        # 全链路外围向 A 股传导通道与大盘开盘预期量化测算
        transmission_channels = self._compute_transmission_channels(
            indices=indices,
            macro=macro,
            global_score=global_score,
            cross_border=cross_border,
        )
        open_forecast = self._compute_open_forecast(
            global_score=global_score,
            channels=transmission_channels,
            posture=posture,
        )

        report = self._build_report(
            posture=posture,
            global_score=global_score,
            groups=groups,
            macro=macro,
            us_volume=us_volume,
            cross_border=cross_border,
            data_status=data_status,
            sector_groups=sector_groups,
            collected_at=collected_at,
        )
        return {
            "record_date": (record_date or today_cn()).isoformat(),
            "risk_posture": posture,
            "posture_label": POSTURE_LABELS[posture],
            "global_score": round(global_score, 2),
            "coverage": coverage,
            "summary": summary,
            "index_groups": groups,
            "sector_groups": sector_groups,
            "macro": macro,
            "us_volume": us_volume,
            "cross_border": cross_border,
            "data_status": data_status,
            "transmission_channels": transmission_channels,
            "open_forecast": open_forecast,
            "report": report,
        }

    @staticmethod
    def _compute_transmission_channels(
        indices: Dict[str, List[Dict]],
        macro: Dict[str, Any],
        global_score: float,
        cross_border: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """量化计算外围向 A 股四大核心通道的传导效应与赛道映射。"""
        code_pct: Dict[str, float] = {}
        for region_items in indices.values():
            for it in region_items:
                c = it.get("code")
                p = it.get("change_pct")
                if c and p is not None:
                    code_pct[c] = float(p)

        for it in macro.get("items", []):
            c = it.get("code")
            p = it.get("change_pct")
            if c and p is not None:
                code_pct[c] = float(p)

        # 1. 科技成长通道 (Tech Growth)
        ixic_pct = code_pct.get("IXIC", 0.0)
        hstech_pct = code_pct.get("HSTECH", 0.0)
        kq11_pct = code_pct.get("KQ11", 0.0)
        tech_score = round(0.5 * ixic_pct + 0.3 * hstech_pct + 0.2 * kq11_pct, 2)
        tech_intensity = "强力提振" if tech_score >= 1.0 else "温和利好" if tech_score >= 0.3 else "承压调整" if tech_score <= -0.5 else "中性平稳"
        tech_direction = "up" if tech_score >= 0.3 else "down" if tech_score <= -0.3 else "flat"

        tech_channel = {
            "channel_id": "tech_growth",
            "name": "科技成长通道",
            "icon": "🚀",
            "score": tech_score,
            "direction": tech_direction,
            "intensity": tech_intensity,
            "external_sources": [
                {"name": "纳斯达克", "code": "IXIC", "change_pct": ixic_pct},
                {"name": "恒生科技", "code": "HSTECH", "change_pct": hstech_pct},
                {"name": "韩国KOSDAQ", "code": "KQ11", "change_pct": kq11_pct},
            ],
            "ashare_targets": ["半导体芯片", "AI算力", "消费电子", "机器人", "通信设备"],
            "transmission_logic": "美股科技巨头与亚太科技链共振，直接映射 A 股硬科技与高贝塔成长股开盘情绪与估值预期。",
        }

        # 2. 核心蓝筹与外资通道 (Blue-Chip & Foreign Capital)
        hsi_pct = code_pct.get("HSI", 0.0)
        spx_pct = code_pct.get("SPX", 0.0)
        dxy_pct = code_pct.get("DXY", 0.0)
        usdcnh_pct = code_pct.get("USDCNH", 0.0)
        bluechip_score = round(0.45 * hsi_pct + 0.35 * spx_pct - 0.20 * usdcnh_pct, 2)
        bluechip_intensity = "外资共振提振" if bluechip_score >= 0.8 else "权重支撑良好" if bluechip_score >= 0.2 else "外资流出承压" if bluechip_score <= -0.5 else "中性博弈"
        bluechip_direction = "up" if bluechip_score >= 0.2 else "down" if bluechip_score <= -0.3 else "flat"

        bluechip_channel = {
            "channel_id": "bluechip_foreign",
            "name": "核心蓝筹与外资通道",
            "icon": "🏛️",
            "score": bluechip_score,
            "direction": bluechip_direction,
            "intensity": bluechip_intensity,
            "external_sources": [
                {"name": "恒生指数", "code": "HSI", "change_pct": hsi_pct},
                {"name": "标普500", "code": "SPX", "change_pct": spx_pct},
                {"name": "美元指数", "code": "DXY", "change_pct": dxy_pct},
            ],
            "ashare_targets": ["白酒食品", "银行金融", "中字头央国企", "新能源整车"],
            "transmission_logic": "港股核心资产及人民币汇率预期引导北向资金与机构配置，决定沪深300及大盘指数托底强度。",
        }

        # 3. 大宗顺周期与通胀通道 (Commodity & Cyclicals)
        wti_pct = code_pct.get("WTI", 0.0)
        gold_pct = code_pct.get("GOLD", 0.0)
        cyclical_score = round(0.5 * wti_pct + 0.5 * gold_pct, 2)
        cyclical_intensity = "大宗商品暴涨催化" if cyclical_score >= 1.2 else "资源通胀升温" if cyclical_score >= 0.4 else "大宗承压回调" if cyclical_score <= -0.6 else "中性平衡"
        cyclical_direction = "up" if cyclical_score >= 0.4 else "down" if cyclical_score <= -0.4 else "flat"

        cyclical_channel = {
            "channel_id": "cyclical_commodity",
            "name": "顺周期与大宗通道",
            "icon": "⛏️",
            "score": cyclical_score,
            "direction": cyclical_direction,
            "intensity": cyclical_intensity,
            "external_sources": [
                {"name": "WTI原油", "code": "WTI", "change_pct": wti_pct},
                {"name": "COMEX黄金", "code": "GOLD", "change_pct": gold_pct},
            ],
            "ashare_targets": ["有色金属", "贵金属", "石油石化", "煤炭开采", "基础化工"],
            "transmission_logic": "全球大宗商品价格直接影响上游资源类上市公司现货定价与输入性通胀/避险预期。",
        }

        # 4. 流动性与避险情绪通道 (Macro & Liquidity)
        vix_pct = code_pct.get("VIX", 0.0)
        tnx_pct = code_pct.get("TNX", 0.0)
        macro_score = round(-0.5 * (vix_pct / 5.0) - 0.5 * tnx_pct, 2)
        macro_intensity = "风险偏好活跃" if macro_score >= 0.3 else "避险情绪升温" if macro_score <= -0.5 else "宏观情绪平稳"
        macro_direction = "up" if macro_score >= 0.2 else "down" if macro_score <= -0.3 else "flat"

        macro_channel = {
            "channel_id": "macro_sentiment",
            "name": "流动性与避险情绪通道",
            "icon": "🛡️",
            "score": macro_score,
            "direction": macro_direction,
            "intensity": macro_intensity,
            "external_sources": [
                {"name": "恐慌指数VIX", "code": "VIX", "change_pct": vix_pct},
                {"name": "美债10Y收益率", "code": "TNX", "change_pct": tnx_pct},
            ],
            "ashare_targets": ["高股息红利", "公用事业", "电力电网", "防守避险板块"],
            "transmission_logic": "全球波动率与无风险利率决定市场整体估值折现率与高低切换风格，高波动时资金涌入防御型红利资产。",
        }

        return [tech_channel, bluechip_channel, cyclical_channel, macro_channel]

    @staticmethod
    def _compute_open_forecast(
        global_score: float,
        channels: List[Dict[str, Any]],
        posture: str,
    ) -> Dict[str, Any]:
        """测算 A 股大盘开盘综合研判与行动指引。"""
        tech = next((c for c in channels if c["channel_id"] == "tech_growth"), None)
        blue = next((c for c in channels if c["channel_id"] == "bluechip_foreign"), None)

        open_bias_pct = round(
            0.55 * global_score + (0.2 * (tech["score"] if tech else 0.0)) + (0.25 * (blue["score"] if blue else 0.0)),
            2,
        )

        if open_bias_pct >= 0.35:
            bias = "positive_open"
            bias_label = f"偏多高开预期 (+{open_bias_pct:+.2f}%)"
            bias_badge = "⚡ 偏多高开"
            risk_level = "警惕高开脉冲后分化"
            color_theme = "bullish"
        elif open_bias_pct <= -0.35:
            bias = "negative_open"
            bias_label = f"承压低开预期 ({open_bias_pct:+.2f}%)"
            bias_badge = "🛡️ 承压低开"
            risk_level = "防范早盘惯性下探"
            color_theme = "bearish"
        else:
            bias = "neutral_open"
            bias_label = f"平开震荡预期 ({open_bias_pct:+.2f}%)"
            bias_badge = "⚖️ 平开震荡"
            risk_level = "中等，等待量能方向确认"
            color_theme = "neutral"

        sorted_channels = sorted(channels, key=lambda c: abs(c.get("score", 0.0)), reverse=True)
        top_c = sorted_channels[0] if sorted_channels else None
        key_channel_name = f"{top_c['name']}（{top_c['intensity']}）" if top_c else "多通道均衡传导"

        playbook_points = [
            "集合竞价 (09:15-09:25)：重点观察北向资金撮合意向与富时A50期指表现，确认开盘溢价真实性；",
            "开盘前15分钟 (09:30-09:45)：若高开需观察科技/权重龙头量能承接，避免追买集合竞价虚高个股；",
            "盘中防守与止损：若外围传导利好但 A 股冲高回落跌破均价线，严格启动防守纪律，保留机动现金。",
        ]

        return {
            "bias": bias,
            "bias_label": bias_label,
            "bias_badge": bias_badge,
            "expected_open_pct": open_bias_pct,
            "key_channel": key_channel_name,
            "risk_level": risk_level,
            "color_theme": color_theme,
            "playbook_points": playbook_points,
        }

    @staticmethod
    def _build_drivers(
        key: str,
        name: str,
        change_pct: float,
        expected: float,
        direction: str,
        global_score: float,
        rank: int,
        in_top: bool,
    ) -> List[str]:
        """板块前三核心驱动因素（规则化、可复核）。"""
        own = round(SECTOR_MOMENTUM_WEIGHT * change_pct, 2)
        ext = round(GLOBAL_FACTOR_WEIGHT * global_score, 2)
        drivers = [
            f"自身动能贡献 {own:+.2f}（板块涨跌幅 {change_pct:+.2f}%）",
            f"外围评分传导贡献 {ext:+.2f}（全球综合分 {global_score:+.2f}）",
        ]
        if direction == "up":
            if in_top:
                drivers.append(f"领涨榜第 {rank} 位，短期资金关注度与上行动能较强")
            else:
                drivers.append("尽管位居领跌榜，但外围暖风覆盖下存在补涨预期")
        elif direction == "down":
            if in_top:
                drivers.append("领涨榜内但相对强度偏弱，追高风险较高")
            else:
                drivers.append(f"领跌榜第 {rank} 位，资金流出与下行压力较明显")
        else:
            drivers.append("多空因素接近均衡，预期分落入中性区间，宜观望等待方向确认")
        return drivers

    def _build_data_status(
        self,
        groups: List[Dict],
        indices: Dict[str, List[Dict]],
        collected_at: str,
    ) -> Dict[str, Any]:
        """标注各指数组数据完整度（ok / partial / unavailable）与缺失指数清单。"""
        group_status: List[Dict[str, Any]] = []
        present_codes = {
            (item.get("code") or "") for items in indices.values() for item in items if item.get("code")
        }
        overall_ok = True
        for region, meta in INDEX_GROUPS.items():
            present = {code for code in meta["indices"] if code in present_codes}
            missing = [code for code in meta["indices"] if code not in present_codes]
            if not missing:
                status = "ok"
            elif present:
                status = "partial"
                overall_ok = False
            else:
                status = "unavailable"
                overall_ok = False
            as_of_values = [
                str(item.get("as_of") or "")[:10]
                for item in (indices.get(region) or [])
                if item.get("as_of")
            ]
            sources = sorted({
                str(item.get("source") or "")
                for item in (indices.get(region) or [])
                if item.get("source")
            })
            group_status.append({
                "region": region,
                "label": meta["label"],
                "status": status,
                "missing": missing,
                "as_of": min(as_of_values) if as_of_values else "",
                "sources": sources,
            })
        return {
            "collected_at": collected_at,
            "overall": "ok" if overall_ok else "partial",
            "groups": group_status,
        }

    # ------------------------------------------------------------------
    # 报告生成（确定性规则模板，全部数据来源可标注）
    # ------------------------------------------------------------------
    def _build_report(
        self,
        posture: str,
        global_score: float,
        groups: List[Dict],
        macro: Dict[str, Any],
        us_volume: Dict[str, Any],
        cross_border: Dict[str, Any],
        data_status: Dict[str, Any],
        sector_groups: List[Dict],
        collected_at: str,
    ) -> Dict[str, Any]:
        src = f"数据来源：Yahoo Finance / 东方财富 / 新浪财经，采集时间：{collected_at}（北京时间）"

        # 一、市场整体态势分析
        market_assessment = self._build_market_assessment(posture, global_score, macro, cross_border, src)

        # 二、全球市场表现分析
        global_market = self._build_global_market(groups, us_volume, data_status, macro, src)

        # 三、投资策略建议
        strategy = self._build_strategy(posture, global_score, sector_groups, src)

        # 四、风险提示
        risk_disclosure = self._build_risk_disclosure(macro, src)

        return {
            "collected_at": collected_at,
            "source": src,
            "market_assessment": market_assessment,
            "global_market": global_market,
            "strategy": strategy,
            "risk_disclosure": risk_disclosure,
        }

    def _build_market_assessment(
        self,
        posture: str,
        global_score: float,
        macro: Dict[str, Any],
        cross_border: Dict[str, Any],
        src: str,
    ) -> Dict[str, Any]:
        items = {it["code"]: it for it in macro.get("items", [])}
        vix = items.get("VIX")
        tnx = items.get("TNX")
        dxy = items.get("DXY")
        gold = items.get("GOLD")
        wti = items.get("WTI")

        indicators: List[Dict[str, str]] = []
        for code, label in (
            ("VIX", "恐慌指数"),
            ("TNX", "美债10Y收益率"),
            ("DXY", "美元指数"),
            ("WTI", "WTI原油"),
            ("GOLD", "COMEX黄金"),
        ):
            item = items.get(code)
            if item:
                indicators.append({
                    "code": code,
                    "label": label,
                    "current": str(item["current"]),
                    "change_pct": f"{item['change_pct']:+.2f}%",
                    "direction": "up" if item["change_pct"] > 0 else "down" if item["change_pct"] < 0 else "flat",
                })
            else:
                indicators.append({
                    "code": code,
                    "label": label,
                    "current": "—",
                    "change_pct": "数据缺失",
                    "direction": "flat",
                })

        # 跨境资金流向
        north = cross_border.get("northbound")
        south = cross_border.get("southbound")
        if north:
            indicators.append({
                "code": "NORTH_FLOW",
                "label": "北向资金(万)",
                "current": f"{north['value_w']:+.2f}",
                "change_pct": "—",
                "direction": "up" if north["value_w"] > 0 else "down" if north["value_w"] < 0 else "flat",
            })
        if south:
            indicators.append({
                "code": "SOUTH_FLOW",
                "label": "南向资金(万)",
                "current": f"{south['value_w']:+.2f}",
                "change_pct": "—",
                "direction": "up" if south["value_w"] > 0 else "down" if south["value_w"] < 0 else "flat",
            })

        parts = [
            f"基于全球综合评分体系，当前市场整体姿态为「{POSTURE_LABELS[posture]}」，"
            f"全球综合评分为 {global_score:+.2f}。",
        ]
        # 风险偏好（VIX）
        if vix is not None:
            v = vix["current"]
            if v < 15:
                vix_note = "处于低位，市场风险偏好较高，恐慌情绪收敛"
            elif v < 25:
                vix_note = "处于正常区间，风险偏好中性"
            else:
                vix_note = "处于高位，市场恐慌情绪升温，波动风险加大"
            parts.append(f"恐慌指数 VIX 当前 {v}（{vix['change_pct']:+.2f}%），{vix_note}。")
        else:
            parts.append("恐慌指数 VIX 数据缺失，风险偏好判断以指数涨跌与替代指标为准。")
        # 利率与汇率
        if tnx is not None:
            parts.append(f"美债 10Y 收益率 {tnx['current']}%（{tnx['change_pct']:+.2f}%），"
                         "反映全球无风险利率与流动性预期。")
        if dxy is not None:
            dxy_note = "美元走强，对新兴市场与人民币资产形成一定压制" if dxy["change_pct"] > 0 else "美元走弱，利于新兴市场与人民币资产估值"
            parts.append(f"美元指数 {dxy['current']}（{dxy['change_pct']:+.2f}%），{dxy_note}。")
        
        # 资金流向判断
        flow_parts = []
        if north:
            flow_parts.append(f"北向资金净流入 {north['value_w']} 万元")
        if south:
            flow_parts.append(f"南向资金净流入 {south['value_w']} 万元")
        if flow_parts:
            parts.append("跨市场资金流向观测：" + "，".join(flow_parts) + "。")
            
        # 大宗商品（资金流向与通胀代理）
        commodity_parts = []
        if gold is not None:
            commodity_parts.append(f"黄金 {gold['change_pct']:+.2f}%")
        if wti is not None:
            commodity_parts.append(f"原油 {wti['change_pct']:+.2f}%")
        if commodity_parts:
            parts.append(f"大宗商品方面：{'、'.join(commodity_parts)}，"
                         "可作为通胀预期与避险资金流向的观测窗口。")
        # 资金流向与宏观环境定性
        if posture == "risk_on":
            parts.append("综合评估：外围风险资产普涨、波动率收敛，风险偏好偏暖，"
                         "资金流向风险资产，A 股开盘具备跟随上行的外部环境支撑。")
        elif posture == "risk_off":
            parts.append("综合评估：外围风险资产承压、波动率抬升，风险偏好收缩，"
                         "资金偏向避险，A 股开盘宜谨慎，关注防御方向与低估值板块。")
        else:
            parts.append("综合评估：外围多空因素交织、方向不明，风险偏好中性，"
                         "A 股开盘预计以结构性行情为主，等待方向确认。")
        parts.append(src)
        return {"title": "一、市场整体态势分析", "text": "".join(parts), "indicators": indicators}

    def _build_global_market(
        self,
        groups: List[Dict],
        us_volume: Dict[str, Any],
        data_status: Dict[str, Any],
        macro: Dict[str, Any],
        src: str,
    ) -> Dict[str, Any]:
        sections: List[Dict[str, str]] = []
        by_region = {g["region"]: g for g in groups}

        # 1) 隔夜美股
        us = by_region.get("us")
        if us:
            main_indices = [it for it in us["indices"] if it.get("code") in ("SPX", "IXIC", "DJI")]
            us_text = "隔夜美股三大指数："
            us_text += "、".join(
                f"{it['name']}收于 {it['current']:,.2f}（{it['change_pct']:+.2f}%）"
                for it in main_indices
            )
            us_text += f"，组内平均 {us['avg_change_pct']:+.2f}%。"
            vol_items = us_volume.get("items", {})
            vol_parts = []
            for code in ("SPX", "IXIC", "DJI"):
                v = vol_items.get(code)
                if v and v.get("ratio") is not None:
                    verb = "放量" if v["ratio"] >= 1.1 else "缩量" if v["ratio"] <= 0.9 else "量能持平"
                    vol_parts.append(f"{v['name']}{verb}（成交 {v['volume']:,} 手，为前日 {v['ratio']:.2f} 倍）")
            if vol_parts:
                us_text += "量能方面：" + "、".join(vol_parts) + "。"
            else:
                us_text += "量能数据缺失，暂以价格变动为主要观测口径。"
            us_text += "关键影响因素：美债收益率、美元指数、VIX 与大宗商品变动（见风险偏好指标），叠加财报季与经济数据发布节奏；具体事件归因需结合当日财经新闻逐条核对。"
            us_text += f"（{src}）"
            sections.append({"heading": "隔夜美股市场回顾", "text": us_text})
        else:
            sections.append({
                "heading": "隔夜美股市场回顾",
                "text": f"隔夜美股指数数据缺失（数据源不可用，缺失范围：SPX / IXIC / DJI，时间区间：采集时刻 {data_status.get('collected_at', '未知')} 前一日美盘）。"
                        "替代分析方案：① 参考 VIX、美债收益率、美元指数等替代指标（见风险偏好指标）；"
                        "② 参考港股与日股开盘表现推断外围情绪；③ 历史相关性显示美股与 A 股创业板、科技板块联动较高，可据此调整仓位敏感度。",
            })

        # 2) 韩国股市
        kr = by_region.get("kr")
        if kr:
            kr_text = "韩国股市：KOSPI、KOSDAQ 组内平均 "
            kr_text += f"{kr['avg_change_pct']:+.2f}%，其中 " + "、".join(
                f"{it['name']}{it['change_pct']:+.2f}%" for it in kr["indices"]
            )
            kr_text += "。韩国市场与 A 股在半导体、电子产业链存在较高关联度：韩股走强通常映射产业链景气回升，"
            kr_text += "对 A 股半导体、消费电子等方向具有正向外溢；韩股走弱则提示相关产业链承压。"
            kr_text += f"（{src}）"
            sections.append({"heading": "韩国股市动态评估", "text": kr_text})
        else:
            sections.append({
                "heading": "韩国股市动态评估",
                "text": "韩国股市指数数据缺失（数据源不可用，缺失范围：KS11 / KQ11）。"
                       "替代分析方案：① 通过美股费城半导体指数与台股表现推断亚太科技链情绪；"
                       "② 结合中韩贸易与产业数据评估关联度；③ 关注韩元兑美元汇率作为资金流向代理。",
            })

        # 3) 全球主要指数综合
        others = [g for g in groups if g["region"] in ("hk", "jp", "eu")]
        if others:
            others_text = "全球主要市场："
            others_text += "、".join(f"{g['label']}{g['avg_change_pct']:+.2f}%" for g in others)
            others_text += "。"
            sections.append({"heading": "全球主要指数综合表现", "text": others_text + f"（{src}）"})
        else:
            sections.append({
                "heading": "全球主要指数综合表现",
                "text": "港股 / 日股 / 欧洲主要指数数据缺失（数据源不可用，缺失范围：HSI / HSTECH / HSCEI / N225 / TOPX / GDAXI / FTSE / STOXX50）。"
                       "替代分析方案：① 以美股与韩国市场表现为主要外围锚；② 监测富时中国A50期货、人民币汇率与离岸资金动向；"
                       "③ 参考隔夜欧洲央行与主要央行政策表态的媒体报道。",
            })

        # 4) 数据完整度标注
        missing_notes = []
        for gs in data_status.get("groups", []):
            if gs.get("missing"):
                missing_notes.append(f"{gs['label']} 缺失 {len(gs['missing'])} 项（{'、'.join(gs['missing'])}）")
        if missing_notes:
            sections.append({
                "heading": "数据缺失标注与替代分析",
                "text": "本次采集存在数据缺失：" + "；".join(missing_notes) + "。"
                       f"缺失时间区间：{data_status.get('collected_at', '未知')} 前对应市场最近交易日。"
                       "全球综合评分已按剩余可用分组权重归一化，缺失组不计入但保留权重占比信息（coverage 字段）；"
                       "替代指标（VIX / 美债收益率 / 美元指数）与历史相关性分析已在上文提供，供参考修正判断。",
            })

        return {"title": "二、全球市场表现分析", "sections": sections}

    def _build_strategy(
        self,
        posture: str,
        global_score: float,
        sector_groups: List[Dict],
        src: str,
    ) -> Dict[str, Any]:
        alloc = ALLOCATION_BY_POSTURE.get(posture, ALLOCATION_BY_POSTURE["neutral"])
        posture_label = POSTURE_LABELS[posture]

        core_boards = []
        theme_boards = []
        for sg in sector_groups:
            for board in sg.get("top", []):
                if board["direction"] == "up":
                    if sg["key"] == "industry":
                        core_boards.append(board["name"])
                    else:
                        theme_boards.append(board["name"])
        core_text = "、".join(core_boards[:6]) if core_boards else "以上涨且符合盈利质量的行业龙头为主"
        theme_text = "、".join(theme_boards[:6]) if theme_boards else "聚焦当日强势概念与题材热点"

        parts = [
            f"当前市场姿态「{posture_label}」（全球综合评分 {global_score:+.2f}），建议采用核心 / 卫星 / 主题三层配置：",
            f"① 核心配置（{alloc['core']}%）：以 {core_text} 等低波动、现金流稳定的行业龙头为底仓，控制回撤；",
            f"② 卫星配置（{alloc['satellite']}%）：配置景气度向上、估值合理的行业方向，跟随板块轮动；",
            f"③ 主题配置（{alloc['theme']}%）：配置 {theme_text} 等高弹性方向，严格设置止损，快进快出。",
        ]
        if posture == "risk_on":
            parts.append("仓位管理：总仓位可提升至 7-8 成，保留 2-3 成机动仓位应对盘中波动；"
                         "个股止损建议 -5% ~ -8%，指数回撤 -3% 触发减仓。")
        elif posture == "risk_off":
            parts.append("仓位管理：总仓位控制在 5 成以内，优先防御型低估值板块；"
                         "个股止损建议 -3% ~ -5%，指数回撤 -2% 即减仓避险。")
        else:
            parts.append("仓位管理：总仓位 5-6 成，等待方向确认后再加仓；"
                         "个股止损建议 -5%，指数回撤 -2.5% 触发降仓。")

        profiles = [
            {
                "name": "稳健型",
                "text": "以核心配置为主（可上调至 70%+），降低主题仓位，优先红利、公用事业等低波动方向，严控回撤。",
            },
            {
                "name": "平衡型",
                "text": "按上述核心/卫星/主题比例执行，动态调整，关注成交额与北向资金变化进行加减仓。",
            },
            {
                "name": "进取型",
                "text": "可适度提高主题与卫星仓位（主题上限 +10%），把握高弹性机会，但必须严格执行止损纪律。",
            },
        ]
        parts.append(src)
        return {
            "title": "三、投资策略建议",
            "allocation": alloc,
            "text": "".join(parts),
            "profiles": profiles,
        }

    def _build_risk_disclosure(self, macro: Dict[str, Any], src: str) -> Dict[str, Any]:
        items = {it["code"]: it for it in macro.get("items", [])}
        vix = items.get("VIX")
        tnx = items.get("TNX")
        dxy = items.get("DXY")
        current_notes = []
        if vix is not None:
            current_notes.append(f"VIX 当前 {vix['current']}（{vix['change_pct']:+.2f}%），"
                                 "若突破 25 视为风险偏好显著收缩信号")
        if tnx is not None:
            current_notes.append(f"美债 10Y 收益率 {tnx['current']}%，快速上行将压制成长股估值")
        if dxy is not None:
            current_notes.append(f"美元指数 {dxy['current']}，大幅走强对新兴市场形成资金外流压力")
        items_out = []
        for risk in RISK_ITEMS:
            items_out.append({
                "name": risk["name"],
                "monitor": risk["monitor"],
                "plan": risk["plan"],
            })
        text = "风险提示：" + "；".join(current_notes) + "。" if current_notes else "风险提示：当前宏观代理指标数据缺失，请结合实时新闻与盘面确认风险水平。"
        return {
            "title": "四、风险提示",
            "text": text + f"（{src}）",
            "items": items_out,
        }

    def _build_summary(
        self,
        posture: str,
        global_score: float,
        groups: List[Dict],
        data_status: Dict[str, Any],
        macro: Dict[str, Any],
    ) -> str:
        parts = [f"隔夜外围市场综合评分为 {global_score:+.2f}，整体姿态：{POSTURE_LABELS[posture]}。"]
        if groups:
            pieces = "、".join(
                f"{g['label']}{g['avg_change_pct']:+.2f}%" for g in groups
            )
            parts.append(f"主要市场表现：{pieces}。")
        missing_count = sum(1 for gs in data_status.get("groups", []) if gs.get("missing"))
        if missing_count:
            parts.append(f"另有 {missing_count} 个市场分组存在指数缺失，已按剩余权重归一化处理。")
        if posture == "risk_on":
            parts.append("外围偏暖，当日 A 股板块预计以跟随上行、题材活跃为主，可关注高弹性方向。")
        elif posture == "risk_off":
            parts.append("外围承压，当日 A 股板块预计偏防御，谨慎追高，优先观察低估值与防御方向。")
        else:
            parts.append("外围分化，A 股板块预计以结构性行情为主，建议等待方向确认。")
        return "".join(parts)

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------
    def _get_by_date(self, record_date: date) -> Optional[PreMarketAnalysis]:
        with self.db.get_session() as session:
            return session.execute(
                select(PreMarketAnalysis).where(PreMarketAnalysis.record_date == record_date)
            ).scalar_one_or_none()

    def get_latest(self, limit: int = 1) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(PreMarketAnalysis)
                .order_by(PreMarketAnalysis.record_date.desc())
                .limit(limit)
            ).scalars().all()
            return [row.to_dict() for row in rows]

    def _collect_cross_border_flow(self) -> Dict[str, Any]:
        """采集跨境资金流向（北向、南向净流入）。"""
        from data_provider.cross_border_flow import CrossBorderFlowFetcher
        return CrossBorderFlowFetcher.get_latest_flow_summary()

    def run_analysis(self, record_date: Optional[date] = None, force: bool = False) -> Dict[str, Any]:
        """执行一次开盘前分析并持久化。

        同一交易日仅生成一次；force=True 时允许覆盖。
        """
        target_date = record_date or today_cn()

        if not force:
            existing = self._get_by_date(target_date)
            if existing is not None:
                result = existing.to_dict()
                result["cached"] = True
                return result

        indices = self._collect_indices()
        sectors = self._collect_sectors()
        macro = self._collect_macro()
        us_volume = self._collect_us_volume()
        cross_border = self._collect_cross_border_flow()
        
        payload = self._analyze(
            indices,
            sectors,
            macro=macro,
            us_volume=us_volume,
            cross_border=cross_border,
            record_date=target_date,
        )

        try:
            with self.db.get_session() as session:
                if force:
                    existing = session.execute(
                        select(PreMarketAnalysis).where(PreMarketAnalysis.record_date == target_date)
                    ).scalar_one_or_none()
                    if existing is not None:
                        existing.risk_posture = payload["risk_posture"]
                        existing.global_score = payload["global_score"]
                        existing.payload = json.dumps(payload, ensure_ascii=False)
                        session.commit()
                        session.refresh(existing)
                        result = existing.to_dict()
                        result["cached"] = False
                        return result
                row = PreMarketAnalysis(
                    record_date=target_date,
                    risk_posture=payload["risk_posture"],
                    global_score=payload["global_score"],
                    payload=json.dumps(payload, ensure_ascii=False),
                )
                session.add(row)
                session.commit()
                session.refresh(row)
                result = row.to_dict()
                result["cached"] = False
                return result
        except IntegrityError:
            # 并发去重：另一进程/线程已生成今日结果，返回既有数据
            existing = self._get_by_date(target_date)
            if existing is not None:
                result = existing.to_dict()
                result["cached"] = True
                return result
            raise

    # ------------------------------------------------------------------
    # 背景定时调度（交易日开盘前窗口内执行一次）
    # ------------------------------------------------------------------
    @staticmethod
    def is_pre_market_enabled() -> bool:
        return os.getenv("PRE_MARKET_ENABLED", "true").strip().lower() not in {
            "0", "false", "no", "off",
        }

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        """判断当前是否应执行开盘前分析。"""
        from src.core.trading_calendar import is_market_open

        now = now or _cn_now()
        today = now.date()
        if not self.is_pre_market_enabled():
            return False, "disabled"
        try:
            if not is_market_open("cn", today):
                return False, "not_trading_day"
        except Exception as exc:  # noqa: BLE001 - 交易日历异常时 fail-open 继续
            logger.warning("[PreMarket] 交易日判断失败，按交易日处理: %s", exc)

        start = _normalize_window(os.getenv("PRE_MARKET_START_TIME", ""), "08:00")
        end = _normalize_window(os.getenv("PRE_MARKET_END_TIME", ""), "09:30")
        if not _is_in_window(now, start, end):
            return False, "outside_window"

        if self._get_by_date(today) is not None:
            return False, "already_done"
        return True, "ready"

    def _maybe_warmup_market_snapshot(self) -> None:
        """开盘前预拉：交易日预热窗口（默认 07:00 起）内填充全市场统计/指数本地缓存。

        每交易日最多执行一次；预拉失败仅告警，不阻断后续分析（分析内自带 fail-open）。
        """
        now = _cn_now()
        if self._warmed_date == now.date():
            return
        warm_start = _normalize_window(os.getenv("PRE_MARKET_WARM_START_TIME", ""), "07:00")
        end = _normalize_window(os.getenv("PRE_MARKET_END_TIME", ""), "09:30")
        if not _is_in_window(now, warm_start, end):
            return
        try:
            from src.core.trading_calendar import is_market_open

            if not is_market_open("cn", now.date()):
                return
        except Exception as exc:  # noqa: BLE001 - 交易日历异常时照常预拉
            logger.warning("[PreMarket] 交易日判断失败，按交易日预拉: %s", exc)
        self._warmed_date = now.date()
        try:
            from data_provider.base import DataFetcherManager

            manager = DataFetcherManager()
            stats = manager.warmup_market_snapshot()
            logger.info(
                "[PreMarket] 开盘前预拉完成 up=%s down=%s flat=%s",
                stats.get("up_count"), stats.get("down_count"), stats.get("flat_count"),
            )
        except Exception as exc:  # noqa: BLE001 - 预拉失败不影响分析
            logger.warning("[PreMarket] 开盘前预拉失败（不影响后续分析）: %s", exc)

    def start_background_scheduler(self, interval_seconds: int = 60) -> threading.Thread:
        """启动背景守护线程：窗口内每分钟检查一次，同一交易日只执行一次。"""
        def _loop() -> None:
            logger.info("[PreMarket] 开盘前分析调度线程已启动，窗口 08:00-09:30（交易日）")
            while True:
                try:
                    self._maybe_warmup_market_snapshot()
                    ok, reason = self.should_run_now()
                    if ok:
                        logger.info("[PreMarket] 到达开盘前分析窗口，开始执行")
                        try:
                            result = self.run_analysis()
                            logger.info(
                                "[PreMarket] 分析完成 posture=%s score=%+.2f",
                                result.get("risk_posture"),
                                result.get("global_score"),
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[PreMarket] 分析执行失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[PreMarket] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[PreMarket] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="PreMarketScheduler")
        thread.start()
        logger.info("[PreMarket] 后台调度线程已启动 (间隔 %d 秒)", interval_seconds)
        return thread


# 别名导出以兼容不同命名习惯
PreMarketService = PreMarketAnalysisService
