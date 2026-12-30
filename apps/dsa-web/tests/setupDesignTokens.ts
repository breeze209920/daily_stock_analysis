import { readFileSync } from 'node:fs';
import { join } from 'node:path';

/**
 * 测试环境色板注入（仅 vitest，位于 src 之外，不参与应用 tsconfig）。
 *
 * jsdom 不加载 index.css（顶部 Tailwind 指令会让 CSS 解析中断），这里只把色板令牌
 * 注入 :root，让 src/theme/tokens.ts 的 palette() 在测试里也能解析出真实色值。
 * 唯一真源仍是 src/index.css，本文件不复制任何 hex。
 */
function installPaletteTokensForTests(): void {
  try {
    const css = readFileSync(join(process.cwd(), 'src', 'index.css'), 'utf8');
    const declarations = css.match(/--palette-[a-z0-9-]+:\s*#[0-9a-fA-F]{3,8};/g);
    if (!declarations || declarations.length === 0) return;
    const style = document.createElement('style');
    style.setAttribute('data-test-design-tokens', 'palette');
    style.textContent = `:root { ${declarations.join(' ')} }`;
    document.head.appendChild(style);
  } catch {
    // 读不到色板时保持静默：测试环境无样式表，palette() 按空值降级
  }
}

installPaletteTokensForTests();
