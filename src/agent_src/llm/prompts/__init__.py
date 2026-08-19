"""
Prompt 管理模块
"""

from .registry import (
    # 内置模板
    EVENT_EXTRACT_TEMPLATE,
    IMPORTANCE_ASSESS_TEMPLATE,
    REPORT_OVERVIEW_TEMPLATE,
    REPORT_SUMMARY_TEMPLATE,
    STOCK_ANALYSIS_TEMPLATE,
    PromptRegistry,
    prompt_registry,
)
from .template import OutputFormat, PromptTemplate, create_json_output_instruction

__all__ = [
    "PromptTemplate",
    "OutputFormat",
    "create_json_output_instruction",
    "PromptRegistry",
    "prompt_registry",
    # 内置模板
    "EVENT_EXTRACT_TEMPLATE",
    "IMPORTANCE_ASSESS_TEMPLATE",
    "REPORT_SUMMARY_TEMPLATE",
    "REPORT_OVERVIEW_TEMPLATE",
    "STOCK_ANALYSIS_TEMPLATE",
]
