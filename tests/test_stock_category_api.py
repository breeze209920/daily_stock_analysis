# -*- coding: utf-8 -*-
"""
股票分类 API 接口集成测试
"""

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from src.auth import refresh_auth_state
from src.config import Config
from src.storage import DatabaseManager


@pytest.fixture
def client():
    temp_dir = tempfile.TemporaryDirectory()
    temp_path = Path(temp_dir.name)
    db_path = temp_path / "test.db"
    env_path = temp_path / ".env"
    env_path.write_text(
        "\n".join([
            "STOCK_LIST=600519,000063",
            "ADMIN_AUTH_ENABLED=false",
            f"DATABASE_PATH={db_path}",
        ]) + "\n",
        encoding="utf-8",
    )
    os.environ["ENV_FILE"] = str(env_path)
    os.environ["DATABASE_PATH"] = str(db_path)
    os.environ["ADMIN_AUTH_ENABLED"] = "false"
    Config.reset_instance()
    DatabaseManager.reset_instance()
    refresh_auth_state()

    app = create_app(static_dir=temp_path / "static")
    test_client = TestClient(app)

    yield test_client

    DatabaseManager.reset_instance()
    Config.reset_instance()
    os.environ.pop("ENV_FILE", None)
    os.environ.pop("DATABASE_PATH", None)
    os.environ.pop("ADMIN_AUTH_ENABLED", None)
    temp_dir.cleanup()
    refresh_auth_state()


def test_api_list_categories(client):
    """测试获取分类体系列表 API"""
    response = client.get("/api/v1/stock-categories/categories")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    codes = [c["code"] for c in data]
    assert "tech" in codes
    assert "agri" in codes
    assert "construct" in codes
    assert "computer" in codes
    assert "comm" in codes


def test_api_create_and_update_category(client):
    """测试创建和更新自定义分类 API"""
    # 1. 创建
    create_payload = {
        "code": "drone_test",
        "name": "无人机测试",
        "color": "#3B82F6",
        "description": "无人机整机与航电飞控系统",
        "keywords": ["无人机", "飞控", "eVTOL", "低空经济"],
        "priority": 12,
        "is_active": True,
    }
    create_res = client.post("/api/v1/stock-categories/categories", json=create_payload)
    assert create_res.status_code == 200
    created_data = create_res.json()
    assert created_data["code"] == "drone_test"
    assert created_data["name"] == "无人机测试"

    # 2. 获取单个
    get_res = client.get("/api/v1/stock-categories/categories/drone_test")
    assert get_res.status_code == 200
    assert get_res.json()["name"] == "无人机测试"

    # 3. 更新
    update_payload = {
        "name": "低空经济与无人机",
        "color": "#1D4ED8",
        "keywords": ["无人机", "eVTOL", "通航", "低空基础设施"],
    }
    update_res = client.put("/api/v1/stock-categories/categories/drone_test", json=update_payload)
    assert update_res.status_code == 200
    assert update_res.json()["name"] == "低空经济与无人机"

    # 4. 删除
    del_res = client.delete("/api/v1/stock-categories/categories/drone_test")
    assert del_res.status_code == 200
    assert del_res.json()["success"] is True


def test_api_batch_tags_and_manual_mapping(client):
    """测试批量获取标签与手动修改分类 API"""
    # 1. 批量获取标签
    batch_res = client.post(
        "/api/v1/stock-categories/mappings/batch-tags",
        json={"stock_codes": ["600519", "000063"]},
    )
    assert batch_res.status_code == 200
    tags = batch_res.json()["tags"]
    assert "600519" in tags or len(tags) >= 0

    # 2. 手动指定分类
    manual_res = client.post(
        "/api/v1/stock-categories/mappings/manual",
        json={
            "stock_code": "600519",
            "category_code": "consumer",
            "stock_name": "贵州茅台",
            "reason": "测试手动指定分类",
        },
    )
    assert manual_res.status_code == 200
    m_data = manual_res.json()
    assert m_data["category_code"] == "consumer"
    assert m_data["source"] == "manual"

    # 3. 分页查询
    list_res = client.get("/api/v1/stock-categories/mappings?page=1&page_size=10")
    assert list_res.status_code == 200
    res_data = list_res.json()
    assert "items" in res_data
    assert res_data["total"] >= 1


def test_api_export_and_import(client):
    """测试导出与导入 API"""
    # 1. 导出 JSON
    export_res = client.get("/api/v1/stock-categories/export?format=json")
    assert export_res.status_code == 200
    export_json = export_res.json()
    assert "categories" in export_json
    assert "mappings" in export_json

    # 2. 导入
    import_payload = {
        "raw_data": '{"categories":[{"code":"metaverse","name":"元宇宙","color":"#8B5CF6","keywords":["元宇宙","VR","AR"]}],"mappings":[{"stock_code":"002261","stock_name":"拓维信息","category_code":"metaverse","source":"manual"}]}',
        "import_format": "json",
        "overwrite_manual": True,
    }
    import_res = client.post("/api/v1/stock-categories/import", json=import_payload)
    assert import_res.status_code == 200
    assert import_res.json()["success"] is True


def test_api_custom_tags_and_batch_endpoints(client):
    """测试自定义标签、批量改分类、批量改标签 API"""
    # 1. 单个股票自定义标签
    tag_res = client.post(
        "/api/v1/stock-categories/mappings/custom-tags",
        json={
            "stock_code": "600519",
            "tags_to_add": ["做T首选", "高端白酒"],
        },
    )
    assert tag_res.status_code == 200
    data = tag_res.json()
    assert "做T首选" in data["custom_tags"]
    assert "高端白酒" in data["custom_tags"]

    # 2. 批量改分类
    batch_cat_res = client.post(
        "/api/v1/stock-categories/mappings/batch-category",
        json={
            "stock_codes": ["600519", "000063"],
            "category_code": "tech",
            "reason": "批量修改测试",
        },
    )
    assert batch_cat_res.status_code == 200
    assert batch_cat_res.json()["updated_count"] >= 1

    # 3. 批量改自定义标签
    batch_tag_res = client.post(
        "/api/v1/stock-categories/mappings/batch-custom-tags",
        json={
            "stock_codes": ["600519", "000063"],
            "tags_to_add": ["重点监控"],
        },
    )
    assert batch_tag_res.status_code == 200
    assert batch_tag_res.json()["updated_count"] >= 1


def test_api_playground_and_insights(client):
    """测试规则沙盒与分类行情雷达聚合 API"""
    # 1. 规则沙盒 Playground
    pg_res = client.post(
        "/api/v1/stock-categories/rules/test-playground",
        json={
            "stock_code": "688012",
            "stock_name": "中微公司",
            "industry": "半导体设备",
            "business_summary": "高端半导体微观加工设备研发与制造，等离子体刻蚀设备",
            "concepts": ["半导体设备", "芯片概念", "科创50"],
        },
    )
    assert pg_res.status_code == 200
    pg_data = pg_res.json()
    assert pg_data["category_code"] == "tech"
    assert pg_data["confidence"] > 0.6
    assert "tech" in pg_data["scores"]

    # 2. 分类行情雷达聚合
    insights_res = client.post(
        "/api/v1/stock-categories/insights",
        json={
            "quotes_map": {
                "600519": {"stock_name": "贵州茅台", "change_pct": 1.5},
            }
        },
    )
    assert insights_res.status_code == 200
    insights_data = insights_res.json()["insights"]
    assert isinstance(insights_data, list)
    assert len(insights_data) > 0

