import type React from 'react';
import {
  Armchair,
  BriefcaseBusiness,
  Home,
  MessageSquareQuote,
  Search,
  Settings2,
  Wallet,
  Wrench,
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
  key: 'market' | 'trading' | 'sanctum' | 'system';
  labelKey: UiTextKey;
  items: readonly NavItem[];
}

/**
 * 单一导航真源：4 个业务域 + 域内二级入口。
 *
 * 所有 path 保持不变（与 `PAGE_LOADERS` / 路由表一一对应），只调整分组与呈现，
 * 避免书签、深链和外部跳转失效。低频模块（决策信号、操盘手册、告警、机器人看板、
 * 新股识别、回测、用量、深度工作流、记事本、服务器目录）统一收敛到 `工具` 域，
 * 由 `pages/tools/toolRegistry.tsx` 提供内嵌入口。新增页面必须先在这里或工具清单里登记，
 * `__tests__/navigation.test.ts` 会拦截「有路由但无入口」的孤儿页。
 */
export const NAV_SECTIONS: readonly NavSection[] = [
  {
    key: 'market',
    labelKey: 'layout.navSection.market',
    items: [
      { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
      { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
      { key: 'screening', labelKey: 'layout.nav.screening', to: '/screening', icon: Search },
    ],
  },
  {
    key: 'trading',
    labelKey: 'layout.navSection.trading',
    items: [
      { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
      { key: 'sim', labelKey: 'layout.nav.simTrading', to: '/sim', icon: Wallet },
    ],
  },
  {
    key: 'sanctum',
    labelKey: 'layout.navSection.sanctum',
    items: [
      { key: 'sanctum', labelKey: 'layout.nav.sanctum', to: '/sanctum', icon: Armchair },
    ],
  },
  {
    key: 'system',
    labelKey: 'layout.navSection.system',
    items: [
      { key: 'tools', labelKey: 'layout.nav.tools', to: '/tools', icon: Wrench },
      { key: 'settings', labelKey: 'layout.nav.settings', to: '/settings', icon: Settings2 },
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
