/**
 * 持仓打通原型 · 功能交互测试（Node 模拟 DOM，无浏览器依赖）
 * 验证：入口打通 / 平仓 / 增仓 / 做T 的账本联动与入口角标同步。
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const html = fs.readFileSync(
  path.join(__dirname, '..', 'holdings-entry-bridge.html'), 'utf8');
const js = html.match(/<script>([\s\S]*)<\/script>/)[1];

// ---- 轻量 DOM 桩 ----
const STORE = {};
function mkEl(id) {
  return {
    id, _html: '', _text: '', children: [], style: {},
    set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; },
    set textContent(v) { this._text = v; }, get textContent() { return this._text; },
    classList: { _s: {}, add(c) { this._s[c] = 1; }, remove(c) { delete this._s[c]; } },
    setAttribute(k, v) { this[k] = v; }, getAttribute(k) { return this[k]; },
    appendChild(c) { this.children.push(c); }, scrollIntoView() {},
    querySelectorAll() { return []; },
  };
}
global.document = {
  getElementById(id) { if (!STORE[id]) STORE[id] = mkEl(id); return STORE[id]; },
};
global.window = {};

// 暴露内部 API 用于断言
const instrumented = js.replace(
  '  renderAll();\n})();',
  '  renderAll();\n  globalThis.__api={state,onEvalClick,doTrade,calcTotals};\n})();');
eval(instrumented);
const api = globalThis.__api;

// ---- 用例 ----
let passed = 0;
function t(name, fn) { fn(); console.log('  ✓', name); passed++; }

t('初始：2 只持仓，入口未打通', () => {
  assert.strictEqual(api.state.holdings.length, 2);
  assert.strictEqual(api.state.linked, false);
});

t('点持仓入口 → linked=true 且提示已对齐', () => {
  api.onEvalClick('holdings');
  assert.strictEqual(api.state.linked, true);
  assert.ok(/已对齐|已打通/.test(STORE.bridgeText._html));
});

t('入口角标 = 持仓只数', () => {
  assert.ok(new RegExp('>' + api.state.holdings.length + '</span>').test(STORE.evalGrid._html));
});

t('平仓 600 股 → 持仓 2→1，现金增加 15.30×600', () => {
  const cash0 = api.state.cash;
  STORE.f1 = { value: '15.30' };
  STORE.f2 = { value: '600' };
  api.doTrade('close', 0);
  assert.strictEqual(api.state.holdings.length, 1);
  assert.ok(Math.abs(api.state.cash - (cash0 + 15.30 * 600)) < 0.01);
});

t('增仓 100 股 → 数量增加、成本按加权重算', () => {
  const h = api.state.holdings[0];
  const q0 = h.qty, c0 = h.cost;
  STORE.f1 = { value: '50.00' };
  STORE.f2 = { value: '100' };
  api.doTrade('add', 0);
  assert.strictEqual(h.qty, q0 + 100);
  assert.ok(Math.abs(h.cost - (c0 * q0 + 50 * 100) / (q0 + 100)) < 0.001);
});

t('做T → 成本按价差摊低、数量不变、已实现增加', () => {
  const h = api.state.holdings[0];
  const q0 = h.qty, c0 = h.cost, r0 = api.state.realized;
  STORE.f1 = { value: '52.00' };
  STORE.f2 = { value: '48.00' };
  STORE.f3 = { value: '50' };
  api.doTrade('t', 0);
  assert.strictEqual(h.qty, q0);
  assert.ok(h.cost < c0);
  assert.ok(api.state.realized > r0);
});

t('所有账本变动后，入口角标始终与持仓只数同步', () => {
  assert.ok(new RegExp('>' + api.state.holdings.length + '</span>').test(STORE.evalGrid._html));
});

t('今日盈亏符号正确：全线下跌时汇总必须为负（禁止反转）', () => {
  // 重置为两只明确下跌的持仓（todayPct 均为负），排除前面用例的账本变动干扰
  api.state.holdings = [
    { rank: '01', code: 'T1', name: '跌A', cost: 15.214, price: 15.14, qty: 600, todayPct: -4.90, low: 14.86, high: 15.23, held: false },
    { rank: '02', code: 'T2', name: '跌B', cost: 56.34, price: 56.35, qty: 100, todayPct: -2.41, low: 56.00, high: 57.18, held: false },
  ];
  const t = api.calcTotals();
  assert.ok(t.dayPnl < 0, `全线下跌 dayPnl 应为负，实际 ${t.dayPnl}`);
  assert.ok(t.todayPct < 0, `全线下跌 todayPct 应为负，实际 ${t.todayPct}`);
  // 交叉验证：与 TS holdingsMath.ts 的公式 (price - prevClose)*qty 一致
  let expect = 0;
  api.state.holdings.forEach((h) => {
    expect += (h.price - h.price / (1 + h.todayPct / 100)) * h.qty;
  });
  assert.ok(Math.abs(t.dayPnl - expect) < 0.01, '原型 dayPnl 口径应与 TS 模块一致');
});

console.log(`\n持仓交互测试：${passed}/${passed} PASS`);
