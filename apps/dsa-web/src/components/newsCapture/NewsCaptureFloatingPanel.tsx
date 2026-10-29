import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ClipboardPaste,
  Copy,
  ExternalLink,
  Link2,
  Loader2,
  MonitorDown,
  Trash2,
  X,
} from 'lucide-react';
import {
  newsCaptureApi,
  type NewsCaptureItem,
  type NewsCaptureStock,
  type NewsCaptureStructured,
} from '../../api/newsCapture';
import { useNewsCaptureStore } from '../../stores/newsCaptureStore';
import { useStockPoolStore } from '../../stores';
import { notification, Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

const formatBytes = (value: number | null | undefined): string => {
  if (!value || value <= 0) return '--';
  if (value < 1024) return `${value}B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)}KB`;
  return `${(value / 1048576).toFixed(2)}MB`;
};

const formatTime = (iso: string | null | undefined): string => {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const OCR_STATUS_TEXT: Record<string, string> = {
  ok: '已提取文字',
  empty: '图中未识别到文字',
  unavailable: '文字提取不可用（未配置视觉模型）',
  failed: '文字提取失败，可稍后重试',
  none: '尚无截图',
};

/**
 * 股票资讯速记 · 全局悬浮面板。
 *
 * 交互形态：挂在应用外壳上、跨路由常驻；导航栏「模拟盘」后一键唤起，或按
 * Ctrl/Cmd+Shift+S 随时开关，不跳转页面。
 *
 * 一次记录留三样东西：网页原始结构化数据、压缩后的截图、截图文字。
 */
export const NewsCaptureFloatingPanel: React.FC = () => {
  const open = useNewsCaptureStore((state) => state.open);
  const setOpen = useNewsCaptureStore((state) => state.setOpen);
  const toggle = useNewsCaptureStore((state) => state.toggle);

  const [items, setItems] = useState<NewsCaptureItem[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [url, setUrl] = useState('');
  const [title, setTitle] = useState('');
  const [note, setNote] = useState('');
  const [tags, setTags] = useState('');
  const [structured, setStructured] = useState<NewsCaptureStructured | null>(null);
  const [shot, setShot] = useState<{ blob: Blob; preview: string } | null>(null);
  const [pending, setPending] = useState<'fetch' | 'shot' | 'save' | 'ocr' | null>(null);
  const [keyword, setKeyword] = useState('');
  const [notice, setNotice] = useState<string>('');
  const previewRef = useRef<string>('');

  const resetForm = useCallback(() => {
    setActiveId(null);
    setUrl('');
    setTitle('');
    setNote('');
    setTags('');
    setStructured(null);
    setShot((prev) => {
      if (prev?.preview) window.URL.revokeObjectURL(prev.preview);
      return null;
    });
  }, []);

  const loadList = useCallback(async (search = '') => {
    try {
      const list = await newsCaptureApi.list({ limit: 50, keyword: search });
      setItems(list);
    } catch (err) {
      setNotice(`读取列表失败：${err instanceof Error ? err.message : String(err)}`);
    }
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    void loadList(keyword);
    return undefined;
  }, [open, keyword, loadList]);

  // 全局快捷键：不切窗口即可唤起/收起
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 's') {
        event.preventDefault();
        toggle();
      }
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [toggle, setOpen]);

  useEffect(() => () => {
    if (previewRef.current) window.URL.revokeObjectURL(previewRef.current);
  }, []);

  const acceptBlob = useCallback((blob: Blob) => {
    if (previewRef.current) window.URL.revokeObjectURL(previewRef.current);
    const preview = window.URL.createObjectURL(blob);
    previewRef.current = preview;
    setShot({ blob, preview });
    setNotice('');
  }, []);

  // 面板打开时，粘贴板里的截图直接收下（复制图表/资讯最常用）
  useEffect(() => {
    if (!open) return undefined;
    const onPaste = (event: ClipboardEvent) => {
      const files = Array.from(event.clipboardData?.files ?? []);
      const image = files.find((file) => file.type.startsWith('image/'));
      if (image) {
        event.preventDefault();
        acceptBlob(image);
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [open, acceptBlob]);

  const captureScreen = useCallback(async () => {
    setPending('shot');
    try {
      const media = navigator.mediaDevices;
      if (!media?.getDisplayMedia) {
        throw new Error('当前环境不支持屏幕捕捉，请改用「选择图片」或直接粘贴截图');
      }
      const stream = await media.getDisplayMedia({ video: true });
      const video = document.createElement('video');
      video.srcObject = stream;
      video.muted = true;
      await video.play();
      await new Promise((resolve) => window.setTimeout(resolve, 150));
      const canvas = document.createElement('canvas');
      canvas.width = video.videoWidth || 1280;
      canvas.height = video.videoHeight || 720;
      canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height);
      stream.getTracks().forEach((track) => track.stop());
      const blob = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob((value) => resolve(value), 'image/webp', 0.92),
      );
      if (!blob) throw new Error('截图编码失败');
      acceptBlob(blob);
    } catch (err) {
      setNotice(`截图失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setPending(null);
    }
  }, [acceptBlob]);

  const fetchPage = useCallback(async () => {
    if (!url.trim()) return;
    setPending('fetch');
    setNotice('');
    try {
      const data = await newsCaptureApi.fetchPage(url.trim());
      setStructured(data);
      if (data.title) setTitle((prev) => prev || String(data.title));
      if (data.site_name) setTags((prev) => prev || String(data.site_name));
    } catch (err) {
      setNotice(`抓取失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setPending(null);
    }
  }, [url]);

  const save = useCallback(async () => {
    if (!title.trim() && !url.trim() && !shot && !note.trim()) {
      setNotice('至少填标题、网址、备注或截一张图');
      return;
    }
    setPending('save');
    setNotice('');
    try {
      const item = await newsCaptureApi.create({
        title: title.trim() || structured?.title || url.trim(),
        url: url.trim(),
        source: structured?.site_name || '',
        note,
        tags,
        structured,
      });
      let saved = item;
      if (shot) {
        saved = await newsCaptureApi.uploadScreenshot(item.id, shot.blob, true);
        if (saved.ocr_status && saved.ocr_status !== 'ok') {
          setNotice(OCR_STATUS_TEXT[saved.ocr_status] ?? '截图已保存');
        }
      }
      resetForm();
      await loadList(keyword);
      setActiveId(saved.id);
    } catch (err) {
      setNotice(`保存失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setPending(null);
    }
  }, [title, url, note, tags, structured, shot, resetForm, loadList, keyword]);

  const openItem = useCallback((item: NewsCaptureItem) => {
    setActiveId(item.id);
    setUrl(item.url);
    setTitle(item.title);
    setNote(item.note);
    setTags(item.tags);
    setStructured(item.structured);
  }, []);

  const rerunOcr = useCallback(async (id: number) => {
    setPending('ocr');
    try {
      const result = await newsCaptureApi.rerunOcr(id);
      setNotice(result.success ? '文字已重新提取' : OCR_STATUS_TEXT[result.ocr_status] ?? '提取不可用');
      await loadList(keyword);
      const refreshed = await newsCaptureApi.list({ limit: 50, keyword });
      setItems(refreshed);
    } catch (err) {
      setNotice(`提取失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setPending(null);
    }
  }, [keyword, loadList]);

  const removeItem = useCallback(async (id: number) => {
    try {
      await newsCaptureApi.remove(id);
      if (activeId === id) resetForm();
      await loadList(keyword);
    } catch (err) {
      notification.error({ message: '删除失败', description: err instanceof Error ? err.message : String(err) });
    }
  }, [activeId, resetForm, loadList, keyword]);

  const copyOcr = useCallback(async (item: NewsCaptureItem) => {
    try {
      await navigator.clipboard.writeText(item.ocr_text || '');
      notification.success({ message: '已复制提取文字' });
    } catch {
      notification.warning({ message: '复制失败', description: '浏览器未授权剪贴板写入' });
    }
  }, []);

  /** 把识别出的个股交给个股栏：复用既有的分析提交通道，不新增接口。 */
  const addToStockPool = useCallback(async (stock: NewsCaptureStock) => {
    try {
      await useStockPoolStore.getState().submitAnalysis({
        stockCode: stock.code,
        stockName: stock.name || undefined,
        selectionSource: 'manual',
        notify: true,
      });
      notification.success({ message: `已加入个股栏：${stock.name || stock.code}` });
    } catch (err) {
      notification.error({
        message: '加入个股栏失败',
        description: err instanceof Error ? err.message : String(err),
      });
    }
  }, []);

  const active = items.find((item) => item.id === activeId) ?? null;

  if (!open) return null;

  return (
    <div
      data-testid="news-capture-panel"
      className="fixed bottom-4 right-4 z-[200] flex max-h-[86vh] w-[min(94vw,26rem)] flex-col overflow-hidden rounded-xl border border-border/70 bg-card/98 text-foreground shadow-2xl backdrop-blur"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/60 px-3 py-2">
        <span className="flex items-center gap-1.5 text-xs font-semibold">
          <Link2 className="h-3.5 w-3.5 text-primary" />
          {uiText('auto.components.1702')}
          <span className="font-normal text-muted-text">Ctrl/Cmd+Shift+S</span>
        </span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => { resetForm(); }}
            className="rounded-md px-1.5 py-0.5 text-[10px] text-muted-text transition-colors hover:bg-hover hover:text-foreground"
          >
            {uiText('auto.components.1703')}
          </button>
          <button
            type="button"
            aria-label={uiText('auto.components.1704')}
            onClick={() => setOpen(false)}
            className="flex h-6 w-6 items-center justify-center rounded-md text-muted-text transition-colors hover:bg-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          <input
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder={uiText('auto.components.1705')}
            className="min-w-0 flex-1 rounded-lg border border-border/60 bg-background/60 px-2 py-1.5 text-xs focus:border-primary/50 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void fetchPage()}
            disabled={!url.trim() || pending === 'fetch'}
            className="flex h-7 items-center gap-1 rounded-lg border border-border/60 px-2 text-[11px] transition-colors hover:bg-hover disabled:opacity-50"
          >
            {pending === 'fetch' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Link2 className="h-3 w-3" />}
            {uiText('auto.components.198')}
          </button>
        </div>

        {structured?.description ? (
          <p className="rounded-lg border border-border/50 bg-background/50 px-2 py-1 text-[10px] leading-snug text-muted-text">
            {structured.site_name ? <span className="font-semibold text-foreground/80">{structured.site_name} · </span> : null}
            {structured.description}
          </p>
        ) : null}

        <input
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder={uiText('auto.components.1706')}
          className="w-full rounded-lg border border-border/60 bg-background/60 px-2 py-1.5 text-xs focus:border-primary/50 focus:outline-none"
        />
        <div className="flex items-center gap-1.5">
          <input
            value={tags}
            onChange={(event) => setTags(event.target.value)}
            placeholder={uiText('auto.components.1707')}
            className="min-w-0 flex-1 rounded-lg border border-border/60 bg-background/60 px-2 py-1.5 text-xs focus:border-primary/50 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void captureScreen()}
            disabled={pending === 'shot'}
            className="flex h-7 items-center gap-1 rounded-lg border border-border/60 px-2 text-[11px] transition-colors hover:bg-hover disabled:opacity-50"
          >
            {pending === 'shot' ? <Loader2 className="h-3 w-3 animate-spin" /> : <MonitorDown className="h-3 w-3" />}
            {uiText('auto.components.1708')}
          </button>
          <label className="flex h-7 cursor-pointer items-center gap-1 rounded-lg border border-border/60 px-2 text-[11px] transition-colors hover:bg-hover">
            <ClipboardPaste className="h-3 w-3" />
            {uiText('auto.components.1709')}
            <input
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) acceptBlob(file);
                event.target.value = '';
              }}
            />
          </label>
        </div>

        {shot ? (
          <div className="flex items-start gap-2 rounded-lg border border-primary/30 bg-primary/[0.04] p-1.5">
            <img src={shot.preview} alt={uiText('auto.components.1710')} className="h-12 w-20 rounded object-cover" />
            <div className="min-w-0 flex-1 text-[10px] leading-snug text-muted-text">
              {uiText('auto.components.1711')}{formatBytes(shot.blob.size)}{uiText('auto.components.1712')}
            </div>
            <button
              type="button"
              aria-label={uiText('auto.components.1713')}
              onClick={() => { if (shot.preview) window.URL.revokeObjectURL(shot.preview); setShot(null); }}
              className="text-muted-text transition-colors hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <p className="text-[10px] text-muted-text">{uiText('auto.components.1714')}</p>
        )}

        <textarea
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder={uiText('auto.components.1715')}
          rows={2}
          className="w-full resize-none rounded-lg border border-border/60 bg-background/60 px-2 py-1.5 text-xs focus:border-primary/50 focus:outline-none"
        />

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void save()}
            disabled={pending === 'save'}
            className="flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg bg-primary text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-60"
          >
            {pending === 'save' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            {uiText('auto.components.1716')}
          </button>
          {active ? (
            <>
              <button
                type="button"
                aria-label={uiText('auto.components.1717')}
                onClick={() => void copyOcr(active)}
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-border/60 text-muted-text transition-colors hover:bg-hover hover:text-foreground"
              >
                <Copy className="h-3.5 w-3.5" />
              </button>
              {active.has_image ? (
                <button
                  type="button"
                  onClick={() => void rerunOcr(active.id)}
                  disabled={pending === 'ocr'}
                  className="flex h-8 items-center gap-1 rounded-lg border border-border/60 px-2 text-[11px] text-muted-text transition-colors hover:bg-hover hover:text-foreground disabled:opacity-50"
                >
                  {pending === 'ocr' ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
                  {uiText('auto.components.1718')}
                </button>
              ) : null}
              <button
                type="button"
                aria-label={uiText('auto.components.1719')}
                onClick={() => void removeItem(active.id)}
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-danger/40 text-danger transition-colors hover:bg-danger/10"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </>
          ) : null}
        </div>

        {notice ? (
          <p className="rounded-lg border border-warning/40 bg-warning/10 px-2 py-1 text-[10px] text-warning">{notice}</p>
        ) : null}

        {active?.ocr_text ? (
          <div className="rounded-lg border border-border/50 bg-background/50 p-2">
            <div className="mb-1 flex items-center justify-between text-[10px] font-semibold text-muted-text">
              <span>
                {uiText('auto.components.1720')} {OCR_STATUS_TEXT[active.ocr_status] ?? active.ocr_status}
                {active.ocr_engine === 'tesseract' ? uiText('auto.components.1721') : active.ocr_engine === 'vision' ? uiText('auto.components.1722') : ''}
              </span>
              {active.original_bytes > 0 ? (
                <span className="font-normal">
                  {formatBytes(active.original_bytes)} → {formatBytes(active.image_bytes)}
                  {active.original_bytes > 0 ? `（省 ${Math.round((1 - active.image_bytes / active.original_bytes) * 100)}%）` : ''}
                </span>
              ) : null}
            </div>
            <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words text-[10px] leading-relaxed text-foreground/90">
              {active.ocr_text}
            </pre>
            {active.stocks?.length ? (
              <div className="mt-2 flex flex-wrap items-center gap-1 border-t border-border/40 pt-1.5">
                <span className="text-[10px] text-muted-text">{uiText('auto.components.1723')}</span>
                {active.stocks.map((stock) => (
                  <Tooltip key={stock.code} content={uiText('auto.components.1724')}>
                    <button
                      type="button"
                      onClick={() => void addToStockPool(stock)}
                      className="rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary transition-colors hover:bg-primary/20"
                    >
                      {stock.name || stock.code}
                      <span className="ml-1 font-mono opacity-70">{stock.code}</span>
                    </button>
                  </Tooltip>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="border-t border-border/40 pt-2">
          <div className="mb-1.5 flex items-center gap-1.5">
            <input
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              placeholder={uiText('auto.components.1725')}
              className="min-w-0 flex-1 rounded-lg border border-border/60 bg-background/60 px-2 py-1 text-[11px] focus:border-primary/50 focus:outline-none"
            />
            <span className="shrink-0 text-[10px] text-muted-text">{items.length} {uiText('auto.components.566')}</span>
          </div>
          <div className="space-y-1">
            {items.length === 0 ? (
              <p className="py-3 text-center text-[10px] text-muted-text">{uiText('auto.components.1726')}</p>
            ) : null}
            {items.map((item) => (
              <div
                key={item.id}
                className={`flex cursor-pointer items-center gap-2 rounded-lg border px-1.5 py-1 transition-colors ${
                  item.id === activeId ? 'border-primary/40 bg-primary/[0.05]' : 'border-border/40 hover:bg-hover/40'
                }`}
                onClick={() => openItem(item)}
              >
                {item.has_image ? (
                  <img
                    src={newsCaptureApi.imageUrl(item.id, true)}
                    alt=""
                    className="h-8 w-12 shrink-0 rounded object-cover"
                    loading="lazy"
                  />
                ) : (
                  <span className="flex h-8 w-12 shrink-0 items-center justify-center rounded bg-surface/60 text-[9px] text-muted-text">
                    {uiText('auto.components.1727')}
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[11px] font-medium text-foreground">{item.title || item.url || uiText('auto.components.1426')}</div>
                  <div className="flex items-center gap-1.5 text-[9px] text-muted-text">
                    <span>{formatTime(item.captured_at)}</span>
                    {item.tags ? <span className="truncate">· {item.tags}</span> : null}
                    {item.ocr_status === 'ok' ? <span className="text-primary/80">{uiText('auto.components.1728')}</span> : null}
                  </div>
                </div>
                {item.url ? (
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={uiText('auto.components.1729')}
                    className="shrink-0 text-muted-text transition-colors hover:text-foreground"
                    onClick={(event) => event.stopPropagation()}
                  >
                    <ExternalLink className="h-3 w-3" />
                  </a>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};

export default NewsCaptureFloatingPanel;
