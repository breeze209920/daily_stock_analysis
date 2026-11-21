#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把交易所名录中的 A 股新股追加进本地股票索引。

背景：``apps/dsa-web/public/stocks.index.json`` 由 ``generate_index_from_csv.py`` 从
Tushare CSV 生成，往往落后于交易所最新名录，导致近期新股（含北交所 920xxx）在索引里
查不到，进而影响新股系统的 stock_index sanity 校验与前端搜索联想。

本脚本复用 ``src.services.new_stock_service.load_full_exchange_listings()``（akshare
沪/深/北全量名录），把「名录里已有、索引里没有」的 6 位 A 股代码按既有 10 元素压缩
结构追加到索引末尾：

    [ts_code, symbol, name, pinyin_full, pinyin_abbr, aliases, market, type, active, lot_size]

- ts_code 后缀按市场补：沪 ``.SH`` / 深 ``.SZ`` / 北 ``.BJ``
- market：沪深 'CN'、北交所 'BSE'；type='stock'、active=true、lot_size(popularity)=100、aliases=[]
- 拼音字段优先用 pypinyin 生成；未安装时留空字符串，不引入新依赖

幂等：按 6 位代码判重（同时兼容 ``920201.BJ`` 这类带后缀的既有条目），重复运行不会
重复追加，也不会改动或重排既有条目。
安全：写盘前按 ``<索引名>.bak-<时间戳>`` 备份，采用临时文件 + 原子替换。
降级：akshare 不可用 / 名录为空 / 名录抛异常时只记 warning，原样返回且不改文件。

用法：
    python scripts/sync_index_new_stocks.py
    python scripts/sync_index_new_stocks.py --index apps/dsa-web/public/stocks.index.json
    python scripts/sync_index_new_stocks.py --also-static   # 同时写 static/ 副本
    python scripts/sync_index_new_stocks.py --fix-bse-market  # 把 CN+.BJ 条目迁移为 BSE
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logger = logging.getLogger("sync_index_new_stocks")

DEFAULT_INDEX_PATH = ROOT / "apps" / "dsa-web" / "public" / "stocks.index.json"
DEFAULT_STATIC_INDEX_PATH = ROOT / "static" / "stocks.index.json"

# 交易所名录 market → ts_code 后缀
_MARKET_SUFFIX = {"sh": ".SH", "sz": ".SZ", "bj": ".BJ"}
# 追加条目的固定字段值（market：沪深 "CN"、北交所 "BSE"）
_ENTRY_MARKET = "CN"
_BSE_MARKET = "BSE"
_ENTRY_TYPE = "stock"
_ENTRY_ACTIVE = True
_ENTRY_POPULARITY = 100
# 摘要里最多展示的新增代码个数
_SAMPLE_SIZE = 10

try:
    from pypinyin import Style, lazy_pinyin

    PYPINYIN_AVAILABLE = True
except ImportError:  # pragma: no cover - 依赖缺失时只降级
    lazy_pinyin = None
    Style = None
    PYPINYIN_AVAILABLE = False


def _is_six_digit_code(code: Any) -> bool:
    """是否为 6 位纯数字 A 股代码。"""
    raw = str(code if code is not None else "").strip()
    return len(raw) == 6 and raw.isdigit()


def _normalize_name_for_pinyin(name: str) -> str:
    """去掉 N/ST/*ST 等前缀与全角字符，避免污染拼音索引。"""
    original = unicodedata.normalize("NFKC", str(name or "")).strip()
    normalized = re.sub(r"^(?:\*?ST|N)+", "", original, flags=re.IGNORECASE)
    return normalized.strip() or original


def _generate_pinyin(name: str) -> Tuple[str, str]:
    """生成 (拼音全拼, 首字母缩写)；pypinyin 不可用或异常时返回空字符串。"""
    if not PYPINYIN_AVAILABLE:
        return "", ""
    try:
        normalized = _normalize_name_for_pinyin(name)
        full = "".join(lazy_pinyin(normalized, style=Style.NORMAL))
        abbr = "".join(lazy_pinyin(normalized, style=Style.FIRST_LETTER))
        return full, abbr
    except Exception as exc:  # noqa: BLE001 - 单个名称拼音失败只降级为空
        logger.warning("生成拼音失败 %s: %s", name, exc)
        return "", ""


def _entry_code_base(item: Any) -> Optional[str]:
    """从既有索引条目取 6 位代码基码（兼容 ``920201.BJ`` 这类带后缀条目）。"""
    if not isinstance(item, list) or not item:
        return None
    candidates = [item[0]]
    if len(item) > 1:
        candidates.append(item[1])
    for value in candidates:
        raw = str(value if value is not None else "").strip()
        if not raw:
            continue
        base = raw.split(".", 1)[0]
        if _is_six_digit_code(base):
            return base
    return None


def _existing_codes(items: Sequence[Any]) -> set:
    """收集既有条目的 6 位代码集合，用于幂等判重。"""
    codes: set = set()
    for item in items:
        base = _entry_code_base(item)
        if base:
            codes.add(base)
    return codes


def _to_ts_code(code: str, market: Any) -> Optional[str]:
    """按市场给 6 位代码补 ts_code 后缀；市场未知时返回 None。"""
    suffix = _MARKET_SUFFIX.get(str(market if market is not None else "").strip().lower())
    if not suffix:
        return None
    return f"{code}{suffix}"


def _build_entry(code: str, name: Any, market: Any) -> Optional[List[Any]]:
    """构造一条与既有条目形状一致的 10 元素压缩条目；市场未知时返回 None。"""
    ts_code = _to_ts_code(code, market)
    if ts_code is None:
        return None
    display_name = str(name or "").strip() or code
    pinyin_full, pinyin_abbr = _generate_pinyin(display_name)
    # 北交所条目写 market="BSE"，与历史索引标记一致；沪深写 "CN"
    entry_market = (
        _BSE_MARKET
        if str(market if market is not None else "").strip().lower() == "bj"
        else _ENTRY_MARKET
    )
    return [
        ts_code,
        code,
        display_name,
        pinyin_full,
        pinyin_abbr,
        [],
        entry_market,
        _ENTRY_TYPE,
        _ENTRY_ACTIVE,
        _ENTRY_POPULARITY,
    ]


def _load_exchange_listings() -> List[Dict[str, Any]]:
    """加载交易所全量名录；akshare 不可用/失败/为空时返回空列表，不抛异常。"""
    try:
        from src.services import new_stock_service

        listings, _state = new_stock_service.load_full_exchange_listings()
    except Exception as exc:  # noqa: BLE001 - 名录失败不影响既有索引
        logger.warning("交易所名录加载失败，索引不做变更: %s", exc)
        return []
    if not listings:
        logger.warning("交易所名录为空（akshare 不可用或接口失败），索引不做变更")
        return []
    return list(listings)


def collect_new_entries(
    payload: Sequence[Any], listings: Sequence[Dict[str, Any]]
) -> List[List[Any]]:
    """从名录中挑出索引尚未收录的 6 位 A 股，返回待追加条目（不改动入参）。"""
    existing = _existing_codes(payload)
    entries: List[List[Any]] = []
    for item in listings or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not _is_six_digit_code(code) or code in existing:
            continue
        entry = _build_entry(code, item.get("name"), item.get("market"))
        if entry is None:
            continue
        entries.append(entry)
        existing.add(code)  # 名录内部同一代码只追加一次
    return entries


def _serialize_index(payload: Sequence[Any]) -> str:
    """按既有索引风格序列化：每条一行，键值紧凑分隔。"""
    lines = ["["]
    last = len(payload) - 1
    for index, item in enumerate(payload):
        body = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        lines.append(body + ("," if index < last else ""))
    lines.append("]")
    return "\n".join(lines) + "\n"


def _write_index_atomic(index_path: Path, payload: Sequence[Any]) -> Path:
    """备份同目录旧索引后，以临时文件 + 原子替换写入，返回备份文件路径。"""
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup_path = index_path.with_name(f"{index_path.name}.bak-{stamp}")
    previous = index_path.read_text(encoding="utf-8") if index_path.is_file() else ""
    if previous:
        backup_path.write_text(previous, encoding="utf-8")

    fd, temp_name = tempfile.mkstemp(
        dir=str(index_path.parent),
        prefix=f".{index_path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_serialize_index(payload))
        os.replace(temp_name, index_path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return backup_path


_BSE_TS_SUFFIX = ".BJ"


def fix_bse_market(
    index_path: Path = DEFAULT_INDEX_PATH,
    *,
    also_static: bool = False,
    static_index_path: Path = DEFAULT_STATIC_INDEX_PATH,
) -> Dict[str, Any]:
    """把索引里 market="CN" 且 ts_code 以 .BJ 结尾的北交所条目改为 market="BSE"。

    幂等：没有可修正条目时不写文件（changed=False）。只改 market 字段，其余字段
    与条目顺序保持不变；写盘前备份、临时文件原子替换。
    """
    path = Path(index_path)
    if not path.is_file():
        raise FileNotFoundError(f"索引文件不存在: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"索引结构非法（应为数组）: {path}")

    changed_codes: List[str] = []
    for item in payload:
        if not isinstance(item, list) or len(item) < 7:
            continue
        ts_code = str(item[0] if item[0] is not None else "").strip().upper()
        if not ts_code.endswith(_BSE_TS_SUFFIX):
            continue
        if str(item[6] if item[6] is not None else "").strip().upper() != "CN":
            continue
        item[6] = _BSE_MARKET
        changed_codes.append(ts_code)

    result: Dict[str, Any] = {
        "indexPath": str(path),
        "fixed": len(changed_codes),
        "changed": bool(changed_codes),
        "changedCodes": changed_codes,
        "staticIndexPath": None,
    }
    if not changed_codes:
        return result

    _write_index_atomic(path, payload)
    if also_static:
        static_path = Path(static_index_path)
        if static_path.is_file():
            _write_index_atomic(static_path, payload)
            result["staticIndexPath"] = str(static_path)
    return result


def sync_new_stocks(
    index_path: Path = DEFAULT_INDEX_PATH,
    *,
    also_static: bool = False,
    static_index_path: Path = DEFAULT_STATIC_INDEX_PATH,
    listings_loader: Optional[Callable[[], Sequence[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """把名录新股合并进索引文件，返回统计信息。

    名录不可用/为空/无新增时原样返回（changed=False）且不写文件；只追加、不改动或
    重排既有条目。``also_static=True`` 时同步写 static/ 副本（服务端直接读取时使用）。
    """
    path = Path(index_path)
    if not path.is_file():
        raise FileNotFoundError(f"索引文件不存在: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"索引结构非法（应为数组）: {path}")

    loader = listings_loader or _load_exchange_listings
    listings = list(loader() or [])
    original = len(payload)
    if not listings:
        return {
            "indexPath": str(path),
            "original": original,
            "added": 0,
            "total": original,
            "newCodes": [],
            "changed": False,
            "reason": "交易所名录为空（akshare 不可用或接口失败）",
        }

    entries = collect_new_entries(payload, listings)
    total = original + len(entries)
    if not entries:
        return {
            "indexPath": str(path),
            "original": original,
            "added": 0,
            "total": total,
            "newCodes": [],
            "changed": False,
            "reason": "索引已包含名录内全部 A 股，无需追加",
        }

    merged = list(payload) + entries
    _write_index_atomic(path, merged)
    if also_static:
        _write_index_atomic(Path(static_index_path), merged)

    return {
        "indexPath": str(path),
        "original": original,
        "added": len(entries),
        "total": total,
        "newCodes": [entry[1] for entry in entries],
        "changed": True,
        "reason": "",
        "staticIndexPath": str(static_index_path) if also_static else None,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """命令行入口：同步一次索引，返回进程退出码。"""
    parser = argparse.ArgumentParser(
        description="把交易所名录中的 A 股新股追加进本地股票索引（幂等、原子写入）"
    )
    parser.add_argument(
        "--index",
        default=str(DEFAULT_INDEX_PATH),
        help=f"索引文件路径（默认 {DEFAULT_INDEX_PATH}）",
    )
    parser.add_argument(
        "--also-static",
        dest="also_static",
        action="store_true",
        help="同时写入 static/stocks.index.json 副本（服务端直接读取时使用，默认关闭）",
    )
    parser.add_argument(
        "--static-index",
        dest="static_index",
        default=str(DEFAULT_STATIC_INDEX_PATH),
        help=f"--also-static 时的静态副本路径（默认 {DEFAULT_STATIC_INDEX_PATH}）",
    )
    parser.add_argument(
        "--fix-bse-market",
        dest="fix_bse_market",
        action="store_true",
        help="只执行北交所 market 迁移：把 market='CN' 且 ts_code 以 .BJ 结尾的条目改为 'BSE'",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.fix_bse_market:
        try:
            fix_result = fix_bse_market(
                Path(args.index),
                also_static=args.also_static,
                static_index_path=Path(args.static_index),
            )
        except (OSError, ValueError) as exc:
            logger.error("北交所 market 迁移失败: %s", exc)
            return 1
        print(f"北交所 market 迁移完成: 修正 {fix_result['fixed']} 条（market CN → BSE）")
        if fix_result["changed"]:
            print(f"索引文件: {fix_result['indexPath']}")
            if fix_result.get("staticIndexPath"):
                print(f"静态副本: {fix_result['staticIndexPath']}")
        return 0

    try:
        result = sync_new_stocks(
            Path(args.index),
            also_static=args.also_static,
            static_index_path=Path(args.static_index),
        )
    except (OSError, ValueError) as exc:
        logger.error("索引同步失败: %s", exc)
        return 1

    print(
        f"索引同步完成: 原 {result['original']} 条 + 新增 {result['added']} 条 "
        f"= 共 {result['total']} 条"
    )
    if result["added"]:
        sample = ", ".join(result["newCodes"][:_SAMPLE_SIZE])
        print(f"新增样例（前 {_SAMPLE_SIZE} 个 code）: {sample}")
        print(f"索引文件: {result['indexPath']}")
        if result.get("staticIndexPath"):
            print(f"静态副本: {result['staticIndexPath']}")
    else:
        print(f"无新增: {result['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
