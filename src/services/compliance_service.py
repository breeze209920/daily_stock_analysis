# -*- coding: utf-8 -*-
"""Compliance and investor suitability service."""

from enum import Enum
from typing import Dict, Optional, Any

class RiskLevel(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

class ComplianceService:
    """Service to handle strategy risk assessment and compliance checks."""
    
    def __init__(self):
        # In a real database, this would track user consent and test states
        self.user_risk_profiles: Dict[str, RiskLevel] = {}

    def assess_strategy_risk(self, strategy_config: Dict[str, Any]) -> RiskLevel:
        """Assess the risk level of a given strategy based on factors and leverage."""
        # Dummy logic: if high concentration or high leverage factors are used -> HIGH
        factors = strategy_config.get("factors", [])
        if "VOLATILITY_20D" in factors or strategy_config.get("leverage", 1) > 1:
            return RiskLevel.HIGH
        elif "MOMENTUM_1M" in factors:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def requires_secondary_confirmation(self, strategy_config: Dict[str, Any], user_id: str) -> bool:
        """Check if executing this strategy requires a secondary confirmation prompt."""
        risk = self.assess_strategy_risk(strategy_config)
        if risk == RiskLevel.HIGH:
            return True
        return False

    def update_user_profile(self, user_id: str, risk_level: RiskLevel):
        """Update user risk tolerance profile."""
        self.user_risk_profiles[user_id] = risk_level

compliance_service = ComplianceService()
