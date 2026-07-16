import re
import logging
from typing import List, Dict, Any, Optional

from src.repositories.analysis_repo import AnalysisRepository
from src.storage import DatabaseManager

logger = logging.getLogger(__name__)

class NewsAnalysisMatcher:
    """
    资讯数据与AI分析数据自动化匹配系统
    实现数据清洗、特征提取、关联匹配、结果整合。
    """
    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.repo = AnalysisRepository(db_manager)

    def clean_data(self, text: str) -> str:
        """
        数据清洗：过滤HTML标签、标准化空白字符，降低噪音。
        """
        if not text:
            return ""
        # 移除常见的 HTML 标签
        cleaned = re.sub(r'<[^>]+>', ' ', text)
        # 移除常见的免责声明和无意义文本 (降低 token 噪音)
        cleaned = re.sub(r'(免责声明|风险提示|本文不构成|投资建议).*', '', cleaned)
        # 合并多余空白符
        cleaned = re.sub(r'\s+', ' ', cleaned)
        return cleaned.strip()

    def get_historical_analysis(self, stock_code: str) -> Optional[Dict[str, Any]]:
        """
        特征提取（基于历史AI分析）：从数据库捞取该股票最新一次的AI分析结论特征。
        """
        try:
            history_list = self.repo.get_list(code=stock_code, limit=1)
            if not history_list:
                return None
            
            latest = history_list[0]
            if not latest.analysis_summary and not latest.operation_advice:
                return None
                
            return {
                "summary": latest.analysis_summary or "无明确摘要",
                "advice": latest.operation_advice or "无明确建议",
                "trend": latest.trend_prediction or "无明确趋势",
                "date": str(latest.created_at)[:10] if latest.created_at else "近期"
            }
        except Exception as exc:
            logger.warning("特征提取(获取历史分析记录)失败: %s", exc)
            return None

    def integrate_results(self, stock_code: str, news_items: List[Dict[str, Any]]) -> str:
        """
        关联匹配与结果整合：将清洗后的最新资讯与历史特征在 Prompt 层面进行深层融合判定。
        """
        historical = self.get_historical_analysis(stock_code)
        if not historical:
            return "" # 无历史记录，不触发匹配

        # 虽然在调用方(pipeline)已去重，但为了确保安全，这里再次进行轻量级清洗校验
        cleaned_news_count = 0
        for item in news_items:
            title = self.clean_data(item.get("title", ""))
            summary = self.clean_data(item.get("summary", ""))
            if title or summary:
                cleaned_news_count += 1
                
        if cleaned_news_count == 0:
            return ""

        # 结果整合，生成结构化 Matching 块
        integration_prompt = f"""
### 历史 AI 分析追踪与关联匹配 (自动化校验系统)
系统检测到该股票在 {historical['date']} 存在最近一次 AI 深度分析记录。为实现【资讯数据】与【历史AI分析数据】的精准关联，以下是历史特征提取：
- **历史核心结论**：{historical['summary']}
- **历史操作建议**：{historical['advice']}
- **历史趋势预测**：{historical['trend']}

**关联匹配任务**：
请务必结合上方的最新【舆情情报】，与此处提取的【历史AI分析】进行深度交叉匹配判定，并在最终报告中给出反馈：
1. **预测印证匹配**：最新资讯是否印证、支撑了 {historical['date']} 的历史趋势预测？
2. **事件落地匹配**：历史分析中提示的潜在风险或潜在利好，是否已在最新资讯中得到落地兑现？
3. **逻辑重构（整合）**：若最新匹配结果与历史预测发生显著偏离或矛盾，请重点标红提示，并基于最新事实重构逻辑，修正最新的操作建议。
"""
        return integration_prompt
