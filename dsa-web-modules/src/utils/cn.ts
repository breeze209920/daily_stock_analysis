/**
 * className 合并工具（最小可用实现）
 *
 * 目标路径：apps/dsa-web/src/utils/cn.ts
 * 接入时：若工程已有 cn（clsx + tailwind-merge），删除本文件，保留 import 即可。
 */
export type ClassValue =
  | string
  | number
  | null
  | undefined
  | false
  | ClassValue[]
  | { [key: string]: boolean | undefined };

export function cn(...inputs: ClassValue[]): string {
  const out: string[] = [];
  const walk = (v: ClassValue): void => {
    if (!v && v !== 0) return;
    if (typeof v === 'string' || typeof v === 'number') {
      out.push(String(v));
    } else if (Array.isArray(v)) {
      v.forEach(walk);
    } else if (typeof v === 'object') {
      Object.keys(v).forEach((k) => {
        if (v[k]) out.push(k);
      });
    }
  };
  inputs.forEach(walk);
  return out.join(' ');
}
