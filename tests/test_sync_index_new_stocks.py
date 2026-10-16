# -*- coding: utf-8 -*-
"""索引同步脚本 ``scripts/sync_index_new_stocks.py`` 单测（完全离线）。

覆盖：追加条目的形状与 ts_code 后缀与 market 标记（沪深 CN / 北交所 BSE）/ 幂等 /
名录为空或抛异常时文件原样不变 / 既有条目逐条不变 / 非 6 位与未知市场代码忽略 /
带后缀既有条目不重复追加 / ``--also-static`` 副本 /
``--fix-bse-market`` 迁移 / ``stock_index_loader`` 可解析追加后的文件。

交易所名录 loader 一律 monkeypatch 为假实现，测试不联网。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from scripts import sync_index_new_stocks as syncer
from src.data import stock_index_loader

EXCHANGE_LOADER_TARGET = "src.services.new_stock_service.load_full_exchange_listings"


def _row(ts_code: str, code: str, name: str, market: str = "CN") -> list:
    """构造 static/public 索引的一行压缩结构。"""
    return [ts_code, code, name, "", "", [], market, "stock", True, 100]


def _write_index(path: Path, rows: list) -> None:
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def _stub_listings(monkeypatch, listings: list) -> None:
    """把交易所全量名录 loader 替换为固定候选（不联网）。"""

    def _loader():
        return list(listings), {}

    monkeypatch.setattr(EXCHANGE_LOADER_TARGET, _loader)


def _make_index(tmp_path: Path) -> Path:
    index_path = tmp_path / "stocks.index.json"
    _write_index(index_path, [_row("600111.SH", "600111", "沪市老股")])
    return index_path


# ----------------------------------------------------------------------
# ① 新 code 被追加，形状 / 后缀 / 字段正确
# ----------------------------------------------------------------------
def test_appends_new_codes_with_correct_shape(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    _stub_listings(
        monkeypatch,
        [
            # 与索引重复 → 不追加
            {"code": "600111", "name": "沪市老股", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"},
            {"code": "301686", "name": "C中塑股份", "listing_date": date(2026, 9, 12), "market": "sz"},
            {"code": "601091", "name": "ST沈鼓", "listing_date": date(2026, 9, 11), "market": "sh"},
        ],
    )

    result = syncer.sync_new_stocks(index_path)

    assert result["changed"] is True
    assert result["original"] == 1
    assert result["added"] == 3
    assert result["total"] == 4
    assert result["newCodes"] == ["920201", "301686", "601091"]

    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(payload) == 4
    by_code = {item[1]: item for item in payload}

    bj = by_code["920201"]
    assert len(bj) == 10
    assert bj[0] == "920201.BJ"      # 北交所补 .BJ
    assert bj[1] == "920201"
    assert bj[2] == "N百瑞吉"
    assert isinstance(bj[3], str) and isinstance(bj[4], str)
    if syncer.PYPINYIN_AVAILABLE:
        assert bj[3] == "bairuiji"
        assert bj[4] == "brj"
    assert bj[5] == []
    assert bj[6] == "BSE"           # 北交所条目标记为 BSE
    assert bj[7] == "stock"
    assert bj[8] is True
    assert bj[9] == 100

    assert by_code["301686"][0] == "301686.SZ"  # 深市补 .SZ
    assert by_code["601091"][0] == "601091.SH"  # 沪市补 .SH
    assert by_code["301686"][6] == "CN"          # 深市 market 仍为 CN
    assert by_code["601091"][6] == "CN"          # 沪市 market 仍为 CN
    assert by_code["601091"][2] == "ST沈鼓"      # 索引保留 ST 前缀，不做过滤

    # 写盘前按既有备份约定留下 .bak-<时间戳>
    assert list(tmp_path.glob("stocks.index.json.bak-*"))


# ----------------------------------------------------------------------
# ② 重复运行幂等
# ----------------------------------------------------------------------
def test_second_run_is_idempotent(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    first = syncer.sync_new_stocks(index_path)
    assert first["added"] == 1
    after_first = index_path.read_bytes()

    second = syncer.sync_new_stocks(index_path)
    assert second["added"] == 0
    assert second["changed"] is False
    assert second["total"] == first["total"]
    assert index_path.read_bytes() == after_first  # 第二次不再写文件


# ----------------------------------------------------------------------
# ③ 名录为空 / 抛异常 → 文件原样不变且不抛异常
# ----------------------------------------------------------------------
def test_empty_listings_leave_file_untouched(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    original = index_path.read_bytes()

    _stub_listings(monkeypatch, [])
    result = syncer.sync_new_stocks(index_path)

    assert result["added"] == 0
    assert result["changed"] is False
    assert index_path.read_bytes() == original
    assert not list(tmp_path.glob("stocks.index.json.bak-*"))  # 未改动不产生备份


def test_failing_listings_leave_file_untouched(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    original = index_path.read_bytes()

    def _boom():
        raise RuntimeError("akshare 不可用")

    monkeypatch.setattr(EXCHANGE_LOADER_TARGET, _boom)
    result = syncer.sync_new_stocks(index_path)  # 不应抛异常

    assert result["added"] == 0
    assert result["changed"] is False
    assert index_path.read_bytes() == original


# ----------------------------------------------------------------------
# ④ 既有条目逐条不变（不改动、不重排）
# ----------------------------------------------------------------------
def test_existing_entries_are_preserved(tmp_path, monkeypatch) -> None:
    index_path = tmp_path / "stocks.index.json"
    rows = [
        _row("600111.SH", "600111", "沪市老股"),
        _row("920964.BJ", "920964", "润农节水", "BSE"),
        _row("000555.SZ", "000555", "深市老股"),
    ]
    _write_index(index_path, rows)
    _stub_listings(
        monkeypatch,
        [{"code": "601091", "name": "ST沈鼓", "listing_date": date(2026, 9, 11), "market": "sh"}],
    )

    syncer.sync_new_stocks(index_path)

    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert payload[: len(rows)] == rows  # 既有 3 条逐条、原序不变
    assert payload[len(rows)][1] == "601091"


# ----------------------------------------------------------------------
# ⑤ 非 6 位 / 未知市场代码被忽略
# ----------------------------------------------------------------------
def test_ignores_invalid_codes_and_unknown_market(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    _stub_listings(
        monkeypatch,
        [
            {"code": "60051", "name": "五位", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "6000001", "name": "七位", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "abcdef", "name": "非数字", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "", "name": "空", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "600999", "name": "未知市场", "listing_date": date(2026, 9, 1), "market": "hk"},
            {"code": "430001", "name": "北交所新股", "listing_date": date(2026, 9, 1), "market": "bj"},
        ],
    )

    result = syncer.sync_new_stocks(index_path)

    assert result["added"] == 1
    assert result["newCodes"] == ["430001"]
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert [item[1] for item in payload] == ["600111", "430001"]
    assert payload[1][6] == "BSE"  # 北交所 430xxx 标记为 BSE


# ----------------------------------------------------------------------
# ⑥ 带后缀的既有条目不会被重复追加
# ----------------------------------------------------------------------
def test_existing_suffixed_entry_is_not_duplicated(tmp_path, monkeypatch) -> None:
    index_path = tmp_path / "stocks.index.json"
    _write_index(index_path, [_row("920201.BJ", "920201", "N百瑞吉", "BSE")])
    _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    result = syncer.sync_new_stocks(index_path)

    assert result["added"] == 0
    assert result["changed"] is False
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(payload) == 1
    assert payload[0][0] == "920201.BJ"


# ----------------------------------------------------------------------
# ⑦ stock_index_loader 能正常解析追加后的文件
# ----------------------------------------------------------------------
def test_stock_index_loader_parses_appended_index(tmp_path, monkeypatch) -> None:
    index_path = _make_index(tmp_path)
    _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )
    syncer.sync_new_stocks(index_path)

    stock_index_loader._clear_stock_index_cache_for_tests()
    monkeypatch.setattr(
        stock_index_loader, "get_stock_index_candidate_paths", lambda: (index_path,)
    )
    try:
        # 追加后的索引仍可被 loader 解析出名称（裸码与 .BJ 后缀都可命中）
        assert stock_index_loader.get_index_stock_name("920201") == "N百瑞吉"
        assert stock_index_loader.get_index_stock_name("920201.BJ") == "N百瑞吉"
    finally:
        stock_index_loader._clear_stock_index_cache_for_tests()


# ----------------------------------------------------------------------
# ⑧ CLI：摘要输出 / --also-static / 索引缺失
# ----------------------------------------------------------------------
def test_main_prints_summary(tmp_path, monkeypatch, capsys) -> None:
    index_path = _make_index(tmp_path)
    _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    rc = syncer.main(["--index", str(index_path)])

    assert rc == 0
    out = capsys.readouterr().out
    assert "索引同步完成: 原 1 条 + 新增 1 条 = 共 2 条" in out
    assert "新增样例（前 10 个 code）: 920201" in out


def test_main_returns_nonzero_when_index_missing(tmp_path) -> None:
    rc = syncer.main(["--index", str(tmp_path / "missing.json")])
    assert rc == 1


def test_also_static_writes_copy(tmp_path, monkeypatch) -> None:
    index_path = tmp_path / "public" / "stocks.index.json"
    static_path = tmp_path / "static" / "stocks.index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    _write_index(index_path, [_row("600111.SH", "600111", "沪市老股")])
    _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    result = syncer.sync_new_stocks(
        index_path, also_static=True, static_index_path=static_path
    )

    assert result["staticIndexPath"] == str(static_path)
    assert json.loads(static_path.read_text(encoding="utf-8")) == json.loads(
        index_path.read_text(encoding="utf-8")
    )


# ----------------------------------------------------------------------
# ⑨ --fix-bse-market：把 market=CN 且 ts_code 以 .BJ 结尾的条目迁移为 BSE
# ----------------------------------------------------------------------
def test_fix_bse_market_migrates_cn_bj_entries(tmp_path) -> None:
    index_path = tmp_path / "stocks.index.json"
    rows = [
        _row("600111.SH", "600111", "沪市老股"),
        _row("920201.BJ", "920201", "N百瑞吉", "CN"),      # 待迁移
        _row("832000.BJ", "832000", "北交所老股", "BSE"),   # 已是 BSE，保持不动
        _row("000555.SZ", "000555", "深市老股"),
    ]
    # 用与本脚本一致的序列化风格书写，便于逐行比对“其它行逐字节不变”
    index_path.write_text(syncer._serialize_index(rows), encoding="utf-8")
    before_lines = index_path.read_text(encoding="utf-8").split("\n")

    result = syncer.fix_bse_market(index_path)

    assert result["fixed"] == 1
    assert result["changed"] is True
    assert result["changedCodes"] == ["920201.BJ"]

    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert payload[1][6] == "BSE"           # 目标条目已迁移
    assert payload[1][:6] == rows[1][:6]    # 其余字段不变
    assert payload[1][7:] == rows[1][7:]
    assert payload[0] == rows[0]            # 其它条目内容不变
    assert payload[2] == rows[2]
    assert payload[3] == rows[3]

    # 仅目标条目所在行发生变化，其它行逐字节不变
    after_lines = index_path.read_text(encoding="utf-8").split("\n")
    assert len(after_lines) == len(before_lines)
    changed_lines = [
        i for i, (b, a) in enumerate(zip(before_lines, after_lines, strict=False)) if a != b
    ]
    assert len(changed_lines) == 1
    assert '"920201.BJ"' in after_lines[changed_lines[0]]
    assert '"BSE"' in after_lines[changed_lines[0]]

    # 写盘前留下 .bak-<时间戳> 备份
    assert list(tmp_path.glob("stocks.index.json.bak-*"))


def test_fix_bse_market_is_idempotent(tmp_path) -> None:
    index_path = tmp_path / "stocks.index.json"
    _write_index(index_path, [_row("920201.BJ", "920201", "N百瑞吉", "CN")])

    first = syncer.fix_bse_market(index_path)
    assert first["fixed"] == 1
    after_first = index_path.read_bytes()

    second = syncer.fix_bse_market(index_path)
    assert second["fixed"] == 0
    assert second["changed"] is False
    assert index_path.read_bytes() == after_first  # 第二次不再写文件


def test_fix_bse_market_syncs_static_copy(tmp_path) -> None:
    index_path = tmp_path / "public" / "stocks.index.json"
    static_path = tmp_path / "static" / "stocks.index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    static_path.parent.mkdir(parents=True, exist_ok=True)
    _write_index(index_path, [_row("920201.BJ", "920201", "N百瑞吉", "CN")])
    _write_index(static_path, [_row("920201.BJ", "920201", "N百瑞吉", "CN")])

    result = syncer.fix_bse_market(
        index_path, also_static=True, static_index_path=static_path
    )

    assert result["staticIndexPath"] == str(static_path)
    assert json.loads(static_path.read_text(encoding="utf-8"))[0][6] == "BSE"


def test_fix_bse_market_cli_prints_count(tmp_path, capsys) -> None:
    index_path = tmp_path / "stocks.index.json"
    _write_index(index_path, [_row("920201.BJ", "920201", "N百瑞吉", "CN")])

    rc = syncer.main(["--index", str(index_path), "--fix-bse-market"])

    assert rc == 0
    out = capsys.readouterr().out
    assert "北交所 market 迁移完成: 修正 1 条" in out
