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
});
