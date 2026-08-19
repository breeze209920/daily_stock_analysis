import React, { useState, useEffect, useCallback } from 'react';
import {
  Modal,
  Tabs,
  Table,
  Button as AntButton,
  Input as AntInput,
  Select as AntSelect,
  Space,
  message,
  Popconfirm,
  Upload,
  Card as AntCard,
  Tooltip as AntTooltip,
} from 'antd';
import {
  Plus,
  Edit2,
  Trash2,
  RefreshCw,
  Download,
  Upload as UploadIcon,
  Search,
  Sparkles,
  User,
  SlidersHorizontal,
  FolderTree,
  FileSpreadsheet,
  FlaskConical,
  CheckSquare,
} from 'lucide-react';
import type {
  RulePlaygroundResponse,
  StockCategoryItem,
  StockCategoryMappingItem,
} from '../../types/stockCategory';
import { stockCategoryApi } from '../../api/stockCategory';
import { StockCategoryTag, StockCategoryTagGroup } from './StockCategoryTag';

// 常用推荐预设颜色
const PRESET_COLORS = [
  '#8B5CF6', // 紫色 - 科技
  '#10B981', // 绿色 - 农业
  '#F59E0B', // 橙黄 - 建筑
  '#3B82F6', // 蓝色 - 计算机
  '#06B6D4', // 青蓝 - 通信
  '#EAB308', // 金黄 - 金融
  '#EC4899', // 粉红 - 医药
  '#F97316', // 橙红 - 消费
  '#EF4444', // 红色 - 能源
  '#6366F1', // 靛蓝 - 制造
  '#14B8A6', // 蓝绿
  '#64748B', // 石板灰
];

interface StockCategoryManagerProps {
  open: boolean;
  onClose: () => void;
  onDataChanged?: () => void;
}

export const StockCategoryManager: React.FC<StockCategoryManagerProps> = ({
  open,
  onClose,
  onDataChanged,
}) => {
  const [activeTab, setActiveTab] = useState<string>('categories');

  // Categories 状态
  const [categories, setCategories] = useState<StockCategoryItem[]>([]);
  const [categoriesLoading, setCategoriesLoading] = useState(false);
  const [editingCategory, setEditingCategory] = useState<StockCategoryItem | null>(null);
  const [isCategoryModalOpen, setIsCategoryModalOpen] = useState(false);
  const [categoryForm, setCategoryForm] = useState<{
    code: string;
    name: string;
    color: string;
    description: string;
    keywordsText: string;
    priority: number;
  }>({
    code: '',
    name: '',
    color: '#8B5CF6',
    description: '',
    keywordsText: '',
    priority: 10,
  });

  // Mappings 状态
  const [mappings, setMappings] = useState<StockCategoryMappingItem[]>([]);
  const [mappingsTotal, setMappingsTotal] = useState(0);
  const [mappingsPage, setMappingsPage] = useState(1);
  const [mappingsPageSize, setMappingsPageSize] = useState(20);
  const [mappingsLoading, setMappingsLoading] = useState(false);
  const [filterCategory, setFilterCategory] = useState<string | undefined>(undefined);
  const [filterSource, setFilterSource] = useState<string | undefined>(undefined);
  const [searchKeyword, setSearchKeyword] = useState<string>('');

  // 批量选择与操作状态
  const [selectedStockCodes, setSelectedStockCodes] = useState<string[]>([]);
  const [batchActionType, setBatchActionType] = useState<'category' | 'add_tag' | 'remove_tag' | null>(null);
  const [batchTargetCategory, setBatchTargetCategory] = useState<string>('');
  const [batchTagInput, setBatchTagInput] = useState<string>('');
  const [batchActionLoading, setBatchActionLoading] = useState(false);

  // 规则调试沙盒状态
  const [pgStockCode, setPgStockCode] = useState('600519');
  const [pgStockName, setPgStockName] = useState('贵州茅台');
  const [pgIndustry, setPgIndustry] = useState('白酒与饮料制造');
  const [pgSummary, setPgSummary] = useState('主营贵州茅台酒及系列酒的生产和销售，高端酱香白酒龙头。');
  const [pgConcepts, setPgConcepts] = useState('白酒概念, 消费龙头, 核心资产, 沪股通');
  const [pgLoading, setPgLoading] = useState(false);
  const [pgResult, setPgResult] = useState<RulePlaygroundResponse | null>(null);

  // 导入导出状态
  const [isSyncing, setIsSyncing] = useState(false);
  const [importText, setImportText] = useState('');
  const [importFormat, setImportFormat] = useState<'json' | 'csv'>('json');
  const [importOverwriteManual, setImportOverwriteManual] = useState(false);
  const [importLoading, setImportLoading] = useState(false);

  // 加载分类列表
  const fetchCategories = useCallback(async () => {
    try {
      setCategoriesLoading(true);
      const res = await stockCategoryApi.getCategories(false);
      setCategories(Array.isArray(res) ? res : []);
    } catch (err: any) {
      setCategories([]);
      message.error(err?.response?.data?.message || '加载分类列表失败');
    } finally {
      setCategoriesLoading(false);
    }
  }, []);

  // 加载股票映射
  const fetchMappings = useCallback(async () => {
    try {
      setMappingsLoading(true);
      const res = await stockCategoryApi.listMappings({
        category_code: filterCategory,
        source: filterSource,
        search: searchKeyword.trim() || undefined,
        page: mappingsPage,
        page_size: mappingsPageSize,
      });
      setMappings(res.items);
      setMappingsTotal(res.total);
    } catch (err: any) {
      message.error(err?.response?.data?.message || '加载股票映射失败');
    } finally {
      setMappingsLoading(false);
    }
  }, [filterCategory, filterSource, searchKeyword, mappingsPage, mappingsPageSize]);

  useEffect(() => {
    if (open) {
      fetchCategories();
      fetchMappings();
    }
  }, [open, fetchCategories, fetchMappings]);

  // 打开分类编辑弹窗
  const handleOpenCategoryModal = (cat?: StockCategoryItem) => {
    if (cat) {
      setEditingCategory(cat);
      setCategoryForm({
        code: cat.code,
        name: cat.name,
        color: cat.color,
        description: cat.description || '',
        keywordsText: (cat.keywords || []).join(', '),
        priority: cat.priority || 10,
      });
    } else {
      setEditingCategory(null);
      setCategoryForm({
        code: '',
        name: '',
        color: PRESET_COLORS[Math.floor(Math.random() * PRESET_COLORS.length)],
        description: '',
        keywordsText: '',
        priority: 10,
      });
    }
    setIsCategoryModalOpen(true);
  };

  // 保存分类
  const handleSaveCategory = async () => {
    if (!categoryForm.name.trim()) {
      message.warning('请输入分类名称');
      return;
    }
    const keywords = categoryForm.keywordsText
      .split(/[,，\n]/)
      .map((k) => k.trim())
      .filter(Boolean);

    try {
      if (editingCategory) {
        await stockCategoryApi.updateCategory(editingCategory.code, {
          name: categoryForm.name.trim(),
          color: categoryForm.color,
          description: categoryForm.description.trim() || undefined,
          keywords: keywords,
          priority: categoryForm.priority,
        });
        message.success(`分类【${categoryForm.name}】已更新`);
      } else {
        if (!categoryForm.code.trim()) {
          message.warning('请输入分类英文代码');
          return;
        }
        await stockCategoryApi.createCategory({
          code: categoryForm.code.trim().toLowerCase(),
          name: categoryForm.name.trim(),
          color: categoryForm.color,
          description: categoryForm.description.trim() || undefined,
          keywords: keywords,
          priority: categoryForm.priority,
        });
        message.success(`分类【${categoryForm.name}】创建成功`);
      }
      setIsCategoryModalOpen(false);
      fetchCategories();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '保存分类失败');
    }
  };

  // 删除分类
  const handleDeleteCategory = async (code: string) => {
    try {
      await stockCategoryApi.deleteCategory(code);
      message.success('分类已删除/停用');
      fetchCategories();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '删除分类失败');
    }
  };

  // 重新判定单只股票
  const handleReclassifyStock = async (stockCode: string) => {
    try {
      const res = await stockCategoryApi.batchClassify([stockCode], true);
      if (res.length > 0) {
        message.success(`已重新判定 ${stockCode} 为【${res[0].category_name}】`);
        fetchMappings();
        fetchCategories();
        onDataChanged?.();
      }
    } catch (err: any) {
      message.error(err?.response?.data?.message || '判定失败');
    }
  };

  // 批量操作执行
  const handleBatchAction = async () => {
    if (!selectedStockCodes.length) {
      message.warning('请先勾选股票');
      return;
    }
    setBatchActionLoading(true);
    try {
      if (batchActionType === 'category') {
        if (!batchTargetCategory) {
          message.warning('请选择目标分类');
          return;
        }
        const res = await stockCategoryApi.batchUpdateCategory({
          stock_codes: selectedStockCodes,
          category_code: batchTargetCategory,
          reason: '用户批量手动指定分类',
        });
        message.success(res.message);
      } else if (batchActionType === 'add_tag') {
        if (!batchTagInput.trim()) {
          message.warning('请输入要添加的标签名称');
          return;
        }
        const res = await stockCategoryApi.batchUpdateCustomTags({
          stock_codes: selectedStockCodes,
          tags_to_add: [batchTagInput.trim()],
        });
        message.success(res.message);
        setBatchTagInput('');
      } else if (batchActionType === 'remove_tag') {
        if (!batchTagInput.trim()) {
          message.warning('请输入要移除的标签名称');
          return;
        }
        const res = await stockCategoryApi.batchUpdateCustomTags({
          stock_codes: selectedStockCodes,
          tags_to_remove: [batchTagInput.trim()],
        });
        message.success(res.message);
        setBatchTagInput('');
      }
      setSelectedStockCodes([]);
      setBatchActionType(null);
      fetchMappings();
      fetchCategories();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '批量操作失败');
    } finally {
      setBatchActionLoading(false);
    }
  };

  // 批量重新判定勾选股票
  const handleBatchReclassifySelected = async () => {
    if (!selectedStockCodes.length) return;
    setBatchActionLoading(true);
    try {
      const res = await stockCategoryApi.batchClassify(selectedStockCodes, true);
      message.success(`已重新判定 ${res.length} 只股票`);
      setSelectedStockCodes([]);
      fetchMappings();
      fetchCategories();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '批量重新判定失败');
    } finally {
      setBatchActionLoading(false);
    }
  };

  // 规则调试沙盒即时测试
  const handleRunPlaygroundTest = async () => {
    setPgLoading(true);
    try {
      const conceptsList = pgConcepts
        .split(/[,，\n]/)
        .map((c) => c.trim())
        .filter(Boolean);

      const res = await stockCategoryApi.testRulePlayground({
        stock_code: pgStockCode.trim() || '600000',
        stock_name: pgStockName.trim() || undefined,
        industry: pgIndustry.trim() || undefined,
        business_summary: pgSummary.trim() || undefined,
        concepts: conceptsList,
      });
      setPgResult(res);
    } catch (err: any) {
      message.error(err?.response?.data?.message || '规则测试失败');
    } finally {
      setPgLoading(false);
    }
  };

  // 一键同步全量自选股分类
  const handleAutoSync = async (overwrite: boolean) => {
    try {
      setIsSyncing(true);
      const res = await stockCategoryApi.autoSync(overwrite);
      message.success(res.message || `同步完成，共更新 ${res.total_synced} 只股票分类`);
      fetchMappings();
      fetchCategories();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '分类同步失败');
    } finally {
      setIsSyncing(false);
    }
  };

  // 导出数据
  const handleExport = async (format: 'json' | 'csv') => {
    try {
      const blob = await stockCategoryApi.exportData(format);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `stock_categories_${new Date().toISOString().slice(0, 10)}.${format}`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.URL.revokeObjectURL(url);
      message.success(`已导出 ${format.toUpperCase()} 文件`);
    } catch (_err: any) {
      message.error('导出失败');
    }
  };

  // 导入数据
  const handleImport = async () => {
    if (!importText.trim()) {
      message.warning('请先粘贴或上传导入内容');
      return;
    }
    try {
      setImportLoading(true);
      const res = await stockCategoryApi.importData(importText, importFormat, importOverwriteManual);
      message.success(res.message || `成功导入 ${res.imported_categories} 个分类与 ${res.imported_mappings} 条股票映射`);
      setImportText('');
      fetchCategories();
      fetchMappings();
      onDataChanged?.();
    } catch (err: any) {
      message.error(err?.response?.data?.message || '导入失败，请检查数据格式');
    } finally {
      setImportLoading(false);
    }
  };

  return (
    <Modal
      title={
        <div className="flex items-center gap-2 text-base font-semibold">
          <FolderTree className="w-5 h-5 text-primary" />
          <span>股票分类体系与标签管理中心</span>
        </div>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      width={960}
      destroyOnClose
      className="stock-category-manager-modal"
    >
      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: 'categories',
            label: (
              <span className="flex items-center gap-1.5">
                <SlidersHorizontal className="w-4 h-4" />
                分类体系与规则 ({categories.length})
              </span>
            ),
            children: (
              <div className="space-y-4 pt-1">
                <div className="flex items-center justify-between">
                  <p className="text-xs text-muted-text">
                    系统已内置科技、农业、建筑、计算机、通信等核心类别，您可根据需要自由扩展或微调关键词。
                  </p>
                  <AntButton
                    type="primary"
                    size="small"
                    icon={<Plus className="w-3.5 h-3.5" />}
                    onClick={() => handleOpenCategoryModal()}
                  >
                    新增自定义分类
                  </AntButton>
                </div>

                <Table
                  dataSource={categories}
                  rowKey="code"
                  loading={categoriesLoading}
                  pagination={false}
                  size="small"
                  columns={[
                    {
                      title: '类别名称',
                      dataIndex: 'name',
                      key: 'name',
                      width: 140,
                      render: (_, record) => (
                        <StockCategoryTag
                          categoryCode={record.code}
                          categoryName={record.name}
                          categoryColor={record.color}
                          size="md"
                          showTooltip={false}
                        />
                      ),
                    },
                    {
                      title: '代码 (Key)',
                      dataIndex: 'code',
                      key: 'code',
                      width: 110,
                      render: (text) => <span className="font-mono text-xs text-muted-text">{text}</span>,
                    },
                    {
                      title: '股票数',
                      dataIndex: 'stock_count',
                      key: 'stock_count',
                      width: 90,
                      render: (count) => (
                        <span className="font-medium text-xs px-2 py-0.5 rounded-full bg-muted/60">
                          {count} 只
                        </span>
                      ),
                    },
                    {
                      title: '匹配规则关键词',
                      dataIndex: 'keywords',
                      key: 'keywords',
                      render: (keywords: string[]) => (
                        <div className="flex flex-wrap gap-1 max-h-16 overflow-y-auto">
                          {(keywords || []).slice(0, 10).map((kw, i) => (
                            <span key={i} className="text-[11px] px-1.5 py-0.2 rounded bg-muted/40 text-secondary-text">
                              {kw}
                            </span>
                          ))}
                          {(keywords || []).length > 10 && (
                            <span className="text-[10px] text-muted-text">+{keywords.length - 10}个</span>
                          )}
                        </div>
                      ),
                    },
                    {
                      title: '操作',
                      key: 'action',
                      width: 120,
                      render: (_, record) => (
                        <Space size="small">
                          <AntButton
                            type="text"
                            size="small"
                            icon={<Edit2 className="w-3.5 h-3.5 text-muted-text hover:text-primary" />}
                            onClick={() => handleOpenCategoryModal(record)}
                          />
                          {!record.is_system && (
                            <Popconfirm
                              title="确认删除该分类？"
                              onConfirm={() => handleDeleteCategory(record.code)}
                              okText="删除"
                              cancelText="取消"
                            >
                              <AntButton
                                type="text"
                                size="small"
                                danger
                                icon={<Trash2 className="w-3.5 h-3.5" />}
                              />
                            </Popconfirm>
                          )}
                        </Space>
                      ),
                    },
                  ]}
                />
              </div>
            ),
          },
          {
            key: 'mappings',
            label: (
              <span className="flex items-center gap-1.5">
                <FileSpreadsheet className="w-4 h-4" />
                个股分类映射台账 ({mappingsTotal})
              </span>
            ),
            children: (
              <div className="space-y-3 pt-1">
                {/* 顶部工具栏与筛选 */}
                <div className="flex flex-wrap items-center justify-between gap-2 bg-muted/20 p-2.5 rounded-xl border border-border/40">
                  <div className="flex flex-wrap items-center gap-2">
                    <AntSelect
                      placeholder="全部分类"
                      allowClear
                      style={{ width: 130 }}
                      size="small"
                      value={filterCategory}
                      onChange={(v) => {
                        setFilterCategory(v);
                        setMappingsPage(1);
                      }}
                      options={categories.map((c) => ({
                        label: (
                          <div className="flex items-center gap-1.5">
                            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: c.color }} />
                            <span>{c.name}</span>
                          </div>
                        ),
                        value: c.code,
                      }))}
                    />

                    <AntSelect
                      placeholder="来源"
                      allowClear
                      style={{ width: 110 }}
                      size="small"
                      value={filterSource}
                      onChange={(v) => {
                        setFilterSource(v);
                        setMappingsPage(1);
                      }}
                      options={[
                        { label: '算法自动判定', value: 'auto' },
                        { label: '用户手动指定', value: 'manual' },
                      ]}
                    />

                    <AntInput
                      placeholder="搜索代码/名称/行业"
                      size="small"
                      allowClear
                      style={{ width: 170 }}
                      prefix={<Search className="w-3.5 h-3.5 text-muted-text" />}
                      value={searchKeyword}
                      onChange={(e) => setSearchKeyword(e.target.value)}
                      onPressEnter={() => {
                        setMappingsPage(1);
                        fetchMappings();
                      }}
                    />
                  </div>

                  <div className="flex items-center gap-2">
                    <AntButton
                      size="small"
                      icon={<RefreshCw className={`w-3.5 h-3.5 ${isSyncing ? 'animate-spin' : ''}`} />}
                      loading={isSyncing}
                      onClick={() => handleAutoSync(false)}
                    >
                      一键同步分类
                    </AntButton>
                  </div>
                </div>

                {/* 批量操作控制条（勾选时激活） */}
                {selectedStockCodes.length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 p-2 bg-primary/10 border border-primary/30 rounded-lg animate-fadeIn">
                    <div className="flex items-center gap-2 text-xs">
                      <CheckSquare className="w-4 h-4 text-primary" />
                      <span className="font-semibold text-primary">已选中 {selectedStockCodes.length} 只股票</span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {/* 批量改分类 */}
                      <AntSelect
                        placeholder="批量改分类至..."
                        size="small"
                        style={{ width: 140 }}
                        value={batchTargetCategory || undefined}
                        onChange={(v) => {
                          setBatchTargetCategory(v);
                          setBatchActionType('category');
                        }}
                        options={categories.map((c) => ({
                          label: c.name,
                          value: c.code,
                        }))}
                      />

                      {/* 批量添加自定义标签 */}
                      <AntInput
                        placeholder="批量添加个性标签"
                        size="small"
                        style={{ width: 130 }}
                        value={batchActionType === 'add_tag' ? batchTagInput : ''}
                        onChange={(e) => {
                          setBatchActionType('add_tag');
                          setBatchTagInput(e.target.value);
                        }}
                        onPressEnter={handleBatchAction}
                      />

                      <AntButton
                        type="primary"
                        size="small"
                        loading={batchActionLoading}
                        onClick={handleBatchAction}
                      >
                        应用修改
                      </AntButton>

                      <AntButton
                        size="small"
                        loading={batchActionLoading}
                        onClick={handleBatchReclassifySelected}
                      >
                        重新算法判定
                      </AntButton>

                      <AntButton
                        type="text"
                        size="small"
                        onClick={() => setSelectedStockCodes([])}
                      >
                        取消选择
                      </AntButton>
                    </div>
                  </div>
                )}

                <Table
                  dataSource={mappings}
                  rowKey="stock_code"
                  loading={mappingsLoading}
                  size="small"
                  rowSelection={{
                    selectedRowKeys: selectedStockCodes,
                    onChange: (keys) => setSelectedStockCodes(keys as string[]),
                  }}
                  pagination={{
                    current: mappingsPage,
                    pageSize: mappingsPageSize,
                    total: mappingsTotal,
                    showSizeChanger: true,
                    onChange: (page, size) => {
                      setMappingsPage(page);
                      setMappingsPageSize(size);
                    },
                  }}
                  columns={[
                    {
                      title: '股票',
                      key: 'stock',
                      width: 140,
                      render: (_, record) => (
                        <div>
                          <div className="font-semibold text-xs text-foreground">{record.stock_name || record.stock_code}</div>
                          <div className="font-mono text-[11px] text-muted-text">{record.stock_code}</div>
                        </div>
                      ),
                    },
                    {
                      title: '归属分类与标签',
                      key: 'category',
                      width: 240,
                      render: (_, record) => (
                        <StockCategoryTagGroup
                          tag={record}
                          editable={true}
                          categories={categories}
                          onCategoryChanged={() => {
                            fetchMappings();
                            fetchCategories();
                            onDataChanged?.();
                          }}
                        />
                      ),
                    },
                    {
                      title: '判定来源 & 置信度',
                      key: 'source',
                      width: 130,
                      render: (_, record) => (
                        <div className="flex items-center gap-1.5 text-xs">
                          {record.source === 'manual' ? (
                            <span className="inline-flex items-center gap-1 text-amber-500 font-medium">
                              <User className="w-3 h-3" /> 手动指定
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-emerald-500 font-medium">
                              <Sparkles className="w-3 h-3" /> 算法 {Math.round((record.confidence || 1) * 100)}%
                            </span>
                          )}
                        </div>
                      ),
                    },
                    {
                      title: '原始行业 / 判定依据',
                      key: 'reason',
                      render: (_, record) => (
                        <div className="text-[11px] text-muted-text space-y-0.5 max-w-sm">
                          {record.industry && (
                            <div className="text-secondary-text">行业: {record.industry}</div>
                          )}
                          {record.reason && (
                            <div className="line-clamp-2 text-[10px] text-muted-text/80">{record.reason}</div>
                          )}
                        </div>
                      ),
                    },
                    {
                      title: '操作',
                      key: 'action',
                      width: 80,
                      render: (_, record) => (
                        <Space size="small">
                          <AntTooltip title="重新运行算法判定">
                            <AntButton
                              type="text"
                              size="small"
                              icon={<RefreshCw className="w-3.5 h-3.5 text-muted-text hover:text-primary" />}
                              onClick={() => handleReclassifyStock(record.stock_code)}
                            />
                          </AntTooltip>
                        </Space>
                      ),
                    },
                  ]}
                />
              </div>
            ),
          },
          {
            key: 'playground',
            label: (
              <span className="flex items-center gap-1.5">
                <FlaskConical className="w-4 h-4 text-primary" />
                规则测试沙盒 (Playground)
              </span>
            ),
            children: (
              <div className="space-y-4 pt-2">
                <div className="bg-muted/20 p-3 rounded-xl border border-border/40">
                  <p className="text-xs text-muted-text mb-3">
                    输入任意股票名称、行业、主营业务和题材概念，即时测试多维分类判定算法的计算得分与权重分配。
                  </p>

                  <div className="grid grid-cols-2 gap-3 text-xs">
                    <div>
                      <label className="block text-secondary-text font-medium mb-1">测试股票代码 / 名称</label>
                      <div className="flex gap-2">
                        <AntInput
                          placeholder="股票代码"
                          style={{ width: 110 }}
                          value={pgStockCode}
                          onChange={(e) => setPgStockCode(e.target.value)}
                        />
                        <AntInput
                          placeholder="公司名称"
                          className="flex-1"
                          value={pgStockName}
                          onChange={(e) => setPgStockName(e.target.value)}
                        />
                      </div>
                    </div>

                    <div>
                      <label className="block text-secondary-text font-medium mb-1">所属行业属性 (权重 40%)</label>
                      <AntInput
                        placeholder="如 通信设备、半导体制造、白酒制造"
                        value={pgIndustry}
                        onChange={(e) => setPgIndustry(e.target.value)}
                      />
                    </div>

                    <div className="col-span-2">
                      <label className="block text-secondary-text font-medium mb-1">主营业务与产品描述 (权重 35%)</label>
                      <AntInput.TextArea
                        rows={2}
                        placeholder="如 光模块研发、CPO光电共封、数据中心高速互联交换芯片..."
                        value={pgSummary}
                        onChange={(e) => setPgSummary(e.target.value)}
                      />
                    </div>

                    <div className="col-span-2">
                      <label className="block text-secondary-text font-medium mb-1">所属概念题材列表 (权重 15%，逗号分隔)</label>
                      <AntInput
                        placeholder="如 CPO概念, 光模块, 算力硬件, 5G通信"
                        value={pgConcepts}
                        onChange={(e) => setPgConcepts(e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="mt-3 flex justify-end">
                    <AntButton
                      type="primary"
                      icon={<FlaskConical className="w-3.5 h-3.5" />}
                      loading={pgLoading}
                      onClick={handleRunPlaygroundTest}
                    >
                      即时测试判定
                    </AntButton>
                  </div>
                </div>

                {/* 判定测试结果展示 */}
                {pgResult && (
                  <AntCard
                    size="small"
                    className="border-primary/30 bg-primary/5"
                    title={
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-primary flex items-center gap-1.5">
                          <Sparkles className="w-4 h-4" />
                          判定测试结果
                        </span>
                        <StockCategoryTag
                          categoryCode={pgResult.category_code}
                          categoryName={pgResult.category_name}
                          categoryColor={pgResult.category_color}
                          confidence={pgResult.confidence}
                          size="md"
                        />
                      </div>
                    }
                  >
                    <div className="space-y-3 text-xs">
                      <div className="flex items-center justify-between bg-surface p-2 rounded border border-border/40">
                        <div>
                          <span className="text-muted-text">判定依据：</span>
                          <span className="text-foreground font-medium">{pgResult.reason}</span>
                        </div>
                        <div>
                          <span className="text-muted-text">置信度：</span>
                          <span className="text-emerald-500 font-bold font-mono">
                            {Math.round(pgResult.confidence * 100)}%
                          </span>
                        </div>
                      </div>

                      {/* 提取出的概念标签 */}
                      {pgResult.concept_tags && pgResult.concept_tags.length > 0 && (
                        <div className="flex items-center gap-2">
                          <span className="text-muted-text shrink-0">自动提取题材概念：</span>
                          <div className="flex flex-wrap gap-1">
                            {pgResult.concept_tags.map((t) => (
                              <span
                                key={t}
                                className="text-[10px] px-2 py-0.5 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20"
                              >
                                {t}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* 得分权重分解柱状图 */}
                      <div>
                        <div className="text-[11px] text-muted-text font-medium mb-1.5">各分类综合匹配得分：</div>
                        <div className="space-y-1.5">
                          {Object.entries(pgResult.scores).map(([catCode, score]) => {
                            const cat = categories.find((c) => c.code === catCode);
                            const percent = Math.min(100, Math.round((score / 60) * 100));
                            return (
                              <div key={catCode} className="flex items-center gap-2 text-[11px]">
                                <span className="w-16 text-right text-muted-text shrink-0 font-medium">
                                  {cat?.name || catCode}
                                </span>
                                <div className="flex-1 bg-muted/40 h-3 rounded-full overflow-hidden">
                                  <div
                                    className="h-full rounded-full transition-all duration-300"
                                    style={{
                                      width: `${percent}%`,
                                      backgroundColor: cat?.color || '#8B5CF6',
                                    }}
                                  />
                                </div>
                                <span className="font-mono text-xs w-10 text-right text-foreground font-semibold">
                                  {score}分
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  </AntCard>
                )}
              </div>
            ),
          },
          {
            key: 'import_export',
            label: (
              <span className="flex items-center gap-1.5">
                <Download className="w-4 h-4" />
                导入与导出
              </span>
            ),
            children: (
              <div className="space-y-5 pt-2">
                {/* 导出区域 */}
                <AntCard size="small" title={<span className="font-semibold text-xs">导出分类数据</span>}>
                  <p className="text-xs text-muted-text mb-3">
                    将当前分类体系定义及所有股票分类映射关系导出为备份文件或用于其他环境。
                  </p>
                  <Space>
                    <AntButton
                      icon={<Download className="w-3.5 h-3.5" />}
                      onClick={() => handleExport('json')}
                    >
                      导出为 JSON 格式
                    </AntButton>
                    <AntButton
                      icon={<Download className="w-3.5 h-3.5" />}
                      onClick={() => handleExport('csv')}
                    >
                      导出为 CSV 格式
                    </AntButton>
                  </Space>
                </AntCard>

                {/* 导入区域 */}
                <AntCard size="small" title={<span className="font-semibold text-xs">导入分类数据</span>}>
                  <div className="space-y-3">
                    <div className="flex items-center gap-4">
                      <div className="flex items-center gap-2 text-xs">
                        <span className="text-muted-text">格式:</span>
                        <AntSelect
                          size="small"
                          value={importFormat}
                          onChange={setImportFormat}
                          options={[
                            { label: 'JSON 格式', value: 'json' },
                            { label: 'CSV 格式', value: 'csv' },
                          ]}
                        />
                      </div>
                      <label className="flex items-center gap-1.5 text-xs text-secondary-text cursor-pointer">
                        <input
                          type="checkbox"
                          checked={importOverwriteManual}
                          onChange={(e) => setImportOverwriteManual(e.target.checked)}
                          className="rounded"
                        />
                        <span>覆盖已有的手动指定分类</span>
                      </label>
                    </div>

                    <AntInput.TextArea
                      rows={6}
                      placeholder={
                        importFormat === 'json'
                          ? '粘贴 JSON 内容，或包含 categories 和 mappings 字段的对象...'
                          : '粘贴 CSV 格式文本（第一行为表头：stock_code,category_code,stock_name,reason）...'
                      }
                      value={importText}
                      onChange={(e) => setImportText(e.target.value)}
                    />

                    <div className="flex justify-end gap-2">
                      <Upload
                        beforeUpload={(file) => {
                          const reader = new FileReader();
                          reader.onload = (e) => {
                            const content = e.target?.result as string;
                            if (content) {
                              setImportText(content);
                              if (file.name.endsWith('.csv')) {
                                setImportFormat('csv');
                              } else {
                                setImportFormat('json');
                              }
                            }
                          };
                          reader.readAsText(file);
                          return false;
                        }}
                        showUploadList={false}
                      >
                        <AntButton size="small" icon={<UploadIcon className="w-3.5 h-3.5" />}>
                          选择本地文件
                        </AntButton>
                      </Upload>

                      <AntButton
                        type="primary"
                        size="small"
                        loading={importLoading}
                        onClick={handleImport}
                      >
                        执行导入
                      </AntButton>
                    </div>
                  </div>
                </AntCard>
              </div>
            ),
          },
        ]}
      />

      {/* 创建 / 编辑分类 Modal */}
      <Modal
        title={editingCategory ? `编辑分类：${editingCategory.name}` : '新建自定义分类'}
        open={isCategoryModalOpen}
        onOk={handleSaveCategory}
        onCancel={() => setIsCategoryModalOpen(false)}
        okText="保存"
        cancelText="取消"
        width={480}
      >
        <div className="space-y-3.5 py-2 text-xs">
          <div>
            <label className="block text-secondary-text font-medium mb-1">
              分类代码 (英文标识，不可重复) *
            </label>
            <AntInput
              placeholder="如 semicon, new_energy, cloud"
              value={categoryForm.code}
              disabled={!!editingCategory}
              onChange={(e) => setCategoryForm({ ...categoryForm, code: e.target.value })}
            />
          </div>

          <div>
            <label className="block text-secondary-text font-medium mb-1">
              分类名称 (中文) *
            </label>
            <AntInput
              placeholder="如 智能机器人、储能设备"
              value={categoryForm.name}
              onChange={(e) => setCategoryForm({ ...categoryForm, name: e.target.value })}
            />
          </div>

          <div>
            <label className="block text-secondary-text font-medium mb-1">专属色彩</label>
            <div className="flex items-center gap-2">
              <input
                type="color"
                value={categoryForm.color}
                onChange={(e) => setCategoryForm({ ...categoryForm, color: e.target.value })}
                className="w-8 h-8 rounded border border-border cursor-pointer"
              />
              <AntInput
                style={{ width: 110 }}
                value={categoryForm.color}
                onChange={(e) => setCategoryForm({ ...categoryForm, color: e.target.value })}
              />
              <div className="flex flex-wrap gap-1.5 ml-2">
                {PRESET_COLORS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    className="w-4 h-4 rounded-full border border-black/10 hover:scale-125 transition-transform"
                    style={{ backgroundColor: c }}
                    onClick={() => setCategoryForm({ ...categoryForm, color: c })}
                  />
                ))}
              </div>
            </div>
          </div>

          <div>
            <label className="block text-secondary-text font-medium mb-1">
              判定匹配关键词（以逗号或换行分隔）
            </label>
            <AntInput.TextArea
              rows={3}
              placeholder="例如：机器人，减速器，伺服电机，自动化，工业视觉"
              value={categoryForm.keywordsText}
              onChange={(e) => setCategoryForm({ ...categoryForm, keywordsText: e.target.value })}
            />
          </div>

          <div>
            <label className="block text-secondary-text font-medium mb-1">分类描述</label>
            <AntInput
              placeholder="简要说明该类别的涵盖范围与行业特征"
              value={categoryForm.description}
              onChange={(e) => setCategoryForm({ ...categoryForm, description: e.target.value })}
            />
          </div>
        </div>
      </Modal>
    </Modal>
  );
};
