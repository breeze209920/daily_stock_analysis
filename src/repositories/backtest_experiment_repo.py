# -*- coding: utf-8 -*-
"""回测实验与参数扫描台账的仓储层。

与 ``BacktestRepository`` 同约定：构造签名 ``__init__(self, db_manager=None)``，
默认取 ``DatabaseManager`` 单例；返回 ORM 行，序列化交给模型自身的 ``to_dict()``。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, desc, func, select

from src.storage import (
    BacktestExperiment,
    BacktestExperimentRun,
    DatabaseManager,
)

logger = logging.getLogger(__name__)


class BacktestExperimentRepository:
    """``backtest_experiments`` / ``backtest_experiment_runs`` 的数据访问层。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------
    # 实验
    # ------------------------------------------------------------------

    def create_experiment(self, **fields: Any) -> BacktestExperiment:
        with self.db.get_session() as session:
            experiment = BacktestExperiment(**fields)
            session.add(experiment)
            session.commit()
            session.refresh(experiment)
            return experiment

    def update_experiment(self, experiment_id: int, **fields: Any) -> bool:
        if not fields:
            return False
        with self.db.get_session() as session:
            row = session.get(BacktestExperiment, experiment_id)
            if row is None:
                return False
            for key, value in fields.items():
                setattr(row, key, value)
            session.commit()
            return True

    def get_experiment(self, experiment_id: int) -> Optional[BacktestExperiment]:
        with self.db.get_session() as session:
            return session.get(BacktestExperiment, experiment_id)

    def list_experiments(
        self,
        *,
        strategy_name: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[BacktestExperiment]:
        with self.db.get_session() as session:
            stmt = select(BacktestExperiment)
            if strategy_name:
                stmt = stmt.where(BacktestExperiment.strategy_name == strategy_name)
            if status:
                stmt = stmt.where(BacktestExperiment.status == status)
            stmt = stmt.order_by(desc(BacktestExperiment.id))
            stmt = stmt.limit(max(1, int(limit))).offset(max(0, int(offset)))
            return list(session.execute(stmt).scalars().all())

    def count_experiments(self, *, strategy_name: Optional[str] = None) -> int:
        with self.db.get_session() as session:
            stmt = select(func.count()).select_from(BacktestExperiment)
            if strategy_name:
                stmt = stmt.where(BacktestExperiment.strategy_name == strategy_name)
            return int(session.execute(stmt).scalar_one() or 0)

    def find_latest_completed_experiment(self, strategy_name: str) -> Optional[BacktestExperiment]:
        """取某策略最近一次完成、且确实跑出最优参数的实验。"""
        with self.db.get_session() as session:
            stmt = (
                select(BacktestExperiment)
                .where(BacktestExperiment.strategy_name == strategy_name)
                .where(BacktestExperiment.status == 'completed')
                .where(BacktestExperiment.best_run_id.isnot(None))
                .order_by(desc(BacktestExperiment.finished_at), desc(BacktestExperiment.id))
                .limit(1)
            )
            return session.execute(stmt).scalars().first()

    def delete_experiment(self, experiment_id: int) -> bool:
        """删除实验及其全部运行记录（先删子表，避免依赖级联配置）。"""
        with self.db.get_session() as session:
            session.execute(
                delete(BacktestExperimentRun).where(
                    BacktestExperimentRun.experiment_id == experiment_id
                )
            )
            result = session.execute(
                delete(BacktestExperiment).where(BacktestExperiment.id == experiment_id)
            )
            session.commit()
            return bool(result.rowcount)

    # ------------------------------------------------------------------
    # 运行
    # ------------------------------------------------------------------

    def bulk_create_runs(self, experiment_id: int, runs: List[Dict[str, Any]]) -> int:
        if not runs:
            return 0
        with self.db.get_session() as session:
            session.add_all(
                BacktestExperimentRun(
                    experiment_id=experiment_id,
                    run_index=int(item.get('run_index', index)),
                    params_json=item['params_json'],
                    params_hash=item['params_hash'],
                    status=item.get('status', 'pending'),
                )
                for index, item in enumerate(runs)
            )
            session.commit()
            return len(runs)

    def get_runs(self, experiment_id: int) -> List[BacktestExperimentRun]:
        with self.db.get_session() as session:
            stmt = (
                select(BacktestExperimentRun)
                .where(BacktestExperimentRun.experiment_id == experiment_id)
                .order_by(BacktestExperimentRun.run_index)
            )
            return list(session.execute(stmt).scalars().all())

    def get_run(self, run_id: int) -> Optional[BacktestExperimentRun]:
        with self.db.get_session() as session:
            return session.get(BacktestExperimentRun, run_id)

    def count_runs(self, experiment_id: int, *, status: Optional[str] = None) -> int:
        with self.db.get_session() as session:
            stmt = (
                select(func.count())
                .select_from(BacktestExperimentRun)
                .where(BacktestExperimentRun.experiment_id == experiment_id)
            )
            if status:
                stmt = stmt.where(BacktestExperimentRun.status == status)
            return int(session.execute(stmt).scalar_one() or 0)

    def update_run(self, run_id: int, **fields: Any) -> bool:
        if not fields:
            return False
        with self.db.get_session() as session:
            row = session.get(BacktestExperimentRun, run_id)
            if row is None:
                return False
            for key, value in fields.items():
                setattr(row, key, value)
            session.commit()
            return True
