/**
 * 界面文案抽取脚本（一次性 / 可重复执行）
 *
 * 目标：把 Web 界面里硬编码的展示文案抽离到 `src/i18n/uiTextAuto.ts`，
 * 运行时通过 `uiText('auto.xxx')` 解析，最终统一由「设置 → 文案配置」管理。
 *
 * 抽取范围（只动“会显示出来”的位置，避免误改业务判断用的字符串）：
 * 1. JSX 文本节点（含中文）
 * 2. JSX 表达式容器里直接作为展示值的字符串 / 无插值模板字符串
 * 3. 白名单展示类属性的字符串字面量（label / placeholder / aria-label / title / content 等）
 *
 * 安全约束：
 * - 不处理注释、比较运算、case 分支、对象键等逻辑位置；
 * - 跳过 `src/i18n`、`src/locales`、测试文件；
 * - 文件头出现 `ui-text-ignore-file` 或目标行出现 `ui-text-ignore` 时跳过；
 * - 同一份原文只会生成一个键，重复执行时复用既有键，不会重排历史键。
 *
 * 用法（在 apps/dsa-web 下执行）：
 *   node scripts/extract-ui-text.mjs            # 预览统计，不落盘
 *   node scripts/extract-ui-text.mjs --apply    # 实际改写源码
 */
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

const WEB_ROOT = path.resolve(import.meta.dirname, '..');
const SRC_DIR = path.join(WEB_ROOT, 'src');
const AUTO_FILE = path.join(SRC_DIR, 'i18n', 'uiTextAuto.ts');
const TRANSLATE_MODULE = path.join(SRC_DIR, 'i18n', 'translate');

const APPLY = process.argv.includes('--apply');
const HAN_RE = /\p{Script=Han}/u;
const SKIP_DIR_NAMES = new Set(['i18n', 'locales', 'node_modules']);
const SKIP_FILE_RE = /\.(test|spec)\.(ts|tsx)$|\.d\.ts$/;

/** 展示类属性白名单：只有这些属性的字符串字面量会被抽离。 */
const DISPLAY_ATTRS = new Set([
  'aria-label',
  'aria-description',
  'placeholder',
  'alt',
  'label',
  'title',
  'description',
  'content',
  'emptyTitle',
  'emptyDescription',
  'confirmText',
  'cancelText',
  'loadingText',
  'hint',
  'helperText',
  'subtitle',
  'caption',
]);

const IGNORE_FILE_MARK = 'ui-text-ignore-file';
const IGNORE_LINE_MARK = 'ui-text-ignore';

function toPosix(value) {
  return value.split(path.sep).join('/');
}

function collectFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (SKIP_DIR_NAMES.has(entry.name) || entry.name === '__tests__') continue;
      out.push(...collectFiles(fullPath));
      continue;
    }
    if (!/\.(ts|tsx)$/.test(entry.name) || SKIP_FILE_RE.test(entry.name)) continue;
    out.push(fullPath);
  }
  return out;
}

function sectionOf(file) {
  const relative = toPosix(path.relative(SRC_DIR, file));
  const first = relative.split('/')[0];
  if (!relative.includes('/')) return 'app';
  return first.replace(/[^a-zA-Z0-9-]/g, '-').toLowerCase() || 'app';
}

/** 读取既有 AUTO_ZH，保证重复执行时键稳定。 */
function loadExistingEntries() {
  if (!fs.existsSync(AUTO_FILE)) return { entries: [], maxIndex: new Map() };
  const text = fs.readFileSync(AUTO_FILE, 'utf8');
  const sourceFile = ts.createSourceFile('uiTextAuto.ts', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const entries = [];
  const maxIndex = new Map();
  /** `} as const` / 括号会让 initializer 不是 ObjectLiteralExpression，这里逐层剥掉再判断。 */
  const unwrap = (node) => {
    let current = node;
    while (
      current
      && (ts.isAsExpression(current) || ts.isParenthesizedExpression(current) || ts.isSatisfiesExpression?.(current))
    ) {
      current = current.expression;
    }
    return current;
  };
  const visit = (node) => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.text === 'AUTO_ZH' && node.initializer) {
      const literal = unwrap(node.initializer);
      if (!literal || !ts.isObjectLiteralExpression(literal)) return;
      for (const prop of literal.properties) {
        if (!ts.isPropertyAssignment(prop)) continue;
        const nameNode = prop.name;
        const key = ts.isStringLiteral(nameNode) ? nameNode.text : null;
        const value = ts.isStringLiteral(prop.initializer) ? prop.initializer.text : null;
        if (!key || value === null) continue;
        entries.push([key, value]);
        const match = /^auto\.(.+)\.(\d+)$/.exec(key);
        if (match) {
          const current = maxIndex.get(match[1]) ?? 0;
          maxIndex.set(match[1], Math.max(current, Number(match[2])));
        }
      }
      return;
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return { entries, maxIndex };
}

/** 该字符串节点所在位置是否属于“展示值”。 */
function isDisplayLiteralSite(node) {
  const parent = node.parent;
  if (!parent) return false;
  if (ts.isJsxExpression(parent)) return true;
  if (ts.isConditionalExpression(parent)) return parent.whenTrue === node || parent.whenFalse === node;
  if (ts.isArrayLiteralExpression(parent)) return true;
  if (ts.isParenthesizedExpression(parent)) return isDisplayLiteralSite(parent);
  if (ts.isBinaryExpression(parent)) {
    return (
      parent.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken
      || parent.operatorToken.kind === ts.SyntaxKind.BarBarToken
    );
  }
  if (ts.isCallExpression(parent)) return parent.arguments.includes(node);
  return false;
}

function isStringLike(node) {
  return ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node);
}

function nodeText(node) {
  return ts.isNoSubstitutionTemplateLiteral(node) ? node.text : node.text;
}

const { entries: existingEntries, maxIndex } = loadExistingEntries();
const textToKey = new Map();
for (const [key, value] of existingEntries) {
  if (!textToKey.has(value)) textToKey.set(value, key);
}

const stats = { files: 0, edits: 0, newKeys: 0, skippedFiles: [] };
const fileEdits = [];

function quote(value) {
  return `'${value.replace(/\\/g, '\\\\').replace(/'/g, "\\'")}'`;
}

function keyFor(value, section) {
  const existing = textToKey.get(value);
  if (existing) return existing;
  const next = (maxIndex.get(section) ?? 0) + 1;
  maxIndex.set(section, next);
  const key = `auto.${section}.${next}`;
  textToKey.set(value, key);
  stats.newKeys += 1;
  return key;
}

function lineOf(sourceFile, position) {
  return sourceFile.getLineAndCharacterOfPosition(position).line;
}

function hasIgnoreMarker(sourceFile, lines, position) {
  return (lines[lineOf(sourceFile, position)] ?? '').includes(IGNORE_LINE_MARK);
}

/**
 * 还原 JSX 文本节点的可见内容。
 *
 * 关键：只替换「去掉首尾空白后的内容区间」，首尾空白原样留在源码里，
 * 让 React 按 JSX 规则继续裁剪 —— 这样 `成交 <b>{n}</b> 笔` 这类同一行内
 * 紧邻表达式的空格不会丢，也不会因为重复补空格而变成两个空格。
 * 中间换行按 JSX 规则折叠为一个空格。
 */
function analyzeJsxText(raw) {
  const first = raw.search(/[^ \t\r\n]/);
  if (first < 0) return null;
  const tailMatch = raw.match(/[ \t\r\n]+$/);
  const last = tailMatch ? raw.length - tailMatch[0].length : raw.length;
  const content = raw.slice(first, last);
  const value = content.replace(/[ \t]*\r?\n[ \t]*/g, ' ');
  return { value, start: first, end: last };
}

function processFile(file) {
  const text = fs.readFileSync(file, 'utf8');
  if (text.includes(IGNORE_FILE_MARK)) {
    stats.skippedFiles.push(toPosix(path.relative(WEB_ROOT, file)));
    return;
  }
  const sourceFile = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const lines = text.split(/\r?\n/);
  const section = sectionOf(file);
  const edits = [];

  const record = (start, end, replacement, ignorePosition = start) => {
    if (hasIgnoreMarker(sourceFile, lines, ignorePosition)) return;
    edits.push({ start, end, replacement });
  };

  const handleJsxText = (node) => {
    const raw = node.text;
    if (!raw || !HAN_RE.test(raw)) return;
    if (raw.includes('&')) return;
    const analyzed = analyzeJsxText(raw);
    if (!analyzed) return;
    const { value, start, end } = analyzed;
    if (!value || !HAN_RE.test(value) || value.includes('{') || value.includes('}')) return;
    // 只替换内容区间，前后空白留在源码里（JSX 自己会按规则裁剪），渲染结果与原文一致
    record(node.pos + start, node.pos + end, `{uiText(${quote(keyFor(value, section))})}`, node.getStart(sourceFile));
  };

  const handleExpression = (node) => {
    if (!node) return;
    // 已经是 `uiText('键')` / `t('键')` 的调用，说明该文案早已被抽出，直接跳过，避免二次包裹。
    if (
      ts.isCallExpression(node)
      && ts.isIdentifier(node.expression)
      && (node.expression.text === 'uiText' || node.expression.text === 't')
    ) {
      return;
    }
    if (isStringLike(node)) {
      const raw = nodeText(node);
      const value = raw.trim();
      if (!value || !HAN_RE.test(value) || value.includes('{') || value.includes('}')) return;
      if (!isDisplayLiteralSite(node)) return;
      // 表达式里的字面量首尾空格是有意义的（如 `? ' · 回退' : ''`），用字符串拼接保留，
      // 键值仍用去掉空白的原文，避免出现「带空格 / 不带空格」两份同义键。
      const leading = /^[ \t]/.test(raw) || raw.startsWith('\n');
      const trailing = /[ \t\r\n]$/.test(raw);
      let replacement = `uiText(${quote(keyFor(value, section))})`;
      if (leading && trailing) replacement = `' ' + ${replacement} + ' '`;
      else if (leading) replacement = `' ' + ${replacement}`;
      else if (trailing) replacement = `${replacement} + ' '`;
      record(node.getStart(sourceFile), node.getEnd(), replacement);
      return;
    }
    // 表达式里可能还嵌套 JSX（如 `items.map(...)` 的返回值），要按 JSX 规则继续处理；
    // 其余子树里的字符串只会在“展示位置”命中，比较 / case / 对象键等逻辑位置不会改动。
    ts.forEachChild(node, (child) => {
      if (ts.isJsxElement(child) || ts.isJsxFragment(child) || ts.isJsxSelfClosingElement(child)) {
        walk(child);
        return;
      }
      handleExpression(child);
    });
  };

  const walk = (node) => {
    if (ts.isJsxAttribute(node)) {
      const attrName = node.name.getText(sourceFile);
      const initializer = node.initializer;
      if (DISPLAY_ATTRS.has(attrName) && initializer && !ts.isStringLiteral(initializer)) {
        // `content={cond ? '中文' : ''}` 这类属性值走表达式分支，否则会漏掉属性里的展示文案
        if (ts.isJsxExpression(initializer)) handleExpression(initializer.expression);
        return;
      }
      if (DISPLAY_ATTRS.has(attrName) && initializer && ts.isStringLiteral(initializer)) {
        const value = initializer.text.trim();
        if (value && HAN_RE.test(value) && !value.includes('{') && !value.includes('}')) {
          record(initializer.getStart(sourceFile), initializer.getEnd(), `{uiText(${quote(keyFor(value, section))})}`);
        }
      }
      return;
    }
    if (ts.isJsxText(node)) {
      handleJsxText(node);
      return;
    }
    if (ts.isJsxExpression(node)) {
      handleExpression(node.expression);
      return;
    }
    ts.forEachChild(node, walk);
  };

  walk(sourceFile);
  if (!edits.length) return;

  stats.files += 1;
  stats.edits += edits.length;
  fileEdits.push({ file, sourceFile, text, edits });
}

const files = collectFiles(SRC_DIR).sort();
for (const file of files) processFile(file);

// 应用改写：从后往前替换，避免位置漂移
const changedFiles = [];
for (const { file, sourceFile, text, edits } of fileEdits) {
  let output = text;
  const ordered = [...edits].sort((a, b) => b.start - a.start);

  const alreadyImported = sourceFile.statements.some(
    (statement) =>
      ts.isImportDeclaration(statement)
      && ts.isStringLiteral(statement.moduleSpecifier)
      && statement.moduleSpecifier.text.endsWith('/i18n/translate'),
  );
  if (!alreadyImported) {
    const imports = sourceFile.statements.filter(ts.isImportDeclaration);
    const insertAt = imports.length ? imports[imports.length - 1].getEnd() : 0;
    const specifier = toPosix(path.relative(path.dirname(file), TRANSLATE_MODULE));
    // import 插入也当作一次编辑，和其它替换一起按位置倒序应用，避免前面的替换改变长度后插入点漂移。
    ordered.push({ start: insertAt, end: insertAt, replacement: `\nimport { uiText } from '${specifier}';` });
    ordered.sort((a, b) => b.start - a.start);
  }

  for (const edit of ordered) {
    output = output.slice(0, edit.start) + edit.replacement + output.slice(edit.end);
  }
  changedFiles.push({ file, output });
}

// 生成 AUTO_ZH
const generatedEntries = [...textToKey.entries()].map(([value, key]) => [key, value]);
generatedEntries.sort((a, b) => {
  const aMatch = /^auto\.(.+)\.(\d+)$/.exec(a[0]);
  const bMatch = /^auto\.(.+)\.(\d+)$/.exec(b[0]);
  if (aMatch && bMatch) {
    if (aMatch[1] !== bMatch[1]) return aMatch[1].localeCompare(bMatch[1]);
    return Number(aMatch[2]) - Number(bMatch[2]);
  }
  return a[0].localeCompare(b[0]);
});

const autoSource = `/**
 * 自动抽取的界面文案（由 \`scripts/extract-ui-text.mjs\` 生成，按「原文」去重后追加，请勿手工调整顺序）。
 *
 * - 新增文案只会追加，不会重排已有键，保证历史覆盖值继续命中；
 * - 英文缺失时自动回落中文原文，可在「设置 → 文案配置」中逐条补充翻译；
 * - 想改措辞请直接改对应键的值，或迁移为 \`uiText.ts\` 中的语义键。
 */
export const AUTO_ZH = {
${generatedEntries.map(([key, value]) => `  ${quote(key)}: ${JSON.stringify(value)},`).join('\n')}
} as const;

export type AutoUiTextKey = keyof typeof AUTO_ZH;

/** 英文覆盖：未写到的键自动回落中文，可在「设置 → 文案配置」中补充。 */
export const AUTO_EN: Partial<Record<AutoUiTextKey, string>> = {};
`;

console.log(`扫描文件: ${files.length}`);
console.log(`待改写文件: ${stats.files}`);
console.log(`待改写文案: ${stats.edits}`);
console.log(`新增文案键: ${stats.newKeys}`);
console.log(`文案键总数: ${generatedEntries.length}`);
if (stats.skippedFiles.length) {
  console.log(`显式跳过文件: ${stats.skippedFiles.length}`);
}

if (!APPLY) {
  console.log('\n预览模式，未写入任何文件。执行 `node scripts/extract-ui-text.mjs --apply` 落盘。');
  process.exit(0);
}

for (const { file, output } of changedFiles) {
  fs.writeFileSync(file, output, 'utf8');
}
fs.writeFileSync(AUTO_FILE, autoSource, 'utf8');
console.log(`\n已改写 ${changedFiles.length} 个文件，并更新 ${toPosix(path.relative(WEB_ROOT, AUTO_FILE))}。`);
