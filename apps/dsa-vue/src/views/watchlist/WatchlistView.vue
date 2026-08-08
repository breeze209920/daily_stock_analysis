<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { useMarketStore } from '@/stores/market'
import { useTask } from '@/hooks'
import { stockApi } from '@/api'
import { ElMessage, ElDialog, ElAutocomplete } from 'element-plus'
import { Plus, Delete, Search, ArrowUp, ArrowDown, TrendCharts, Refresh, Star, Loading, Bell, Warning } from '@element-plus/icons-vue'
import type { StockQuote, StockBasic } from '@/api/types'

const router = useRouter()
const userStore = useUserStore()
const marketStore = useMarketStore()
const { analyzeStock: doAnalyze, isCreating } = useTask()

const quotes = ref<Map<string, StockQuote>>(new Map())
const loading = ref(true)
const filterKeyword = ref('')
const flashingPrices = ref<Set<string>>(new Set())
const favoritedSet = ref<Set<string>>(new Set())

// 自选股列表
const watchlist = computed(() => userStore.watchlist)

// 收藏状态存 localStorage
function loadFavorites() {
  try {
    const raw = localStorage.getItem('watchlist_favorites')
    if (raw) {
      const arr = JSON.parse(raw) as string[]
      favoritedSet.value = new Set(arr)
    }
  } catch {}
}

function saveFavorites() {
  localStorage.setItem('watchlist_favorites', JSON.stringify([...favoritedSet.value]))
}

function toggleFavorite(tsCode: string) {
  if (favoritedSet.value.has(tsCode)) {
    favoritedSet.value.delete(tsCode)
  } else {
    favoritedSet.value.add(tsCode)
  }
  saveFavorites()
}

function isFavorited(tsCode: string) {
  return favoritedSet.value.has(tsCode)
}

// 排序：收藏优先，再按添加顺序
const sortedWatchlist = computed(() => {
  let list = [...watchlist.value]
  if (filterKeyword.value.trim()) {
    const kw = filterKeyword.value.toLowerCase()
    list = list.filter(code => {
      const q = quotes.value.get(code)
      return code.toLowerCase().includes(kw) || (q?.name || '').toLowerCase().includes(kw)
    })
  }
  list.sort((a, b) => {
    const fa = favoritedSet.value.has(a) ? 0 : 1
    const fb = favoritedSet.value.has(b) ? 0 : 1
    return fa - fb
  })
  return list
})

// 预警等级计算
function getAlertLevel(tsCode: string): { label: string; cls: string } | null {
  const q = quotes.value.get(tsCode)
  if (!q) return null
  const p = q.pct_chg || 0
  if (p <= -3) return { label: '止损预警', cls: 'alert-danger' }
  if (p <= -1.5) return { label: '暂缓观望', cls: 'alert-warn' }
  if (p >= 3) return { label: '强势突破', cls: 'alert-bull' }
  if (p >= 1.5) return { label: '条件入场', cls: 'alert-up' }
  return { label: '盘中监控', cls: 'alert-neutral' }
}

// 弹窗
const addDialogVisible = ref(false)
const searchKeyword = ref('')
const selectedStock = ref<StockBasic | null>(null)
const isAdding = ref(false)

onMounted(async () => {
  loadFavorites()
  await loadQuotes()
})

async function loadQuotes() {
  if (watchlist.value.length > 0) {
    loading.value = true
    try {
      const list = await marketStore.fetchQuotes(watchlist.value)
      list.forEach(q => quotes.value.set(q.ts_code, q))
    } finally {
      loading.value = false
    }
  } else {
    loading.value = false
  }
}

async function refreshQuotes() {
  if (!watchlist.value.length) return
  const old = new Map(quotes.value)
  const list = await marketStore.fetchQuotes(watchlist.value)
  list.forEach(q => {
    const oldPrice = old.get(q.ts_code)?.price
    quotes.value.set(q.ts_code, q)
    if (oldPrice && oldPrice !== q.price) {
      flashingPrices.value.add(q.ts_code)
      setTimeout(() => flashingPrices.value.delete(q.ts_code), 600)
    }
  })
}

function getQuote(tsCode: string) { return quotes.value.get(tsCode) }

function getPriceClass(p?: number) {
  if (!p) return 'flat'
  return p > 0 ? 'up' : p < 0 ? 'down' : 'flat'
}

function formatPct(p?: number) {
  if (p === undefined || p === null) return '--'
  return (p > 0 ? '+' : '') + p.toFixed(2) + '%'
}

function formatVol(v?: number) {
  if (!v) return '--'
  if (v >= 100000000) return (v / 100000000).toFixed(1) + '亿'
  if (v >= 10000) return (v / 10000).toFixed(1) + '万'
  return v.toFixed(0)
}

async function removeStock(e: Event, tsCode: string) {
  e.stopPropagation()
  await userStore.removeFromWatchlist(tsCode)
  quotes.value.delete(tsCode)
  ElMessage.success('已移除')
}

async function analyzeStock(e: Event, tsCode: string) {
  e.stopPropagation()
  const taskId = await doAnalyze(tsCode)
  if (taskId) router.push(`/analysis/${taskId}`)
}

function openAddDialog() {
  addDialogVisible.value = true
  searchKeyword.value = ''
  selectedStock.value = null
}

function handleStockSearch(query: string, cb: (r: StockBasic[]) => void) {
  if (!query.trim()) return cb([])
  stockApi.searchStocks(query, 10).then(cb).catch(() => cb([]))
}

function handleStockSelect(stock: Record<string, any>) {
  selectedStock.value = stock as StockBasic
  searchKeyword.value = stock.ts_code || ''
}

async function handleAddStock() {
  if (!selectedStock.value) return ElMessage.warning('请先选择股票')
  const tsCode = selectedStock.value.ts_code
  if (watchlist.value.includes(tsCode)) return ElMessage.warning('该股票已在自选股中')
  isAdding.value = true
  try {
    const ok = await userStore.addToWatchlist(tsCode)
    if (ok) {
      ElMessage.success(`已添加 ${selectedStock.value.name}`)
      addDialogVisible.value = false
      const list = await marketStore.fetchQuotes([tsCode])
      list.forEach(q => quotes.value.set(q.ts_code, q))
    } else {
      ElMessage.error('添加失败')
    }
  } finally {
    isAdding.value = false
  }
}
</script>

<template>
  <div class="watchlist-page">
    <!-- 预警功能说明横幅 -->
    <div class="alert-banner">
      <div class="alert-banner-icon">
        <Bell />
      </div>
      <div class="alert-banner-content">
        <div class="alert-banner-title">自动关联预警已启用</div>
        <div class="alert-banner-desc">您的自选股已获得与真实持仓同等级别的监控服务，包含盘中实时信号、止损触发预警和系统风险巡检，满足条件时自动推送提醒。</div>
      </div>
      <div class="alert-banner-tags">
        <span class="btag btag-live">🔴 盘中实时</span>
        <span class="btag btag-stop">⚠️ 止损预警</span>
        <span class="btag btag-scan">🔍 风险巡检</span>
      </div>
    </div>

    <!-- 顶栏 -->
    <div class="page-header">
      <div class="header-left">
        <span class="title-icon"><Star /></span>
        <h1 class="title">个股栏</h1>
        <span class="count-badge">{{ watchlist.length }} 只</span>
      </div>
      <div class="header-right">
        <div class="search-wrap">
          <Search class="search-icon-svg" />
          <input v-model="filterKeyword" type="text" placeholder="搜索..." class="search-inp" />
        </div>
        <button class="icon-btn" @click="refreshQuotes" title="刷新行情">
          <Refresh />
        </button>
        <button class="add-btn" @click="openAddDialog">
          <Plus /> 添加
        </button>
      </div>
    </div>

    <!-- 收藏说明行 -->
    <div class="sort-hint" v-if="watchlist.length > 0">
      <Star class="hint-icon" /> 已收藏股票自动置顶排列 · 点击 ★ 可切换收藏状态
    </div>

    <!-- 加载中 -->
    <div v-if="loading" class="skeleton-grid">
      <div v-for="i in 6" :key="i" class="skeleton-card">
        <div class="sk-line w-24" /><div class="sk-line w-16 mt1" />
        <div class="sk-line w-20 mt2" /><div class="sk-line w-14 mt1" />
      </div>
    </div>

    <!-- 卡片列表 -->
    <div v-else-if="sortedWatchlist.length > 0" class="cards-grid">
      <div
        v-for="(tsCode, idx) in sortedWatchlist"
        :key="tsCode"
        class="stock-card"
        :class="{ 'is-favorited': isFavorited(tsCode) }"
        :style="{ animationDelay: `${idx * 0.04}s` }"
        @click="router.push(`/stock/${tsCode}`)"
      >
        <!-- 卡片左侧竖条 -->
        <div class="card-stripe" :class="`stripe-${getPriceClass(getQuote(tsCode)?.pct_chg)}`" />

        <!-- 卡片主体 -->
        <div class="card-body">
          <!-- 第一行：名称 + 操作 -->
          <div class="card-row card-top">
            <div class="stock-name-wrap">
              <span class="stock-name">{{ getQuote(tsCode)?.name || tsCode }}</span>
              <span class="stock-code">{{ tsCode }}</span>
            </div>
            <div class="card-actions" @click.stop>
              <!-- 收藏星 -->
              <button
                class="star-btn"
                :class="{ 'is-active': isFavorited(tsCode) }"
                @click="toggleFavorite(tsCode)"
                title="收藏置顶"
              >
                <Star />
              </button>
              <!-- AI分析 -->
              <button class="action-mini analyze-mini" :disabled="isCreating" @click="analyzeStock($event, tsCode)" title="AI分析">
                <TrendCharts />
              </button>
              <!-- 删除 -->
              <button class="action-mini delete-mini" @click="removeStock($event, tsCode)" title="移除">
                <Delete />
              </button>
            </div>
          </div>

          <!-- 第二行：价格 + 涨跌幅 -->
          <div class="card-row card-price-row">
            <span
              class="price-num"
              :class="[`price-${getPriceClass(getQuote(tsCode)?.pct_chg)}`, { flashing: flashingPrices.has(tsCode) }]"
            >
              {{ getQuote(tsCode)?.price?.toFixed(2) || '--' }}
            </span>
            <div class="pct-badge" :class="`pct-${getPriceClass(getQuote(tsCode)?.pct_chg)}`">
              <ArrowUp v-if="(getQuote(tsCode)?.pct_chg || 0) > 0" class="arr-icon" />
              <ArrowDown v-else-if="(getQuote(tsCode)?.pct_chg || 0) < 0" class="arr-icon" />
              {{ formatPct(getQuote(tsCode)?.pct_chg) }}
            </div>
          </div>

          <!-- 第三行：成交量 + 预警标签 -->
          <div class="card-row card-bottom">
            <span class="vol-text">量 {{ formatVol(getQuote(tsCode)?.vol) }}</span>
            <div v-if="getAlertLevel(tsCode)" class="alert-tag" :class="getAlertLevel(tsCode)!.cls">
              <Warning class="alert-icon" />
              {{ getAlertLevel(tsCode)!.label }}
            </div>
          </div>

          <!-- 监控状态条 -->
          <div class="monitor-bar">
            <span class="monitor-dot" />
            <span class="monitor-text">后台监控运行中</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 空状态 -->
    <div v-else class="empty-state">
      <div class="empty-icon"><Star /></div>
      <h3>暂无自选股</h3>
      <p>添加股票后，系统将自动启用预警监控</p>
      <button class="empty-add-btn" @click="openAddDialog"><Plus /> 添加第一只股票</button>
    </div>

    <!-- 添加弹窗 -->
    <ElDialog v-model="addDialogVisible" title="添加自选股" width="480px" class="add-dialog">
      <div class="dialog-body">
        <label>搜索股票</label>
        <ElAutocomplete
          v-model="searchKeyword"
          :fetch-suggestions="handleStockSearch"
          placeholder="输入代码或名称"
          clearable class="dialog-search" value-key="ts_code" :debounce="300"
          @select="handleStockSelect"
        >
          <template #prefix><Search /></template>
          <template #default="{ item }">
            <div class="sug-item">
              <span class="sug-name">{{ item.name }}</span>
              <span class="sug-code">{{ item.ts_code }}</span>
            </div>
          </template>
        </ElAutocomplete>
        <div v-if="selectedStock" class="preview-box">
          <span class="pv-name">{{ selectedStock.name }}</span>
          <span class="pv-code">{{ selectedStock.ts_code }}</span>
        </div>
      </div>
      <template #footer>
        <button class="btn-cancel" @click="addDialogVisible = false">取消</button>
        <button class="btn-confirm" :disabled="!selectedStock || isAdding" @click="handleAddStock">
          <Loading v-if="isAdding" class="spin" />
          {{ isAdding ? '添加中...' : '确认添加' }}
        </button>
      </template>
    </ElDialog>
  </div>
</template>

<style lang="scss" scoped>
$up: #ef4444;
$down: #22c55e;
$flat: #64748b;
$primary: #3b82f6;
$warn: #f59e0b;

.watchlist-page {
  max-width: 1100px;
  margin: 0 auto;
  padding: 24px 28px;
}

/* ===== 预警横幅 ===== */
.alert-banner {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  padding: 16px 20px;
  background: linear-gradient(135deg, rgba(59,130,246,0.12), rgba(139,92,246,0.08));
  border: 1px solid rgba(59,130,246,0.3);
  border-radius: 14px;
  margin-bottom: 20px;
}

.alert-banner-icon {
  width: 40px; height: 40px;
  border-radius: 10px;
  background: rgba(59,130,246,0.2);
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
  color: $primary;
  svg { width: 20px; height: 20px; }
}

.alert-banner-content { flex: 1; }
.alert-banner-title {
  font-size: 14px; font-weight: 700;
  color: var(--text-primary); margin-bottom: 4px;
}
.alert-banner-desc {
  font-size: 12px; color: var(--text-secondary); line-height: 1.6;
}

.alert-banner-tags {
  display: flex; flex-direction: column; gap: 6px; flex-shrink: 0;
}

.btag {
  font-size: 11px; font-weight: 600;
  padding: 3px 10px; border-radius: 20px;
  white-space: nowrap;
  &.btag-live { background: rgba(239,68,68,0.12); color: $up; }
  &.btag-stop { background: rgba(245,158,11,0.12); color: $warn; }
  &.btag-scan { background: rgba(59,130,246,0.12); color: $primary; }
}

/* ===== 顶栏 ===== */
.page-header {
  display: flex; align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
  gap: 16px;
}

.header-left {
  display: flex; align-items: center; gap: 10px;
  .title-icon svg { width: 22px; height: 22px; color: $warn; }
  .title { font-size: 22px; font-weight: 700; color: var(--text-primary); margin: 0; }
  .count-badge {
    font-size: 13px; color: var(--text-tertiary);
    background: var(--bg-tertiary);
    padding: 3px 10px; border-radius: 10px;
  }
}

.header-right {
  display: flex; align-items: center; gap: 10px;
}

.search-wrap {
  display: flex; align-items: center; gap: 8px;
  background: var(--bg-secondary);
  border: 1px solid transparent;
  border-radius: 10px; padding: 8px 14px;
  transition: all 0.2s;
  &:focus-within { border-color: $primary; box-shadow: 0 0 0 3px rgba($primary,0.1); }
}
.search-icon-svg { width: 15px; height: 15px; color: var(--text-tertiary); }
.search-inp {
  border: none; background: transparent; outline: none;
  font-size: 13px; color: var(--text-primary); width: 140px;
  &::placeholder { color: var(--text-tertiary); }
}

.icon-btn {
  width: 38px; height: 38px;
  display: flex; align-items: center; justify-content: center;
  background: var(--bg-secondary); border: none; border-radius: 10px;
  color: var(--text-secondary); cursor: pointer; transition: all 0.2s;
  svg { width: 16px; height: 16px; }
  &:hover { background: var(--bg-tertiary); color: $primary; }
}

.add-btn {
  display: flex; align-items: center; gap: 6px;
  padding: 9px 18px;
  background: $primary; border: none; border-radius: 10px;
  color: white; font-size: 13px; font-weight: 600;
  cursor: pointer; transition: all 0.2s;
  svg { width: 15px; height: 15px; }
  &:hover { background: darken($primary, 8%); transform: translateY(-1px); }
}

/* ===== 排序提示 ===== */
.sort-hint {
  display: flex; align-items: center; gap: 6px;
  font-size: 12px; color: var(--text-tertiary);
  margin-bottom: 16px;
  .hint-icon { width: 13px; height: 13px; color: $warn; }
}

/* ===== 骨架屏 ===== */
.skeleton-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 16px;
}
.skeleton-card {
  background: var(--bg-card);
  border-radius: 14px; padding: 20px; height: 130px;
}
.sk-line {
  height: 13px; border-radius: 4px;
  background: linear-gradient(90deg, var(--bg-tertiary) 25%, var(--bg-secondary) 50%, var(--bg-tertiary) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.5s infinite;
  &.w-24 { width: 96px; }
  &.w-20 { width: 80px; }
  &.w-16 { width: 64px; }
  &.w-14 { width: 56px; }
  &.mt1 { margin-top: 6px; }
  &.mt2 { margin-top: 14px; }
}
@keyframes shimmer {
  from { background-position: -200% 0; }
  to { background-position: 200% 0; }
}

/* ===== 卡片网格 ===== */
.cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 16px;
}

.stock-card {
  background: var(--bg-card);
  border: 1px solid var(--border-light);
  border-radius: 14px;
  overflow: hidden;
  display: flex;
  cursor: pointer;
  transition: all 0.2s;
  animation: fadeUp 0.35s ease-out both;
  &:hover {
    border-color: rgba($primary, 0.4);
    box-shadow: 0 4px 20px rgba(0,0,0,0.12);
    transform: translateY(-2px);
  }
  &.is-favorited {
    border-color: rgba($warn, 0.35);
    background: linear-gradient(135deg, var(--bg-card), rgba($warn, 0.03));
  }
}

@keyframes fadeUp {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}

/* 左侧色条 */
.card-stripe {
  width: 4px; flex-shrink: 0;
  &.stripe-up { background: $up; }
  &.stripe-down { background: $down; }
  &.stripe-flat { background: $flat; }
}

.card-body { flex: 1; padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; }

.card-row { display: flex; align-items: center; justify-content: space-between; }

/* 名称行 */
.stock-name-wrap { display: flex; align-items: baseline; gap: 8px; }
.stock-name { font-size: 15px; font-weight: 700; color: var(--text-primary); }
.stock-code {
  font-size: 11px; font-family: monospace;
  color: var(--text-tertiary);
  background: var(--bg-tertiary);
  padding: 2px 7px; border-radius: 4px;
}

/* 操作按钮组 */
.card-actions { display: flex; align-items: center; gap: 5px; }

.star-btn {
  width: 28px; height: 28px;
  display: flex; align-items: center; justify-content: center;
  background: transparent; border: none; border-radius: 6px;
  cursor: pointer; transition: all 0.2s;
  color: var(--text-tertiary);
  svg { width: 15px; height: 15px; }
  &:hover { color: $warn; }
  &.is-active { color: $warn; }
}

.action-mini {
  width: 28px; height: 28px;
  display: flex; align-items: center; justify-content: center;
  border: none; border-radius: 6px; cursor: pointer; transition: all 0.2s;
  svg { width: 13px; height: 13px; }
  &.analyze-mini {
    background: rgba(139,92,246,0.12); color: #8b5cf6;
    &:hover { background: rgba(139,92,246,0.22); }
  }
  &.delete-mini {
    background: transparent; color: var(--text-tertiary);
    &:hover { background: rgba($up, 0.1); color: $up; }
  }
  &:disabled { opacity: 0.5; cursor: not-allowed; }
}

/* 价格行 */
.card-price-row { align-items: baseline; }
.price-num {
  font-size: 22px; font-weight: 800; font-family: monospace;
  &.price-up { color: $up; }
  &.price-down { color: $down; }
  &.price-flat { color: var(--text-secondary); }
  &.flashing { animation: priceFlash 0.6s ease-out; }
}
@keyframes priceFlash {
  0% { background: transparent; }
  30% { background: rgba($up, 0.15); border-radius: 6px; }
  100% { background: transparent; }
}

.pct-badge {
  display: inline-flex; align-items: center; gap: 3px;
  padding: 4px 10px; border-radius: 7px;
  font-size: 13px; font-weight: 700; font-family: monospace;
  .arr-icon { width: 11px; height: 11px; }
  &.pct-up { background: rgba($up, 0.1); color: $up; }
  &.pct-down { background: rgba($down, 0.1); color: $down; }
  &.pct-flat { background: var(--bg-tertiary); color: $flat; }
}

/* 底行 */
.card-bottom { align-items: center; }
.vol-text { font-size: 12px; color: var(--text-tertiary); font-family: monospace; }

/* 预警标签 */
.alert-tag {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 3px 10px; border-radius: 20px;
  font-size: 11px; font-weight: 700;
  .alert-icon { width: 10px; height: 10px; }
  &.alert-danger { background: rgba($up, 0.15); color: $up; }
  &.alert-warn { background: rgba($warn, 0.15); color: $warn; }
  &.alert-bull { background: rgba($up, 0.1); color: $up; }
  &.alert-up { background: rgba(34,197,94,0.1); color: $down; }
  &.alert-neutral { background: rgba(59,130,246,0.1); color: $primary; }
}

/* 监控状态条 */
.monitor-bar {
  display: flex; align-items: center; gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--border-light);
}
.monitor-dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: $down;
  box-shadow: 0 0 6px rgba(34,197,94,0.6);
  animation: blink 2s ease-in-out infinite;
}
@keyframes blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
.monitor-text { font-size: 11px; color: var(--text-tertiary); }

/* ===== 空状态 ===== */
.empty-state {
  display: flex; flex-direction: column; align-items: center;
  justify-content: center; padding: 80px 24px;
  background: var(--bg-card); border-radius: 14px;
  border: 1px solid var(--border-light); text-align: center;
  .empty-icon {
    width: 72px; height: 72px; border-radius: 20px;
    background: rgba($warn, 0.1);
    display: flex; align-items: center; justify-content: center;
    margin-bottom: 20px;
    svg { width: 36px; height: 36px; color: $warn; }
  }
  h3 { font-size: 18px; font-weight: 600; color: var(--text-primary); margin: 0 0 8px; }
  p { font-size: 13px; color: var(--text-tertiary); margin: 0 0 24px; }
}
.empty-add-btn {
  display: inline-flex; align-items: center; gap: 8px;
  padding: 12px 24px; background: $primary; border: none;
  border-radius: 10px; color: white; font-size: 14px;
  font-weight: 600; cursor: pointer; transition: all 0.2s;
  svg { width: 16px; height: 16px; }
  &:hover { background: darken($primary, 8%); transform: translateY(-2px); }
}

/* ===== 弹窗 ===== */
:deep(.add-dialog) {
  .el-dialog { border-radius: 16px; overflow: hidden; }
  .el-dialog__header { padding: 18px 22px; border-bottom: 1px solid var(--border-light); margin: 0; }
  .el-dialog__body { padding: 22px; }
  .el-dialog__footer { padding: 14px 22px 18px; border-top: 1px solid var(--border-light); display: flex; justify-content: flex-end; gap: 10px; }
}

.dialog-body {
  label { display: block; font-size: 13px; font-weight: 600; color: var(--text-primary); margin-bottom: 10px; }
}
.dialog-search { width: 100%; }
.sug-item { display: flex; justify-content: space-between; padding: 4px 0; }
.sug-name { font-weight: 600; color: var(--text-primary); }
.sug-code { font-size: 12px; color: var(--text-tertiary); font-family: monospace; }

.preview-box {
  margin-top: 14px; padding: 14px 16px;
  background: rgba($primary, 0.05);
  border: 1px solid rgba($primary, 0.2);
  border-radius: 10px;
  display: flex; align-items: baseline; gap: 12px;
}
.pv-name { font-size: 17px; font-weight: 700; color: var(--text-primary); }
.pv-code { font-size: 13px; color: $primary; font-family: monospace; }

.btn-cancel {
  padding: 9px 18px; background: var(--bg-secondary);
  border: 1px solid var(--border-color); border-radius: 9px;
  font-size: 13px; color: var(--text-secondary);
  cursor: pointer; transition: all 0.2s;
  &:hover { background: var(--bg-tertiary); }
}
.btn-confirm {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 9px 22px; background: $primary; border: none;
  border-radius: 9px; font-size: 13px; font-weight: 600;
  color: white; cursor: pointer; transition: all 0.2s;
  .spin { animation: spin 1s linear infinite; }
  &:hover:not(:disabled) { background: darken($primary, 8%); }
  &:disabled { opacity: 0.6; cursor: not-allowed; }
}
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 640px) {
  .watchlist-page { padding: 14px; }
  .alert-banner-tags { display: none; }
  .cards-grid { grid-template-columns: 1fr; }
  .search-inp { width: 100px; }
}
</style>
