# -*- coding: utf-8 -*-
"""公司行为日历（除权事件化）存储、查询与接入测试。"""

from __future__ import annotations

import json
from datetime import date

from src.services import corporate_action_calendar as cal


def test_missing_or_corrupt_calendar_is_empty(tmp_path):
    missing = tmp_path / "missing.json"
    assert cal.load_calendar(missing)["events"] == []
    assert cal.lookup_ex_rights("600519", "2026-06-30", path=missing) is None
    assert cal.is_ex_rights_day("600519", "2026-06-30", path=missing) is False

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert cal.load_calendar(corrupt)["events"] == []

    bad_shape = tmp_path / "bad.json"
    bad_shape.write_text(json.dumps({"events": "oops"}), encoding="utf-8")
    assert cal.load_calendar(bad_shape)["events"] == []


def test_upsert_normalizes_dedupes_and_lookup_is_exact_date(tmp_path):
    path = tmp_path / "calendar.json"
    first = cal.upsert_events(
        [
            {"code": "sh600519", "ex_date": "2026-06-30", "action_type": "cash_dividend",
             "cash_dividend_per_share": 10.0, "source": "manual"},
            {"code": "600519.SH", "ex_date": "2026-06-30", "action_type": "cash_dividend",
             "cash_dividend_per_share": 10.5},
        ],
        path=path,
    )
    assert first["added"] == 1 and first["updated"] == 1 and first["total"] == 1
    assert first["skipped"] == 0

    # 同日不同行为另记一条，查询时除权优先
    cal.upsert_events(
        [{"code": "600519", "ex_date": "2026-06-30", "action_type": "split_adjustment",
          "split_ratio": 1.3, "source": "exchange"}],
        path=path,
    )
    hit = cal.lookup_ex_rights("600519", date(2026, 6, 30), path=path)
    assert hit is not None
    assert hit["action_type"] == "split_adjustment"
    assert hit["split_ratio"] == 1.3
    assert [item["action_type"] for item in hit["events"]] == [
        "split_adjustment", "cash_dividend",
    ]
    # 合并后现金分红保留第二次写入的新值
    cash = next(item for item in hit["events"] if item["action_type"] == "cash_dividend")
    assert cash["cash_dividend_per_share"] == 10.5

    # 精确日期匹配：前一天/后一天都不命中
    assert cal.lookup_ex_rights("600519", "2026-06-29", path=path) is None
    assert cal.lookup_ex_rights("600519", "2026-07-01", path=path) is None
    # 其他代码不命中
    assert cal.lookup_ex_rights("000001", "2026-06-30", path=path) is None

    events = cal.list_events("600519.SH", start="2026-01-01", end="2026-12-31", path=path)
    assert len(events) == 2


def test_upsert_skips_invalid_and_keeps_existing_on_null_update(tmp_path):
    path = tmp_path / "calendar.json"
    result = cal.upsert_events(
        [
            {"code": "600519", "ex_date": "2026-06-30", "action_type": "cash_dividend",
             "cash_dividend_per_share": 10.0, "source": "manual"},
            {"code": "", "ex_date": "2026-06-30"},
            {"code": "600519", "ex_date": "not-a-date"},
            "not-a-mapping",
        ],
        path=path,
    )
    assert result["added"] == 1 and result["skipped"] == 3

    cal.upsert_events(
        [{"code": "600519", "ex_date": "2026-06-30", "action_type": "cash_dividend",
          "note": "更正备注"}],
        path=path,
    )
    hit = cal.lookup_ex_rights("600519", "2026-06-30", path=path)
    assert hit["cash_dividend_per_share"] == 10.0
    assert hit["source"] == "manual"
    assert hit["note"] == "更正备注"


def test_external_file_edit_is_reloaded(tmp_path):
    path = tmp_path / "calendar.json"
    cal.upsert_events(
        [{"code": "600519", "ex_date": "2026-06-30", "action_type": "cash_dividend"}],
        path=path,
    )
    assert cal.lookup_ex_rights("000001", "2026-07-15", path=path) is None

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["events"].append(
        {"code": "000001", "ex_date": "2026-07-15", "action_type": "cash_dividend"}
    )
    payload["updated_at"] = "2026-12-30T12:00:00"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=4), encoding="utf-8")

    hit = cal.lookup_ex_rights("000001", "2026-07-15", path=path)
    assert hit is not None and hit["ex_date"] == "2026-07-15"


def test_events_from_dividend_events_keeps_future_and_skips_missing_ex_date(tmp_path):
    path = tmp_path / "calendar.json"
    events = cal.events_from_dividend_events(
        "600519",
        [
            {"ex_dividend_date": "2027-01-15", "cash_dividend_per_share": 5.0},
            {"event_date": "2026-12-20", "cash_dividend_per_share": 3.0},  # 缺除权日
            {"ex_dividend_date": "2026-06-30", "cash_dividend_per_share": 10.0},
        ],
    )
    assert [item["ex_date"] for item in events] == ["2027-01-15", "2026-06-30"]
    assert all(item["action_type"] == "cash_dividend" for item in events)
    assert all(item["source"] == "fundamental_dividend" for item in events)

    cal.upsert_events(events, path=path)
    future = cal.lookup_ex_rights("600519", "2027-01-15", path=path)
    assert future is not None and future["cash_dividend_per_share"] == 5.0


def test_env_path_override_is_used(tmp_path, monkeypatch):
    path = tmp_path / "env_calendar.json"
    monkeypatch.setenv(cal.ENV_PATH_KEY, str(path))
    cal.upsert_events(
        [{"code": "300750", "ex_date": "2026-08-20", "action_type": "cash_dividend"}]
    )
    assert path.is_file()
    hit = cal.lookup_ex_rights("300750", "2026-08-20")
    assert hit is not None and hit["code"] == "300750"
