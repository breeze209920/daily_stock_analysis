import re

file_path = "apps/dsa-web/src/components/history/StockBar.tsx"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

# 1. Update StockBarTab type
content = re.sub(
    r"export type StockBarTab = 'all' \| 'today' \| 'holdings' \| 'high' \| 'medium' \| 'low' \| 'pending' \| 'news';",
    r"export type StockBarTab = 'all' | 'today' | 'holdings' | 'high' | 'low' | 'pending' | 'news' | 'custom_screen';",
    content
)

# 2. Update STOCK_BAR_TABS array
old_tabs = """const STOCK_BAR_TABS: { key: StockBarTab; label: string; dot: string; Icon: React.ElementType }[] = [
  { key: 'all', label: '全部', dot: 'bg-primary', Icon: LayoutGrid },
  { key: 'today', label: '今日推荐', dot: 'bg-amber-400', Icon: Sparkles },
  { key: 'holdings', label: '💼 持仓', dot: 'bg-amber-400', Icon: Briefcase },
  { key: 'high', label: '高价值', dot: 'bg-emerald-400', Icon: TrendingUp },
  { key: 'medium', label: '中等价值', dot: 'bg-amber-400/60', Icon: Activity },
  { key: 'low', label: '低价值', dot: 'bg-red-400/60', Icon: TrendingDown },
  { key: 'pending', label: '待评估', dot: 'bg-muted-text/50', Icon: Clock },
  { key: 'news', label: '资讯信号', dot: 'bg-sky-400', Icon: Newspaper },
];"""

new_tabs = """const STOCK_BAR_TABS: { key: StockBarTab; label: string; dot: string; Icon: React.ElementType }[] = [
  { key: 'all', label: '全部', dot: 'bg-primary', Icon: LayoutGrid },
  { key: 'custom_screen', label: '指定筛选', dot: 'bg-purple-400', Icon: Filter },
  { key: 'today', label: '今日推荐', dot: 'bg-amber-400', Icon: Sparkles },
  { key: 'holdings', label: '💼 持仓', dot: 'bg-amber-400', Icon: Briefcase },
  { key: 'high', label: '高价值', dot: 'bg-emerald-400', Icon: TrendingUp },
  { key: 'low', label: '低价值', dot: 'bg-red-400/60', Icon: TrendingDown },
  { key: 'pending', label: '待评估', dot: 'bg-muted-text/50', Icon: Clock },
  { key: 'news', label: '资讯信号', dot: 'bg-sky-400', Icon: Newspaper },
];"""
content = content.replace(old_tabs, new_tabs)

# 3. Update Record types and usages for groups
content = re.sub(
    r"groups: Record<'high' \| 'medium' \| 'low', StockBarItemType\[\]> = \{\s*high: \[\],\s*medium: \[\],\s*low: \[\],\s*\};",
    "groups: Record<'high' | 'low', StockBarItemType[]> = { high: [], low: [] };",
    content
)

content = re.sub(
    r"if \(rating === 'high' \|\| rating === 'medium' \|\| rating === 'low'\)",
    "if (rating === 'high' || rating === 'low')",
    content
)

content = re.sub(
    r"groupSignalSummary\[effectiveTab as 'high'\|'medium'\|'low'\]",
    "groupSignalSummary[effectiveTab as 'high'|'low']",
    content
)

# 4. Remove medium from compute and active groups
content = re.sub(
    r"high: compute\(tierSegments\.groups\.high\),\s*medium: compute\(tierSegments\.groups\.medium\),\s*low: compute\(tierSegments\.groups\.low\),",
    "high: compute(tierSegments.groups.high),\n        low: compute(tierSegments.groups.low),",
    content
)

content = re.sub(
    r"high: tierSegments\.groups\.high\.length,\s*medium: tierSegments\.groups\.medium\.length,\s*low: tierSegments\.groups\.low\.length,",
    "high: tierSegments.groups.high.length,\n      low: tierSegments.groups.low.length,",
    content
)

content = re.sub(
    r"effectiveTab === 'high' \|\| effectiveTab === 'medium' \|\| effectiveTab === 'low'",
    "effectiveTab === 'high' || effectiveTab === 'low'",
    content
)

# 5. Fetch custom_screen_data via SWR
# I'll inject this hook right after todayRecommendStocks hook
custom_screen_hook = """
  // ── 指定筛选：从问财获取最新的结果 ──
  const { data: customScreenData } = useSWR<{ stocks: any[] }>(
    '/api/v1/screening/custom_screen',
    async (url) => {
      const res = await fetch(url);
      if (!res.ok) return { stocks: [] };
      return res.json();
    },
    { refreshInterval: 60_000 }
  );
  const customScreenStocks = useMemo(() => {
    return customScreenData?.stocks || [];
  }, [customScreenData]);
"""

if "customScreenData" not in content:
    # find where to inject
    today_hook_pos = content.find("const todayRecommendStocks = useMemo(() => {")
    if today_hook_pos != -1:
        content = content[:today_hook_pos] + custom_screen_hook + "\n  " + content[today_hook_pos:]

# 6. Add custom_screen render block inside the main area
# Locate the 'today' tab rendering and insert before it
custom_screen_render = """
              {/* 指定筛选选项卡 */}
              {effectiveTab === 'custom_screen' && (
                <div role="tabpanel" className="space-y-1.5">
                  <div className="rounded-xl border border-purple-500/25 bg-purple-500/5 p-2.5">
                    <div className="flex items-center gap-1.5 text-[11px] font-bold text-purple-400 uppercase tracking-wider select-none mb-1.5">
                      <Filter className="w-3.5 h-3.5" />
                      指定筛选结果 ({customScreenStocks.length} 只)
                    </div>
                    {customScreenStocks.length > 0 ? (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {customScreenStocks.map((stock) => {
                          return (
                            <div
                              key={stock.code}
                              onClick={() => handleRecommendSelect(stock.code)}
                              className="group relative cursor-pointer overflow-hidden rounded-md border border-purple-500/20 bg-surface/40 px-2 py-1.5 hover:border-purple-400 hover:bg-purple-500/10 transition-all"
                            >
                              <div className="flex items-center gap-2">
                                <span className="text-sm font-bold text-foreground">
                                  {stock.name || stock.code}
                                </span>
                                <span className={`text-[10px] font-mono font-bold ${stock.change_pct >= 0 ? 'text-danger' : 'text-success'}`}>
                                  {stock.change_pct > 0 ? '+' : ''}{stock.change_pct?.toFixed(2)}%
                                </span>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="text-[10px] text-muted-text">暂无数据。请检查选股脚本是否成功执行。</div>
                    )}
                  </div>
                </div>
              )}
"""

if "effectiveTab === 'custom_screen'" not in content:
    # insert before today
    today_render_pos = content.find("{effectiveTab === 'today' && (")
    if today_render_pos != -1:
        content = content[:today_render_pos] + custom_screen_render + "\n              " + content[today_render_pos:]

# Add Filter icon to imports if not present
if "Filter" not in content[:content.find("from 'lucide-react'")]:
    content = content.replace("LayoutGrid,", "LayoutGrid, Filter,")

# Also add to tab counts map
if "custom_screen: customScreenStocks.length," not in content:
    content = content.replace("today: todayRecommendStocks.length,", "today: todayRecommendStocks.length,\n      custom_screen: customScreenStocks.length,")

with open(file_path, "w", encoding="utf-8") as f:
    f.write(content)

print("StockBar.tsx patched successfully.")
