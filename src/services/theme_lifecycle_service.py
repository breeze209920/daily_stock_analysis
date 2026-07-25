# -*- coding: utf-8 -*-
"""Theme Lifecycle Service."""

from enum import Enum
from typing import Dict, Any

class LifecycleStage(Enum):
    INTRODUCTION = "导入期"
    GROWTH = "成长期"
    MATURITY = "成熟期"
    DECLINE = "衰退期"

class ThemeLifecycleService:
    """Service to evaluate the lifecycle stage of a theme or hotspot."""

    def evaluate_stage(self, heat_score: float, fund_flow: float, turnover_rate: float) -> LifecycleStage:
        """
        Evaluate the lifecycle stage based on heat score, fund flow, and turnover rate.
        This uses a simplified threshold model.
        """
        if heat_score < 30 and fund_flow > 0:
            return LifecycleStage.INTRODUCTION
        elif heat_score >= 30 and fund_flow > 1000 and turnover_rate > 5:
            return LifecycleStage.GROWTH
        elif heat_score > 70 and fund_flow < 0 and turnover_rate > 10:
            return LifecycleStage.MATURITY
        elif heat_score < 50 and fund_flow < 0:
            return LifecycleStage.DECLINE
        return LifecycleStage.MATURITY

theme_lifecycle_service = ThemeLifecycleService()
