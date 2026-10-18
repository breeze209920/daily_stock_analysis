from src.services import market_force_map_service as svc


def test_parse_lhb_detail_keeps_net_buy_and_institution_count():
    stocks = {}
    count = svc._parse_lhb_detail(
        [
            {
                "代码": "000530",
                "名称": "冰山冷热",
                "龙虎榜净买额": 18103730.96,
                "龙虎榜买入额": 130675443.68,
                "龙虎榜卖出额": 112571712.72,
                "上榜原因": "日涨幅偏离值达到7%",
                "解读": "3家机构买入，成功率41.55%",
            }
        ],
        stocks,
    )
    item = stocks["000530"]
    assert count == 1
    assert item["hot_money_on_list"] is True
    assert item["hot_money_net_buy_yi"] == 0.181
    assert item["institution_buy_count"] == 3


def test_parse_block_trades_aggregates_amount_and_premium():
    stocks = {}
    count = svc._parse_block_trades(
        [
            {
                "证券代码": "000685",
                "证券简称": "中山公用",
                "成交额": 28711100,
                "折溢率": -0.10,
                "买方营业部": "机构专用",
                "卖方营业部": "某营业部",
            },
            {
                "证券代码": "000685",
                "证券简称": "中山公用",
                "成交额": 10000000,
                "折溢率": 0.02,
                "买方营业部": "某营业部",
                "卖方营业部": "某营业部",
            },
        ],
        stocks,
    )
    item = stocks["000685"]
    assert count == 2
    assert item["block_trade_count"] == 2
    assert item["block_trade_amount_yi"] == 0.387
    assert item["block_trade_premium_pct"] == -4.0
    assert item["block_trade_institution"] is True


def test_parse_margin_and_institutional_holdings():
    stocks = {}
    svc._parse_margin(
        [
            {
                "标的证券代码": "600000",
                "标的证券简称": "浦发银行",
                "融资余额": 1000000000,
                "融资买入额": 120000000,
                "融资偿还额": 80000000,
                "融券余额": 30000000,
            }
        ],
        stocks,
    )
    svc._parse_institutional_holdings(
        [
            {
                "证券代码": "600000",
                "证券简称": "浦发银行",
                "机构数": 12,
                "持股比例": 3.2,
                "持股比例增幅": 0.4,
                "占流通股比例": 5.1,
            }
        ],
        stocks,
    )
    item = stocks["600000"]
    assert item["margin_balance_yi"] == 10.0
    assert item["margin_net_buy_yi"] == 0.4
    assert item["institution_count"] == 12
    assert item["institution_holding_ratio_pct"] == 3.2
    assert item["institution_float_ratio_pct"] == 5.1


def test_parse_lhb_branches_classifies_foreign_and_hot_money():
    branches = svc._parse_lhb_branches(
        [
            {
                "营业部名称": "沪股通专用",
                "买入股票": "A B",
                "买入总金额": 100000000,
                "卖出总金额": 20000000,
                "总买卖净额": 80000000,
            },
            {
                "营业部名称": "高盛(中国)证券有限责任公司上海浦东新区世纪大道证券营业部",
                "买入股票": "C",
                "买入总金额": 50000000,
                "卖出总金额": 10000000,
                "总买卖净额": 40000000,
            },
            {
                "营业部名称": "中信证券股份有限公司上海分公司",
                "买入股票": "D",
                "买入总金额": 30000000,
                "卖出总金额": 10000000,
                "总买卖净额": 20000000,
            },
        ]
    )
    assert [item["kind"] for item in branches] == ["foreign", "foreign", "hot_money"]
    assert branches[0]["net_buy_yi"] == 0.8
