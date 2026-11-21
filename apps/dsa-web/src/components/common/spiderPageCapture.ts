import type { SpiderPoint } from './promptSpiderEngine';

const CAPTURE_SELECTOR = [
  'button',
  'a',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'p',
  'li',
  'td',
  'th',
  'label',
  'dt',
  'dd',
  'time',
  'blockquote',
  'figcaption',
  'img[alt]',
  'summary',
  '[title]',
  '[role="button"]',
  '[aria-label]',
  '[data-testid]',
  '[data-code]',
].join(',');

const COLLECTION_SELECTOR = [
  CAPTURE_SELECTOR,
  'span',
  'strong',
  'em',
  'small',
  'code',
  'pre',
  '[role]',
].join(',');

const BLOCKED_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'CANVAS',
  'INPUT',
  'TEXTAREA',
  'SELECT',
  'OPTION',
  'SVG',
  'PATH',
  'IFRAME',
]);

const SENSITIVE_ATTRIBUTE = /(token|secret|password|passwd|auth|cookie|session|license|key)/i;

export interface SpiderPageCaptureElement {
  tag: string;
  domPath?: string;
  role: string | null;
  ariaLabel: string | null;
  testId: string | null;
  id: string | null;
  classNames: string[];
  text: string;
  attributes: Record<string, string>;
  rect: {
    x: number;
    y: number;
    width: number;
    height: number;
  };
}

export interface SpiderPageCapture {
  id: string;
  itemKey?: string;
  capturedAt: string;
  available: boolean;
  reason: string | null;
  point: SpiderPoint;
  pageUrl: string;
  pageTitle: string;
  element: SpiderPageCaptureElement | null;
  viewport: {
    width: number;
    height: number;
    scrollX: number;
    scrollY: number;
  };
}

export interface SpiderPageSnapshot {
  id: string;
  runId?: string;
  capturedAt: string;
  pageUrl: string;
  pageTitle: string;
  items: SpiderPageCapture[];
  itemCount?: number;
  candidateCount: number;
  complete: boolean;
  progress: number;
  segmentIndex: number;
  totalSegments: number;
  scrollX: number;
  scrollY: number;
  documentHeight: number;
  viewportHeight: number;
  round: number;
  coverage?: Record<string, unknown>;
  truncated?: boolean;
  rootsScanned?: number;
}

export interface SpiderPageScan {
  items: SpiderPageCapture[];
  candidateCount: number;
  truncated: boolean;
  rootsScanned: number;
  shadowRoots: number;
  sameOriginFrames: number;
}

const normalizeText = (value: string | null | undefined): string => (
  String(value ?? '').replace(/\s+/g, ' ').trim()
);

const isInsideSpiderOverlay = (element: Element): boolean => (
  Boolean(element.closest('[data-testid="spider-fullscreen"], [data-spider-skip="true"]'))
);

const safeDataAttributes = (element: Element): Record<string, string> => {
  const result: Record<string, string> = {};
  for (const attribute of Array.from(element.attributes)) {
    if (!attribute.name.startsWith('data-')) continue;
    if (attribute.name === 'data-spider-skip') continue;
    if (SENSITIVE_ATTRIBUTE.test(attribute.name)) continue;
    const value = normalizeText(attribute.value);
    if (!value || value.length > 240) continue;
    result[attribute.name] = value;
    if (Object.keys(result).length >= 12) break;
  }
  return result;
};

const elementDomPath = (element: Element): string => {
  const parts: string[] = [];
  let current: Element | null = element;
  while (current && current !== element.ownerDocument.body && parts.length < 8) {
    const tag = current.tagName.toLowerCase();
    const testId = current.getAttribute('data-testid');
    const id = current.id;
    if (id) {
      parts.unshift(`#${id}`);
      break;
    }
    if (testId) {
      parts.unshift(`${tag}[data-testid="${testId}"]`);
      break;
    }
    const parent: Element | null = current.parentElement;
    const siblings = parent
      ? Array.from(parent.children).filter((sibling) => sibling.tagName === current?.tagName)
      : [];
    const index = Math.max(0, siblings.indexOf(current)) + 1;
    parts.unshift(`${tag}:nth-of-type(${index})`);
    current = parent;
  }
  return parts.join(' > ');
};

const directText = (element: Element): string => (
  Array.from(element.childNodes)
    .filter((node) => node.nodeType === 3)
    .map((node) => node.textContent ?? '')
    .join(' ')
);

const toElementInfo = (
  element: Element,
  directTextOnly = false,
): SpiderPageCaptureElement | null => {
  if (BLOCKED_TAGS.has(element.tagName) || isInsideSpiderOverlay(element)) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return null;
  const style = typeof window !== 'undefined' ? window.getComputedStyle(element) : null;
  const opacity = style ? Number.parseFloat(style.opacity) : NaN;
  if (
    style
    && (
      style.display === 'none'
      || style.visibility === 'hidden'
      || (Number.isFinite(opacity) && opacity === 0)
    )
  ) {
    return null;
  }
  const text = normalizeText(
    directTextOnly ? directText(element) : element.textContent,
  ).slice(0, 600)
    || normalizeText(element.getAttribute('alt')).slice(0, 600)
    || normalizeText(element.getAttribute('title')).slice(0, 600);
  const ariaLabel = normalizeText(element.getAttribute('aria-label')).slice(0, 240) || null;
  const testId = element.getAttribute('data-testid');
  if (!text && !ariaLabel && !testId) return null;
  return {
    tag: element.tagName.toLowerCase(),
    domPath: elementDomPath(element),
    role: element.getAttribute('role'),
    ariaLabel,
    testId,
    id: element.id || null,
    classNames: Array.from(element.classList).slice(0, 12),
    text,
    attributes: safeDataAttributes(element),
    rect: {
      x: rect.x,
      y: rect.y,
      width: rect.width,
      height: rect.height,
    },
  };
};

const findCandidateAtPoint = (
  point: SpiderPoint,
  doc: Document,
): Element | null => {
  const stack = typeof doc.elementsFromPoint === 'function'
    ? doc.elementsFromPoint(point.x, point.y)
    : Array.from(doc.querySelectorAll(CAPTURE_SELECTOR));
  const candidates = stack
    .filter((element) => !isInsideSpiderOverlay(element))
    .filter((element) => element !== doc.body && element !== doc.documentElement)
    .map((element) => (
      element.matches(CAPTURE_SELECTOR) ? element : element.closest(CAPTURE_SELECTOR)
    ))
    .filter((element): element is Element => Boolean(element));
  for (const element of candidates) {
    if (toElementInfo(element)) return element;
  }
  return null;
};

export function capturePageContentAt(
  point: SpiderPoint,
  doc: Document = document,
): SpiderPageCapture {
  const timestamp = Date.now();
  const candidate = findCandidateAtPoint(point, doc);
  const element = candidate ? toElementInfo(candidate) : null;
  const itemKey = element?.domPath
    ? `document::${element.domPath}`
    : `document::point:${Math.round(point.x)}:${Math.round(point.y)}`;
  return {
    id: `capture-${timestamp}-${Math.round(point.x)}-${Math.round(point.y)}`,
    itemKey,
    capturedAt: new Date(timestamp).toISOString(),
    available: Boolean(element),
    reason: element ? null : 'no-visible-page-content',
    point: { x: point.x, y: point.y },
    pageUrl: doc.location?.href ?? '',
    pageTitle: doc.title ?? '',
    element,
    viewport: {
      width: typeof window !== 'undefined' ? window.innerWidth : doc.documentElement.clientWidth,
      height: typeof window !== 'undefined' ? window.innerHeight : doc.documentElement.clientHeight,
      scrollX: typeof window !== 'undefined' ? window.scrollX : 0,
      scrollY: typeof window !== 'undefined' ? window.scrollY : 0,
    },
  };
}

/**
 * Visible DOM points used as autonomous capture targets across the whole page.
 * The list is bounded so scanning does not compete with the 60fps render loop.
 */
export function collectVisiblePageCapturePoints(
  doc: Document = document,
  limit = 18,
): SpiderPoint[] {
  const viewportWidth = typeof window !== 'undefined' ? window.innerWidth : doc.documentElement.clientWidth;
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : doc.documentElement.clientHeight;
  const points: SpiderPoint[] = [];
  const seen = new Set<string>();
  for (const element of Array.from(doc.querySelectorAll(CAPTURE_SELECTOR))) {
    const info = toElementInfo(element);
    if (!info) continue;
    const { rect } = info;
    if (
      rect.width > viewportWidth * 0.96
      || rect.height > viewportHeight * 0.72
      || rect.x + rect.width < 0
      || rect.y + rect.height < 0
      || rect.x > viewportWidth
      || rect.y > viewportHeight
    ) {
      continue;
    }
    const point = {
      x: rect.x + rect.width * 0.5,
      y: rect.y + rect.height * 0.5,
    };
    const key = `${Math.round(point.x / 24)}:${Math.round(point.y / 24)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    points.push(point);
    if (points.length >= limit) break;
  }
  return points;
}

interface CaptureRoot {
  root: Document | ShadowRoot;
  key: string;
  kind: 'document' | 'shadow' | 'iframe';
}

const collectSearchRoots = (doc: Document): CaptureRoot[] => {
  const roots: CaptureRoot[] = [{ root: doc, key: 'document', kind: 'document' }];
  const seen = new Set<Document | ShadowRoot>([doc]);
  const queue: CaptureRoot[] = [...roots];
  while (queue.length) {
    const current = queue.shift();
    if (!current) continue;
    for (const element of Array.from(current.root.querySelectorAll<HTMLElement>('*'))) {
      if (isInsideSpiderOverlay(element)) continue;
      if (element.shadowRoot && !seen.has(element.shadowRoot)) {
        seen.add(element.shadowRoot);
        const rootKey = `${current.key}>shadow:${element.tagName.toLowerCase()}:${roots.length}`;
        const entry: CaptureRoot = { root: element.shadowRoot, key: rootKey, kind: 'shadow' };
        roots.push(entry);
        queue.push(entry);
      }
      if (element instanceof HTMLIFrameElement) {
        try {
          const frameDocument = element.contentDocument;
          if (frameDocument && !seen.has(frameDocument)) {
            seen.add(frameDocument);
            const rootKey = `${current.key}>iframe:${element.src || roots.length}`;
            const entry: CaptureRoot = { root: frameDocument, key: rootKey, kind: 'iframe' };
            roots.push(entry);
            queue.push(entry);
          }
        } catch {
          // Cross-origin frames remain outside the readable page boundary.
        }
      }
    }
  }
  return roots;
};

/**
 * 可切片执行的全页扫描器：每次 runBatch 只处理有限节点/时间预算，
 * 由渲染循环在帧间推进。避免 2 万节点一次性 getBoundingClientRect +
 * getComputedStyle 造成整页掉帧。
 */
export class SpiderPageContentScanner {
  private readonly doc: Document;
  private readonly limit: number;
  private readonly roots: CaptureRoot[];
  private readonly captures: SpiderPageCapture[] = [];
  private readonly seen = new Set<string>();
  private rootIndex = 0;
  private rootKey = '';
  private elements: Element[] = [];
  private elementIndex = 0;
  private candidateCount = 0;
  private truncated = false;
  private finished = false;

  constructor(doc: Document = document, limit = 20000) {
    this.doc = doc;
    this.limit = Math.max(1, limit);
    this.roots = collectSearchRoots(doc);
  }

  get done(): boolean {
    return this.finished;
  }

  runBatch(budgetMs = 6, maxNodes = 800): boolean {
    const clock = typeof performance !== 'undefined' ? performance.now() : Date.now();
    const deadline = clock + Math.max(0, budgetMs);
    let processed = 0;
    while (!this.finished) {
      if (this.elementIndex >= this.elements.length) {
        if (this.rootIndex >= this.roots.length) {
          this.finished = true;
          break;
        }
        const root = this.roots[this.rootIndex];
        this.rootIndex += 1;
        this.rootKey = root.key;
        this.elements = Array.from(root.root.querySelectorAll(COLLECTION_SELECTOR));
        this.elementIndex = 0;
        continue;
      }
      const element = this.elements[this.elementIndex];
      this.elementIndex += 1;
      processed += 1;
      this.candidateCount += 1;
      if (!isInsideSpiderOverlay(element)) {
        const info = toElementInfo(element, true);
        if (info) {
          const localKey = info.domPath
            || `${info.tag}:${info.testId ?? info.id ?? info.ariaLabel ?? info.text}`;
          const key = `${this.rootKey}::${localKey}`;
          if (!this.seen.has(key)) {
            this.seen.add(key);
            const point = {
              x: info.rect.x + info.rect.width * 0.5,
              y: info.rect.y + info.rect.height * 0.5,
            };
            this.captures.push({
              id: `page-${this.captures.length}-${Math.round(point.x)}-${Math.round(point.y)}`,
              itemKey: key,
              capturedAt: new Date().toISOString(),
              available: true,
              reason: null,
              point,
              pageUrl: this.doc.location?.href ?? '',
              pageTitle: this.doc.title ?? '',
              element: info,
              viewport: {
                width: typeof window !== 'undefined' ? window.innerWidth : this.doc.documentElement.clientWidth,
                height: typeof window !== 'undefined' ? window.innerHeight : this.doc.documentElement.clientHeight,
                scrollX: typeof window !== 'undefined' ? window.scrollX : 0,
                scrollY: typeof window !== 'undefined' ? window.scrollY : 0,
              },
            });
            if (this.captures.length >= this.limit) {
              this.truncated = true;
              this.finished = true;
              break;
            }
          }
        }
      }
      if (processed >= maxNodes) break;
      if (processed % 64 === 0) {
        const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
        if (now >= deadline) break;
      }
    }
    return this.finished;
  }

  result(): SpiderPageScan {
    return {
      items: this.captures,
      candidateCount: this.candidateCount,
      truncated: this.truncated,
      rootsScanned: this.roots.length,
      shadowRoots: this.roots.filter((root) => root.kind === 'shadow').length,
      sameOriginFrames: this.roots.filter((root) => root.kind === 'iframe').length,
    };
  }
}

/**
 * Complete, bounded semantic scan used by the automatic traversal loop.
 * Off-screen nodes remain addressable because their document state is read
 * directly; auto-scroll only exists to trigger lazy content and expose it in
 * the visual traversal.
 */
export function scanPageContent(
  doc: Document = document,
  limit = 20000,
): SpiderPageScan {
  const scanner = new SpiderPageContentScanner(doc, limit);
  while (!scanner.runBatch(Number.POSITIVE_INFINITY, Number.POSITIVE_INFINITY)) {
    // 同步调用时一次跑完，保持既有调用方语义不变。
  }
  return scanner.result();
}

export function collectPageContentCaptures(
  doc: Document = document,
  limit = 20000,
): SpiderPageCapture[] {
  return scanPageContent(doc, limit).items;
}

export function spiderPageContentSignature(items: SpiderPageCapture[]): string {
  let hash = 2166136261;
  const payload = items
    .map((item) => item.itemKey || item.id)
    .sort()
    .join('\n');
  for (let index = 0; index < payload.length; index += 1) {
    hash ^= payload.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `${items.length}:${(hash >>> 0).toString(16)}`;
}

export function createSpiderPageSnapshot(input: {
  doc?: Document;
  items: SpiderPageCapture[];
  candidateCount: number;
  complete: boolean;
  progress: number;
  segmentIndex: number;
  totalSegments: number;
  round: number;
  runId?: string;
  itemCount?: number;
  coverage?: Record<string, unknown>;
  truncated?: boolean;
  rootsScanned?: number;
}): SpiderPageSnapshot {
  const doc = input.doc ?? document;
  const scrollingElement = doc.scrollingElement;
  const timestamp = Date.now();
  return {
    id: `snapshot-${timestamp}-${input.round}-${input.segmentIndex}`,
    runId: input.runId || `snapshot-${timestamp}-${input.round}`,
    capturedAt: new Date(timestamp).toISOString(),
    pageUrl: doc.location?.href ?? '',
    pageTitle: doc.title ?? '',
    items: input.items,
    itemCount: input.itemCount ?? input.items.length,
    candidateCount: input.candidateCount,
    complete: input.complete,
    progress: input.progress,
    segmentIndex: input.segmentIndex,
    totalSegments: input.totalSegments,
    scrollX: typeof window !== 'undefined' ? window.scrollX : 0,
    scrollY: typeof window !== 'undefined' ? window.scrollY : 0,
    documentHeight: Math.max(
      scrollingElement?.scrollHeight ?? 0,
      doc.body?.scrollHeight ?? 0,
    ),
    viewportHeight: typeof window !== 'undefined' ? window.innerHeight : 0,
    round: input.round,
    coverage: input.coverage ?? {},
    truncated: Boolean(input.truncated),
    rootsScanned: input.rootsScanned ?? 0,
  };
}
