import type React from 'react';
import {
  BarChart3,
  Bell,
  BookOpen,
  Bot,
  BriefcaseBusiness,
  Coins,
  Grid3x3,
  Home,
  Landmark,
  MessageSquareQuote,
  Moon,
  NotepadText,
  Rocket,
  Search,
  Server,
  Settings2,
  Wallet,
  Workflow,
  Wrench,
  // 静研堂专用 icon（禅静室 / 空间 / 笔记本 / 消息）
  Armchair,
  CalendarDays,
  MessageCircle,
  NotebookPen,
} from 'lucide-react';

import type { UiTextKey } from '../i18n/uiText';
import { prefetchRoute } from './pageLoaders';

export interface NavItem {
  key: string;
  labelKey: UiTextKey;
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  exact?: boolean;
  badge?: 'completion';
  /** 低频 / 运维类入口：抽屉里额外标注，避免被误认为是日常主流程。 */
  tag?: 'ops';
}

export interface NavSection {
  key: 'market' | 'trading' | 'monitor' | 'research' | 'sanctum' | 'system';
  labelKey: UiTextKey;
  items: readonly NavItem[];
}

/**
 * 单一导航真源：5 个业务域 + 域内二级入口。
 *
 * 所有 path 保持不变（与 `PAGE_LOADERS` / 路由表一一对应），只调整分组与呈现，
 * 避免书签、深链和外部跳转失效。新增页面必须先在这里登记，
 * `__tests__/navigation.test.ts` 会拦截「有路由但无入口」的孤儿页。
 */
export const NAV_SECTIONS: readonly NavSection[] = [
  {
    key: 'market',
    labelKey: 'layout.navSection.market',
    items: [
      { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
      { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
      { key: 'decision-signals', labelKey: 'layout.nav.decisionSignals', to: '/decision-signals', icon: BarChart3 },
      { key: 'screening', labelKey: 'layout.nav.screening', to: '/screening', icon: Search },
    ],
  },
  {
    key: 'trading',
    labelKey: 'layout.navSection.trading',
    items: [
      { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
      { key: 'sim', labelKey: 'layout.nav.simTrading', to: '/sim', icon: Wallet },
      { key: 'grid', labelKey: 'layout.nav.grid', to: '/grid', icon: Grid3x3 },
      { key: 'shadow-trading', labelKey: 'layout.nav.shadowTrading', to: '/shadow-trading', icon: Moon },
      { key: 'playbook', labelKey: 'layout.nav.playbook', to: '/playbook', icon: BookOpen },
    ],
  },
  {
    key: 'monitor',
    labelKey: 'layout.navSection.monitor',
    items: [
      { key: 'alerts', labelKey: 'layout.nav.alerts', to: '/alerts', icon: Bell },
      { key: 'robot-dashboard', labelKey: 'layout.nav.robotDashboard', to: '/robot-dashboard', icon: Bot },
    ],
  },
  {
    key: 'research',
    labelKey: 'layout.navSection.research',
    items: [
      { key: 'backtest', labelKey: 'layout.nav.backtest', to: '/backtest', icon: BarChart3 },
      { key: 'ipo', labelKey: 'layout.nav.newStocks', to: '/ipo', icon: Rocket },
      { key: 'usage', labelKey: 'layout.nav.usage', to: '/usage', icon: Coins },
      { key: 'workflows', labelKey: 'layout.nav.workflows', to: '/workflows', icon: Workflow },
      { key: 'notepad', labelKey: 'layout.nav.notepad', to: '/notepad', icon: NotepadText },
    ],
  },
  {
    key: 'sanctum',
    labelKey: 'layout.navSection.sanctum',
    items: [
      { key: 'sanctum-seats', labelKey: 'layout.nav.sanctumSeats', to: '/sanctum/seats', icon: Armchair },
      { key: 'sanctum-workbench', labelKey: 'layout.nav.sanctumWorkbench', to: '/sanctum/workbench', icon: NotebookPen },
      { key: 'sanctum-review', labelKey: 'layout.nav.sanctumReview', to: '/sanctum/review', icon: CalendarDays },
      { key: 'sanctum-hub', labelKey: 'layout.nav.sanctumHub', to: '/sanctum/hub', icon: MessageCircle },
    ],
  },
  {
    key: 'system',
    labelKey: 'layout.navSection.system',
    items: [
      { key: 'tools', labelKey: 'layout.nav.tools', to: '/tools', icon: Wrench },
      { key: 'settings', labelKey: 'layout.nav.settings', to: '/settings', icon: Settings2 },
      { key: 'server-files', labelKey: 'layout.nav.serverFiles', to: '/server-files', icon: Server, tag: 'ops' },
      { key: 'trading-platform', labelKey: 'layout.nav.tradingPlatform', to: '/trading-platform', icon: Landmark, tag: 'ops' },
    ],
  },
] as const;

export const ALL_NAV_ITEMS: readonly NavItem[] = NAV_SECTIONS.flatMap((section) => section.items);

/** 移动端底栏常驻 4 项；其余入口通过「更多」抽屉进入，与桌面共用同一份模型。 */
const MOBILE_NAV_KEYS = ['home', 'chat', 'screening', 'portfolio'] as const;

export const MOBILE_NAV_ITEMS: readonly NavItem[] = MOBILE_NAV_KEYS
  .map((key) => ALL_NAV_ITEMS.find((item) => item.key === key))
  .filter((item): item is NavItem => Boolean(item));

export const prefetchNavRoute = (path: string): void => prefetchRoute(path);
