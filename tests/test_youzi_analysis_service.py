from __future__ import annotations

from src.services.youzi_analysis_service import (
    _load_payload,
    build_youzi_overview,
    parse_simu_holdings,
    parse_youzi_data,
)


def test_parse_youzi_and_simu_payloads() -> None:
    youzi = parse_youzi_data(
        """
        const YOUZI_DATA = {
          "update_date": "2026-09-18",
          "youzi_summary": {
            "赵老哥": {"active": true, "latest_date": "2026-09-18", "stock_count": 1, "recent_stocks": []}
          },
          "common_stocks": [
            {"code": "600519", "name": "贵州茅台", "youzis": ["赵老哥", "牛散葛卫东"], "youzi_count": 2, "change_rate": 4.2}
          ]
        };
        """
    )
    simu = parse_simu_holdings(
        """
        const SIMU_HOLDINGS = {
          "徐开东": { period: "2026-06-30", count: 1, style: "低价长线", stocks: [
            { c: "600519", n: "贵州茅台", ch: "增", s: 100.5 }
          ] }
        };
        """
    )

    assert youzi["update_date"] == "2026-09-18"
    assert simu["徐开东"]["stocks"][0]["c"] == "600519"


def test_build_youzi_overview_merges_local_direction_and_categories() -> None:
    overview = build_youzi_overview(
        {
            "update_date": "2026-09-18",
            "update_time": "2026-09-18 18:00:15",
            "data_range": "5个交易日",
            "total_lhb_stocks": 280,
            "active_youzi_count": 2,
            "youzi_summary": {
                "赵老哥": {
                    "active": True,
                    "latest_date": "2026-09-18",
                    "total_count": 2,
                    "stock_count": 1,
                    "recent_stocks": [],
                },
                "牛散葛卫东": {
                    "active": True,
                    "latest_date": "2026-09-18",
                    "total_count": 1,
                    "stock_count": 1,
                    "recent_stocks": [],
                },
            },
            "common_stocks": [
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "youzis": ["赵老哥", "牛散葛卫东"],
                    "youzi_count": 2,
                    "latest_date": "2026-09-18",
                    "first_date": "2026-09-16",
                    "change_rate": 4.2,
                }
            ],
        },
        {
            "徐开东": {
                "period": "2026-06-30",
                "count": 1,
                "style": "低价长线",
                "stocks": [{"c": "600519", "n": "贵州茅台", "ch": "增", "s": 100.5}],
            }
        },
        quant_snapshot={
            "success": True,
            "rankings": {
                "strict_opportunity": [
                    {
                        "code": "600519",
                        "next_day_probability_pct": 68.0,
                        "next_day_value_score": 82.0,
                        "expected_return_pct": 1.2,
                        "reasons": ["量价共振"],
                    }
                ]
            },
        },
    )

    assert overview["success"] is True
    assert overview["counts"]["all"] == 1
    assert overview["counts"]["hot_money"] == 1
    assert overview["counts"]["veteran"] == 1
    assert overview["counts"]["private_fund"] == 1
    assert overview["counts"]["consensus"] == 1
    assert overview["counts"]["divergence"] == 0
    item = overview["items"]["all"][0]
    assert item["system"]["direction"] == "偏多"
    assert "游资/席位共同参与 2 家" in item["reason"]
    assert "资金与系统形成共识" in item["reason"]


def test_youzi_only_participation_uses_seat_active_instead_of_false_divergence() -> None:
    overview = build_youzi_overview(
        {
            "common_stocks": [
                {
                    "code": "688185",
                    "name": "康希诺",
                    "youzis": ["赵老哥"],
                    "latest_date": "2026-09-18",
                    "first_date": "2026-09-16",
                }
            ],
        },
        {},
    )

    item = overview["items"]["all"][0]
    assert item["holdings"] == []
    assert item["capitalDirection"] == "席位活跃"
    assert item["divergence"] is False


def test_stable_holder_changes_are_not_reported_as_divergence() -> None:
    overview = build_youzi_overview(
        {"common_stocks": []},
        {
            "高毅资产": {
                "period": "2026-06-30",
                "count": 1,
                "style": "价值",
                "stocks": [{"c": "600519", "n": "贵州茅台", "ch": "持", "s": 100.0}],
            }
        },
    )

    item = overview["items"]["all"][0]
    assert item["capitalDirection"] == "持仓稳定"
    assert item["divergence"] is False


def test_local_only_payload_never_calls_remote(monkeypatch) -> None:
    youzi_text = """
    const YOUZI_DATA = {
      "update_date": "2026-09-18",
      "youzi_summary": {},
      "common_stocks": [
        {"code": "600519", "name": "贵州茅台", "youzis": ["赵老哥"]}
      ]
    };
    """
    simu_text = "const SIMU_HOLDINGS = {};"

    def _read(name: str):
        return youzi_text if name == "youzi_data.js" else simu_text

    monkeypatch.setattr(
        "src.services.youzi_analysis_service._load_local_text",
        _read,
    )
    monkeypatch.setattr(
        "src.services.youzi_analysis_service._fetch_text",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("remote fetch must not run")
        ),
    )

    payload = _load_payload(force=True, allow_fetch=False)

    assert payload["success"] is True
    assert payload["items"]["all"][0]["code"] == "600519"
