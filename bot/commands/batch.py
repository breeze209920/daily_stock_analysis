# -*- coding: utf-8 -*-
"""
===================================
批量分析命令
===================================

批量分析自选股列表中的所有股票。
"""

import logging
import threading
from typing import List

from bot.commands.base import BotCommand
from bot.models import BotMessage, BotResponse
from src.services.backend_copy import backend_copy

logger = logging.getLogger(__name__)


class BatchCommand(BotCommand):
    """
    批量分析命令
    
    批量分析配置中的自选股列表，生成汇总报告。
    
    用法：
        /batch      - 分析所有自选股
        /batch 3    - 只分析前3只
    """

    @property
    def name(self) -> str:
        return "batch"

    @property
    def aliases(self) -> List[str]:
        return ["b", "批量", "全部"]

    @property
    def description(self) -> str:
        return "批量分析自选股"

    @property
    def usage(self) -> str:
        return "/batch [数量]"

    @property
    def admin_only(self) -> bool:
        """批量分析需要管理员权限（防止滥用）"""
        return False  # 可以根据需要设为 True

    def execute(self, message: BotMessage, args: List[str]) -> BotResponse:
        """执行批量分析命令"""
        from src.config import get_config

        config = get_config()
        config.refresh_stock_list()

        stock_list = config.stock_list

        if not stock_list:
            return BotResponse.error_response(backend_copy("backend.bot.batch.emptyStockList"))

        # 解析数量参数
        limit = None
        if args:
            try:
                limit = int(args[0])
                if limit <= 0:
                    return BotResponse.error_response(backend_copy("backend.bot.batch.invalidLimit"))
            except ValueError:
                return BotResponse.error_response(
                    backend_copy("backend.bot.batch.invalidNumber", value=args[0])
                )

        # 限制分析数量
        if limit:
            stock_list = stock_list[:limit]

        logger.info(f"[BatchCommand] 开始批量分析 {len(stock_list)} 只股票")

        # 在后台线程中执行分析
        thread = threading.Thread(
            target=self._run_batch_analysis,
            args=(stock_list, message),
            daemon=True
        )
        thread.start()

        return BotResponse.markdown_response(
            backend_copy(
                "backend.bot.batch.started",
                count=len(stock_list),
                stocks=", ".join(stock_list[:5]),
                ellipsis="..." if len(stock_list) > 5 else "",
            )
        )

    def _run_batch_analysis(self, stock_list: List[str], message: BotMessage) -> None:
        """后台执行批量分析（审计 M17：与 CLI/定时共用统一编排语义）。

        此前直接构造裸 pipeline.run——缺交易日门控（节假日 bot 触发照样全量
        跑、浪费 LLM 费用）、缺大盘复盘/通知合并/daily context/飞书文档/
        自动回测与盘后对账。现经 ``analysis_orchestration.run_full_analysis``
        编排（bot 通过不反向依赖 main 的中性模块，M14 分层结论保持）。
        """
        try:
            import argparse

            from src.config import get_config
            from src.core.analysis_orchestration import run_full_analysis

            config = get_config()

            # 与 CLI 默认语义对齐：bot 批量同样受交易日门控（强制执行能力
            # 留给后续 bot 命令参数，如 /batch --force）；workers=None 保持
            # pipeline 自身默认并发（与原 bot 行为一致，避免反爬限流）。
            bot_args = argparse.Namespace(
                dry_run=False,
                no_notify=False,
                no_market_review=False,
                single_notify=False,
                force_run=False,
                no_context_snapshot=False,
                schedule=False,
                workers=None,
            )

            run_full_analysis(
                config,
                bot_args,
                stock_codes=stock_list,
                query_source="bot",
                source_message=message,
            )

            logger.info("[BatchCommand] 批量分析完成")

        except Exception as e:
            logger.error(f"[BatchCommand] 批量分析失败: {e}")
            logger.exception(e)
