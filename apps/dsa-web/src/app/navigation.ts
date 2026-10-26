import type React from 'react';
import {
  BriefcaseBusiness,
  Home,
  MessageSquareQuote,
  NotepadText,
  Search,
  Settings2,
  Wallet,
  Wrench,
} from 'lucide-react';

import type { UiTextKey } from '../i18n/uiText';
import { prefetchRoute } from './pageLoaders';

export interface PrimaryNavItem {
  key: string;
  labelKey: UiTextKey;
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  exact?: boolean;
  badge?: 'completion';
}

export const PRIMARY_NAV_ITEMS: readonly PrimaryNavItem[] = [
  { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
  { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
  { key: 'screening', labelKey: 'layout.nav.screening', to: '/screening', icon: Search },
  { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
  { key: 'sim', labelKey: 'layout.nav.simTrading', to: '/sim', icon: Wallet },
  { key: 'notepad', labelKey: 'layout.nav.notepad', to: '/notepad', icon: NotepadText },
  { key: 'tools', labelKey: 'layout.nav.tools', to: '/tools', icon: Wrench },
  { key: 'settings', labelKey: 'layout.nav.settings', to: '/settings', icon: Settings2 },
] as const;

const MOBILE_NAV_KEYS = new Set(['home', 'chat', 'screening', 'portfolio']);

export const MOBILE_NAV_ITEMS = PRIMARY_NAV_ITEMS.filter((item) => MOBILE_NAV_KEYS.has(item.key));

export const prefetchNavRoute = (path: string): void => prefetchRoute(path);
