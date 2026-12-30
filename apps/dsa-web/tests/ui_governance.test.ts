import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const srcRoot = join(process.cwd(), 'src');
// 覆盖所有常见原生 HTML 元素：交互控件、文本容器、表格、列表、媒体、标题。
// 组件 prop（如 <Card title=...>）不在该标签集合内，不会被误判。
const nativeTitlePattern =
  /<(button|a|input|textarea|select|div|span|p|td|th|tr|table|li|ul|ol|img|h[1-6]|section|article|label|small|strong|em|i|b|header|footer|nav|aside|figure|figcaption|time|code|pre|blockquote)\b[^>]*\btitle=/;
const inputTerminalPattern = /\binput-terminal\b/;

function collectSourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const fullPath = join(dir, entry);
    const stats = statSync(fullPath);

    if (stats.isDirectory()) {
      return collectSourceFiles(fullPath);
    }

    if (!/\.(ts|tsx)$/.test(fullPath)) {
      return [];
    }

    if (/\.test\.(ts|tsx)$/.test(fullPath)) {
      return [];
    }

    return [fullPath];
  });
}

const sourceFiles = collectSourceFiles(srcRoot);

describe('web UI governance guards', () => {
  it('does not reintroduce native title attributes on common interactive elements', () => {
    const violations = sourceFiles.filter((filePath) => nativeTitlePattern.test(readFileSync(filePath, 'utf8')));
    expect(violations).toEqual([]);
  });

  it('keeps input-terminal out of application source', () => {
    const violations = sourceFiles.filter((filePath) => inputTerminalPattern.test(readFileSync(filePath, 'utf8')));
    expect(violations).toEqual([]);
  });

  it('does not grow hardcoded hex colors outside theme token definitions', () => {
    // 设计令牌唯一来源：index.css / ui-unified.css 的主题定义；其余文件硬编码色值属于存量漂移。
    // 基线（2026-12-19 实测，scripts/audit_ui_tokens.py）：本测试口径（排除 *.test.*）73 处 / 5 文件。
    // Phase 3 已把 491 处迁移到 --palette-* / --ifx-* 令牌（原基线 564 处 / 58 文件）。
    // 剩余构成：数据型分类色 70（stockCategoryHelper 56 + StockCategoryManager 14，随 API/DB 持久化，
    // 且被 `${color}40` 拼接）、3 处注释/Issue 号误匹配（#234 / #528 / #1596）。
    // 只允许下降、不允许增长；迁移存量时同步下调基线。
    const hexPattern = /#[0-9a-fA-F]{3,8}\b/g;
    const allowedFiles = new Set(['index.css', 'ui-unified.css']);
    let total = 0;
    const offenders: string[] = [];
    for (const filePath of sourceFiles) {
      const name = filePath.replace(/\\/g, '/').split('/').pop() ?? '';
      if (allowedFiles.has(name)) continue;
      const hits = readFileSync(filePath, 'utf8').match(hexPattern) ?? [];
      if (hits.length > 0) {
        total += hits.length;
        offenders.push(filePath);
      }
    }
    expect(total, `硬编码 hex 颜色较基线增长（文件数 ${offenders.length}）`).toBeLessThanOrEqual(73);
  });

  it('does not grow arbitrary Tailwind value classes', () => {
    // 任意值 Tailwind 类（text-[..] / w-[..] / p-[..] 等）是设计令牌之外的第二类漂移。
    // 基线（2026-12-19 实测，本测试口径排除 *.test.*）：415 处 / 119 文件
    // （原 547 处 / 133 文件；已收敛 100 处颜色类为 text-muted-foreground / text-login-* 等语义类）。
    // 只允许下降、不允许增长。
    const arbitraryPattern =
      /\b(?:text|p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|gap|w|h|min-w|min-h|max-w|max-h|rounded|leading|tracking|space-[xy]|top|left|right|bottom|inset)-\[[^\]]+\]/g;
    let total = 0;
    const offenders: string[] = [];
    for (const filePath of sourceFiles) {
      const hits = readFileSync(filePath, 'utf8').match(arbitraryPattern) ?? [];
      if (hits.length > 0) {
        total += hits.length;
        offenders.push(filePath);
      }
    }
    expect(total, `任意值 Tailwind 类较基线增长（文件数 ${offenders.length}）`).toBeLessThanOrEqual(415);
  });

  it('does not grow visual-token arbitrary classes (text/rounded/tracking/leading)', () => {
    // 任意值类拆分为「视觉令牌类」与「布局尺寸类」：
    // - 视觉令牌类（text-[..] / rounded-[..] / tracking-[..] / leading-[..]）属于设计规范范畴，必须收敛为令牌；
    // - 布局尺寸类（w-[260px] / min-w-[860px] 等）为组件级布局常量，按规范保留白名单、由上一个用例兜住总量。
    // 基线（2026-12-19 实测，本测试口径）：42 处 / 23 文件（44 处含测试文件）。
    // 只允许下降、不允许增长。
    const visualPattern = /\b(?:text|rounded|tracking|leading)-\[[^\]]+\]/g;
    let total = 0;
    const offenders: string[] = [];
    for (const filePath of sourceFiles) {
      const hits = readFileSync(filePath, 'utf8').match(visualPattern) ?? [];
      if (hits.length > 0) {
        total += hits.length;
        offenders.push(filePath);
      }
    }
    expect(total, `视觉令牌类任意值较基线增长（文件数 ${offenders.length}）`).toBeLessThanOrEqual(42);
  });

  it('defines overridden Tailwind numbered palette variables in index.css as complete CSS colors', () => {
    // Tailwind v4 的 bg-amber-400 等工具类直接生成 background-color: var(--color-amber-400)，
    // 若 :root/.dark 把变量覆盖成裸 HSL 通道（如 "37 92% 50%"），背景/边框会被浏览器判为非法值而变透明
    //（左栏「实时推理中枢」在线/连接中状态圆点因此不可见）。
    const css = readFileSync(join(process.cwd(), 'src', 'index.css'), 'utf8');
    const declarations = Array.from(
      css.matchAll(/^\s*(--color-[a-z]+-\d+)\s*:\s*([^;]+);/gm),
      (match) => ({ name: match[1], value: match[2].trim() }),
    );

    expect(declarations.length).toBeGreaterThan(0);
    for (const { name, value } of declarations) {
      expect(value, `${name} 必须是完整 CSS 颜色，不能写裸 HSL 通道三元组`).not.toMatch(/^\d+(?:\.\d+)?\s+\d/);
    }
  });

  it('does not hand-wrap numbered palette text utilities in hsl(var(...))', () => {
    // 变量为完整颜色后，手写 .text-* { color: hsl(var(--color-*)) } 会变成 hsl(hsl(...)) 非法值，
    // 且非分层规则会覆盖 Tailwind 的 text-*\/透明度 变体。
    const css = readFileSync(join(process.cwd(), 'src', 'index.css'), 'utf8');
    const manualRules = Array.from(css.matchAll(/^\.text-[a-z]+-\d+\s*\{[^}]*\}/gm), (match) => match[0]);
    for (const rule of manualRules) {
      expect(rule).not.toContain('hsl(var(');
    }
  });
});
