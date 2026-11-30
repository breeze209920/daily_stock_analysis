# -*- coding: utf-8 -*-
"""
===================================
甲乙智能交易机器人 (JiaYi AI Robot)
===================================

职责：
1. 从全市场进行量化初筛 (Quant Screening)
2. 调用多智能体架构进行深度分析 (Agent Orchestrator)
3. 生成决策报告并通过通知渠道发送
"""

import logging
import time
from typing import Any, Dict

from src.agent.factory import build_agent_executor
from src.config import get_config
from src.notification import NotificationService
from src.services.quant_screening_service import QuantScreeningService

logger = logging.getLogger(__name__)

class JiaYiRobotService:
    def __init__(self, config=None):
        self.config = config or get_config()
        self.screening_service = QuantScreeningService()
        self.orchestrator = build_agent_executor(config=self.config)
        
        # Override the mode directly for this specific use case
        if hasattr(self.orchestrator, "mode"):
            self.orchestrator.mode = "jiayi_robot"
            
    def run_daily_pipeline(self, notify: bool = True) -> Dict[str, Any]:
        """执行甲乙机器人全流程"""
        logger.info("[JiaYiRobot] 开始执行甲乙智能交易机器人流程...")
        
        # 1. 选股 (Screening)
        logger.info("[JiaYiRobot] 阶段 1: 全市场量化初筛")
        try:
            from src.data.data_warehouse_sync import dw_engine
            df_pool = dw_engine.query_high_momentum_stocks(min_vol_ratio=1.5)
            if df_pool is not None and not df_pool.empty:
                pool = df_pool['code'].tolist()
            else:
                pool = None
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[JiaYiRobot] DuckDB不可用，使用动态池: {e}")
            pool = None

        if not pool:
            hot_stocks = self.screening_service.data_manager.get_hot_stocks(n=20)
            if hot_stocks:
                pool = [s["code"] for s in hot_stocks]
                logger.info(f"[JiaYiRobot] 使用 {len(pool)} 只动态人气股作为兜底候选池")
            else:
                logger.warning("[JiaYiRobot] 动态获取人气股失败，使用默认候选池")
                pool = ["600519", "000001", "300750", "000858", "002594", "601127", "300308"]

        results = []
        for code in pool:
            score_data = self.screening_service._evaluate_stock_4d(code)
            if score_data and score_data['composite_score'] > 60:
                results.append(score_data)
                
        results.sort(key=lambda x: x['composite_score'], reverse=True)
        top_candidates = [cand['code'] for cand in results[:3]] # Pick top 3 for deep analysis
        
        if not top_candidates:
            top_candidates = pool[:3]
            
        logger.info(f"[JiaYiRobot] 阶段 1 完成，筛选出 {len(top_candidates)} 只潜力股: {top_candidates}")
        
        # 2. 深度分析与预测 (Deep Analysis & Prediction)
        logger.info("[JiaYiRobot] 阶段 2: 多智能体深度研判与风控")
        
        analyzed_results = []
        
        for code in top_candidates:
            logger.info(f"[JiaYiRobot] 开始分析: {code}")
            try:
                # 触发 Multi-Agent 架构 (Technical -> Intel -> Risk -> Specialist -> Decision)
                result = self.orchestrator.run(
                    task=f"请对 {code} 进行全面的甲乙机器人深度分析", 
                    context={"stock_code": code}
                )
                
                if result.success and result.dashboard:
                    analyzed_results.append({
                        "code": code,
                        "dashboard": result.dashboard,
                        "raw_content": result.content
                    })
                else:
                    logger.warning(f"[JiaYiRobot] {code} 分析失败: {result.error}")
            except Exception as e:
                logger.exception(f"[JiaYiRobot] 分析 {code} 时发生异常: {e}")
                
        # 3. 最终决策与通知 (Decision & Notification)
        logger.info("[JiaYiRobot] 阶段 3: 最终决策与通知")
        
        if not analyzed_results:
            logger.warning("[JiaYiRobot] 没有成功分析任何股票，终止流程。")
            return {"status": "failed", "reason": "No stocks analyzed successfully"}
            
        # 这里为了简化，直接将多个分析结果组合成一篇综合报告
        lines = ["# 🤖 甲乙智能交易机器人 - 每日决策报告\n"]
        lines.append(f"**生成时间**: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        lines.append("## 核心标的分析结论")
        
        for res in analyzed_results:
            code = res['code']
            dash = res['dashboard']
            signal = dash.get('signal', 'HOLD')
            conf = dash.get('confidence', 0.0)
            reason = dash.get('reasoning', '无描述')
            
            lines.append(f"### {code} - 评级: **{signal}** (信心: {conf}%)")
            lines.append(f"> {reason}\n")
            
        lines.append("\n---\n*本报告由 甲乙智能体 自动生成，综合了技术面、资金面、情绪面及风控。投资有风险，决策需谨慎。*")
        markdown_text = "\n".join(lines)
        
        if notify:
            notifier = NotificationService(source_message="JIAYI_ROBOT")
            if notifier.is_available():
                sent = notifier.send(markdown_text, route_type="report")
                if sent:
                    logger.info("[JiaYiRobot] 报告推送成功！")
                else:
                    logger.warning("[JiaYiRobot] 报告推送失败。")
            else:
                logger.info("[JiaYiRobot] 通知通道不可用，跳过推送。")
                
        return {
            "status": "success",
            "analyzed_count": len(analyzed_results),
            "report": markdown_text
        }

def run_jiayi_robot_scheduled(notify: bool = True):
    svc = JiaYiRobotService()
    svc.run_daily_pipeline(notify=notify)
