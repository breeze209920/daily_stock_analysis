# -*- coding: utf-8 -*-
"""
===================================
股票智能分析系统 - 大盘复盘模块（支持 A 股 / 港股 / 美股 / 日本 / 韩国）
===================================

职责：
1. 根据 MARKET_REVIEW_REGION 配置选择市场区域（cn / hk / us / jp / kr / both）
2. 执行大盘复盘分析并生成复盘报告
3. 保存和发送复盘报告
"""

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.analyzer import AnalysisResult, GeminiAnalyzer
from src.config import get_config
from src.llm.generation_backend import GenerationError
from src.market_analyzer import MarketAnalyzer
from src.notification import NotificationService
from src.report_language import normalize_report_language
from src.schemas.market_light import MARKET_LIGHT_REGIONS
from src.search_service import SearchService
from src.services.market_stats_health import (
    collect_stats_health_records,
    record_stats_health,
    render_pre_check_summary_markdown,
    render_stats_health_page,
    render_stats_health_summary_markdown,
)
from src.services.run_diagnostics import (
    current_diagnostic_snapshot,
    record_history_run,
    record_notification_run,
)

logger = logging.getLogger(__name__)

MARKET_REVIEW_HISTORY_CODE = "MARKET"
MARKET_REVIEW_REPORT_TYPE = "market_review"
_MARKET_REVIEW_MARKETS = (
    ('cn', 'cn_title', 'A 股'),
    ('hk', 'hk_title', '港股'),
    ('us', 'us_title', '美股'),
    ('jp', 'jp_title', '日股'),
    ('kr', 'kr_title', '韩股'),
)
_MARKET_REVIEW_REGION_ORDER = tuple(market for market, _, _ in _MARKET_REVIEW_MARKETS)
_VALID_MARKET_REVIEW_REGIONS = frozenset(_MARKET_REVIEW_REGION_ORDER)

# 大盘复盘后自动触发智能量化选股（Agent）的同步等待上限：
# - 由 MARKET_REVIEW_AUTO_SCREENING_ENABLED 控制开关（默认开启）；
# - 只同步等待该时长，超时即降级：不阻塞复盘报告生成，后台守护线程继续完成；
# - 避免大盘复盘（定时任务 / API / CLI / bot 触发）被 LLM 选股链路拖死（504 / 超时）。
_SCREENING_JOIN_TIMEOUT_SECONDS = 60.0

# intraday 信号台账路径（tuning_track 对比数据来源，data/intraday_signal_stats.json）
_INTRADAY_SIGNAL_STATS_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "intraday_signal_stats.json"
)


@dataclass
class MarketReviewRunResult:
    """Structured result for API/Web consumers while keeping Markdown compatibility."""

    report: str
    market_review_payload: Dict[str, Any] = field(default_factory=dict)


_TUNING_TRACK_SECTION_TITLE = "📊 信号调参跟踪（intraday 台账）"


def _load_intraday_tuning_track(stats_path: Optional[str] = None) -> list:
    """读取 intraday 信号台账的调参跟踪对比列表（缺失/损坏时返回空列表）。"""
    path = Path(stats_path) if stats_path else _INTRADAY_SIGNAL_STATS_PATH
    try:
        stats = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    comparisons = (stats.get("tuning_track") or {}).get("comparisons") or []
    return [c for c in comparisons if isinstance(c, dict) and c.get("side")]


def _render_tuning_track_markdown(comparisons: list) -> str:
    """把调参跟踪对比渲染为 Markdown 正文（无样本返回空串，不含标题行）。"""
    if not comparisons:
        return ""
    lines = [
        "最近应用执行参数后的 h5 命中率对比（方向样本口径）：",
        "",
        "| 方向 | 基线命中率 | 当前命中率 | Δpp | 判定 | 应用时间 |",
        "|:---|:---|:---|:---|:---|:---|",
    ]
    for c in comparisons:
        side = "买入" if c.get("side") == "entry" else (
            "卖出" if c.get("side") == "exit" else str(c.get("side")))
        before = c.get("before")
        now = c.get("now")
        before_s = f"{before * 100:.1f}%" if isinstance(before, (int, float)) else "-"
        now_s = f"{now * 100:.1f}%" if isinstance(now, (int, float)) else "-"
        delta = c.get("delta_pp")
        delta_s = f"{delta:+.1f}pp" if isinstance(delta, (int, float)) else "-"
        verdict = c.get("verdict") or "-"
        applied = (c.get("applied_at") or "")[:16] or "-"
        lines.append(f"| {side} | {before_s} | {now_s} | {delta_s} | {verdict} | {applied} |")
    return "\n".join(lines)


def _collect_stats_alignment_conflicts(payload: Dict[str, Any]) -> list:
    """从复盘 payload 提取市场统计对齐冲突（live vs 仓库）。

    冲突判定：仓库对齐生效（stats_source=warehouse）且 宽度 Δpp ≥15，
    或 涨跌停差符号相反（双方均非零）。单市场与多市场 payload 均支持。
    """
    conflicts: list = []

    def _check(breadth: Any, region: str) -> None:
        if not isinstance(breadth, dict):
            return
        if breadth.get("stats_source") != "warehouse":
            return
        cc = breadth.get("stats_cross_check") or {}
        if cc.get("comparable", True) is False:
            # 周末/补数据日 live 快照与仓库最后交易日不对应，不判定为数据源冲突
            return
        gap_pp = cc.get("breadth_gap_pp")
        live_diff = cc.get("live_limit_diff")
        wh_diff = cc.get("warehouse_limit_diff")
        limit_conflict = (
            live_diff is not None and wh_diff is not None
            and live_diff != 0 and wh_diff != 0
            and (live_diff > 0) != (wh_diff > 0)
        )
        if (gap_pp is not None and abs(gap_pp) >= 15) or limit_conflict:
            conflicts.append({
                "region": region,
                "live_up_ratio": cc.get("live_up_ratio"),
                "warehouse_up_ratio": cc.get("warehouse_up_ratio"),
                "breadth_gap_pp": gap_pp,
                "live_limit_diff": live_diff,
                "warehouse_limit_diff": wh_diff,
            })

    markets = payload.get("markets")
    if isinstance(markets, dict):
        for mkt, market_payload in markets.items():
            if isinstance(market_payload, dict):
                _check(market_payload.get("breadth"), mkt)
    else:
        _check(payload.get("breadth"), payload.get("region") or "cn")
    return conflicts


def _render_stats_alignment_alert_markdown(conflicts: list) -> str:
    """渲染数据源冲突告警正文（无冲突返回空串）。"""
    if not conflicts:
        return ""
    lines = [
        "# ⚠️ 市场统计数据源告警",
        "",
        "大盘复盘统计已与日线仓库对齐，发现实时数据源冲突，已自动修正为仓库口径：",
        "",
        "| 市场 | live 宽度 | 仓库宽度 | Δpp | live 涨跌停差 | 仓库涨跌停差 |",
        "|:---|:---|:---|:---|:---|:---|",
    ]
    for c in conflicts:
        live_ratio = c.get("live_up_ratio")
        wh_ratio = c.get("warehouse_up_ratio")
        live_s = f"{live_ratio * 100:.1f}%" if live_ratio is not None else "-"
        wh_s = f"{wh_ratio * 100:.1f}%" if wh_ratio is not None else "-"
        gap_s = f"{c['breadth_gap_pp']:+.1f}pp" if c.get("breadth_gap_pp") is not None else "-"
        ldiff = c.get("live_limit_diff")
        wdiff = c.get("warehouse_limit_diff")
        ldiff_s = f"{int(ldiff):+d}" if ldiff is not None else "-"
        wdiff_s = f"{int(wdiff):+d}" if wdiff is not None else "-"
        lines.append(f"| {c.get('region') or '-'} | {live_s} | {wh_s} | {gap_s} | {ldiff_s} | {wdiff_s} |")
    lines.extend([
        "",
        "影响：盘面信号/宽度已按日线仓库（warehouse.duckdb daily_bars）重算，报告含「数据核验」证据行。",
        "请检查实时数据源（TickFlow / tushare / akshare）状态与口径，避免盘中决策继续依赖失真统计。",
    ])
    return "\n".join(lines)


def _refresh_market_review_history_diagnostics(*, query_id: str) -> None:
    """Refresh persisted market-review diagnostics after late flow events are recorded."""
    diagnostic_snapshot = current_diagnostic_snapshot()
    if diagnostic_snapshot is None:
        return

    try:
        from src.storage import DatabaseManager

        db = DatabaseManager.get_instance()
        updater = getattr(db, "update_analysis_history_diagnostics", None)
        if callable(updater):
            updater(
                query_id=query_id,
                code=MARKET_REVIEW_HISTORY_CODE,
                diagnostics=diagnostic_snapshot,
            )
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
        logger.warning("回写大盘复盘运行诊断失败（fail-open）: %s", exc, exc_info=True)


def _record_market_review_notification_run(
    *,
    query_id: str,
    channel: str,
    status: str,
    success: bool,
    attempts: int = 1,
    error_message: Optional[Any] = None,
) -> None:
    record_notification_run(
        channel=channel,
        status=status,
        success=success,
        attempts=attempts,
        error_message=error_message,
    )
    _refresh_market_review_history_diagnostics(query_id=query_id)


def _collect_market_light_snapshot(
    snapshots: Dict[str, Dict[str, Any]],
    *,
    region: str,
    review_result: Any,
) -> None:
    if region not in MARKET_LIGHT_REGIONS:
        return
    snapshot = getattr(review_result, "market_light_snapshot", None)
    if isinstance(snapshot, dict) and snapshot:
        snapshots[region] = snapshot


def _get_market_review_text(language: str) -> dict[str, str]:
    normalized = normalize_report_language(language)
    if normalized == "en":
        return {
            "root_title": "# 🎯 Market Review",
            "push_title": "🎯 Market Review",
            "cn_title": "# A-share Market Recap",
            "us_title": "# US Market Recap",
            "hk_title": "# HK Market Recap",
            "jp_title": "# Japan Market Recap",
            "kr_title": "# Korea Market Recap",
            "separator": "> Next market recap follows",
        }
    if normalized == "ko":
        return {
            "root_title": "# 🎯 시황 리뷰",
            "push_title": "🎯 시황 리뷰",
            "cn_title": "# 중국 A주 시황 리뷰",
            "us_title": "# 미국 시황 리뷰",
            "hk_title": "# 홍콩 시황 리뷰",
            "jp_title": "# 일본 시황 리뷰",
            "kr_title": "# 한국 시황 리뷰",
            "separator": "> 다음 시장 시황 리뷰",
        }
    return {
        "root_title": "# 🎯 大盘复盘",
        "push_title": "🎯 大盘复盘",
        "cn_title": "# A股大盘复盘",
        "us_title": "# 美股大盘复盘",
        "hk_title": "# 港股大盘复盘",
        "jp_title": "# 日股大盘复盘",
        "kr_title": "# 韩股大盘复盘",
        "separator": "> 以下为下一市场大盘复盘",
    }


def _get_market_review_market_heading(language: Any, market: str) -> str:
    review_text = _get_market_review_text(str(language or "zh"))
    title_key = next(
        (candidate_title_key for mkt, candidate_title_key, _ in _MARKET_REVIEW_MARKETS if mkt == market),
        "",
    )
    return str(review_text.get(title_key) or market.upper()).lstrip("#").strip()


def _resolve_market_review_regions(raw_region: Optional[str]) -> list[str]:
    """Normalize MARKET_REVIEW_REGION into an ordered, non-empty region list."""

    region = str(raw_region or 'cn').strip().lower()
    if region == 'both':
        return list(_MARKET_REVIEW_REGION_ORDER)
    if ',' in region:
        requested = {
            item.strip().lower()
            for item in region.split(',')
            if item.strip().lower() in _VALID_MARKET_REVIEW_REGIONS
        }
        return [market for market in _MARKET_REVIEW_REGION_ORDER if market in requested] or ['cn']
    if region in _VALID_MARKET_REVIEW_REGIONS:
        return [region]
    return ['cn']


def run_market_review(
    notifier: NotificationService,
    analyzer: Optional[GeminiAnalyzer] = None,
    search_service: Optional[SearchService] = None,
    config: Optional[object] = None,
    send_notification: bool = True,
    merge_notification: bool = False,
    override_region: Optional[str] = None,
    query_id: Optional[str] = None,
    return_structured: bool = False,
    save_report_file: bool = True,
    persist_history: bool = True,
    trigger_source: str = "cli",
) -> Optional[str] | Optional[MarketReviewRunResult]:
    """
    执行大盘复盘分析

    Args:
        notifier: 通知服务
        analyzer: AI分析器（可选）
        search_service: 搜索服务（可选）
        config: 本次复盘使用的配置（可选，未传时读取全局配置）
        send_notification: 是否发送通知
        merge_notification: 是否合并推送（跳过本次推送，由 main 层合并个股+大盘后统一发送，Issue #190）
        override_region: 覆盖 config 的 market_review_region（Issue #373 交易日过滤后有效子集）
        query_id: 历史记录关联 ID；API 后台任务会传入 task_id，CLI/Bot 为空时自动生成
        save_report_file: 是否保存 Markdown 文件；上下文生成路径可关闭以避免多区域临时复盘互相覆盖
        persist_history: 是否写入 analysis_history；预热路径可关闭以避免覆盖用户可见的同日大盘复盘记录
        trigger_source: 触发来源，用于日志排障（cli/schedule/api/bot/service 等）

    Returns:
        复盘报告文本
    """
    runtime_config = config or get_config()
    history_query_id = query_id or f"market_review_{uuid.uuid4().hex}"
    review_text = _get_market_review_text(getattr(runtime_config, "report_language", "zh"))
    raw_region = (
        override_region
        if override_region is not None
        else (getattr(runtime_config, 'market_review_region', 'cn') or 'cn')
    )
    run_markets = _resolve_market_review_regions(raw_region)
    persist_region = ','.join(run_markets) if len(run_markets) > 1 else run_markets[0]
    logger.info(
        "[MarketReview] component=market_review action=start trigger_source=%s query_id=%s region=%s",
        trigger_source,
        history_query_id,
        persist_region,
    )

    try:
        if len(run_markets) > 1:
            # 多市场顺序执行，合并报告
            parts = []
            market_light_snapshots: Dict[str, Dict[str, Any]] = {}
            market_review_payloads: Dict[str, Dict[str, Any]] = {}
            for mkt, title_key, label in _MARKET_REVIEW_MARKETS:
                if mkt not in run_markets:
                    continue
                logger.info(
                    "[MarketReview] component=market_review action=build_report "
                    "trigger_source=%s query_id=%s region=%s label=%s",
                    trigger_source,
                    history_query_id,
                    mkt,
                    label,
                )
                mkt_analyzer = MarketAnalyzer(
                    search_service=search_service,
                    analyzer=analyzer,
                    region=mkt,
                    config=runtime_config,
                )
                review_result = mkt_analyzer.run_daily_review_with_snapshot()
                mkt_report = review_result.report
                _collect_market_light_snapshot(
                    market_light_snapshots,
                    region=mkt,
                    review_result=review_result,
                )
                market_review_payloads[mkt] = _coerce_market_review_payload(
                    review_result,
                    region=mkt,
                    report=mkt_report,
                )
                if mkt_report:
                    parts.append(f"{review_text[title_key]}\n\n{mkt_report}")
            if parts:
                review_report = f"\n\n---\n\n{review_text['separator']}\n\n".join(parts)
            else:
                review_report = None
        else:
            run_region = run_markets[0]
            label = next(
                (market_label for mkt, _, market_label in _MARKET_REVIEW_MARKETS if mkt == run_region),
                run_region,
            )
            logger.info(
                "[MarketReview] component=market_review action=build_report "
                "trigger_source=%s query_id=%s region=%s label=%s",
                trigger_source,
                history_query_id,
                run_region,
                label,
            )
            market_analyzer = MarketAnalyzer(
                search_service=search_service,
                analyzer=analyzer,
                region=run_region,
                config=runtime_config,
            )
            review_result = market_analyzer.run_daily_review_with_snapshot()
            review_report = review_result.report
            market_light_snapshots = {}
            _collect_market_light_snapshot(
                market_light_snapshots,
                region=run_region,
                review_result=review_result,
            )
            market_review_payloads = {
                run_region: _coerce_market_review_payload(
                    review_result,
                    region=run_region,
                    report=review_report,
                )
            }

        if review_report and getattr(
            runtime_config, "market_review_auto_screening_enabled", True
        ):
            # === [NEW] 触发智能量化选股 (Agent) ===
            try:
                from src.services.screening_service import ScreeningService
                logger.info("[MarketReview] Triggering automated ScreeningService")
                screening_svc = ScreeningService()
                dummy_task_id = "auto_market_review_" + uuid.uuid4().hex

                # 选股链路含 LLM/行情调用，可能耗时数分钟：
                # 在后台守护线程中执行，仅同步等待上限内完成才把 AI 选股结果拼入复盘；
                # 超时则跳过拼接并继续生成报告，避免大盘复盘被选股链路拖死（504 / 超时）。
                import threading

                class ScreeningThread(threading.Thread):
                    def __init__(self):
                        super().__init__(daemon=True)
                        self.result = {}
                        self.error = None
                    def run(self):
                        try:
                            # model_type 是 LLM 路由：screening_service 会把它直接传给
                            # llm_manager.chat(model=...)。这里原先传的是 Kronos 的 K 线
                            # 预测模型名（kronos-mini），litellm 不认识该路由，每次自动选股
                            # 都白跑一次「LLM Provider NOT provided」。传 None 交给
                            # llm_manager 按系统配置解析默认主模型。
                            self.result = screening_svc._run_screening_pipeline_sync(
                                task_id=dummy_task_id,
                                prompt_ids=None,
                                model_type=None,
                            )
                        except Exception as e:  # noqa: BLE001
                            self.error = e

                st = ScreeningThread()
                st.start()
                st.join(timeout=_SCREENING_JOIN_TIMEOUT_SECONDS)

                if st.is_alive():
                    logger.warning(
                        "[MarketReview] Auto screening exceeded %.0fs, report continues without AI picks",
                        _SCREENING_JOIN_TIMEOUT_SECONDS,
                    )
                    st.result = {}
                    st.error = None
                elif st.error:
                    raise st.error

                screening_result = st.result
                if screening_result.get("status") == "completed":
                    final_stocks = screening_result.get("final_stocks", [])
                    if final_stocks and isinstance(final_stocks, list):
                        ai_picks_md = "\n\n## 🤖 AI 智能量化选股推荐 (Agent)\n\n"
                        ai_picks_md += "| 股票代码 | 名称 | 综合得分 | 推荐理由 |\n|:---|:---|:---|:---|\n"
                        for stock in final_stocks:
                            code = str(stock.get("code", "-"))
                            name = str(stock.get("name", "-"))
                            score = str(stock.get("score", "-"))
                            reason = str(stock.get("reason", "-")).replace("\n", " ").replace("|", "｜")
                            ai_picks_md += f"| {code} | {name} | {score} | {reason} |\n"

                        review_report += ai_picks_md
                        logger.info(f"[MarketReview] Successfully appended {len(final_stocks)} AI picks to report.")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
                logger.error(f"[MarketReview] Auto screening failed during market review: {e}", exc_info=True)
            # === [END NEW] ===

        # intraday 台账调参跟踪并入报告（文件/历史/推送全链路生效）
        if review_report:
            try:
                tuning_track_md = _render_tuning_track_markdown(
                    _load_intraday_tuning_track(
                        getattr(runtime_config, "intraday_signal_stats_path", None)
                    )
                )
            except Exception:
                logger.exception(
                    "[MarketReview] component=market_review action=append_tuning_track failed"
                )
                tuning_track_md = ""
            if tuning_track_md:
                review_report = f"{review_report}\n\n## {_TUNING_TRACK_SECTION_TITLE}\n\n{tuning_track_md}"

        if review_report:
            market_review_payload = _build_combined_market_review_payload(
                review_report=review_report,
                payloads=market_review_payloads,
                region=persist_region,
                language=getattr(runtime_config, "report_language", "zh"),
                root_title=review_text["root_title"],
            )
            if tuning_track_md:
                # 单市场结构化 payload：渲染走 sections，需同步追加（多市场走 markdown_report 已含）
                sections = market_review_payload.get("sections")
                if isinstance(sections, list):
                    sections.append({
                        "key": "tuning_track",
                        "title": _TUNING_TRACK_SECTION_TITLE,
                        "markdown": tuning_track_md,
                    })
            markdown_report = _render_market_review_payload_markdown(
                market_review_payload,
                wrapper_title=review_text["root_title"],
            )
            merge_markdown_report = _render_market_review_merge_markdown(
                market_review_payload,
                review_report=review_report,
            )

            # 数据源健康台账：每日复盘把对齐结果持久化（告警渠道未配置也不丢记录；
            # 与报告文件同开关 save_report_file，路径可由 runtime_config 注入），
            # 并把摘要追加到推送正文尾部（单市场推送与合并推送均生效）。
            stats_health_note = ""
            if save_report_file:
                try:
                    health_records = collect_stats_health_records(market_review_payload)
                    if health_records:
                        record_stats_health(
                            health_records,
                            path=getattr(runtime_config, "market_stats_alignment_history_path", None),
                        )
                        render_stats_health_page(
                            path=getattr(runtime_config, "market_stats_health_page_path", None),
                        )
                        logger.info(
                            "[MarketReview] component=market_review action=record_stats_health "
                            "trigger_source=%s query_id=%s region=%s records=%d",
                            trigger_source,
                            history_query_id,
                            persist_region,
                            len(health_records),
                        )
                    stats_health_note = render_stats_health_summary_markdown(
                        history_path=getattr(runtime_config, "market_stats_alignment_history_path", None),
                    )
                except Exception:
                    logger.exception(
                        "[MarketReview] component=market_review action=record_stats_health "
                        "failed trigger_source=%s query_id=%s region=%s",
                        trigger_source,
                        history_query_id,
                        persist_region,
                    )
            if stats_health_note:
                merge_markdown_report = f"{merge_markdown_report}\n\n{stats_health_note}"
            # 开盘前预检摘要并入推送尾部（当日早间产物；无记录/损坏时为空串不打扰）
            try:
                pre_check_note = render_pre_check_summary_markdown(
                    getattr(runtime_config, "pre_market_check_latest_path", None),
                )
            except Exception:
                logger.exception(
                    "[MarketReview] component=market_review action=append_pre_check_summary failed "
                    "trigger_source=%s query_id=%s region=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                )
                pre_check_note = ""
            if pre_check_note:
                merge_markdown_report = f"{merge_markdown_report}\n\n{pre_check_note}"

            if save_report_file:
                # 保存报告到文件
                date_str = datetime.now().strftime('%Y%m%d')
                report_filename = f"market_review_{date_str}.md"
                filepath = notifier.save_report_to_file(
                    markdown_report,
                    report_filename
                )
                logger.info(
                    "[MarketReview] component=market_review action=save_report "
                    "trigger_source=%s query_id=%s region=%s path=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                    filepath,
                )

            if persist_history:
                _persist_market_review_history(
                    review_report=review_report,
                    markdown_report=markdown_report,
                    region=persist_region,
                    config=runtime_config,
                    query_id=history_query_id,
                    market_light_snapshots=market_light_snapshots,
                    market_review_payload=market_review_payload,
                )

            # 推送通知（合并模式下跳过，由 main 层统一发送）
            if merge_notification and send_notification:
                logger.info(
                    "[MarketReview] component=market_review action=skip_standalone_notification "
                    "trigger_source=%s query_id=%s region=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                )
                _record_market_review_notification_run(
                    query_id=history_query_id,
                    channel="report",
                    status="skipped",
                    success=False,
                    attempts=0,
                )
            elif send_notification and notifier.is_available():
                # 添加标题（尾部追加数据源健康摘要）
                report_content = _render_market_review_payload_markdown(
                    market_review_payload,
                    wrapper_title=review_text["push_title"],
                )
                if stats_health_note:
                    report_content = f"{report_content}\n\n{stats_health_note}"
                # 开盘前预检摘要并入单市场推送尾部（当日早间产物；无记录/损坏时为空串）
                try:
                    pre_check_note = render_pre_check_summary_markdown(
                        getattr(runtime_config, "pre_market_check_latest_path", None),
                    )
                except Exception:
                    logger.exception(
                        "[MarketReview] component=market_review action=append_pre_check_summary failed "
                        "trigger_source=%s query_id=%s region=%s",
                        trigger_source,
                        history_query_id,
                        persist_region,
                    )
                    pre_check_note = ""
                if pre_check_note:
                    report_content = f"{report_content}\n\n{pre_check_note}"

                success = notifier.send(report_content, email_send_to_all=True, route_type="report")
                _record_market_review_notification_run(
                    query_id=history_query_id,
                    channel="report",
                    status="success" if success else "failed",
                    success=success,
                )
                if success:
                    logger.info(
                        "[MarketReview] component=market_review action=send_notification "
                        "status=success trigger_source=%s query_id=%s region=%s",
                        trigger_source,
                        history_query_id,
                        persist_region,
                    )
                else:
                    logger.warning(
                        "[MarketReview] component=market_review action=send_notification "
                        "status=failed trigger_source=%s query_id=%s region=%s",
                        trigger_source,
                        history_query_id,
                        persist_region,
                    )
            elif not send_notification:
                logger.info(
                    "[MarketReview] component=market_review action=skip_notification "
                    "reason=no_notify trigger_source=%s query_id=%s region=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                )
                _record_market_review_notification_run(
                    query_id=history_query_id,
                    channel="report",
                    status="skipped",
                    success=False,
                    attempts=0,
                )
            else:
                logger.info(
                    "[MarketReview] component=market_review action=skip_notification "
                    "reason=not_configured trigger_source=%s query_id=%s region=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                )
                _record_market_review_notification_run(
                    query_id=history_query_id,
                    channel="report",
                    status="not_configured",
                    success=False,
                    attempts=0,
                )

            # 市场统计对齐冲突告警（live vs 仓库，route_type=market_stats）
            try:
                conflicts = _collect_stats_alignment_conflicts(market_review_payload)
                if conflicts:
                    alert_md = _render_stats_alignment_alert_markdown(conflicts)
                    if send_notification and notifier.is_available():
                        success = notifier.send(
                            alert_md,
                            email_send_to_all=True,
                            route_type="market_stats",
                        )
                        _record_market_review_notification_run(
                            query_id=history_query_id,
                            channel="market_stats",
                            status="success" if success else "failed",
                            success=success,
                        )
                        logger.info(
                            "[MarketReview] component=market_review action=send_market_stats_alert "
                            "status=%s trigger_source=%s query_id=%s region=%s conflicts=%d",
                            "success" if success else "failed",
                            trigger_source,
                            history_query_id,
                            persist_region,
                            len(conflicts),
                        )
                    else:
                        logger.warning(
                            "[MarketReview] component=market_review action=skip_market_stats_alert "
                            "reason=not_configured trigger_source=%s query_id=%s region=%s conflicts=%d",
                            trigger_source,
                            history_query_id,
                            persist_region,
                            len(conflicts),
                        )
            except Exception:
                logger.exception(
                    "[MarketReview] component=market_review action=send_market_stats_alert "
                    "failed trigger_source=%s query_id=%s region=%s",
                    trigger_source,
                    history_query_id,
                    persist_region,
                )

            if return_structured:
                return MarketReviewRunResult(
                    report=review_report,
                    market_review_payload=market_review_payload,
                )
            if merge_notification:
                return merge_markdown_report
            return review_report

    except GenerationError:
        logger.exception(
            "[MarketReview] component=market_review action=failed "
            "reason=generation_backend_config trigger_source=%s query_id=%s region=%s",
            trigger_source,
            history_query_id,
            persist_region,
        )
        raise
    except Exception:
        logger.exception(
            "[MarketReview] component=market_review action=failed "
            "trigger_source=%s query_id=%s region=%s",
            trigger_source,
            history_query_id,
            persist_region,
        )
        raise

    return None


def _coerce_market_review_payload(
    review_result: Any,
    *,
    region: str,
    report: Optional[str],
) -> Dict[str, Any]:
    payload = getattr(review_result, "structured_payload", None)
    if isinstance(payload, dict) and payload:
        return payload
    return {
        "version": 1,
        "kind": MARKET_REVIEW_REPORT_TYPE,
        "region": region,
        "title": "",
        "sections": [{"key": "full_review", "title": "Review", "markdown": report or ""}],
        "markdown_report": report or "",
    }


def _infer_report_session() -> str:
    """按北京时间推断复盘时点；盘中按开盘前口径（不用半日数据自称盘后）。

    与 ``MarketReviewService`` 的窗口保持一致：收盘后 15:05 起算 post_close。
    """
    from src.services.pre_market_service import CN_TZ, _normalize_window

    now = datetime.now(CN_TZ)
    start = _normalize_window(os.getenv("MARKET_REVIEW_POST_START_TIME", ""), "15:05")
    return (
        "post_close"
        if (now.hour, now.minute) >= (start.hour, start.minute)
        else "pre_open"
    )


def _report_collected_at() -> str:
    """北京时间采集时刻（ISO 秒级）。"""
    from src.services.pre_market_service import CN_TZ

    return datetime.now(CN_TZ).isoformat(timespec="seconds")


def _build_combined_market_review_payload(
    *,
    review_report: str,
    payloads: Dict[str, Dict[str, Any]],
    region: str,
    language: str,
    root_title: str,
    review_session: Optional[str] = None,
    collected_at: Optional[str] = None,
) -> Dict[str, Any]:
    normalized_language = normalize_report_language(language)
    title = root_title.lstrip("#").strip()
    session = review_session or _infer_report_session()
    collected = collected_at or _report_collected_at()
    session_meta = {
        "review_session": session,
        "review_session_label": "收盘后复盘" if session == "post_close" else "开盘前研判",
        "collected_at": collected,
    }
    if len(payloads) == 1:
        payload = dict(next(iter(payloads.values())))
        payload["version"] = payload.get("version") or 1
        payload["kind"] = MARKET_REVIEW_REPORT_TYPE
        payload["region"] = region
        payload["language"] = payload.get("language") or normalized_language
        payload["root_title"] = title
        payload["markdown_report"] = review_report
        payload.update(session_meta)
        return payload
    return {
        "version": 1,
        "kind": MARKET_REVIEW_REPORT_TYPE,
        "region": region,
        "language": normalized_language,
        "title": title,
        "root_title": title,
        "markets": payloads,
        "markdown_report": review_report,
        **session_meta,
    }


def _render_market_review_payload_markdown(
    payload: Dict[str, Any],
    *,
    wrapper_title: Optional[str] = None,
) -> str:
    """Render Markdown from the structured market-review payload for file/push compatibility."""
    body = _render_market_review_payload_body(payload)
    if wrapper_title:
        return f"{wrapper_title}\n\n{body}".strip()
    return body.strip()


def _render_market_review_merge_markdown(
    payload: Dict[str, Any],
    *,
    review_report: str,
) -> str:
    """Render market-review body for the outer combined notification wrapper."""
    markets = payload.get("markets")
    if isinstance(markets, dict) and markets:
        return _render_market_review_payload_markdown(payload)
    return _append_missing_sector_payload_block(review_report, payload)


def _render_market_review_payload_body(payload: Dict[str, Any]) -> str:
    markets = payload.get("markets")
    if isinstance(markets, dict) and markets:
        markdown_report = payload.get("markdown_report")
        if isinstance(markdown_report, str) and markdown_report.strip():
            original_markdown = markdown_report.strip()
            rendered = original_markdown
            for market in _MARKET_REVIEW_REGION_ORDER:
                market_payload = markets.get(market)
                if not isinstance(market_payload, dict):
                    continue
                title_prefix = str(market_payload.get("title") or market.upper()).strip()
                wrapper_title = _get_market_review_market_heading(payload.get("language"), market)
                segment_title_prefix = title_prefix
                if wrapper_title and _extract_market_markdown_segment(original_markdown, wrapper_title):
                    segment_title_prefix = wrapper_title
                rendered = _append_missing_sector_payload_block_to_market_segment(
                    rendered,
                    market_payload,
                    title_prefix=title_prefix,
                    segment_title_prefix=segment_title_prefix,
                )
            return rendered
        parts = []
        for market in _MARKET_REVIEW_REGION_ORDER:
            market_payload = markets.get(market)
            if isinstance(market_payload, dict):
                parts.append(_render_single_market_review_payload(market_payload))
        return "\n\n---\n\n".join(part for part in parts if part).strip()
    return _render_single_market_review_payload(payload)


def _render_single_market_review_payload(payload: Dict[str, Any]) -> str:
    sections = payload.get("sections")
    if not isinstance(sections, list) or not sections:
        markdown = payload.get("markdown_report")
        rendered = markdown if isinstance(markdown, str) else ""
        return _append_missing_sector_payload_block(rendered, payload)

    title = payload.get("title")
    normalized_title = _normalize_market_review_heading(title)
    lines = []
    if isinstance(title, str) and title.strip():
        lines.extend([f"## {title.strip()}", ""])
    for section in sections:
        if not isinstance(section, dict):
            continue
        section_title = str(section.get("title") or "").strip()
        markdown = str(section.get("markdown") or "").strip()
        if not markdown:
            continue
        should_render_section_title = (
            section_title
            and section.get("key") != "overview"
            and _normalize_market_review_heading(section_title) != normalized_title
        )
        if should_render_section_title:
            lines.extend([f"### {section_title}", ""])
        lines.extend([markdown, ""])
    return _append_missing_sector_payload_block("\n".join(lines).strip(), payload)


def _append_missing_sector_payload_block(
    markdown: str,
    payload: Dict[str, Any],
    *,
    title_prefix: str = "",
    existing_markdown: Optional[Any] = None,
    segment_title_prefix: str = "",
) -> str:
    sector_block = _render_sector_payload_markdown_block(payload, title_prefix=title_prefix)
    if not sector_block:
        return markdown.strip()
    markdown_to_check = markdown if existing_markdown is None else existing_markdown
    check_title_prefix = segment_title_prefix or title_prefix
    if _markdown_has_sector_table(markdown_to_check, title_prefix=check_title_prefix):
        return markdown.strip()

    base = markdown.strip()
    if not base:
        return sector_block
    return f"{base}\n\n{sector_block}".strip()


def _append_missing_sector_payload_block_to_market_segment(
    markdown: str,
    payload: Dict[str, Any],
    *,
    title_prefix: str = "",
    segment_title_prefix: str = "",
) -> str:
    base = markdown.strip()
    check_title_prefix = segment_title_prefix or title_prefix
    sector_block = _render_sector_payload_markdown_block(payload, title_prefix=title_prefix)
    if not sector_block:
        return base
    if _markdown_has_sector_table(base, title_prefix=check_title_prefix):
        return base

    segment_span = _find_market_markdown_segment_span(base, check_title_prefix)
    if segment_span is None:
        return _append_missing_sector_payload_block(
            base,
            payload,
            title_prefix=title_prefix,
            existing_markdown=base,
            segment_title_prefix=check_title_prefix,
        )

    start, end = segment_span
    segment = base[start:end].strip()
    rendered_segment = f"{segment}\n\n{sector_block}".strip() if segment else sector_block
    suffix = base[end:]
    if suffix and not suffix.startswith(("\n", "\r")):
        rendered_segment = f"{rendered_segment}\n\n"
    return f"{base[:start]}{rendered_segment}{suffix}".strip()


def _render_sector_payload_markdown_block(
    payload: Dict[str, Any],
    *,
    title_prefix: str = "",
) -> str:
    sector_block = _render_sector_payload_block(payload)
    if not sector_block:
        return ""
    language = normalize_report_language(payload.get("language"))
    title = "Sector Highlights" if language == "en" else "板块主线"
    heading = f"{title_prefix} / {title}" if title_prefix else title
    return f"### {heading}\n\n{sector_block}".strip()


def _markdown_has_sector_table(markdown: Any, *, title_prefix: str = "") -> bool:
    text = str(markdown or "")
    if title_prefix:
        title = title_prefix.strip()
        prefixed_markers = (
            f"### {title} / 板块主线",
            f"### {title} / Sector Highlights",
        )
        if any(marker in text for marker in prefixed_markers):
            return True
        segment = _extract_market_markdown_segment(text, title)
        if segment is None:
            return False
        text = segment

    return _markdown_contains_sector_markers(text)


def _extract_market_markdown_segment(markdown: str, title: str) -> Optional[str]:
    segment_span = _find_market_markdown_segment_span(markdown, title)
    if segment_span is None:
        return None
    start, end = segment_span
    return markdown[start:end]


def _find_market_markdown_segment_span(markdown: str, title: str) -> Optional[tuple[int, int]]:
    if not title:
        return None
    heading_pattern = re.compile(rf"(?m)^(#{{1,2}})\s+{re.escape(title)}\s*$")
    match = heading_pattern.search(markdown)
    if not match:
        return None
    heading_level = len(match.group(1))
    next_heading = re.search(
        rf"(?m)^(?:#{{1,{heading_level}}}\s+|---\s*$)",
        markdown[match.end():],
    )
    end = match.end() + next_heading.start() if next_heading else len(markdown)
    return match.start(), end


def _markdown_contains_sector_markers(text: str) -> bool:
    markers = (
        "#### 领涨板块",
        "#### 领跌板块",
        "#### 行业板块领涨",
        "#### 行业板块领跌",
        "#### Leading Sectors",
        "#### Lagging Sectors",
        "#### Leading Industry Sectors",
        "#### Lagging Industry Sectors",
        "| 排名 | 板块 |",
        "| 排名 | 行业板块 |",
        "| Rank | Sector |",
    )
    return any(marker in text for marker in markers)


def _render_sector_payload_block(payload: Dict[str, Any]) -> str:
    sectors = payload.get("sectors")
    if not isinstance(sectors, dict):
        return ""
    top = sectors.get("top") if isinstance(sectors.get("top"), list) else []
    bottom = sectors.get("bottom") if isinstance(sectors.get("bottom"), list) else []
    if not top and not bottom:
        return ""

    language = normalize_report_language(payload.get("language"))
    lines = []
    if top:
        if language == "en":
            lines.extend(["#### Leading Sectors", "| Rank | Sector | Change |", "|------|--------|--------|"])
        else:
            lines.extend(["#### 领涨板块 Top 5", "| 排名 | 板块 | 涨跌幅 |", "|------|------|--------|"])
        for rank, sector in enumerate(top[:5], 1):
            if not isinstance(sector, dict):
                continue
            name = str(sector.get("name") or "-").strip() or "-"
            lines.append(f"| {rank} | {name} | {_format_sector_change_pct(sector)} |")
    if bottom:
        if lines:
            lines.append("")
        if language == "en":
            lines.extend(["#### Lagging Sectors", "| Rank | Sector | Change |", "|------|--------|--------|"])
        else:
            lines.extend(["#### 领跌板块 Top 5", "| 排名 | 板块 | 涨跌幅 |", "|------|------|--------|"])
        for rank, sector in enumerate(bottom[:5], 1):
            if not isinstance(sector, dict):
                continue
            name = str(sector.get("name") or "-").strip() or "-"
            lines.append(f"| {rank} | {name} | {_format_sector_change_pct(sector)} |")
    return "\n".join(lines).strip()


def _format_sector_change_pct(sector: Dict[str, Any]) -> str:
    raw = sector.get("change_pct", sector.get("changePct"))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return "--"
    return f"{value:+.2f}%"


def _normalize_market_review_heading(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.lstrip("#").strip().lower().split())


def _persist_market_review_history(
    *,
    review_report: str,
    markdown_report: str,
    region: str,
    config: object,
    query_id: Optional[str] = None,
    market_light_snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
    market_review_payload: Optional[Dict[str, Any]] = None,
) -> int:
    """Persist market review output into the existing analysis history table."""
    try:
        from src.storage import DatabaseManager

        report_language = normalize_report_language(getattr(config, "report_language", "zh"))
        summary = _summarize_market_review(review_report, report_language)
        if report_language == "en":
            stock_name = "Market Review"
            operation_advice = "View review"
            trend_prediction = "Market review"
        elif report_language == "ko":
            stock_name = "시황 리뷰"
            operation_advice = "리뷰 보기"
            trend_prediction = "시황 리뷰"
        else:
            stock_name = "大盘复盘"
            operation_advice = "查看复盘"
            trend_prediction = "大盘复盘"

        sentiment_score = 50
        if market_light_snapshots:
            primary_region = region.split(",")[0] if region else "cn"
            primary_snapshot = market_light_snapshots.get(primary_region)
            if not primary_snapshot and market_light_snapshots:
                primary_snapshot = next(iter(market_light_snapshots.values()))
            if primary_snapshot:
                sentiment_score = primary_snapshot.get("score", 50)
                if primary_snapshot.get("guidance"):
                    operation_advice = primary_snapshot["guidance"]

        result = AnalysisResult(
            code=MARKET_REVIEW_HISTORY_CODE,
            name=stock_name,
            sentiment_score=sentiment_score,
            trend_prediction=trend_prediction,
            operation_advice=operation_advice,
            analysis_summary=summary,
            report_language=report_language,
            news_summary=review_report,
            raw_response=markdown_report,
            data_sources="market_review",
        )

        history_query_id = query_id or f"market_review_{uuid.uuid4().hex}"
        context_snapshot = {
            "report_kind": MARKET_REVIEW_REPORT_TYPE,
            "market_review_region": region,
            "report_language": report_language,
        }
        if market_light_snapshots:
            context_snapshot["market_light_snapshots"] = market_light_snapshots
        if market_review_payload:
            context_snapshot["market_review_payload"] = market_review_payload
        diagnostic_snapshot = current_diagnostic_snapshot()
        if diagnostic_snapshot is not None:
            context_snapshot["diagnostics"] = diagnostic_snapshot
        context_snapshot["analysis_context_pack_overview"] = _build_market_review_context_overview(
            region=region,
            report_language=report_language,
            diagnostic_snapshot=diagnostic_snapshot,
        )

        db = DatabaseManager.get_instance()
        saved_history_id = db.save_analysis_history(
            result=result,
            query_id=history_query_id,
            report_type=MARKET_REVIEW_REPORT_TYPE,
            news_content=review_report,
            context_snapshot=context_snapshot,
            save_snapshot=True,
        )
        valid_saved_history_id = (
            saved_history_id
            if (
                isinstance(saved_history_id, int)
                and not isinstance(saved_history_id, bool)
                and saved_history_id > 0
            )
            else None
        )
        record_history_run(
            report_saved=bool(saved_history_id),
            metadata_saved=bool(saved_history_id),
            analysis_history_id=valid_saved_history_id,
        )
        _refresh_market_review_history_diagnostics(query_id=history_query_id)
        if saved_history_id:
            # 事件驱动失效（性能复查 2026-12-19）：新情绪分已入库，主动清共享缓存，
            # 让下一次读取即时拿到新值，无需等 60s TTL 自然过期。失败只影响新鲜度，
            # 不影响本次报告保存结果，故吞掉异常。
            try:
                from src.services.market_sentiment_cache import invalidate_market_sentiment_cache

                invalidate_market_sentiment_cache()
            except Exception as exc:  # noqa: BLE001 - 缓存失效失败不阻断复盘保存
                logger.debug("[MarketReview] 情绪缓存失效失败: %s", exc)
            logger.info("大盘复盘历史记录已保存: query_id=%s", history_query_id)
        else:
            logger.warning("大盘复盘历史记录保存失败: query_id=%s", history_query_id)
        return saved_history_id
    except Exception as exc:
        record_history_run(
            report_saved=False,
            metadata_saved=False,
            error_message=exc,
        )
        logger.warning("大盘复盘历史记录保存异常，报告文件与推送流程继续: %s", exc, exc_info=True)
        return 0


def _build_market_review_context_overview(
    *,
    region: str,
    report_language: str,
    diagnostic_snapshot: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build a low-sensitivity overview block for market-review run-flow rendering."""
    warnings: list[str] = []
    counts = {
        "available": 1,
        "missing": 0,
        "not_supported": 0,
        "fallback": 0,
        "stale": 0,
        "estimated": 0,
        "partial": 0,
        "fetch_failed": 0,
    }
    metadata: Dict[str, Any] = {
        "trigger_source": "market_review",
        "scope": "market_review",
        "report_type": MARKET_REVIEW_REPORT_TYPE,
    }
    if isinstance(diagnostic_snapshot, dict):
        metadata["trigger_source"] = diagnostic_snapshot.get("trigger_source") or metadata["trigger_source"]
        metadata["scope"] = diagnostic_snapshot.get("scope") or metadata["scope"]

    label = (
        "Market review" if report_language == "en"
        else "시황 리뷰" if report_language == "ko"
        else "大盘复盘"
    )
    return {
        "pack_version": "market_review/1.0",
        "created_at": datetime.now().isoformat(),
        "subject": {
            "code": MARKET_REVIEW_HISTORY_CODE,
            "stock_name": label,
            "market": region,
        },
        "blocks": [
            {
                "key": MARKET_REVIEW_REPORT_TYPE,
                "label": label,
                "status": "available",
                "source": MARKET_REVIEW_REPORT_TYPE,
                "warnings": warnings,
                "missing_reasons": [],
            }
        ],
        "counts": counts,
        "warnings": warnings,
        "metadata": metadata,
        "data_quality": {
            "level": "good",
            "overall_score": 100,
            "available": 1,
            "total": 1,
            "missing": 0,
        },
    }


def _summarize_market_review(review_report: str, report_language: str) -> str:
    for line in (review_report or "").splitlines():
        text = line.strip().lstrip("#").strip()
        if text and not text.startswith("---") and not text.startswith(">"):
            return text[:200]
    if report_language == "en":
        return "Market review report generated."
    if report_language == "ko":
        return "시황 리뷰 리포트가 생성되었습니다."
    return "大盘复盘报告已生成。"
