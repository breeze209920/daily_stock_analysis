# -*- coding: utf-8 -*-
"""
=========================================================
本地引擎与 AI 协同增强编排器 (AI Enhancement Orchestrator)
=========================================================

职责：
1. 管理本地确定性量化引擎与外部 LLM AI 的协同生命周期。
2. 支持三种协同模式：
   - LOCAL_ONLY: 纯本地极速计算，0 网络开销，100% 离线确定性。
   - AI_POLISH: 本地量化骨架驱动，AI 负责专业叙事升华与多语言修辞。
   - AI_DEEP_DIVE: 深度协同，融合本地硬指标 + 外部多源新闻/公告/宏观产业链推理。
3. 全链路容错熔断机制：当 AI 出现欠费、限流、断网或格式异常时，100% 保全本地量化结论与决策仪表盘，实现无感平滑降级。
"""

import logging
from enum import Enum
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


class SynergyMode(str, Enum):
    """协同模式枚举。"""

    LOCAL_ONLY = "local_only"          # 纯本地快速模式
    AI_POLISH = "ai_polish"            # 本地骨架 + AI 叙事润色
    AI_DEEP_DIVE = "ai_deep_dive"      # 深度协同（量化 + 宏观产业舆情推理）


class AIEnhancementOrchestrator:
    """AI 协同增强编排器。"""

    def __init__(self, default_mode: SynergyMode = SynergyMode.LOCAL_ONLY):
        self.default_mode = default_mode

    def orchestrate(
        self,
        code: str,
        name: str,
        local_narrative: Dict[str, Any],
        news_context: Optional[str] = None,
        fundamental_context: Optional[Dict[str, Any]] = None,
        llm_caller: Optional[Callable[[str], Optional[str]]] = None,
        mode: Optional[SynergyMode] = None,
    ) -> Dict[str, Any]:
        """
        协同编排入口：根据模式将本地量化成果与 AI 认知能力进行分层融合。

        Args:
            code: 标的代码
            name: 标的名称
            local_narrative: LocalNarrativeGenerator 生成的纯本地研报字典
            news_context: 资讯上下文（用于深度协同模式）
            fundamental_context: 基本面与行业数据
            llm_caller: LLM 调用回调函数 (prompt) -> text
            mode: 协同模式，默认使用初始化设置

        Returns:
            Dict[str, Any]: 最终标准研报字典（含 enhancement_status 与 dashboard）
        """
        synergy_mode = mode or self.default_mode
        local_score = local_narrative.get("score", 50)
        local_op = local_narrative.get("operation_advice", "持有观望")

        # 1. 纯本地模式：直接输出，零延迟
        if synergy_mode == SynergyMode.LOCAL_ONLY or not llm_caller:
            result = dict(local_narrative)
            result["enhancement_status"] = "local_baseline"
            result["synergy_mode"] = SynergyMode.LOCAL_ONLY.value
            return result

        # 2. AI 润色模式 (AI_POLISH)
        if synergy_mode == SynergyMode.AI_POLISH:
            try:
                polish_prompt = self._build_polish_prompt(code, name, local_narrative)
                ai_text = llm_caller(polish_prompt)
                if ai_text and len(ai_text.strip()) >= 10:
                    result = dict(local_narrative)
                    result["analysis_summary"] = ai_text.strip()
                    result["enhancement_status"] = "ai_polished"
                    result["synergy_mode"] = SynergyMode.AI_POLISH.value
                    return result
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
                logger.warning("[AIEnhancement] AI 润色调用异常，自动降级为本地研报: %s", exc)

        # 3. AI 深度透视模式 (AI_DEEP_DIVE)
        elif synergy_mode == SynergyMode.AI_DEEP_DIVE:
            try:
                deep_prompt = self._build_deep_dive_prompt(
                    code=code,
                    name=name,
                    local_narrative=local_narrative,
                    news_context=news_context,
                    fundamental_context=fundamental_context,
                )
                ai_text = llm_caller(deep_prompt)
                if ai_text and len(ai_text.strip()) >= 15:
                    result = dict(local_narrative)
                    result["analysis_summary"] = (
                        f"【AI 深度协同透视】\n{ai_text.strip()}\n\n"
                        f"【本地量化底座】综合得分 {local_score} 分，操作建议【{local_op}】。"
                    )
                    result["enhancement_status"] = "ai_deep_enhanced"
                    result["synergy_mode"] = SynergyMode.AI_DEEP_DIVE.value
                    return result
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
                logger.warning("[AIEnhancement] AI 深度分析调用异常，自动降级为本地研报: %s", exc)

        # 降级回退保护 (Fallback)
        result = dict(local_narrative)
        result["enhancement_status"] = "ai_fallback"
        result["synergy_mode"] = synergy_mode.value
        return result

    @staticmethod
    def _build_polish_prompt(code: str, name: str, local_narrative: Dict[str, Any]) -> str:
        """构建轻量级叙事润色 Prompt。"""
        summary = local_narrative.get("analysis_summary", "")
        key_points = local_narrative.get("key_points", "")
        score = local_narrative.get("score", 50)
        advice = local_narrative.get("operation_advice", "观望")

        return (
            f"请将以下股票量化分析研报摘要进行专业投资经理风格的简练润色，"
            f"严格保持原有的量化评分（{score}分）与操作建议（{advice}）不变，"
            f"用词严谨、逻辑清晰、杜绝空话。\n\n"
            f"标的：{name} ({code})\n"
            f"原始摘要：\n{summary}\n"
            f"核心看点：\n{key_points}\n\n"
            f"请直接输出润色后的研报段落，不超过 250 字："
        )

    @staticmethod
    def _build_deep_dive_prompt(
        code: str,
        name: str,
        local_narrative: Dict[str, Any],
        news_context: Optional[str] = None,
        fundamental_context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """构建深度协同 Prompt（量化指标 + 新闻资讯 + 宏观产业推演）。"""
        score = local_narrative.get("score", 50)
        advice = local_narrative.get("operation_advice", "观望")
        tech_text = local_narrative.get("technical_analysis", "")
        outlook = local_narrative.get("short_term_outlook", "")
        news = news_context or "近期无重大舆情"

        fund_info = ""
        if fundamental_context:
            pe = fundamental_context.get("pe_ratio", "--")
            industry = fundamental_context.get("industry", "--")
            fund_info = f"行业：{industry}，市盈率：{pe}"

        return (
            f"你是一位专业资深投资策略总监。请结合本地量化技术底座与近期市场资讯，"
            f"为标的 {name} ({code}) 提供深度的基本面、消息面与量化技术面协同洞察。\n\n"
            f"【本地量化确定性指标】：\n"
            f"- 综合量化得分：{score} / 100\n"
            f"- 操作建议：{advice}\n"
            f"- 技术面研判：{tech_text}\n"
            f"- 三情景展望：\n{outlook}\n"
            f"{f'【基本面概况】：{fund_info}' if fund_info else ''}\n\n"
            f"【近期舆情与新闻资讯】：\n{news[:600]}\n\n"
            f"请给出包含：1. 消息面驱动力与实质影响；2. 技术面与消息面共振逻辑；3. 核心交易策略 的结构化深度解读："
        )
