# -*- coding: utf-8 -*-
"""
M10 第一步：``data_provider.base.normalize_stock_code`` 与
``src.services.stock_code_utils.normalize_code`` 的行为对比基线。

两者**同名异义**，是审计 M10 指出的最大隐患：

- ``base.normalize_stock_code``（数据源层原语）：**格式剥离器**。
  对交易所前缀/后缀做盲剥离（只校验位数），无效输入**原样返回**，永不返回 None。
  HK 码的规范化输出是带前缀形式（``HK00700``）。
- ``stock_code_utils.normalize_code``（服务层标准入口）：**校验规范化器**。
  前缀/后缀剥离前先验证交易所与代码的一致性（如 SH000001 会被拒绝，
  因为 000001 推断为深市），无效输入返回 ``None``。
  HK 码的规范化输出是 5 位裸数字（``00700``）。

本测试固化上述差异作为收敛基线：迁移调用方前必须明确要哪种语义。
层级约定见 ``src/services/stock_code_utils.py`` 模块 docstring。
"""

import unittest

from data_provider.base import normalize_stock_code as base_normalize
from src.services.stock_code_utils import normalize_code as utils_normalize


class TestAgreementCases(unittest.TestCase):
    """两个实现行为一致的用例（收敛时无需迁移）。"""

    CASES = [
        ("600519", "600519"),
        ("SH600519", "600519"),
        ("sh600519", "600519"),
        ("SH.600519", "600519"),
        ("SZ000001", "000001"),
        ("SZ.000001", "000001"),
        ("SS600519", "600519"),
        ("600519.SH", "600519"),
        ("600519.SS", "600519"),
        ("BJ920748", "920748"),  # 92xxxx BSE 新格式
        ("BJ.920748", "920748"),
        ("920748.BJ", "920748"),
        ("BJ430047", "430047"),  # 43xxxx BSE 历史格式
        ("AAPL", "AAPL"),
        ("7203.T", "7203.T"),
        ("005930.KS", "005930.KS"),
        ("6505.TWO", "6505.TWO"),
        ("2330.TW", "2330.TW"),
    ]

    def test_agreement(self):
        for raw, expected in self.CASES:
            with self.subTest(raw=raw):
                self.assertEqual(base_normalize(raw), expected, "base")
                self.assertEqual(utils_normalize(raw), expected, "utils")


class TestDivergenceInvalidInput(unittest.TestCase):
    """差异 1：无效输入。base 原样透传，utils 返回 None。"""

    def test_empty_string(self):
        self.assertEqual(base_normalize(""), "")
        self.assertIsNone(utils_normalize(""))

    def test_garbage_passthrough(self):
        # base 对完全无效的输入原样返回（含原始大小写），utils 返回 None。
        self.assertEqual(base_normalize("garbage!!!"), "garbage!!!")
        self.assertIsNone(utils_normalize("garbage!!!"))

    def test_none_raises_in_both(self):
        # 两者均不处理 None（strip 前崩溃）——调用方需自行判空。
        with self.assertRaises(AttributeError):
            base_normalize(None)  # type: ignore[arg-type]
        with self.assertRaises(AttributeError):
            utils_normalize(None)  # type: ignore[arg-type]


class TestDivergencePrefixValidation(unittest.TestCase):
    """差异 2：前缀剥离是否校验交易所一致性。"""

    def test_sh_prefix_with_sz_code(self):
        # SH000001：000001 实际是深市代码。base 盲剥离；utils 校验后拒绝。
        self.assertEqual(base_normalize("SH000001"), "000001")
        self.assertIsNone(utils_normalize("SH000001"))

    def test_sz_prefix_with_sh_code(self):
        # SZ600519：600519 实际是沪市代码。base 盲剥离；utils 拒绝。
        self.assertEqual(base_normalize("SZ600519"), "600519")
        self.assertIsNone(utils_normalize("SZ600519"))

    def test_prefix_wrong_digit_length(self):
        # SH 后接 5 位数字：base 接受（5/6 位均剥），utils 的 SH 契约只收 6 位。
        self.assertEqual(base_normalize("SH60051"), "60051")
        self.assertIsNone(utils_normalize("SH60051"))

    def test_suffix_with_wrong_exchange(self):
        # 600519.SZ：600519 实际是沪市代码。base 盲剥后缀；utils 校验后拒绝。
        self.assertEqual(base_normalize("600519.SZ"), "600519")
        self.assertIsNone(utils_normalize("600519.SZ"))


class TestDivergenceHongKongCanonicalForm(unittest.TestCase):
    """差异 3：HK 码的规范化输出形式不同。"""

    def test_hk_prefix_form(self):
        self.assertEqual(base_normalize("HK00700"), "HK00700")
        self.assertEqual(utils_normalize("HK00700"), "00700")

    def test_hk_suffix_form(self):
        self.assertEqual(base_normalize("1810.HK"), "HK01810")
        self.assertEqual(utils_normalize("1810.HK"), "01810")

    def test_hk_bare_digits(self):
        # 裸 5 位数字：base 不动（无前缀无后缀），utils 也按输入返回。
        self.assertEqual(base_normalize("00700"), "00700")
        self.assertEqual(utils_normalize("00700"), "00700")


class TestDelegatedLooseStripImplementations(unittest.TestCase):
    """M10 收口：委托 data_provider.base 剥离原语的实现保持 A 股域等价。

    以下实现已委托（或在输入域内与）``base_normalize`` 等价，本测试固化
    委托后的行为，防止后续实现回退或漂移：

    - ``market_quant_service._normalize_code``（量化快照域）
    - ``youzi_analysis_service._normalize_code``（游资名单域）
    - ``data_provider.fundamental_adapter._normalize_code``（基本面域）
    """

    A_SHARE_CASES = [
        "600519", "600519.SH", "000001.SZ", "920748.BJ",
        "SH600519", "SZ000001", "BJ920748", "sh600519",
        "000001", "430047", "920493",
    ]

    def _delegates(self):
        from data_provider.fundamental_adapter import _normalize_code as fund_norm
        from src.services.market_quant_service import _normalize_code as quant_norm
        from src.services.youzi_analysis_service import _normalize_code as youzi_norm

        return [("fundamental_adapter", fund_norm), ("market_quant", quant_norm), ("youzi", youzi_norm)]

    def test_a_share_domain_equivalence(self):
        for raw in self.A_SHARE_CASES:
            expected = base_normalize(raw)
            for name, fn in self._delegates():
                with self.subTest(raw=raw, impl=name):
                    self.assertEqual(fn(raw), expected)


if __name__ == "__main__":
    unittest.main()
