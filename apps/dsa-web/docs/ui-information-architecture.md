# UI Information Architecture

This document defines the ownership boundaries for the web client. New UI work
should extend the owning module instead of mounting a second implementation in
another page.

## Global shell

- `Shell`, `SidebarNav`, and `MobileBottomNav` own persistent navigation.
- `NAV_SECTIONS` and `MOBILE_NAV_ITEMS` are defined only in
  `src/app/navigation.ts`.
- Route-level lazy imports are defined only in `src/app/pageLoaders.ts`.
- Hover/focus prefetch goes through `prefetchRoute`; pages must not create a
  second private import registry.
- `DeferredGlobalWidgets` owns optional global overlays that are not required
  for first paint.

## Home workspace

- `HomePage` is an orchestrator. It owns cross-panel state and navigation
  between home modules, not panel-specific rendering.
- `HomeHeader` owns the command bar and top-level quick actions.
- `HomeSidebarLayout` owns responsive stock-rail placement.
- `HomeSidebarContent` owns composition of the stock list and task surfaces.
- `HomeConsoleToolbar` and `ConsolePanelStack` own console tabs and panel
  visibility.
- Large chart/data helpers live under `components/charts` and
  `components/charts/multiPeriodKLineChartModel.ts`; chart components should
  remain presentation and lifecycle owners.

## Primary pages and tools

- Primary navigation is reserved for repeated daily workflows: home, chat,
  screening, portfolio, simulated trading, tools, and settings.
- Low-frequency pages keep standalone routes for bookmarks and direct links.
- `pages/tools/toolRegistry.tsx` owns the embedded grouping of low-frequency
  pages, including decision signals, playbook, alerts, robot dashboard, new
  stocks, token usage, agent workflows, notepad, and server files.
  `/tools?tool=<key>` is the canonical embedded-tool URL.
- Embedding a page must reuse its existing page component; do not copy business
  logic into `ToolsPage`.

## Trading boundaries

- `/sim` owns simulated accounts, orders, matching, strategies, performance,
  monitoring, and research tools.
- `/portfolio` owns real-position analysis, asset snapshots, and risk context.
- `/sanctum` is a single module with tabs for space reservation, research
  workbench, and online chat; it owns no trading execution.

## Layout system

- `AppPage` owns page width and outer spacing.
- `PageHeader` owns title hierarchy, description width, and page-level actions.
- `SectionCard` owns section headers and responsive action wrapping.
- Use semantic spacing/font tokens before arbitrary pixel values.
- Interactive icon-only controls require an accessible name and the shared
  tooltip system.

## Performance policy

- Production builds omit source maps unless `VITE_BUILD_SOURCEMAP=true`.
- Global optional overlays mount after the route becomes interactive.
- Console interception is disabled in production unless debug mode is
  explicitly requested.
- New large dependencies should be route-, tab-, or interaction-gated. Avoid
  importing chart, markdown, and strategy engines into the app shell.
