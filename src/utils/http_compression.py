# -*- coding: utf-8 -*-
"""按 ``Accept-Encoding`` 选择预压缩响应体。

只服务于「几 MB 级、内容不常变」的 JSON（选股索引、市场势力图快照）：
这些响应原先每次请求都由 GZipMiddleware 现压一遍，在 2 核机器上光压缩
就要吃掉一两秒 CPU；改成按文件版本缓存 gzip/brotli 字节后，命中即直接返回。

brotli 是可选依赖：没装时 ``encode_payloads`` 只返回 gzip，``pick_encoding``
也不会选 br，调用方无需分支。
"""

from __future__ import annotations

import gzip
from typing import Optional, Tuple

try:  # 可选依赖，缺失时退回 gzip
    import brotli as _brotli
except ImportError:  # pragma: no cover - 取决于部署环境
    _brotli = None


def brotli_available() -> bool:
    """是否具备 brotli 编码能力。"""
    return _brotli is not None


def encode_payloads(
    payload: bytes,
    *,
    gzip_level: int = 6,
    brotli_quality: int = 5,
) -> Tuple[bytes, Optional[bytes]]:
    """返回 ``(gzip 字节, brotli 字节)``；没装 brotli 时第二项为 ``None``。"""
    gz = gzip.compress(payload, compresslevel=gzip_level)
    br = _brotli.compress(payload, quality=brotli_quality) if _brotli is not None else None
    return gz, br


def pick_encoding(accept_encoding: Optional[str]) -> Optional[str]:
    """从 ``Accept-Encoding`` 里挑一个我们支持的编码，优先 br。

    只做 token 级别的粗判（含 ``;q=0`` 的条目按不支持处理），
    因为这几条大 JSON 只有 br/gzip 两种预压缩结果。
    """
    if not accept_encoding:
        return None

    accepted = set()
    for item in accept_encoding.split(","):
        token, _, params = item.strip().partition(";")
        token = token.strip().lower()
        if not token:
            continue
        quality = 1.0
        for param in params.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
        if quality > 0:
            accepted.add(token)

    if _brotli is not None and "br" in accepted:
        return "br"
    if "gzip" in accepted or "x-gzip" in accepted:
        return "gzip"
    return None
