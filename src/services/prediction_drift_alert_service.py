# -*- coding: utf-8 -*-
"""预测漂移告警服务 (PredictionDriftAlertService)

目标：
  监控推荐个股预测的命中率滑坡。当系统预测与实际走势出现显著、持续偏差时
  （连续 N 天命中率 < 阈值），自动触发告警，输出诊断摘要并通过通知通道推送。

触发条件（均为可配置 env 变量）：
  DRIFT_ALERT_HIT_RATE_THRESHOLD  命中率告警阈值，默认 0.40
  DRIFT_ALERT_CONSECUTIVE_DAYS    连续不足天数，默认 5
  DRIFT_ALERT_LOOKBACK_WINDOW     回望交易日数，默认 10
  DRIFT_ALERT_LOG_PATH            漂移日志路径

调用方式：
  后台调度（收盘后自动运行）
  CLI: python -m src.services.prediction_drift_alert_service --check
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

# 监控参数（env 可调）
HIT_RATE_THRESHOLD = float(os.getenv("DRIFT_ALERT_HIT_RATE_THRESHOLD", "0.40"))
CONSECUTIVE_MISS_DAYS = int(os.getenv("DRIFT_ALERT_CONSECUTIVE_DAYS", "5"))
LOOKBACK_WINDOW = int(os.getenv("DRIFT_ALERT_LOOKBACK_WINDOW", "10"))
DRIFT_LOG_PATH = Path(os.getenv("DRIFT_ALERT_LOG_PATH", "data/prediction_drift_log.jsonl"))
DEFAULT_START_TIME = os.getenv("DRIFT_ALERT_START_TIME", "15:10")
DEFAULT_END_TIME = os.getenv("DRIFT_ALERT_END_TIME", "23:59")


class PredictionDriftAlertService:
    """检测推荐预测命中率是否出现系统性滑坡，并在异常时触发告警。"""

    def __init__(self, db_manager=None):
        try:
            from src.storage import DatabaseManager
            self.db = db_manager or DatabaseManager.get_instance()
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("DB 初始化失败（按 None 处理）")
            self.db = None

    def compute_recent_daily_hit_rates(
        self,
        days: int = LOOKBACK_WINDOW,
        horizon: int = 3,
    ) -> List[Dict[str, Any]]:
        """计算近 days 个交易日每日的预测命中率（horizon 日口径）。

        返回列表按日期升序排列，格式：
        [{"date": "2026-08-15", "hit": 3, "total": 5, "hit_rate": 0.6}, ...]
        """
        if self.db is None:
            return []
        try:
            from sqlalchemy import select

            # 取值口径必须与写入方一致：写入方落库的是 {"hit": bool, ...}。
            # 此前只认 {"outcome": "hit"/"miss"}，两边永不匹配，导致 daily 恒为空、
            # detect_drift 永远返回「暂无台账数据」——漂移告警事实上从未生效过。
            from src.services.prediction_verification_service import _entry_hit
            from src.storage import StockPredictionRecord
            start = date.today() - timedelta(days=days + 14)
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verify_horizons.isnot(None),
                        )
                    ).scalars().all()
                )

            horizon_key = str(horizon)
            daily: Dict[date, Dict[str, int]] = {}
            for row in rows:
                vh = row.verify_horizons
                if isinstance(vh, str):
                    try:
                        vh = json.loads(vh)
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("记录解析失败（跳过该条）")
                        continue
                if not isinstance(vh, dict):
                    continue
                entry = vh.get(horizon_key) or vh.get(f"{horizon}d")
                if not entry:
                    continue
                hit = _entry_hit(entry)
                if hit is None:
                    continue
                rd = row.record_date
                if isinstance(rd, str):
                    try:
                        rd = date.fromisoformat(rd)
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("记录解析失败（跳过该条）")
                        continue
                bucket = daily.setdefault(rd, {"hit": 0, "miss": 0})
                bucket["hit" if hit else "miss"] += 1

            result = []
            for d, counts in sorted(daily.items()):
                total = counts["hit"] + counts["miss"]
                result.append({
                    "date": d.isoformat(),
                    "hit": counts["hit"],
                    "miss": counts["miss"],
                    "total": total,
                    "hit_rate": round(counts["hit"] / total, 3) if total > 0 else 0.0,
                })
            return result[-days:] if len(result) > days else result
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[DriftAlert] 命中率计算失败: %s", exc)
            return []

    def detect_drift(self, daily_rates: List[Dict[str, Any]]) -> Dict[str, Any]:
        """基于每日命中率序列检测是否存在持续漂移。

        返回：{"alert": bool, "reason": str, "consecutive_miss": int, ...}
        """
        if not daily_rates:
            return {"alert": False, "reason": "暂无台账数据", "consecutive_miss": 0, "details": []}

        # 从最近一天向前数连续不达标天数
        consecutive_miss = 0
        for entry in reversed(daily_rates):
            if entry["total"] >= 3 and entry["hit_rate"] < HIT_RATE_THRESHOLD:
                consecutive_miss += 1
            else:
                break

        total_hit = sum(e["hit"] for e in daily_rates)
        total_cnt = sum(e["total"] for e in daily_rates)
        overall_rate = round(total_hit / total_cnt, 3) if total_cnt > 0 else 0.0

        alert = consecutive_miss >= CONSECUTIVE_MISS_DAYS
        reason = (
            f"连续 {consecutive_miss} 天命中率 < {HIT_RATE_THRESHOLD:.0%}"
            f"（阈值 {CONSECUTIVE_MISS_DAYS} 天），整体命中率 {overall_rate:.1%}"
            if alert
            else f"命中率正常（连续不足天数={consecutive_miss}，阈值={CONSECUTIVE_MISS_DAYS}）"
        )

        return {
            "alert": alert,
            "reason": reason,
            "consecutive_miss": consecutive_miss,
            "overall_hit_rate": overall_rate,
            "total_samples": total_cnt,
            "details": daily_rates,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }

    def run_check(self, horizon: int = 3, notify: bool = True) -> Dict[str, Any]:
        """执行一次漂移检测，必要时推送告警通知。"""
        daily_rates = self.compute_recent_daily_hit_rates(days=LOOKBACK_WINDOW, horizon=horizon)
        result = self.detect_drift(daily_rates)

        # 幂等追加漂移日志
        try:
            DRIFT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with DRIFT_LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[DriftAlert] 漂移日志写入失败: %s", exc)

        if result["alert"]:
            logger.warning("[DriftAlert] ⚠️ 触发预测漂移告警: %s", result["reason"])
            if notify:
                self._push_alert(result)
        else:
            logger.info("[DriftAlert] 命中率正常: %s", result["reason"])

        return result

    def _push_alert(self, result: Dict[str, Any]) -> None:
        """通过通知系统推送漂移告警（失败静默降级）。"""
        try:
            from src.notification import NotificationService
            svc = NotificationService(source_message="DRIFT_ALERT")
            if not svc.is_available():
                return
            lines = [
                "## ⚠️ 预测系统漂移告警",
                "",
                f"**告警原因**：{result['reason']}",
                f"**整体命中率**：{result['overall_hit_rate']:.1%}（近 {LOOKBACK_WINDOW} 个交易日）",
                f"**样本总量**：{result['total_samples']}",
                "",
                "### 近期每日命中率",
            ]
            for entry in result.get("details", [])[-5:]:
                rate = entry.get("hit_rate", 0)
                flag = "🔴" if rate < HIT_RATE_THRESHOLD else "🟢"
                lines.append(f"- {entry['date']}：{flag} {rate:.1%}（{entry['hit']}/{entry['total']}）")
            lines += [
                "",
                "**建议**：检查市场环境变化，考虑手动触发权重校准：",
                "`python -m src.services.weight_calibration_service --apply`",
                "",
                f"*告警时间：{result['checked_at']}*",
            ]
            svc.send("\n".join(lines), route_type="alert")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[DriftAlert] 告警推送失败: %s", exc)

    def read_drift_log(self, last_n: int = 30) -> List[Dict[str, Any]]:
        """读取最近 last_n 条漂移日志记录。"""
        try:
            if not DRIFT_LOG_PATH.exists():
                return []
            lines = DRIFT_LOG_PATH.read_text(encoding="utf-8").strip().splitlines()
            records = []
            for line in lines[-last_n:]:
                try:
                    records.append(json.loads(line))
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    continue
            return records
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[DriftAlert] 读取漂移日志失败: %s", exc)
            return []

    def start_scheduler(
        self,
        interval_seconds: int = 3600,
        start_time: str = DEFAULT_START_TIME,
        end_time: str = DEFAULT_END_TIME,
    ) -> threading.Thread:
        """启动后台调度线程，限定时间窗口内每小时检测一次。"""
        def _loop():
            logger.info("[DriftAlert] 调度线程启动（窗口 %s-%s）", start_time, end_time)
            while True:
                try:
                    now_hm = datetime.now().strftime("%H:%M")
                    if start_time <= now_hm <= end_time:
                        self.run_check()
                except Exception:
                    logger.exception("[DriftAlert] 调度检查异常")
                time.sleep(interval_seconds)

        t = threading.Thread(target=_loop, daemon=True, name="drift-alert-scheduler")
        t.start()
        return t


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    svc = PredictionDriftAlertService()
    args = sys.argv[1:]
    if "--check" in args:
        res = svc.run_check(notify="--notify" in args)
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    elif "--log" in args:
        records = svc.read_drift_log()
        print(json.dumps(records, ensure_ascii=False, indent=2, default=str))
    else:
        print("用法: --check [--notify] | --log")
