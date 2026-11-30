# -*- coding: utf-8 -*-
"""
===================================================
个股分红红利机会与权益筛选服务 (DividendOpportunityService)
===================================================

职责：
1. 筛选并计算当前入场即可获取红利（含未来3天内可实现红利）的个股
2. 明确标注红利类型、派现金额、股息率以及精确获取条件
3. 内存 TTL 缓存，支持并发批量查询与秒级响应
4. 容错与优雅降级

调用方：
- GET /api/v1/stocks/dividend-opportunities
- 个股栏「价值」类目红利卡片与「即刻享红利」专属筛选
"""

import concurrent.futures
import logging
import os
import time
from datetime import date, datetime, timedelta
from threading import Event, RLock
from typing import Any, Dict, List, Optional, Tuple

from src.services.batch_singleflight import BatchSingleFlight

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 1800.0  # 分红信息 30 分钟缓存
BATCH_MAX_WORKERS = 6
# 单次批量请求的墙钟预算：到点就返回已完成部分，其余标 pending。
# 上游单只最慢可达 15s，12 只叠起来会把同步线程槽位占满，
# 进而让势力图/资讯/诊断等面板请求全部排队（用户看到「中控台卡住」）。
BATCH_TIMEOUT_SECONDS = float(os.getenv("STOCK_BATCH_ENRICH_TIMEOUT", "8") or 8)

# 分红原始数据（东财分红送配）变动频率极低，但线上单只拉取要 ~1.0-1.9s，
# 且旧逻辑每次缓存过期都整批重拉，50 只必然撞上 8s 预算而被截断成 pending。
# 这里单独缓存原始 bundle（默认 6 小时），使过期后只需刷新实时价。
DIVIDEND_BUNDLE_TTL_SECONDS = max(
    60.0, float(os.getenv("DIVIDEND_BUNDLE_CACHE_TTL_SECONDS", "21600") or 21600)
)
DIVIDEND_BUNDLE_CACHE_MAX = max(
    64, int(os.getenv("DIVIDEND_BUNDLE_CACHE_MAX", "2000") or 2000)
)
_bundle_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_bundle_cache_lock = RLock()


class DividendOpportunityService:
    """个股分红红利机会与权益筛选服务。"""

    def __init__(self, cache_ttl: float = CACHE_TTL_SECONDS):
        self.cache_ttl = cache_ttl
        self._cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._inflight: Dict[str, Event] = {}
        self._lock = RLock()
        self._batch_flight = BatchSingleFlight("DividendService")

    @staticmethod
    def _fallback_result(code: str, stock_name: Optional[str] = None) -> Dict[str, Any]:
        return {
            "stock_code": code,
            "stock_name": stock_name or code,
            "has_dividend_opportunity": False,
            "is_near_term_3d": False,
            "dividend_type": "数据暂缺",
            "dividend_amount_text": "暂无分红数据",
            "dividend_yield_pct": 0.0,
            "ttm_cash_per_share": 0.0,
            "harvest_condition": "暂无分红数据",
            "record_date": None,
            "ex_dividend_date": None,
            "plan_text": None,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def _error_result(code: str) -> Dict[str, Any]:
        """单只查询异常的占位结果（保持字段完整，前端可直接渲染）。"""
        return {
            "stock_code": code,
            "has_dividend_opportunity": False,
            "is_near_term_3d": False,
            "dividend_type": "查询失败",
            "dividend_amount_text": "网络或数据源异常",
            "dividend_yield_pct": 0.0,
            "ttm_cash_per_share": 0.0,
            "harvest_condition": "查询失败",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def _pending_result(code: str) -> Dict[str, Any]:
        """批量预算用尽的占位结果：明确标记 pending，前端下一批刷新时再取。"""
        data = DividendOpportunityService._error_result(code)
        data.update(
            {
                "dividend_type": "计算中",
                "dividend_amount_text": "数据准备中，稍后自动刷新",
                "harvest_condition": "计算中",
                "pending": True,
            }
        )
        return data

    @staticmethod
    def _fetch_stock_dividend_data(code: str) -> Dict[str, Any]:
        """拉取基本面分红与收益数据（原始 bundle 带 6 小时缓存）。"""
        now_ts = time.time()
        with _bundle_cache_lock:
            cached = _bundle_cache.get(code)
            if cached and now_ts - cached[0] < DIVIDEND_BUNDLE_TTL_SECONDS:
                return dict(cached[1])
        # 该模块只定义了 AkshareFundamentalAdapter，也没有 get_fundamental_data 方法；
        # 真实入口是 get_fundamental_bundle，其返回的 earnings.dividend 正是本方法下游
        # 所取的 events / ttm_cash_dividend_per_share 结构。
        from data_provider.fundamental_adapter import AkshareFundamentalAdapter
        adapter = AkshareFundamentalAdapter()
        try:
            fund_data = adapter.get_dividend_bundle(code) or {}
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("[DividendService] 获取基本面 %s 失败: %s", code, e)
            return {}
        with _bundle_cache_lock:
            if len(_bundle_cache) >= DIVIDEND_BUNDLE_CACHE_MAX:
                _bundle_cache.clear()
            _bundle_cache[code] = (now_ts, fund_data)
        return fund_data

    @staticmethod
    def _fetch_stock_quote(code: str) -> Optional[Any]:
        """获取实时行情（用于计算当前真实股息率）。

        返回 ``UnifiedRealtimeQuote``（data_provider/realtime_types.py 的 dataclass，
        非 dict），下游一律按属性访问取值。
        """
        try:
            from data_provider.base import acquire_data_manager, release_data_manager

            manager = acquire_data_manager()
            try:
                return manager.get_realtime_quote(code)
            finally:
                release_data_manager(manager)
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("分红数据获取失败（按 None 处理）")
            return None

    def get_opportunity(self, code: str, stock_name: Optional[str] = None) -> Dict[str, Any]:
        """计算单只股票的红利机会与获取条件（带缓存）。"""
        import time

        now_ts = time.time()
        owner = False
        event: Optional[Event] = None
        with self._lock:
            cached = self._cache.get(code)
            if cached and (now_ts - cached[0] < self.cache_ttl):
                return dict(cached[1])
            event = self._inflight.get(code)
            if event is None:
                event = Event()
                self._inflight[code] = event
                owner = True

        if not owner and event is not None:
            event.wait(timeout=8.0)
            with self._lock:
                cached = self._cache.get(code)
                if cached and (now_ts - cached[0] < self.cache_ttl):
                    return dict(cached[1])
            return self._fallback_result(code, stock_name)

        try:
            fund = self._fetch_stock_dividend_data(code)
            quote = self._fetch_stock_quote(code)

            # get_realtime_quote 返回 UnifiedRealtimeQuote（dataclass），必须属性访问；
            # 原先用 .get() 会抛 AttributeError 并被外层 except 吞掉，使整个红利机会计算失效。
            name = stock_name or (quote.name if quote else None) or code
            current_price = float(quote.price or 0.0) if quote else 0.0

            earnings = fund.get("earnings") or {}
            dividend_data = earnings.get("dividend") or {}
            events = dividend_data.get("events") or []

            ttm_cash = float(dividend_data.get("ttm_cash_dividend_per_share") or 0.0)
            ttm_yield = float(dividend_data.get("ttm_dividend_yield_pct") or 0.0)

            # 若有当前价格，重算实时股息率
            if current_price > 0 and ttm_cash > 0:
                ttm_yield = round((ttm_cash / current_price) * 100.0, 2)

            today = date.today()
            three_days_later = today + timedelta(days=3)

            is_near_term_3d = False
            has_opportunity = False
            dividend_type = "现金分红"
            dividend_amount_text = ""
            harvest_condition = ""
            record_date_str: Optional[str] = None
            ex_date_str: Optional[str] = None
            plan_text_str: Optional[str] = None

            # 1. 检查最新分红事件（是否有未来 3 天内股权登记 / 除息日）
            if events:
                latest_event = events[0]
                rec_date = latest_event.get("record_date")
                ex_date = latest_event.get("ex_dividend_date")
                event_plan = latest_event.get("plan_text") or latest_event.get("plan")
                event_cash = float(latest_event.get("cash_dividend_per_share") or 0.0)

                record_date_str = str(rec_date) if rec_date else None
                ex_date_str = str(ex_date) if ex_date else None
                plan_text_str = str(event_plan) if event_plan else None

                # 解析日期
                rec_dt: Optional[date] = None
                if record_date_str:
                    try:
                        rec_dt = datetime.strptime(record_date_str[:10], "%Y-%m-%d").date()
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("记录解析失败（跳过）")
                        pass

                ex_dt: Optional[date] = None
                if ex_date_str:
                    try:
                        ex_dt = datetime.strptime(ex_date_str[:10], "%Y-%m-%d").date()
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("字段提取失败（跳过）")
                        pass

                # 判定是否在未来 3 天内可实现
                target_dt = rec_dt or ex_dt
                if target_dt and today <= target_dt <= three_days_later:
                    is_near_term_3d = True
                    has_opportunity = True
                    dividend_type = "实施派现 (3日内分红)"
                    if event_cash > 0:
                        dividend_amount_text = f"10派{event_cash * 10:.2f}元 (每股派{event_cash:.2f}元)"
                    else:
                        dividend_amount_text = plan_text_str or "现金分红派现"

                    if rec_dt:
                        harvest_condition = f"需在 {rec_dt.strftime('%m-%d')} 股权登记日收盘前买入并持有"
                    else:
                        harvest_condition = f"需在 {ex_dt.strftime('%m-%d')} 除权除息日前买入"

                elif target_dt and target_dt > three_days_later:
                    has_opportunity = True
                    dividend_type = "近期分红预案"
                    if event_cash > 0:
                        dividend_amount_text = f"10派{event_cash * 10:.2f}元"
                    else:
                        dividend_amount_text = plan_text_str or "分红预案"
                    harvest_condition = f"预计在 {target_dt.strftime('%m-%d')} 登记日前买入即可享红利"

            # 2. 检查高股息常态红利标的（股息率 >= 3.0% 且分红稳定）
            if not has_opportunity and ttm_yield >= 3.0:
                has_opportunity = True
                is_near_term_3d = False
                dividend_type = "高股息现金红利"
                dividend_amount_text = f"股息率 {ttm_yield:.2f}% (近12月每股派{ttm_cash:.2f}元)"
                harvest_condition = f"当前入场持有即可享年化 {ttm_yield:.1f}% 现金红利回报"

            elif not has_opportunity and ttm_cash > 0:
                has_opportunity = True
                dividend_type = "年度现金分红"
                dividend_amount_text = f"近12月每股派 {ttm_cash:.2f} 元 (股息率 {ttm_yield:.1f}%)"
                harvest_condition = "当前入场可参与后续季度/年度分红派现"

            if not has_opportunity:
                dividend_type = "暂无近期分红"
                dividend_amount_text = "近12个月未实施现金分红"
                harvest_condition = "暂无红利权益"

            result = {
                "stock_code": code,
                "stock_name": name,
                "has_dividend_opportunity": has_opportunity,
                "is_near_term_3d": is_near_term_3d,
                "dividend_type": dividend_type,
                "dividend_amount_text": dividend_amount_text,
                "dividend_yield_pct": round(ttm_yield, 2),
                "ttm_cash_per_share": round(ttm_cash, 3),
                "harvest_condition": harvest_condition,
                "record_date": record_date_str,
                "ex_dividend_date": ex_date_str,
                "plan_text": plan_text_str,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }

            with self._lock:
                self._cache[code] = (now_ts, result)
            return result

        except Exception as e:
            logger.warning("[DividendService] 计算股票 %s 红利机会失败: %s", code, e, exc_info=True)
            fallback = self._fallback_result(code, stock_name)
            with self._lock:
                self._cache[code] = (now_ts, fallback)
            return fallback
        finally:
            if owner and event is not None:
                with self._lock:
                    self._inflight.pop(code, None)
                    event.set()

    def get_opportunities(self, codes: List[str]) -> List[Dict[str, Any]]:
        """并发批量获取多只股票红利机会。

        相同批次的并发请求（前端 pending 重试）合并为一次计算，避免重复拉取
        同一批分红数据并重复占用线程。
        """
        if not codes:
            return []

        unique_codes = list(dict.fromkeys(c.strip() for c in codes if c.strip()))
        if not unique_codes:
            return []
        return self._batch_flight.run(
            tuple(unique_codes),
            lambda: self._compute_opportunities(unique_codes),
            timeout=BATCH_TIMEOUT_SECONDS + 5,
        )

    def _compute_opportunities(self, unique_codes: List[str]) -> List[Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        missing_codes: List[str] = []

        import time
        now_ts = time.time()
        with self._lock:
            for c in unique_codes:
                cached = self._cache.get(c)
                if cached and (now_ts - cached[0] < self.cache_ttl):
                    results[c] = dict(cached[1])
                else:
                    missing_codes.append(c)

        if missing_codes:
            # 用显式 executor + 墙钟预算：超时后不再等阻塞中的上游调用（shutdown(wait=False)），
            # 否则 12 只串成 60s，会把 24 个同步线程槽位占满。
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=BATCH_MAX_WORKERS)
            future_to_code = {
                executor.submit(self.get_opportunity, code): code
                for code in missing_codes
            }
            try:
                deadline = time.monotonic() + BATCH_TIMEOUT_SECONDS
                pending_codes = set(missing_codes)
                try:
                    for future in concurrent.futures.as_completed(
                        future_to_code, timeout=max(0.1, deadline - time.monotonic())
                    ):
                        code = future_to_code[future]
                        pending_codes.discard(code)
                        try:
                            results[code] = future.result()
                        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                            logger.error("[DividendService] 异步执行异常 %s: %s", code, exc)
                            results[code] = self._error_result(code)
                except concurrent.futures.TimeoutError:
                    logger.info(
                        "[DividendService] 批量 %.1fs 预算用尽，先返回已完成 %d/%d，其余标 pending",
                        BATCH_TIMEOUT_SECONDS,
                        len(missing_codes) - len(pending_codes),
                        len(missing_codes),
                    )
                for code in pending_codes:
                    results[code] = self._pending_result(code)
            finally:
                executor.shutdown(wait=False)

        return [results.get(c, {"stock_code": c, "has_dividend_opportunity": False}) for c in unique_codes]


_global_dividend_service: Optional[DividendOpportunityService] = None


def get_dividend_opportunity_service() -> DividendOpportunityService:
    """获取全局单例分红服务。"""
    global _global_dividend_service
    if _global_dividend_service is None:
        _global_dividend_service = DividendOpportunityService()
    return _global_dividend_service
