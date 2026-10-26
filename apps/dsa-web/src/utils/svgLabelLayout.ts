/**
 * SVG 标签避让：给环形势力图的行业标签找不重叠的落点。
 *
 * 原实现里 9 个行业标签按固定半径偏移摆放，相邻行业的角度只差 11° 左右，
 * 标签宽度却有 60~90px，于是两段文字直接压在一起，看起来就是「重影」。
 * 这里在保持「标签沿半径朝外」这一视觉规则的前提下，依次尝试更远的位置、
 * 垂直方向错位、换边，全部冲突时宁可不画，也不叠字。
 */

export type LabelAnchor = 'start' | 'middle' | 'end';

export interface LabelRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface LabelCandidate {
  id: string;
  /** 首选锚点 */
  x: number;
  y: number;
  anchor: LabelAnchor;
  /** 预估文本盒尺寸（px） */
  width: number;
  height: number;
  /** 节点相对圆心的角度，决定「朝外」方向 */
  angle: number;
  /** 节点半径 */
  radius: number;
}

export interface LabelPlacement {
  x: number;
  y: number;
  anchor: LabelAnchor;
}

const overlaps = (a: LabelRect, b: LabelRect) =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

function rectFor(x: number, y: number, anchor: LabelAnchor, width: number, height: number): LabelRect {
  // 实测 SVG 文字盒比估算值高约 2px，这里四周各留 2px 余量，
  // 避免出现「只擦边 1px」的残留重叠。
  const pad = 2;
  const left = (anchor === 'start' ? x : anchor === 'end' ? x - width : x - width / 2) - pad;
  return {
    left,
    top: y - height * 0.8 - pad,
    right: left + width + pad * 2,
    bottom: y + height * 0.25 + pad,
  };
}

/**
 * @param candidates 按优先级排序（先处理的更容易拿到好位置）
 * @param obstacles 已知障碍（中心文字、分类卡片、节点圆等）
 * @param bounds 画布边界，避免标签被裁掉
 */
export function resolveLabelPlacements(
  candidates: LabelCandidate[],
  obstacles: LabelRect[] = [],
  bounds?: { width: number; height: number },
): Map<string, LabelPlacement> {
  const taken: LabelRect[] = [...obstacles];
  const result = new Map<string, LabelPlacement>();

  for (const candidate of candidates) {
    const { angle } = candidate;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    const outward = Math.abs(cos) >= 0.2;
    const preferredAnchor: LabelAnchor = outward ? (cos >= 0 ? 'start' : 'end') : 'middle';
    // candidate.x/y 已经是「沿半径外推 radius+6」后的首选点，这里只在此基础上继续外推
    const radialSteps = [0, 10, 21];
    const perpSteps = [0, -14, 14, -26, 26];

    let placed: LabelPlacement | null = null;
    const anchorOptions: LabelAnchor[] = [
      preferredAnchor,
      preferredAnchor === 'start' ? 'end' : 'start',
    ];
    outer: for (const distance of radialSteps) {
      for (const perp of perpSteps) {
        for (const anchor of anchorOptions) {
          const baseX = candidate.x + cos * distance;
          const baseY = candidate.y + sin * distance;
          const x = baseX + (outward ? 0 : -sin * perp);
          const y = baseY + (outward ? perp : cos * perp);
          if (bounds) {
            const rect = rectFor(x, y, anchor, candidate.width, candidate.height);
            if (rect.left < 2 || rect.right > bounds.width - 2) continue;
            if (rect.top < 2 || rect.bottom > bounds.height - 2) continue;
          }
          const rect = rectFor(x, y, anchor, candidate.width, candidate.height);
          if (taken.some((other) => overlaps(rect, other))) continue;
          placed = { x, y, anchor };
          taken.push(rect);
          break outer;
        }
      }
    }
    if (placed) result.set(candidate.id, placed);
  }

  return result;
}

/** 粗估一行中文/数字混排文本的宽度：中文按 1em，ASCII 按 0.58em */
export function estimateTextWidth(text: string, fontSize: number): number {
  let width = 0;
  for (const char of text) {
    width += /[\u4e00-\u9fa5]/.test(char) ? fontSize : fontSize * 0.58;
  }
  return Math.ceil(width);
}
