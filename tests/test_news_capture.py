# -*- coding: utf-8 -*-
"""资讯记录：截图压缩 / 网页结构化抓取 / OCR 状态 / 按用户隔离。"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.stock_platform.news_capture import (
    PlatformUserNewsCaptureService,
    compress_screenshot,
    extract_text_from_image,
    fetch_page_structured,
)
from src.stock_platform.user_data import UserDataBase


class FakeUserDatabaseManager:
    """内存 SQLite，每个用户独立引擎，模拟真实隔离。"""

    def __init__(self) -> None:
        self._factories = {}

    def _factory(self, user_id: int):
        key = int(user_id)
        if key not in self._factories:
            engine = create_engine(
                "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
            )
            UserDataBase.metadata.create_all(engine)
            self._factories[key] = sessionmaker(
                bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
            )
        return self._factories[key]

    def session(self, user_id: int) -> Session:
        return self._factory(user_id)()

    @contextmanager
    def transaction(self, user_id: int, *, immediate: bool = False) -> Iterator[Session]:
        session = self._factory(user_id)()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_PLATFORM_USER_DATA_DIR", str(tmp_path / "userdata"))
    return PlatformUserNewsCaptureService(database=FakeUserDatabaseManager())


def _png_bytes(width: int = 2200, height: int = 1200) -> bytes:
    """造一张「有文字感」的截图：白底 + 密集黑色小字 + 色块，PNG 体积足够大。"""
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for row in range(40, height - 40, 18):
        draw.text((30, row), "600519 贵州茅台 +3.21% 12345.67 万元 量比 1.82", fill="black")
    for col in range(0, width, 60):
        draw.rectangle([col, 0, col + 20, 30], fill=(col % 255, 90, 160))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def test_compress_screenshot_cuts_size_and_caps_edge():
    raw = _png_bytes()
    out = compress_screenshot(raw)
    assert out["original_bytes"] == len(raw)
    assert out["image_bytes"] < out["original_bytes"]        # 一定更小
    assert out["ratio"] is not None and out["ratio"] < 1.0
    assert max(out["width"], out["height"]) <= 1600          # 长边压到 1600
    assert out["mime"] in ("image/webp", "image/jpeg")
    assert 0 < out["thumb_bytes"] < out["image_bytes"]       # 缩略图更小
    # 压缩后的图仍是可解析图片（文字识别前提）
    import io

    from PIL import Image

    assert Image.open(io.BytesIO(out["data"])).size == (out["width"], out["height"])


def test_compress_screenshot_rejects_junk():
    with pytest.raises(ValueError):
        compress_screenshot(b"not an image")
    with pytest.raises(ValueError):
        compress_screenshot(b"")


def test_records_are_isolated_per_user(service):
    mine = service.create(1, title="我的记录", url="https://example.com/a")
    other = service.create(2, title="别人的记录")

    # 两个用户各自独立的库，自增 id 会重复——重复不代表串号，正文才是判据。
    assert [r["title"] for r in service.list_recent(1)] == ["我的记录"]
    assert [r["title"] for r in service.list_recent(2)] == ["别人的记录"]
    assert service.get(1, mine["id"])["title"] == "我的记录"
    assert service.get(2, other["id"])["title"] == "别人的记录"

    # 删掉 B 的记录，不影响 A 的同 id 记录
    assert service.delete(2, other["id"]) is True
    assert service.get(1, mine["id"])["title"] == "我的记录"
    assert service.list_recent(2) == []

    # 不存在的 id 才返回 None
    assert service.get(1, 9999) is None
    assert service.delete(1, 9999) is False


def test_screenshot_attachment_compresses_and_records_savings(service):
    item = service.create(1, title="带截图")
    raw = _png_bytes()
    updated = service.attach_screenshot(1, item["id"], raw, run_ocr=False)
    assert updated is not None and updated["has_image"] is True
    storage = updated["storage"]
    assert storage["saved_bytes"] > 0 and storage["ratio"] < 1.0
    assert service.image_file(1, item["id"]) is not None
    assert service.image_file(1, item["id"], thumb=True) is not None

    # 删除记录时截图文件一并清掉
    path = service.image_file(1, item["id"])
    assert service.delete(1, item["id"]) is True
    assert not path.exists()


def test_ocr_status_is_honest_when_vision_unavailable(service, monkeypatch):
    import src.services.image_stock_extractor as extractor

    def _boom(*_a, **_k):
        raise RuntimeError("no vision route")

    monkeypatch.setattr(extractor, "call_vision_prompt", _boom)
    monkeypatch.setattr("src.stock_platform.news_capture._ocr_with_tesseract", lambda _raw: None)
    text, status, engine = extract_text_from_image(_png_bytes(400, 200))
    assert text == "" and status == "failed" and engine == ""

    monkeypatch.setattr(extractor, "call_vision_prompt", lambda *a, **k: "  标题  \n\n 600519 贵州茅台  ")
    text, status, engine = extract_text_from_image(_png_bytes(400, 200))
    assert status == "ok" and engine == "vision" and "600519 贵州茅台" in text


def test_ocr_prefers_local_engine_over_vision(monkeypatch):
    """装了本地 tesseract 就先用它：离线、免费，不依赖密钥。"""
    import src.services.image_stock_extractor as extractor
    from src.stock_platform import news_capture as module

    called = {"vision": 0}

    def _vision(*_a, **_k):
        called["vision"] += 1
        return "vision text"

    monkeypatch.setattr(extractor, "call_vision_prompt", _vision)
    monkeypatch.setattr(module, "_ocr_with_tesseract", lambda _raw: "  本地 OCR 文字  ")
    monkeypatch.delenv("NEWS_CAPTURE_OCR_ENGINE", raising=False)

    text, status, engine = module.extract_text_from_image(_png_bytes(400, 200))
    assert (text, status, engine) == ("本地 OCR 文字", "ok", "tesseract")
    assert called["vision"] == 0

    # 显式指定 vision 时不走本地
    monkeypatch.setenv("NEWS_CAPTURE_OCR_ENGINE", "vision")
    text, status, engine = module.extract_text_from_image(_png_bytes(400, 200))
    assert (text, status, engine) == ("vision text", "ok", "vision")
    assert called["vision"] == 1


def test_extract_stocks_from_text_links_codes_and_names():
    from src.stock_platform.news_capture import extract_stocks_from_text

    text = (
        "白酒板块异动：贵州茅台 600519 涨 3.21%，五粮液 000858 跟涨；\n"
        "港股方面 腾讯控股 00700 走强；美股 NVDA 新高。\n"
        "成交额 60051900 元，时间 09:31:02，手机号 13800001111 不应被当作代码。"
    )
    stocks = {item["code"]: item for item in extract_stocks_from_text(text)}
    assert stocks["600519"]["name"] == "贵州茅台"
    assert stocks["600519"]["market"] == "cn"
    assert stocks["000858"]["name"] == "五粮液"
    assert stocks["00700"]["market"] == "hk"
    assert "NVDA" in stocks and stocks["NVDA"]["market"] == "us"
    # 时间/手机号/长数字串不算代码
    assert "13800001111" not in stocks and "60051900" not in stocks


def test_extract_stocks_ignores_market_jargon_words():
    """行情界面常见大写词（PRICE/HIGH/VOL…）不是美股代码——本地 OCR 实测踩过这个坑。"""
    from src.stock_platform.news_capture import extract_stocks_from_text

    text = "PRICE 1234.56 HIGH 1250.00 LOW 1200.00 VOL 123456 RATIO 1.82 NVDA 新高"
    codes = {item["code"] for item in extract_stocks_from_text(text)}
    assert codes == {"NVDA"}
    # 代码左侧的行情术语也不能被当成「股票名」
    named = {item["code"]: item["name"] for item in extract_stocks_from_text("VOL 123456 000858")}
    assert named["000858"] == ""


def test_fetch_page_structured_parses_og_tags(monkeypatch):
    html = """
    <html><head>
      <title>页面标题</title>
      <meta property="og:title" content="茅台：批价企稳" />
      <meta property="og:description" content="渠道反馈批价回升" />
      <meta property="og:site_name" content="示例财经" />
      <link rel="canonical" href="https://example.com/news/1" />
    </head><body><script>ignore()</script><p>正文第一段 600519 贵州茅台。</p></body></html>
    """

    class _Resp:
        text = html
        url = "https://example.com/news/1"

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr("httpx.get", lambda *a, **k: _Resp())
    monkeypatch.setattr(
        "src.stock_platform.news_capture._resolve_public_addresses",
        lambda host, port: ("93.184.216.34",),
    )
    data = fetch_page_structured("https://example.com/news/1")
    assert data["title"] == "茅台：批价企稳"
    assert data["description"] == "渠道反馈批价回升"
    assert data["site_name"] == "示例财经"
    assert "600519" in data["snippet"] and "ignore()" not in data["snippet"]

    with pytest.raises(ValueError):
        fetch_page_structured("ftp://example.com")


def test_fetch_page_structured_blocks_non_public_and_redirected_targets(monkeypatch):
    calls = []

    class _Redirect:
        status_code = 302
        headers = {"location": "http://169.254.169.254/latest/meta-data/"}
        url = "https://example.com/redirect"
        text = ""

        @staticmethod
        def raise_for_status():
            return None

    def _resolve(host, port):
        if host == "example.com":
            return ("93.184.216.34",)
        raise ValueError("网页地址指向非公网地址")

    def _get(url, **kwargs):
        calls.append((url, kwargs))
        return _Redirect()

    monkeypatch.setattr("src.stock_platform.news_capture._resolve_public_addresses", _resolve)
    monkeypatch.setattr("httpx.get", _get)

    with pytest.raises(ValueError, match="非公网地址"):
        fetch_page_structured("http://127.0.0.1/admin")
    assert calls == []

    with pytest.raises(ValueError, match="非公网地址"):
        fetch_page_structured("https://example.com/redirect")
    assert len(calls) == 1
    assert calls[0][1]["follow_redirects"] is False


def test_news_capture_api_crud(tmp_path, monkeypatch):
    """接口层：路由挂载正确 + 增删查通；用户身份来自 require_platform_user。"""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.deps import require_platform_user
    from api.v1.endpoints import news_capture as endpoint
    from src.stock_platform import user_data

    monkeypatch.setenv("STOCK_PLATFORM_USER_DATA_DIR", str(tmp_path / "userdata"))
    manager = FakeUserDatabaseManager()
    monkeypatch.setattr(
        user_data.PlatformUserDatabaseManager,
        "get_instance",
        classmethod(lambda cls: manager),
    )

    app = FastAPI()
    app.include_router(endpoint.router, prefix="/news-capture")
    app.dependency_overrides[require_platform_user] = lambda: SimpleNamespace(id=7)
    client = TestClient(app)

    assert client.get("/news-capture").status_code == 200
    created = client.post("/news-capture", json={"title": "茅台批价企稳", "url": "https://example.com/a"})
    assert created.status_code == 200
    capture_id = created.json()["item"]["id"]

    listed = client.get("/news-capture").json()
    assert [item["title"] for item in listed["items"]] == ["茅台批价企稳"]
    assert listed["version"]

    patched = client.patch(f"/news-capture/{capture_id}", json={"note": "渠道反馈"})
    assert patched.json()["item"]["note"] == "渠道反馈"

    assert client.get(f"/news-capture/{capture_id}").json()["item"]["url"] == "https://example.com/a"
    assert client.get("/news-capture/9999").status_code == 404
    assert client.get(f"/news-capture/{capture_id}/image").status_code == 404
    assert client.delete(f"/news-capture/{capture_id}").json()["deleted"] is True
    assert client.get("/news-capture").json()["items"] == []
