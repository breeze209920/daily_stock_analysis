# -*- coding: utf-8 -*-
"""
Kronos 预测区间宽度「个股校正表」读取模块（离线标定 → 线上读取）
=================================================================

离线标定产物由 ``scripts/calibrate_kronos_bands.py`` 生成，本模块只负责读取与缓存，
把「每只股票的区间半宽校正倍数」提供给预测链路，用于修复个股层面的区间欠覆盖
（实测 80 只票中约 24% 的高波动标的覆盖率明显低于名义 86%）。

设计约定（与仓库既有范式保持一致）
--------------------------------
1. **fail-open**：文件缺失 / JSON 损坏 / 已过期 / 字段异常，一律返回中性值 1.0，
   行为与「未接入本功能」完全一致，绝不影响预测主流程。
2. **mtime 感知缓存**：按 ``(path, st_mtime_ns, st_size)`` 命中缓存，
   文件不变则不重复解析（照 ``src/services/quant/prob_calibration.py`` 的做法）。
3. **只放宽不收窄**：标定脚本已保证 k >= 1.0，本模块读入时再做一次防御性钳制
   （留出验证证明「收窄」是主要伤害来源）；上限与脚本 CLIP_HIGH 对齐。
4. **过期保护**：标定文件超过 ``STALE_DAYS`` 未更新则整体失效，
   避免长期未重新标定却持续生效而带来误导。
5. **仅读快照，不做数据库 I/O**：每请求至多一次 ``os.stat``，
   不引入任何连接开销（预测路径存在并发，且区间函数会被逐根调用）。

环境变量
--------
``KRONOS_BAND_CALIBRATION_FILE``  覆盖标定文件路径（默认 ``data/kronos_band_calibration.json``）
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_PATH = "data/kronos_band_calibration.json"

# 中性倍数：不做任何校正
NEUTRAL = 1.0
# 与 scripts/calibrate_kronos_bands.py 的 CLIP_HIGH 对齐，防止异常文件把区间拉爆
#: 区间半宽校正倍数的上限。
#: 2026-10-16 台账实测（7435 对样本，pred vs actual）：要包住 80% 所需的倍率按振幅分档是
#: `<3% → 6.47/5.90`、`3-6% → 6.05/3.25`、`>6% → 3.22/2.55`（高/低），而原上限 3.0 恰好
#: 把最需要加宽的那一档卡住（这正是包住率只有 55.5%/63.0% 的直接原因之一）。
#: 分期放宽：先到 4.0（≈p60~p70 的折中，避免一次拉到 k80 把区间撑到没有方向信息），
#: 下一步看「包住率↑ 且 MAPE 不劣」再决定是否继续往上。
MAX_MULTIPLIER = 4.0
# 标定文件超过该天数未刷新则整体失效（标定依赖走查，需定期重跑）
STALE_DAYS = 45

# 模块级缓存：{"key": (path, mtime_ns, size), "data": {code: k}, "generated_at": str|None, "stale": bool}
_cache: Dict[str, object] = {}


def _resolve_path() -> str:
    override = os.environ.get("KRONOS_BAND_CALIBRATION_FILE")
    if override:
        return override
    return os.path.join(os.getcwd(), DEFAULT_PATH)


def _parse_generated_at(value: object) -> Optional[float]:
    """把 meta.generated_at 解析为 epoch 秒；支持 'YYYY-MM-DDTHH:MM:SS' 与 ISO 变体。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("/", "-").replace("Z", "+0000")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return time.mktime(time.strptime(text, fmt))
        except (ValueError, OverflowError):
            continue
    try:
        import datetime as _dt

        return _dt.datetime.fromisoformat(value.strip()).timestamp()
    except (ValueError, TypeError):
        return None


def _read_snapshot(path: str) -> Tuple[Dict[str, float], Optional[str], bool]:
    """解析标定文件，返回 (校正表, generated_at, 是否过期)。任何异常都退化为空表。"""
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        return {}, None, False

    meta = payload.get("meta") or {}
    generated_at = meta.get("generated_at") if isinstance(meta, dict) else None

    stale = False
    ts = _parse_generated_at(generated_at)
    if ts is not None:
        age_days = (time.time() - ts) / 86400.0
        if age_days > STALE_DAYS:
            stale = True

    raw_stocks = payload.get("stocks")
    if not isinstance(raw_stocks, dict):
        return {}, generated_at if isinstance(generated_at, str) else None, stale

    table: Dict[str, float] = {}
    for code, item in raw_stocks.items():
        try:
            if isinstance(item, dict):
                k = float(item.get("k"))
            else:
                k = float(item)
        except (TypeError, ValueError):
            continue
        if not (k > 0):
            continue
        # 防御性钳制：只放宽不收窄，且不超过上限
        table[str(code).strip().upper()] = max(1.0, min(k, MAX_MULTIPLIER))

    return table, generated_at if isinstance(generated_at, str) else None, stale


def _load() -> Tuple[Dict[str, float], Optional[str]]:
    """按 mtime 缓存加载校正表；失败返回空表（fail-open）。"""
    path = _resolve_path()
    try:
        st = os.stat(path)
    except OSError:
        _cache.clear()
        return {}, None

    key = (path, st.st_mtime_ns, st.st_size)
    if _cache.get("key") == key:
        return _cache.get("data") or {}, _cache.get("generated_at")  # type: ignore[return-value]

    try:
        table, generated_at, stale = _read_snapshot(path)
    except Exception as exc:  # noqa: BLE001 - 标定文件损坏不得影响预测
        logger.warning("[BandCalib] 标定文件解析失败，本次按中性值处理: %s", exc)
        _cache.clear()
        return {}, None

    if stale:
        logger.warning(
            "[BandCalib] 标定文件已超过 %d 天未更新（generated_at=%s），本次整体失效",
            STALE_DAYS, generated_at,
        )
        table = {}

    _cache.update({"key": key, "data": table, "generated_at": generated_at, "stale": stale})
    return table, generated_at


def get_multiplier(stock_code: str) -> float:
    """返回该股票的区间半宽校正倍数；无标定 / 已失效时返回 1.0。

    预测链路应在**每次请求调用一次**并把结果透传给区间函数，
    绝不要在逐根 K 线的循环里重复调用（那会变成 pred_len 次 stat + 查表）。
    """
    table, _ = _load()
    if not table:
        return NEUTRAL

    code = str(stock_code or "").strip().upper()
    if not code:
        return NEUTRAL

    for candidate in (code, code.split(".")[0]):
        value = table.get(candidate)
        if value is not None:
            return float(value)
    return NEUTRAL


def describe() -> Dict[str, object]:
    """诊断/健康检查用：当前校正表的加载状态。"""
    table, generated_at = _load()
    return {
        "path": _resolve_path(),
        "entries": len(table),
        "generated_at": generated_at,
        "stale": bool(_cache.get("stale")),
        "sample": dict(list(table.items())[:3]),
    }
