from src.services import stock_valuation_service as svc


def test_secid_mapping_only_supports_a_shares() -> None:
    assert svc._secid("002238") == "0.002238"
    assert svc._secid("600519") == "1.600519"
    assert svc._secid("900901") == "1.900901"
    # 920 段属于北交所，不能按「9 开头 = 沪市」映射
    assert svc._secid("920748") == "0.920748"
    assert svc._secid("830799") == "0.830799"
    assert svc._secid("HK00700") is None
    assert svc._secid("AAPL") is None
    assert svc._secid("002238.SZ") is None


def test_parse_payload_uses_f164_as_ttm() -> None:
    # 科翔股份 300903 实测：静态 PE 为负、TTM 为正，必须按 f164 取 TTM
    result = svc._parse_payload(
        "300903",
        {"data": {"f162": 100.9, "f163": -133.38, "f164": 279.41, "f167": 15.46}},
    )
    assert result["pe_ttm"] == 279.41
    assert result["pe_static"] == -133.38
    assert result["pe_dynamic"] == 100.9
    assert result["pb"] == 15.46
    # 静态亏损不能触发 TTM 亏损标记
    assert result["is_loss"] is False


def test_parse_payload_marks_negative_ttm_as_loss() -> None:
    result = svc._parse_payload(
        "002238",
        {"data": {"f162": -54.58, "f163": -28.67, "f164": -24.43, "f167": 2.92}},
    )
    assert result["pe_ttm"] == -24.43
    assert result["is_loss"] is True


def test_parse_payload_prefers_empty_over_dash() -> None:
    result = svc._parse_payload(
        "600519",
        {"data": {"f162": 21.12, "f163": 22.05, "f164": "-", "f167": 6.69}},
    )
    assert result["pe_ttm"] is None
    assert result["pe_dynamic"] == 21.12
    assert result["is_loss"] is False


def test_parse_payload_without_data_keeps_fields_empty() -> None:
    result = svc._parse_payload("002238", {"data": None})
    assert result["pe_ttm"] is None
    assert result["is_loss"] is False
    assert result["stock_code"] == "002238"
