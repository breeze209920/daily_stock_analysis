#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
预测模型偏差分析与失效分类追踪脚本
功能：汇总近期的预测准确率，并识别低置信度（<40%）标的。
"""

import os
import sys
from datetime import datetime, timedelta

# Add src to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from sqlalchemy import func, select

from src.storage import DatabaseManager, TrendEvalRecord


def generate_report():
    print("=" * 60)
    print(" 预测模型准确率追踪报告 (Prediction Analytics Report)")
    print("=" * 60)

    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        # 取最近30天数据
        thirty_days_ago = datetime.now().date() - timedelta(days=30)
        
        # 按股票聚合计算平均命中率
        stmt = (
            select(
                TrendEvalRecord.code,
                func.avg(TrendEvalRecord.hit_rate_1d).label('avg_hit_rate'),
                func.sum(TrendEvalRecord.evaluations).label('total_samples')
            )
            .where(TrendEvalRecord.record_date >= thirty_days_ago)
            .group_by(TrendEvalRecord.code)
            .having(func.sum(TrendEvalRecord.evaluations) >= 30)
            .order_by(func.avg(TrendEvalRecord.hit_rate_1d).desc())
        )
        
        results = session.execute(stmt).all()
        
        if not results:
            print("未能找到满足样本量(>=30)的预测评估数据。")
            return

        print(f"统计范围: {thirty_days_ago} 至今 (最近30日)")
        print(f"总计评估标的数 (样本>=30): {len(results)}\n")
        
        high_conf = []
        med_conf = []
        low_conf = []
        
        for code, avg_hit_rate, samples in results:
            if avg_hit_rate is None:
                continue
            avg_hit_rate = avg_hit_rate * 100 if avg_hit_rate <= 1.0 else avg_hit_rate
            
            if avg_hit_rate >= 60.0:
                high_conf.append((code, avg_hit_rate, samples))
            elif avg_hit_rate >= 40.0:
                med_conf.append((code, avg_hit_rate, samples))
            else:
                low_conf.append((code, avg_hit_rate, samples))
        
        print("🟢 高置信度模型 (命中率 >= 60%):")
        for code, rate, samples in high_conf[:10]:
            print(f"   - {code}: 胜率 {rate:.1f}% (样本: {samples})")
        if len(high_conf) > 10:
            print("   ...")
        
        print("\n🟡 中置信度模型 (40% - 60%):")
        for code, rate, samples in med_conf[:10]:
            print(f"   - {code}: 胜率 {rate:.1f}% (样本: {samples})")
        if len(med_conf) > 10:
            print("   ...")
            
        print("\n🔴 低置信度失效预警 (命中率 < 40%):")
        for code, rate, samples in low_conf:
            print(f"   - {code}: 胜率 {rate:.1f}% (样本: {samples}) - [⚠️建议降级操作]")
            
        print("\n=" * 60)

if __name__ == '__main__':
    generate_report()
