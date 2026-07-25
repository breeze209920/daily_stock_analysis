# -*- coding: utf-8 -*-
"""Data Quality Monitor Service."""

import logging
from typing import Dict, Any, List
import pandas as pd

logger = logging.getLogger(__name__)

class DataQualityMonitor:
    """Service to monitor data completeness and accuracy."""

    def __init__(self):
        self.quality_reports: List[Dict[str, Any]] = []

    def check_completeness(self, data: pd.DataFrame, source_name: str) -> Dict[str, Any]:
        """Check the completeness of data (missing values)."""
        if data.empty:
            return {"source": source_name, "completeness_score": 0.0, "status": "FAIL"}
        
        total_cells = data.size
        missing_cells = data.isnull().sum().sum()
        completeness = 1.0 - (missing_cells / total_cells)
        
        report = {
            "source": source_name,
            "completeness_score": completeness,
            "missing_count": missing_cells,
            "status": "PASS" if completeness > 0.95 else "WARN"
        }
        self.quality_reports.append(report)
        return report

    def check_accuracy(self, data: pd.DataFrame, source_name: str, numeric_columns: List[str]) -> Dict[str, Any]:
        """Check for outliers or invalid values."""
        if data.empty:
            return {"source": source_name, "accuracy_score": 0.0, "status": "FAIL"}
            
        outlier_count = 0
        for col in numeric_columns:
            if col in data.columns:
                # Basic outlier detection (e.g. Z-score > 3)
                mean = data[col].mean()
                std = data[col].std()
                if std > 0:
                    z_scores = (data[col] - mean) / std
                    outliers = (z_scores > 3) | (z_scores < -3)
                    outlier_count += outliers.sum()

        accuracy = 1.0 - (outlier_count / data.size)
        report = {
            "source": source_name,
            "accuracy_score": accuracy,
            "outlier_count": outlier_count,
            "status": "PASS" if accuracy > 0.99 else "WARN"
        }
        self.quality_reports.append(report)
        return report

data_quality_monitor = DataQualityMonitor()
