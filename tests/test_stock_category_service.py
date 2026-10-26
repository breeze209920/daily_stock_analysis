# -*- coding: utf-8 -*-
"""
股票分类体系与判定算法单测
"""

import json

import pytest

from src.repositories.stock_category_repo import StockCategoryRepository
from src.services.stock_category_service import StockCategoryService
from src.storage import DatabaseManager


@pytest.fixture
def db():
    # 使用内存 SQLite 数据库进行测试
    db_mgr = DatabaseManager(db_url="sqlite:///:memory:")
    return db_mgr


@pytest.fixture
def service(db):
    repo = StockCategoryRepository(db_manager=db)
    return StockCategoryService(repo=repo)


def test_default_categories_initialized(service):
    """测试内置基础分类是否正确初始化（至少包含科技、农业、建筑、计算机、通信等）"""
    categories = service.get_categories(active_only=False)
    codes = {c["code"] for c in categories}

    # 验证基础必备分类存在
    assert "tech" in codes
    assert "agri" in codes
    assert "construct" in codes
    assert "computer" in codes
    assert "comm" in codes
    assert "finance" in codes
    assert "medical" in codes
    assert "consumer" in codes
    assert "energy" in codes
    assert "manufacturing" in codes

    # 验证分类属性完整性
    for cat in categories:
        assert cat["name"]
        assert cat["color"].startswith("#")
        assert isinstance(cat["keywords"], list)


def test_custom_category_crud(service):
    """测试自定义分类的新增、更新、删除与扩展接口"""
    # 1. 创建
    created = service.create_category(
        code="robotics",
        name="智能机器人",
        color="#0EA5E9",
        description="人形机器人及核心零部件",
        keywords=["人形机器人", "减速器", "灵巧手", "伺服电机"],
        priority=20,
    )
    assert created is not None
    assert created["code"] == "robotics"
    assert created["name"] == "智能机器人"
    assert "减速器" in created["keywords"]

    # 2. 读取
    cat = service.get_category("robotics")
    assert cat is not None
    assert cat["color"] == "#0EA5E9"

    # 3. 更新
    updated = service.update_category(
        "robotics",
        name="具身智能机器人",
        color="#0284C7",
        keywords=["人形机器人", "减速器", "具身智能", "六维力传感器"],
    )
    assert updated is not None
    assert updated["name"] == "具身智能机器人"
    assert "具身智能" in updated["keywords"]

    # 4. 删除
    del_ok = service.delete_category("robotics")
    assert del_ok is True
    assert service.get_category("robotics") is None


def test_multidimensional_classification_algorithm(service):
    """测试多维分类判定算法（行业、主营业务、产品类型、概念等多维度加权）"""
    # 1. 科技/半导体类股票判定
    res_tech = service.classify_stock_data(
        stock_code="688981",
        stock_name="中芯国际",
        industry="半导体",
        business_summary="主要从事晶圆代工制造与芯片封装测试业务",
    )
    assert res_tech["category_code"] == "tech"
    assert res_tech["confidence"] >= 0.7
    assert "行业" in res_tech["reason"] or "主营" in res_tech["reason"]

    # 2. 通信类股票判定（光模块/通信设备）
    res_comm = service.classify_stock_data(
        stock_code="300308",
        stock_name="中际旭创",
        industry="通信设备",
        business_summary="高端光通信收发模块及5G基站光器件的研发与制造",
        concepts=["CPO概念", "5G通信"],
    )
    assert res_comm["category_code"] == "comm"
    assert res_comm["confidence"] >= 0.7
    assert "通信" in res_comm["reason"] or "光模块" in res_comm["reason"]

    # 3. 计算机/软件类股票判定
    res_comp = service.classify_stock_data(
        stock_code="600588",
        stock_name="用友网络",
        industry="软件开发",
        business_summary="企业云服务、ERP软件平台与大数据算力解决方案",
    )
    assert res_comp["category_code"] == "computer"
    assert res_comp["confidence"] >= 0.7

    # 4. 农业/养殖与种业股票判定
    res_agri = service.classify_stock_data(
        stock_code="000998",
        stock_name="隆平高科",
        industry="种植业",
        business_summary="杂交水稻种子、玉米种子及农作物育种研发与销售",
    )
    assert res_agri["category_code"] == "agri"
    assert res_agri["confidence"] >= 0.7

    # 5. 建筑/基建工程类股票判定
    res_construct = service.classify_stock_data(
        stock_code="601668",
        stock_name="中国建筑",
        industry="房屋建设",
        business_summary="房屋建筑工程总承包、路桥基础设施建设与勘察设计",
    )
    assert res_construct["category_code"] == "construct"
    assert res_construct["confidence"] >= 0.7

    # 6. 消费/食品白酒类股票判定
    res_consumer = service.classify_stock_data(
        stock_code="600519",
        stock_name="贵州茅台",
        industry="白酒",
        business_summary="茅台酒及系列白酒的生产与销售",
    )
    assert res_consumer["category_code"] == "consumer"
    assert res_consumer["confidence"] >= 0.7


def test_manual_category_override(service):
    """测试单个股票手动指定分类（manual 模式锁定与防覆盖机制）"""
    stock_code = "600000"

    # 1. 自动判定并保存
    auto_res = service.classify_and_save_stock(
        stock_code=stock_code,
        stock_name="浦发银行",
        industry="银行",
        business_summary="商业银行业务、存贷款与财富管理",
    )
    assert auto_res["category_code"] == "finance"
    assert auto_res["source"] == "auto"

    # 2. 用户手动修改为“科技”（例如科技金融概念）
    manual_res = service.set_manual_category(
        stock_code=stock_code,
        category_code="tech",
        reason="用户手动指定为科技金融",
    )
    assert manual_res["category_code"] == "tech"
    assert manual_res["source"] == "manual"

    # 3. 再次运行自动判定，验证不会被自动覆盖
    auto_res_2 = service.classify_and_save_stock(
        stock_code=stock_code,
        stock_name="浦发银行",
        industry="银行",
        overwrite_manual=False,
    )
    assert auto_res_2["category_code"] == "tech"
    assert auto_res_2["source"] == "manual"

    # 4. 强制覆盖模式 overwrite_manual=True
    auto_res_3 = service.classify_and_save_stock(
        stock_code=stock_code,
        stock_name="浦发银行",
        industry="银行",
        overwrite_manual=True,
    )
    assert auto_res_3["category_code"] == "finance"
    assert auto_res_3["source"] == "auto"


def test_batch_tags_and_mappings(service):
    """测试批量获取标签与列表分页查询"""
    # 批量分类
    service.classify_and_save_stock("600519", stock_name="贵州茅台", industry="白酒")
    service.classify_and_save_stock("000063", stock_name="中兴通讯", industry="通信设备")
    service.classify_and_save_stock("000001", stock_name="平安银行", industry="银行")

    # 批量获取标签
    tags = service.get_stock_category_tags(["600519", "000063", "000001"])
    assert len(tags) == 3
    assert tags["600519"]["category_code"] == "consumer"
    assert tags["000063"]["category_code"] == "comm"
    assert tags["000001"]["category_code"] == "finance"

    # 分页列表查询
    mappings_res = service.list_mappings(page=1, page_size=10)
    assert mappings_res["total"] >= 3
    assert len(mappings_res["items"]) >= 3


def test_import_and_export(service):
    """测试分类数据 JSON 与 CSV 格式导入导出"""
    # 准备测试数据
    service.classify_and_save_stock("600519", stock_name="贵州茅台", industry="白酒")
    service.classify_and_save_stock("000063", stock_name="中兴通讯", industry="通信设备")

    # 1. 导出 JSON
    json_export = service.export_data("json")
    assert json_export["format"] == "json"
    assert len(json_export["categories"]) > 0
    assert len(json_export["mappings"]) >= 2

    # 2. 导出 CSV
    csv_export = service.export_data("csv")
    assert csv_export["format"] == "csv"
    assert "stock_code,stock_name,category_code" in csv_export["content"]
    assert "600519" in csv_export["content"]

    # 3. 导入 JSON（新增自定义规则与新股票映射）
    import_payload = json.dumps({
        "categories": [
            {
                "code": "quantum",
                "name": "量子科技",
                "color": "#8B5CF6",
                "keywords": ["量子计算", "量子通信", "量子密码"],
            }
        ],
        "mappings": [
            {
                "stock_code": "688027",
                "stock_name": "国盾量子",
                "category_code": "quantum",
                "source": "manual",
                "reason": "量子科技领军企业",
            }
        ],
    })
    import_res = service.import_data(import_payload, "json")
    assert import_res["success"] is True
    assert import_res["imported_categories"] >= 1
    assert import_res["imported_mappings"] >= 1

    # 验证导入结果
    quantum_cat = service.get_category("quantum")
    assert quantum_cat is not None
    assert quantum_cat["name"] == "量子科技"

    tags = service.get_stock_category_tags(["688027"])
    assert tags["688027"]["category_code"] == "quantum"


def test_custom_tags_operations(service):
    """测试个股自定义个性化标签的新增、删除、替换与批量更新"""
    stock_code = "600519"
    service.classify_and_save_stock(stock_code, stock_name="贵州茅台", industry="白酒")

    # 1. 更新单只股票标签
    tags_res = service.update_custom_tags(
        stock_code=stock_code,
        tags_to_add=["做T首选", "高分红"],
    )
    assert "做T首选" in tags_res["custom_tags"]
    assert "高分红" in tags_res["custom_tags"]

    # 2. 删除特定标签并追加新标签
    tags_res_2 = service.update_custom_tags(
        stock_code=stock_code,
        tags_to_remove=["做T首选"],
        tags_to_add=["核心资产"],
    )
    assert "做T首选" not in tags_res_2["custom_tags"]
    assert "高分红" in tags_res_2["custom_tags"]
    assert "核心资产" in tags_res_2["custom_tags"]

    # 3. 批量追加标签
    service.classify_and_save_stock("000858", stock_name="五粮液", industry="白酒")
    batch_res = service.batch_update_custom_tags(
        stock_codes=["600519", "000858"],
        tags_to_add=["消费龙头"],
    )
    assert batch_res["updated_count"] == 2

    tags_dict = service.get_stock_category_tags(["600519", "000858"])
    assert "消费龙头" in tags_dict["600519"]["custom_tags"]
    assert "消费龙头" in tags_dict["000858"]["custom_tags"]


def test_rule_playground_sandbox(service):
    """测试分类规则即时沙盒计算 (Rule Playground)"""
    res = service.test_rule_matching(
        stock_code="300502",
        stock_name="易天股份",
        industry="专用设备制造",
        business_summary="主要从事半导体清洗设备及智能自动化装备的研发与生产",
        concepts=["半导体设备", "智能制造", "芯片概念"],
    )
    assert res["category_code"] in ["tech", "manufacturing"]
    assert res["confidence"] > 0.5
    assert len(res["concept_tags"]) > 0
    assert "tech" in res["scores"]
    assert res["scores"]["tech"] > 0


def test_batch_update_category(service):
    """测试批量修改分类"""
    service.classify_and_save_stock("000001", stock_name="平安银行", industry="银行")
    service.classify_and_save_stock("600036", stock_name="招商银行", industry="银行")

    batch_cat_res = service.batch_update_category(
        stock_codes=["000001", "600036"],
        category_code="finance",
        reason="批量归类为金融",
    )
    assert batch_cat_res["updated_count"] == 2

    tags = service.get_stock_category_tags(["000001", "600036"])
    assert tags["000001"]["category_code"] == "finance"
    assert tags["000001"]["source"] == "manual"
    assert tags["600036"]["category_code"] == "finance"


def test_zero_hit_falls_back_to_uncategorized(service):
    """零命中不得伪装成科技，应归入「未分类」并保持 0 置信度"""
    res = service.classify_stock_data(
        stock_code="601318",
        stock_name="中国平安",
        industry="",
        business_summary="",
        concepts=[],
    )
    assert res["category_code"] == "uncategorized"
    assert res["category_name"] == "未分类"
    assert res["confidence"] == 0.0

    categories = service.get_categories(active_only=False)
    assert any(c["code"] == "uncategorized" for c in categories)


def test_category_market_insights(service):
    """测试分类行情雷达聚合统计"""
    service.classify_and_save_stock("600519", stock_name="贵州茅台", industry="白酒")
    service.classify_and_save_stock("000858", stock_name="五粮液", industry="白酒")

    quotes_map = {
        "600519": {"stock_name": "贵州茅台", "change_pct": 2.5},
        "000858": {"stock_name": "五粮液", "change_pct": -1.0},
    }

    insights = service.get_category_market_insights(quotes_map=quotes_map)
    consumer_insight = next((i for i in insights if i["category_code"] == "consumer"), None)
    assert consumer_insight is not None
    assert consumer_insight["stock_count"] >= 2
    assert consumer_insight["up_count"] >= 1
    assert consumer_insight["down_count"] >= 1

