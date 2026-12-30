# -*- coding: utf-8 -*-
"""
===================================
实时行情统一类型定义 & 熔断机制
===================================

设计目标：
1. 统一各数据源的实时行情返回结构
2. 实现熔断/冷却机制，避免连续失败时反复请求
3. 支持多数据源故障切换

使用方式：
- 所有 Fetcher 的 get_realtime_quote() 统一返回 UnifiedRealtimeQuote
- CircuitBreaker 管理各数据源的熔断状态
"""

import json
import logging
import os
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


# ============================================
# 通用类型转换工具函数
# ============================================
# 设计说明：
# 各数据源返回的原始数据类型不一致（str/float/int/NaN），
# 使用这些函数统一转换，避免在各 Fetcher 中重复定义。

def safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    """
    安全转换为浮点数

    处理场景：
    - None / 空字符串 → default
    - pandas NaN / numpy NaN → default
    - 数值字符串 → float
    - 已是数值 → float

    Args:
        val: 待转换的值
        default: 转换失败时的默认值

    Returns:
        转换后的浮点数，或默认值
    """
    try:
        if val is None:
            return default

        # 处理字符串
        if isinstance(val, str):
            val = val.strip()
            if val == "" or val == "-" or val == "--":
                return default

        # 处理 pandas/numpy NaN
        # 使用 math.isnan 而不是 pd.isna，避免强制依赖 pandas
        import math
        try:
            if math.isnan(float(val)):
                return default
        except (ValueError, TypeError):
            pass

        return float(val)
    except (ValueError, TypeError):
        return default


def safe_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    """
    安全转换为整数

    先转换为 float，再取整，处理 "123.0" 这类情况

    Args:
        val: 待转换的值
        default: 转换失败时的默认值

    Returns:
        转换后的整数，或默认值
    """
    f_val = safe_float(val, default=None)
    if f_val is not None:
        import math
        if not math.isfinite(f_val):
            return default
        try:
            return int(f_val)
        except (OverflowError, ValueError):
            return default
    return default


class RealtimeSource(Enum):
    """实时行情数据源"""
    EFINANCE = "efinance"           # 东方财富（efinance库）
    AKSHARE_EM = "akshare_em"       # 东方财富（akshare库）
    AKSHARE_SINA = "akshare_sina"   # 新浪财经
    AKSHARE_QQ = "akshare_qq"       # 腾讯财经
    TUSHARE = "tushare"             # Tushare Pro
    TICKFLOW = "tickflow"           # TickFlow
    TENCENT = "tencent"             # 腾讯直连
    ZZSHARE = "zzshare"             # zzshare 托管快照（可选增强）
    SINA = "sina"                   # 新浪直连
    STOOQ = "stooq"                 # Stooq 美股兜底
    LONGBRIDGE = "longbridge"       # 长桥（美股/港股兜底）
    FALLBACK = "fallback"           # 降级兜底


@dataclass
class UnifiedRealtimeQuote:
    """
    统一实时行情数据结构

    设计原则：
    - 各数据源返回的字段可能不同，缺失字段用 None 表示
    - 主流程使用 getattr(quote, field, None) 获取，保证兼容性
    - source 字段标记数据来源，便于调试
    """
    code: str
    name: str = ""
    source: RealtimeSource = RealtimeSource.FALLBACK

    # === 数据质量元数据（由 DataFetcherManager 统一补齐）===
    fetched_at: Optional[str] = None             # 本系统获取时间（ISO 8601 datetime）
    provider_timestamp: Optional[str] = None     # Provider 真实行情时间（ISO 8601 datetime）
    is_stale: Optional[bool] = None              # provider_timestamp 超过最小 TTL 阈值时为 True
    stale_seconds: Optional[int] = None          # provider_timestamp 距 fetched_at 的秒数
    fallback_from: Optional[str] = None          # 整源 fallback 的失败首选源 token
    market: Optional[str] = None                 # 市场标签（cn/hk/us/jp/kr/tw）
    currency: Optional[str] = None               # 报价币种（JPY/KRW/TWD/USD/HKD/CNY 等）
    data_quality: Optional[str] = None           # ok/partial/unavailable
    missing_fields: Optional[list[str]] = None   # provider 缺失的关键字段

    # === 核心价格数据（几乎所有源都有）===
    price: Optional[float] = None           # 最新价
    change_pct: Optional[float] = None      # 涨跌幅(%)
    change_amount: Optional[float] = None   # 涨跌额

    # === 量价指标（部分源可能缺失）===
    volume: Optional[int] = None            # 成交量（股，与历史日线口径一致）
    amount: Optional[float] = None          # 成交额（元）
    volume_ratio: Optional[float] = None    # 量比
    turnover_rate: Optional[float] = None   # 换手率(%)
    amplitude: Optional[float] = None       # 振幅(%)

    # === 价格区间 ===
    open_price: Optional[float] = None      # 开盘价
    high: Optional[float] = None            # 最高价
    low: Optional[float] = None             # 最低价
    pre_close: Optional[float] = None       # 昨收价

    # === 估值指标（仅东财等全量接口有）===
    pe_ratio: Optional[float] = None        # 市盈率(动态)
    pb_ratio: Optional[float] = None        # 市净率
    total_mv: Optional[float] = None        # 总市值(元)
    circ_mv: Optional[float] = None         # 流通市值(元)

    # === 其他指标 ===
    change_60d: Optional[float] = None      # 60日涨跌幅(%)
    high_52w: Optional[float] = None        # 52周最高
    low_52w: Optional[float] = None         # 52周最低

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典（过滤 None 值）"""
        result = {
            'code': self.code,
            'name': self.name,
            'source': self.source.value,
        }
        # 只添加非 None 的字段
        optional_fields = [
            'fetched_at', 'provider_timestamp', 'is_stale', 'stale_seconds',
            'fallback_from', 'market', 'currency', 'data_quality', 'missing_fields',
            'price', 'change_pct', 'change_amount', 'volume', 'amount',
            'volume_ratio', 'turnover_rate', 'amplitude',
            'open_price', 'high', 'low', 'pre_close',
            'pe_ratio', 'pb_ratio', 'total_mv', 'circ_mv',
            'change_60d', 'high_52w', 'low_52w'
        ]
        for f in optional_fields:
            val = getattr(self, f, None)
            if val is not None:
                result[f] = val
        return result

    def has_basic_data(self) -> bool:
        """检查是否有基本的价格数据"""
        return self.price is not None and self.price > 0

    def has_volume_data(self) -> bool:
        """检查是否有量价数据"""
        return self.volume_ratio is not None or self.turnover_rate is not None


@dataclass
class ChipDistribution:
    """
    筹码分布数据

    反映持仓成本分布和获利情况
    """
    code: str
    date: str = ""
    source: str = "akshare"

    # 获利情况
    profit_ratio: float = 0.0     # 获利比例(0-1)
    avg_cost: float = 0.0         # 平均成本

    # 筹码集中度
    cost_90_low: float = 0.0      # 90%筹码成本下限
    cost_90_high: float = 0.0     # 90%筹码成本上限
    concentration_90: float = 0.0  # 90%筹码集中度（越小越集中）

    cost_70_low: float = 0.0      # 70%筹码成本下限
    cost_70_high: float = 0.0     # 70%筹码成本上限
    concentration_70: float = 0.0  # 70%筹码集中度

    # 主力持仓动向（由筹码历史序列差分估算：吸筹/派发/平衡）
    main_force_trend: str = "neutral"   # accumulating / distributing / neutral
    main_force_desc: str = ""           # 人类可读描述
    main_force_score: float = 0.0       # -1.0（派发）~ +1.0（吸筹）

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'code': self.code,
            'date': self.date,
            'source': self.source,
            'profit_ratio': self.profit_ratio,
            'avg_cost': self.avg_cost,
            'cost_90_low': self.cost_90_low,
            'cost_90_high': self.cost_90_high,
            'concentration_90': self.concentration_90,
            'concentration_70': self.concentration_70,
            'main_force_trend': self.main_force_trend,
            'main_force_desc': self.main_force_desc,
            'main_force_score': self.main_force_score,
        }

    def get_chip_status(self, current_price: float) -> str:
        """
        获取筹码状态描述

        Args:
            current_price: 当前股价

        Returns:
            筹码状态描述
        """
        status_parts = []

        # 获利比例分析
        if self.profit_ratio >= 0.9:
            status_parts.append("获利盘极高(获利盘>90%)")
        elif self.profit_ratio >= 0.7:
            status_parts.append("获利盘较高(获利盘70-90%)")
        elif self.profit_ratio >= 0.5:
            status_parts.append("获利盘中等(获利盘50-70%)")
        elif self.profit_ratio >= 0.3:
            status_parts.append("套牢盘中等(套牢盘50-70%)")
        elif self.profit_ratio >= 0.1:
            status_parts.append("套牢盘较高(套牢盘70-90%)")
        else:
            status_parts.append("套牢盘极高(套牢盘>90%)")

        # 筹码集中度分析 (90%集中度 < 10% 表示集中)
        if self.concentration_90 < 0.08:
            status_parts.append("筹码高度集中")
        elif self.concentration_90 < 0.15:
            status_parts.append("筹码较集中")
        elif self.concentration_90 < 0.25:
            status_parts.append("筹码分散度中等")
        else:
            status_parts.append("筹码较分散")

        # 成本与现价关系
        if current_price > 0 and self.avg_cost > 0:
            cost_diff = (current_price - self.avg_cost) / self.avg_cost * 100
            if cost_diff > 20:
                status_parts.append(f"现价高于平均成本{cost_diff:.1f}%")
            elif cost_diff > 5:
                status_parts.append(f"现价略高于成本{cost_diff:.1f}%")
            elif cost_diff > -5:
                status_parts.append("现价接近平均成本")
            else:
                status_parts.append(f"现价低于平均成本{abs(cost_diff):.1f}%")

        return "，".join(status_parts)


class CircuitBreaker:
    """
    熔断器 - 管理数据源的熔断/冷却状态

    策略：
    - 连续失败 N 次后进入熔断状态
    - 熔断期间跳过该数据源
    - 冷却时间后自动恢复半开状态
    - 半开状态下单次成功则完全恢复，失败则继续熔断

    状态机：
    CLOSED（正常） --失败N次--> OPEN（熔断）--冷却时间到--> HALF_OPEN（半开）
    HALF_OPEN --成功--> CLOSED
    HALF_OPEN --失败--> OPEN
    """

    # 状态常量
    CLOSED = "closed"      # 正常状态
    OPEN = "open"          # 熔断状态（不可用）
    HALF_OPEN = "half_open"  # 半开状态（试探性请求）

    def __init__(
        self,
        failure_threshold: int = 3,       # 连续失败次数阈值
        cooldown_seconds: float = 300.0,  # 冷却时间（秒），默认5分钟
        half_open_max_calls: int = 1,     # 半开状态最大尝试次数
        state_file: Optional[str] = None,  # 可选：把熔断状态持久化到该文件，跨进程重启保留
        clock: Optional[Callable[[], float]] = None,  # 可选：注入时钟（测试用）；默认墙钟
    ):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.half_open_max_calls = half_open_max_calls
        # 全局核查 2026-12-01 R2：统一收敛共享熔断原语时吸收 monitor_agents
        # 版的可注入时钟设计——持久化语义需要墙钟，故默认仍为 time.time()。
        self._clock = clock if clock is not None else time.time

        # 各数据源状态 {source_name: {state, failures, last_failure_time, half_open_calls}}
        self._states: Dict[str, Dict[str, Any]] = {}
        self._lock = RLock()
        self._state_file = Path(state_file) if state_file else None
        self._state_loaded = False

    def _get_state_locked(self, source: str) -> Dict[str, Any]:
        """获取或初始化数据源状态（调用方需持有锁）。"""
        if source not in self._states:
            self._states[source] = {
                'state': self.CLOSED,
                'failures': 0,
                'last_failure_time': 0.0,
                'half_open_calls': 0,
                'last_error': None,
            }
        return self._states[source]

    def _effective_cooldown_seconds(self, state: Dict[str, Any]) -> float:
        """Apply bounded exponential backoff after repeated failures."""
        extra_failures = max(0, int(state.get('failures', 0)) - self.failure_threshold)
        multiplier = min(4, 2 ** extra_failures)
        return float(self.cooldown_seconds) * multiplier

    def _ensure_state_loaded_locked(self) -> None:
        """首次使用时从磁盘恢复熔断状态（仅 state_file 启用时生效）。

        进程重启（部署 / 崩溃恢复）不该清空「已知不可用数据源」的记忆：否则每次重启后
        的前 N 次请求都会重新探测同一个已被封禁的源，既白等一次超时，也会在运行拓扑里
        重新冒出一个红色的「失败」节点。
        """
        if self._state_file is None or self._state_loaded:
            return
        self._state_loaded = True
        try:
            raw = self._state_file.read_text(encoding='utf-8')
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.debug("[熔断器] 读取状态文件失败（忽略）: %s", exc)
            return
        try:
            payload = json.loads(raw)
        except ValueError:
            logger.debug("[熔断器] 状态文件内容非法，已忽略: %s", self._state_file)
            return
        if not isinstance(payload, dict):
            return

        now = self._clock()
        restored = 0
        for source, info in payload.items():
            if not isinstance(info, dict):
                continue
            state = str(info.get('state') or self.CLOSED)
            if state not in {self.CLOSED, self.OPEN, self.HALF_OPEN}:
                continue
            failures = max(0, int(info.get('failures') or 0))
            last_failure_time = float(info.get('last_failure_time') or 0.0)
            # 冷却早已过期的记录不必恢复：交给正常的半开探测流程即可
            if state != self.CLOSED and last_failure_time > 0 and (
                now - last_failure_time
                >= self._effective_cooldown_seconds({'failures': failures})
            ):
                continue
            if state == self.CLOSED and failures == 0:
                continue
            # 半开是「已用掉探测名额」的瞬态，跨重启一律还原为 OPEN 重新计时
            self._states[source] = {
                'state': self.OPEN if state == self.HALF_OPEN else state,
                'failures': failures,
                'last_failure_time': last_failure_time,
                'half_open_calls': 0,
                'last_error': info.get('last_error'),
            }
            restored += 1
        if restored:
            logger.info(
                "[熔断器] 已从 %s 恢复 %d 条熔断状态", self._state_file, restored
            )

    def _persist_state_locked(self) -> None:
        """把当前熔断状态落盘（best-effort，失败绝不影响主流程）。"""
        if self._state_file is None:
            return
        payload: Dict[str, Dict[str, Any]] = {}
        for source, info in self._states.items():
            if info.get('state') == self.CLOSED and int(info.get('failures') or 0) == 0:
                continue
            payload[source] = {
                'state': info.get('state'),
                'failures': int(info.get('failures') or 0),
                'last_failure_time': float(info.get('last_failure_time') or 0.0),
                'last_error': info.get('last_error'),
            }
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._state_file.with_name(self._state_file.name + '.tmp')
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding='utf-8'
            )
            tmp_path.replace(self._state_file)
        except OSError as exc:
            logger.debug("[熔断器] 写入状态文件失败（忽略）: %s", exc)

    def is_available(self, source: str) -> bool:
        """
        检查数据源是否可用

        返回 True 表示可以尝试请求
        返回 False 表示应跳过该数据源
        """
        with self._lock:
            self._ensure_state_loaded_locked()
            state = self._get_state_locked(source)
            current_time = self._clock()

            if state['state'] == self.CLOSED:
                return True

            if state['state'] == self.OPEN:
                # 检查冷却时间
                time_since_failure = current_time - state['last_failure_time']
                effective_cooldown = self._effective_cooldown_seconds(state)
                if time_since_failure >= effective_cooldown:
                    # 冷却完成，进入半开状态（不预占名额，由 HALF_OPEN 分支统一管理）
                    state['state'] = self.HALF_OPEN
                    state['half_open_calls'] = 0
                    state['last_failure_time'] = current_time
                    logger.info(f"[熔断器] {source} 冷却完成，进入半开状态")
                    # Fall through to HALF_OPEN check below
                else:
                    remaining = effective_cooldown - time_since_failure
                    logger.debug(f"[熔断器] {source} 处于熔断状态，剩余冷却时间: {remaining:.0f}s")
                    return False

            if state['state'] == self.HALF_OPEN:
                if state['half_open_calls'] < self.half_open_max_calls:
                    state['half_open_calls'] += 1
                    return True
                # 所有探测名额已用完；若冷却时间再次到期仍未收到
                # record_success/record_failure 回调，重置名额允许重新探测，
                # 避免永久卡在 HALF_OPEN。
                time_since_failure = current_time - state['last_failure_time']
                if time_since_failure >= self._effective_cooldown_seconds(state):
                    state['half_open_calls'] = 1
                    state['last_failure_time'] = current_time
                    logger.info(f"[熔断器] {source} 半开状态探测超时，重新探测")
                    return True
                return False

            return True

    def record_inconclusive(self, source: str) -> None:
        """记录不确定的探测结果（如返回 None）。

        仅影响 HALF_OPEN 状态：将其转回 OPEN 以便冷却后重新探测。
        CLOSED 状态下为空操作，不影响失败计数。
        """
        with self._lock:
            self._ensure_state_loaded_locked()
            state = self._get_state_locked(source)
            if state['state'] == self.HALF_OPEN:
                state['state'] = self.OPEN
                state['half_open_calls'] = 0
                state['last_failure_time'] = self._clock()
                logger.info(f"[熔断器] {source} 半开探测结果不确定，重新进入冷却")
                self._persist_state_locked()

    def record_success(self, source: str) -> None:
        """记录成功请求"""
        with self._lock:
            self._ensure_state_loaded_locked()
            state = self._get_state_locked(source)

            if state['state'] == self.HALF_OPEN:
                # 半开状态下成功，完全恢复
                logger.info(f"[熔断器] {source} 半开状态请求成功，恢复正常")

            # 重置状态
            state['state'] = self.CLOSED
            state['failures'] = 0
            state['half_open_calls'] = 0
            state['last_error'] = None
            self._persist_state_locked()

    def record_failure(self, source: str, error: Optional[str] = None) -> None:
        """记录失败请求"""
        with self._lock:
            self._ensure_state_loaded_locked()
            state = self._get_state_locked(source)
            current_time = self._clock()

            state['failures'] += 1
            state['last_failure_time'] = current_time
            if error:
                state['last_error'] = str(error)

            if state['state'] == self.HALF_OPEN:
                # 半开状态下失败，继续熔断
                state['state'] = self.OPEN
                state['half_open_calls'] = 0
                cooldown = self._effective_cooldown_seconds(state)
                logger.warning(f"[熔断器] {source} 半开状态请求失败，继续熔断 {cooldown:.0f}s")
            elif state['failures'] >= self.failure_threshold:
                # 达到阈值，进入熔断
                state['state'] = self.OPEN
                cooldown = self._effective_cooldown_seconds(state)
                logger.warning(f"[熔断器] {source} 连续失败 {state['failures']} 次，进入熔断状态 "
                              f"(冷却 {cooldown:.0f}s)")
                if error:
                    logger.warning(f"[熔断器] 最后错误: {error}")
            self._persist_state_locked()

    def get_status(self) -> Dict[str, str]:
        """获取所有数据源状态"""
        with self._lock:
            self._ensure_state_loaded_locked()
            return {source: info['state'] for source, info in self._states.items()}

    def get_snapshot(self) -> Dict[str, Dict[str, Any]]:
        """Return detailed health state for diagnostics and tuning."""
        with self._lock:
            self._ensure_state_loaded_locked()
            return {
                source: {
                    "state": info.get("state", self.CLOSED),
                    "failures": int(info.get("failures", 0)),
                    "last_failure_time": float(info.get("last_failure_time", 0.0)),
                    "last_error": info.get("last_error"),
                    "effective_cooldown_seconds": self._effective_cooldown_seconds(info),
                }
                for source, info in self._states.items()
            }

    def reset(self, source: Optional[str] = None) -> None:
        """重置熔断器状态"""
        with self._lock:
            self._ensure_state_loaded_locked()
            if source:
                if source in self._states:
                    del self._states[source]
            else:
                self._states.clear()
            self._persist_state_locked()


# 全局熔断器实例（实时行情专用）
_realtime_circuit_breaker = CircuitBreaker(
    failure_threshold=3,      # 连续失败3次熔断
    cooldown_seconds=300.0,   # 冷却5分钟
    half_open_max_calls=1
)

# 筹码接口熔断器的持久化状态文件：东财筹码源被 IP 级风控封禁时，
# 部署重启（systemctl restart）不该让熔断记忆清零，否则重启后前 2 次请求
# 会重新探测同一个被封的源、各白等一次超时，并在运行拓扑里重新亮出红色失败节点。
# 可用 CHIP_CIRCUIT_STATE_FILE 覆盖路径，设为空字符串则关闭持久化。
_CHIP_CIRCUIT_STATE_FILE = os.getenv("CHIP_CIRCUIT_STATE_FILE")
if _CHIP_CIRCUIT_STATE_FILE is None:
    _CHIP_CIRCUIT_STATE_FILE = str(
        Path(__file__).resolve().parent.parent / "data" / "chip_circuit_breaker.json"
    )

_chip_circuit_breaker = CircuitBreaker(
    failure_threshold=2,      # 连续失败2次熔断
    cooldown_seconds=600.0,   # 冷却10分钟
    half_open_max_calls=1,
    state_file=_CHIP_CIRCUIT_STATE_FILE or None,
)


def get_realtime_circuit_breaker() -> CircuitBreaker:
    """获取实时行情熔断器"""
    return _realtime_circuit_breaker


def get_chip_circuit_breaker() -> CircuitBreaker:
    """获取筹码接口熔断器"""
    return _chip_circuit_breaker


# 新浪「所有 A 股实时行情」回退熔断器的持久化状态文件。
#
# 该回退（ak.stock_zh_a_spot）是**全市场分页抓取**（约 70 页、单次约 1 分钟），
# 且 akshare 官方 docstring 明确警告「重复运行本函数会被新浪暂时封 IP」。
# 2026-10-14 线上事故：大盘复盘的东财 spot 接口失败后，两个并发请求同时回退到新浪
# 分页抓取，把 2 核 / 3.5G 的机器打到 load 6+、内存换页，API 全线超时。
# 因此这里失败一次即熔断，且跨重启保留记忆，避免反复撞已被封的源。
# 可用 AKSHARE_SINA_SPOT_STATE_FILE 覆盖路径，设为空字符串则关闭持久化。
_SINA_SPOT_CIRCUIT_STATE_FILE = os.getenv("AKSHARE_SINA_SPOT_STATE_FILE")
if _SINA_SPOT_CIRCUIT_STATE_FILE is None:
    _SINA_SPOT_CIRCUIT_STATE_FILE = str(
        Path(__file__).resolve().parent.parent / "data" / "sina_spot_circuit_breaker.json"
    )

_sina_spot_circuit_breaker = CircuitBreaker(
    failure_threshold=1,      # 新浪分页抓取失败一次即熔断
    cooldown_seconds=max(
        60.0, float(os.getenv("AKSHARE_SINA_SPOT_COOLDOWN_SECONDS", "1800") or 1800)
    ),
    half_open_max_calls=1,
    state_file=_SINA_SPOT_CIRCUIT_STATE_FILE or None,
)


def get_sina_spot_circuit_breaker() -> CircuitBreaker:
    """获取新浪全市场行情回退（ak.stock_zh_a_spot）熔断器"""
    return _sina_spot_circuit_breaker
