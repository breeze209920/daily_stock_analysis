export type SpiderTraversalPhase = 'scanning' | 'settling' | 'complete' | 'limited';

export interface SpiderTraversalCoverage {
  phase: SpiderTraversalPhase;
  visitedSegments: number;
  totalSegments: number;
  windowSegments: number;
  horizontalSegments: number;
  scrollContainers: number;
  shadowRoots: number;
  sameOriginFrames: number;
  stablePasses: number;
  truncated: boolean;
}

export interface SpiderTraversalPosition {
  index: number;
  total: number;
  progress: number;
  complete: boolean;
  phase: SpiderTraversalPhase;
  scrollX: number;
  scrollY: number;
  documentHeight: number;
  viewportHeight: number;
  coverage: SpiderTraversalCoverage;
}

interface ScrollTarget {
  key: string;
  kind: 'window' | 'element';
  element?: HTMLElement;
  top: number;
  left: number;
}

interface SearchRoot {
  root: Document | ShadowRoot;
  key: string;
}

const OVERLAP_RATIO = 0.62;
const MIN_STEP_PX = 140;
const MAX_TARGETS = 20000;
const MAX_CONTAINERS = 400;
const REQUIRED_STABLE_PASSES = 2;

const clamp = (value: number, minimum: number, maximum: number): number => (
  Math.min(maximum, Math.max(minimum, value))
);

const isSpiderOverlay = (element: Element): boolean => (
  Boolean(element.closest('[data-testid="spider-fullscreen"], [data-spider-skip="true"]'))
);

const isScrollable = (element: HTMLElement, style: CSSStyleDeclaration): boolean => {
  const overflowY = /(auto|scroll|overlay)/.test(style.overflowY);
  const overflowX = /(auto|scroll|overlay)/.test(style.overflowX);
  return (
    (overflowY && element.scrollHeight > element.clientHeight + 2)
    || (overflowX && element.scrollWidth > element.clientWidth + 2)
  );
};

/**
 * Exhaustive, resumable traversal of the document and every readable nested
 * scroll region. It covers both axes, re-plans after lazy rendering, and only
 * reports 100% after the target plan and semantic content remain stable.
 */
export class SpiderAutoTraversal {
  private readonly doc: Document;
  private readonly view: Window;
  private readonly originalWindow: { x: number; y: number };
  private readonly originalElements = new Map<HTMLElement, { top: number; left: number }>();
  private readonly elementIds = new WeakMap<HTMLElement, number>();
  private readonly seenTargets = new Set<string>();
  private readonly seenRoots = new Set<Document | ShadowRoot>();
  private steps: ScrollTarget[] = [];
  private index = 0;
  private nextAt = 0;
  private dwellMs = 420;
  private started = false;
  private complete = false;
  private limited = false;
  private settling = false;
  private readyForScan = false;
  private stablePasses = 0;
  private lastContentSignature = '';
  private nextElementId = 1;
  private windowSegments = 0;
  private horizontalSegments = 0;
  private shadowRoots = 0;
  private sameOriginFrames = 0;

  constructor(doc: Document = document, view: Window = window) {
    this.doc = doc;
    this.view = view;
    this.originalWindow = {
      x: Number(this.view.scrollX) || 0,
      y: Number(this.view.scrollY) || 0,
    };
    this.refreshPlan();
  }

  begin(now = performance.now()): void {
    this.started = true;
    this.index = 0;
    this.complete = false;
    this.limited = false;
    this.settling = false;
    this.readyForScan = false;
    this.stablePasses = 0;
    this.lastContentSignature = '';
    this.refreshPlan();
    this.applyTarget(0);
    this.nextAt = now + this.dwellMs;
  }

  setCrawlSpeed(speed: number): void {
    this.dwellMs = Math.round(clamp(720 - speed * 3.2, 220, 900));
  }

  /**
   * The render loop supplies a hash/string describing the semantic content
   * captured in the current viewport. Completion waits for two unchanged
   * settling passes so asynchronously rendered content cannot be skipped.
   */
  observeContent(signature: string): void {
    if (this.complete || this.limited) return;
    if (!this.settling) {
      this.stablePasses = 0;
      this.lastContentSignature = signature;
      return;
    }
    if (signature && signature === this.lastContentSignature) {
      this.stablePasses += 1;
    } else {
      this.stablePasses = 0;
      this.lastContentSignature = signature;
    }
  }

  consume(now: number): SpiderTraversalPosition | null {
    if (!this.started || this.complete || this.limited || now < this.nextAt) return null;
    this.readyForScan = true;
    this.nextAt = Number.POSITIVE_INFINITY;
    return this.position(false);
  }

  /**
   * Called after the current viewport has been scanned and persisted. Only
   * then does traversal move to another viewport or settle to completion.
   */
  advance(now: number, contentSignature = ''): SpiderTraversalPosition | null {
    if (!this.readyForScan || this.complete || this.limited) return null;
    this.readyForScan = false;
    this.observeContent(contentSignature);
    if (this.steps[this.index]) this.index += 1;
    this.refreshPlan();

    if (this.index >= this.steps.length) {
      this.settling = true;
      if (this.stablePasses >= REQUIRED_STABLE_PASSES) {
        this.complete = true;
        this.nextAt = now + this.dwellMs;
        return this.position(true);
      }
      this.nextAt = now + this.dwellMs;
      return this.position(false);
    }

    if (this.settling) {
      this.settling = false;
      this.stablePasses = 0;
    }
    this.applyTarget(this.index);
    this.nextAt = now + this.dwellMs;
    return this.position(false);
  }

  position(complete = this.complete): SpiderTraversalPosition {
    const scrollingElement = this.doc.scrollingElement;
    const total = Math.max(1, this.steps.length);
    const visited = Math.min(this.index, total);
    const phase: SpiderTraversalPhase = complete
      ? 'complete'
      : this.limited
        ? 'limited'
        : this.settling
          ? 'settling'
          : 'scanning';
    return {
      index: Math.min(this.index, Math.max(0, total - 1)),
      total,
      progress: complete ? 1 : Math.min(0.96, visited / total),
      complete,
      phase,
      scrollX: Number(this.view.scrollX) || scrollingElement?.scrollLeft || 0,
      scrollY: Number(this.view.scrollY) || scrollingElement?.scrollTop || 0,
      documentHeight: Math.max(
        scrollingElement?.scrollHeight ?? 0,
        this.doc.documentElement?.scrollHeight ?? 0,
        this.doc.body?.scrollHeight ?? 0,
        this.view.innerHeight,
      ),
      viewportHeight: this.view.innerHeight,
      coverage: {
        phase,
        visitedSegments: visited,
        totalSegments: this.steps.length,
        windowSegments: this.windowSegments,
        horizontalSegments: this.horizontalSegments,
        scrollContainers: this.originalElements.size,
        shadowRoots: this.shadowRoots,
        sameOriginFrames: this.sameOriginFrames,
        stablePasses: this.stablePasses,
        truncated: this.limited,
      },
    };
  }

  isComplete(): boolean {
    return this.complete;
  }

  restore(): void {
    try {
      this.view.scrollTo({
        left: this.originalWindow.x,
        top: this.originalWindow.y,
        behavior: 'auto',
      });
    } catch {
      // Scrolling can be unavailable in restricted or detached documents.
    }
    for (const [element, original] of this.originalElements) {
      try {
        element.scrollTo({ top: original.top, left: original.left, behavior: 'auto' });
      } catch {
        try {
          element.scrollTop = original.top;
          element.scrollLeft = original.left;
        } catch {
          // Ignore detached scroll containers.
        }
      }
    }
  }

  private refreshPlan(): void {
    const before = this.steps.length;
    this.planWindow();
    const roots = this.collectSearchRoots();
    for (const searchRoot of roots) {
      this.planContainers(searchRoot.root);
      if (this.steps.length >= MAX_TARGETS) {
        this.limited = true;
        break;
      }
    }
    if (this.steps.length > before) {
      this.settling = false;
      this.stablePasses = 0;
    }
  }

  private addTarget(target: ScrollTarget): void {
    if (this.seenTargets.has(target.key) || this.steps.length >= MAX_TARGETS) {
      if (this.steps.length >= MAX_TARGETS) this.limited = true;
      return;
    }
    this.seenTargets.add(target.key);
    this.steps.push(target);
  }

  private planWindow(): void {
    const scrollingElement = this.doc.scrollingElement ?? this.doc.documentElement;
    const viewportHeight = Math.max(1, this.view.innerHeight);
    const viewportWidth = Math.max(1, this.view.innerWidth);
    const maxScrollY = Math.max(0, scrollingElement.scrollHeight - viewportHeight);
    const maxScrollX = Math.max(0, scrollingElement.scrollWidth - viewportWidth);
    const stepY = Math.max(MIN_STEP_PX, Math.round(viewportHeight * OVERLAP_RATIO));
    const stepX = Math.max(MIN_STEP_PX, Math.round(viewportWidth * OVERLAP_RATIO));
    const ys = this.axisPositions(maxScrollY, stepY);
    const xs = this.axisPositions(maxScrollX, stepX);
    this.windowSegments = xs.length * ys.length;
    this.horizontalSegments += Math.max(0, xs.length - 1);
    for (const top of ys) {
      for (const left of xs) {
        this.addTarget({
          key: `window:${left}:${top}`,
          kind: 'window',
          top,
          left,
        });
      }
    }
  }

  private axisPositions(maxScroll: number, step: number): number[] {
    if (maxScroll <= 1) return [0];
    const positions: number[] = [0];
    for (let value = step; value < maxScroll; value += step) positions.push(value);
    if (positions.at(-1) !== maxScroll) positions.push(maxScroll);
    return positions;
  }

  private collectSearchRoots(): SearchRoot[] {
    const roots: SearchRoot[] = [{ root: this.doc, key: 'document' }];
    this.seenRoots.clear();
    this.seenRoots.add(this.doc);
    this.shadowRoots = 0;
    this.sameOriginFrames = 0;
    const queue: SearchRoot[] = [...roots];
    while (queue.length) {
      const current = queue.shift();
      if (!current) continue;
      for (const element of Array.from(current.root.querySelectorAll<HTMLElement>('*'))) {
        if (isSpiderOverlay(element)) continue;
        if (element.shadowRoot && !this.seenRoots.has(element.shadowRoot)) {
          this.seenRoots.add(element.shadowRoot);
          this.shadowRoots += 1;
          const entry = {
            root: element.shadowRoot,
            key: `${current.key}>shadow:${this.elementId(element)}`,
          };
          roots.push(entry);
          queue.push(entry);
        }
        if (element instanceof HTMLIFrameElement) {
          try {
            const frameDocument = element.contentDocument;
            if (frameDocument && !this.seenRoots.has(frameDocument)) {
              this.seenRoots.add(frameDocument);
              this.sameOriginFrames += 1;
              const entry = {
                root: frameDocument,
                key: `${current.key}>iframe:${this.elementId(element)}`,
              };
              roots.push(entry);
              queue.push(entry);
            }
          } catch {
            // Cross-origin frames are outside the browser-readable boundary.
          }
        }
      }
    }
    return roots;
  }

  private planContainers(root: Document | ShadowRoot): void {
    if (this.originalElements.size >= MAX_CONTAINERS) return;
    const candidates = Array.from(
      root.querySelectorAll<HTMLElement>('main, section, article, aside, div, ul, ol, table'),
    );
    for (const element of candidates) {
      if (this.originalElements.size >= MAX_CONTAINERS) break;
      if (isSpiderOverlay(element)) continue;
      const style = this.view.getComputedStyle(element);
      if (!isScrollable(element, style)) continue;
      if (!this.originalElements.has(element)) {
        this.originalElements.set(element, {
          top: element.scrollTop,
          left: element.scrollLeft,
        });
      }
      const id = this.elementId(element);
      const maxY = Math.max(0, element.scrollHeight - element.clientHeight);
      const maxX = Math.max(0, element.scrollWidth - element.clientWidth);
      const stepY = Math.max(MIN_STEP_PX, Math.round(element.clientHeight * OVERLAP_RATIO));
      const stepX = Math.max(MIN_STEP_PX, Math.round(element.clientWidth * OVERLAP_RATIO));
      const ys = this.axisPositions(maxY, stepY);
      const xs = this.axisPositions(maxX, stepX);
      this.horizontalSegments += Math.max(0, xs.length - 1);
      for (const top of ys) {
        for (const left of xs) {
          this.addTarget({
            key: `element:${id}:${left}:${top}`,
            kind: 'element',
            element,
            top,
            left,
          });
          if (this.steps.length >= MAX_TARGETS) return;
        }
      }
    }
  }

  private elementId(element: Element): number {
    const htmlElement = element as HTMLElement;
    const existing = this.elementIds.get(htmlElement);
    if (existing) return existing;
    const id = this.nextElementId;
    this.nextElementId += 1;
    this.elementIds.set(htmlElement, id);
    return id;
  }

  private applyTarget(index: number): void {
    const target = this.steps[index];
    if (!target) return;
    try {
      if (target.kind === 'window') {
        this.view.scrollTo({ top: target.top, left: target.left, behavior: 'auto' });
        return;
      }
      const element = target.element;
      if (!element) return;
      try {
        element.scrollIntoView({ block: 'center', inline: 'center', behavior: 'auto' });
      } catch {
        // Older browsers can omit the options bag.
      }
      element.scrollTo({ top: target.top, left: target.left, behavior: 'auto' });
    } catch {
      if (target.kind === 'window') {
        const scrollingElement = this.doc.scrollingElement;
        if (scrollingElement) {
          scrollingElement.scrollTop = target.top;
          scrollingElement.scrollLeft = target.left;
        }
      } else if (target.element) {
        target.element.scrollTop = target.top;
        target.element.scrollLeft = target.left;
      }
    }
  }
}
