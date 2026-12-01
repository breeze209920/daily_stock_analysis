# -*- coding: utf-8 -*-
"""
Shared stock code utilities.

层级约定（审计 M10）：

- 本模块（``normalize_code``/``is_code_like``）是**服务层唯一标准入口**：
  先验证交易所与代码的一致性再剥离前后缀，无效输入返回 ``None``。
- ``data_provider.base`` 只提供底层原语（``canonical_stock_code``/
  ``is_bse_code``）与数据源层的**格式剥离器** ``normalize_stock_code``
  （盲剥离、无效输入原样透传、HK 码输出带前缀形式）。
- 两者语义差异（无效输入、SH/SZ 错配拒绝、HK 规范形式）已固化为行为
  对比基线：``tests/test_stock_code_normalization_compare.py``。
  迁移调用方前必须明确需要哪种语义，不得假设两者可互换。
"""

from __future__ import annotations

import re
from typing import Optional

from data_provider.base import canonical_stock_code, is_bse_code
from src.services.market_symbol_utils import normalize_suffix_market_symbol

# Known exchange prefixes (case-insensitive) and the digit lengths they accept.
# e.g. SH600519 -> 600519, HK00700 -> 00700
_PREFIX_DIGIT_LENS: dict = {
    "SH": (6,),
    "SZ": (6,),
    "SS": (6,),
    "BJ": (6,),
    "HK": (1, 2, 3, 4, 5),
}

_SUFFIX_DIGIT_LENS: dict = {
    ".SH": (6,),
    ".SZ": (6,),
    ".SS": (6,),
    ".BJ": (6,),
    ".HK": (1, 2, 3, 4, 5),
    ".T": (4, 5),
    ".KS": (6,),
    ".KQ": (6,),
    # Taiwan: TWSE `.TW` and TPEx `.TWO`; base is 4-6 digits (ETFs up to 6).
    # `.TWO` listed before `.TW` as a defensive ordering convention.
    ".TWO": (4, 5, 6),
    ".TW": (4, 5, 6),
}

_PRESERVE_SUFFIXES = {".T", ".KS", ".KQ", ".TW", ".TWO"}


def _infer_cn_exchange(base: str) -> str:
    """Infer CN exchange from a 6-digit A/B-share code."""
    if not (base.isdigit() and len(base) == 6):
        return ""

    if is_bse_code(base):
        return "BJ"
    if base.startswith(("5", "6", "9")):
        return "SH"
    return "SZ"


def _valid_exchange_code(exchange: str, base: str, digit_lens: tuple[int, ...]) -> bool:
    if not (base.isdigit() and len(base) in digit_lens):
        return False
    if exchange in {"SH", "SS"}:
        return _infer_cn_exchange(base) == "SH"
    if exchange == "SZ":
        return _infer_cn_exchange(base) == "SZ"
    if exchange == "BJ":
        return _infer_cn_exchange(base) == "BJ"
    return True


def _strip_exchange_prefix(text: str) -> Optional[str]:
    """Strip leading exchange prefix (SH/SZ/HK etc.) and return the bare digits, or None."""
    for prefix, digit_lens in _PREFIX_DIGIT_LENS.items():
        dotted_prefix = f"{prefix}."
        if text.startswith(dotted_prefix):
            base = text[len(dotted_prefix):]
            if _valid_exchange_code(prefix, base, digit_lens):
                return base.zfill(5) if prefix == "HK" else base
        if text.startswith(prefix):
            base = text[len(prefix):]
            if _valid_exchange_code(prefix, base, digit_lens):
                return base.zfill(5) if prefix == "HK" else base
    return None


def _strip_exchange_suffix(text: str) -> Optional[str]:
    """Strip exchange suffix (.SH/.SZ/.SS/.HK) and return normalized bare digits, or None."""
    for suffix, digit_lens in _SUFFIX_DIGIT_LENS.items():
        if text.endswith(suffix):
            base = text[: -len(suffix)].strip()
            exchange = suffix.lstrip(".")
            if _valid_exchange_code(exchange, base, digit_lens):
                return base.zfill(5) if suffix == ".HK" else base
    return None


def is_code_like(value: str) -> bool:
    """Check if string looks like a stock code (5-6 digits, 1-5 letters, or prefixed code)."""
    text = value.strip().upper()
    if not text:
        return False
    if text.isdigit() and len(text) in (5, 6):
        return True
    if _strip_exchange_suffix(text) is not None:
        return True
    if re.match(r"^[A-Z]{1,5}(?:\.(?:US|[A-Z]))?$", text):
        return True
    # Support exchange-prefixed codes: SH600519, SZ000001, BJ920493, HK00700
    if _strip_exchange_prefix(text) is not None:
        return True
    return False


def normalize_code(raw: str) -> Optional[str]:
    """Normalize and validate a single stock code.

    Supports:
    - Plain digit codes: 600519, 00700
    - Suffix format: 600519.SH, 600519.SZ, 920493.BJ, 00700.HK
    - Prefix format: SH600519, SH.600519, SZ000001, BJ920493, HK00700 (case-insensitive)
    - US ticker symbols: AAPL, TSLA
    """
    text = raw.strip().upper()
    if not text:
        return None
    if text.isdigit() and len(text) in (5, 6):
        return text
    suffix_symbol = normalize_suffix_market_symbol(text)
    if suffix_symbol is not None:
        return suffix_symbol
    if any(text.endswith(suffix) for suffix in _PRESERVE_SUFFIXES):
        return None
    if re.match(r"^[A-Z]{1,5}(?:\.(?:US|[A-Z]))?$", text):
        return text
    stripped_suffix = _strip_exchange_suffix(text)
    if stripped_suffix is not None:
        return stripped_suffix
    # Support exchange-prefixed codes: SH600519 -> 600519, BJ920493 -> 920493
    stripped = _strip_exchange_prefix(text)
    if stripped is not None:
        return stripped
    return None


def cn_exchange_market(raw: str) -> Optional[str]:
    """Return ``"cn"`` when the code carries a valid SH/SZ/BJ exchange marker, else None.

    上游移植（2026-12-01 D2，#2606）：带沪深京交易所标记的 A 股（``600519.SH`` /
    ``SH600519`` / ``000001.SZ`` / ``BJ920748``）必须参与 CN 交易日过滤——
    ``get_market_for_stock`` 对这些形态返回 None（fail-open），CN 假日照跑。
    无效标记（``00700.SH`` / ``600519.BJ`` / ``SH00700`` / ``BJ600519``）保持
    fail-open（返回 None），由日经数据校验继续上报。纯 6 位数字由
    ``get_market_for_stock`` 直接判定，不经此函数。
    """
    text = (raw or "").strip().upper()
    if not text:
        return None
    for suffix in (".SH", ".SZ", ".BJ", ".SS"):
        if text.endswith(suffix):
            base = text[: -len(suffix)].strip()
            if _valid_exchange_code(suffix.lstrip("."), base, _SUFFIX_DIGIT_LENS[suffix]):
                return "cn"
            return None
    for prefix in ("SH", "SZ", "BJ", "SS"):
        dotted = f"{prefix}."
        if text.startswith(dotted):
            base = text[len(dotted):]
            if _valid_exchange_code(prefix, base, _PREFIX_DIGIT_LENS[prefix]):
                return "cn"
            return None
        if text.startswith(prefix):
            base = text[len(prefix):]
            if _valid_exchange_code(prefix, base, _PREFIX_DIGIT_LENS[prefix]):
                return "cn"
            return None
    return None


def resolve_index_stock_code_for_analysis(raw: str) -> str:
    """Resolve bare JP/KR candidates via stock index and keep suffix forms.

    For code-like inputs and indexed 4-digit JP bare bases:
    - Existing index-backed entries (e.g. ``005930`` -> ``005930.KS``) are
      preferred.
    - Non-matching code-like inputs keep the canonicalized input.

    Non-code-like values are still canonicalized only, letting callers keep
    their own validation policy (e.g. API name resolution path).
    """
    text = (raw or "").strip()
    if not text:
        return ""

    if is_code_like(text) or (text.isdigit() and len(text) == 4):
        from src.data.stock_index_loader import resolve_index_stock_code

        resolved = resolve_index_stock_code(text)
        if resolved:
            return canonical_stock_code(resolved)

    return canonical_stock_code(text)
