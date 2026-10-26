# -*- coding: utf-8 -*-
"""``src.utils.http_compression`` 的编码协商与预压缩测试。

这些大 JSON（选股索引 / 势力图快照）的压缩是「按 Accept-Encoding 选预压缩结果」，
选错了会直接把二进制塞给不支持该编码的客户端，所以把协商规则固定住。
"""

import gzip

from src.utils.http_compression import brotli_available, encode_payloads, pick_encoding


def test_pick_encoding_prefers_brotli_when_offered():
    assert pick_encoding("gzip, deflate, br, zstd") == "br"


def test_pick_encoding_falls_back_to_gzip():
    assert pick_encoding("gzip, deflate") == "gzip"


def test_pick_encoding_respects_zero_quality():
    assert pick_encoding("br;q=0, gzip;q=0.5") == "gzip"
    assert pick_encoding("br;q=0") is None


def test_pick_encoding_rejects_unsupported_or_empty():
    assert pick_encoding(None) is None
    assert pick_encoding("") is None
    assert pick_encoding("identity") is None


def test_encode_payloads_returns_restorable_bytes():
    raw = ('{"code":"600519","name":"贵州茅台"},' * 500).encode("utf-8")

    gz, br = encode_payloads(raw)
    assert gzip.decompress(gz) == raw

    if brotli_available():
        import brotli

        assert br is not None
        assert brotli.decompress(br) == raw
        # br 应当比 gzip 更小，否则这个优化没有意义
        assert len(br) < len(gz)
    else:  # pragma: no cover - 取决于部署环境是否装了 brotli
        assert br is None
