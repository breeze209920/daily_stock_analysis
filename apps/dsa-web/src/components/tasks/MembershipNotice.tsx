import React, { useCallback, useEffect, useState } from 'react';
import { ExternalLink, Megaphone, RefreshCw } from 'lucide-react';
import { platformApi, type PlatformMembershipNotice } from '../../api/platform';
import { useOptionalAuth } from '../../contexts/AuthContext';
import { useUiLanguage } from '../../contexts/UiLanguageContext';

interface MembershipNoticeProps {
  fallbackText?: string;
  source?: 'membership' | 'authorization';
}

function safeLink(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.toString() : '';
  } catch {
    return '';
  }
}

export const MembershipNotice: React.FC<MembershipNoticeProps> = ({
  fallbackText,
  source = 'membership',
}) => {
  const auth = useOptionalAuth();
  const { t } = useUiLanguage();
  const [notice, setNotice] = useState<PlatformMembershipNotice | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const loadNotice = useCallback(async () => {
    if (!auth) return;
    setIsRefreshing(true);
    try {
      setNotice(
        source === 'authorization'
          ? await platformApi.authorizationNotice()
          : await platformApi.membershipNotice(),
      );
    } catch {
      setNotice(null);
    } finally {
      setIsRefreshing(false);
    }
  }, [auth, source]);

  useEffect(() => {
    if (!auth) return undefined;
    const initialTimer = window.setTimeout(() => {
      void loadNotice();
    }, 0);
    const timer = window.setInterval(() => {
      void loadNotice();
    }, 300_000);
    return () => {
      window.clearTimeout(initialTimer);
      window.clearInterval(timer);
    };
  }, [auth, loadNotice]);

  if (!notice?.enabled || !notice.available) {
    if (fallbackText === '') {
      return null;
    }
    return (
      <div className="px-3 py-2 text-xs text-muted-text">
        {fallbackText ?? t('taskPanel.empty')}
      </div>
    );
  }

  const link = safeLink(notice.link_url);
  return (
    <div className="mx-2 mb-2 rounded-xl border border-cyan/15 bg-cyan/5 px-3 py-2.5">
      <div className="flex min-w-0 items-start gap-2">
        <Megaphone className="mt-0.5 h-4 w-4 shrink-0 text-cyan" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <span className="min-w-0 break-words text-xs font-semibold text-foreground">
              {notice.title || t('membership.title')}
            </span>
            {notice.badge ? (
              <span className="rounded-md border border-cyan/20 bg-cyan/10 px-1.5 py-0.5 text-caption text-cyan">
                {notice.badge}
              </span>
            ) : null}
            {notice.updated_at ? (
              <span className="text-caption text-muted-text">{notice.updated_at}</span>
            ) : null}
          </div>

          {notice.content ? (
            <p className="mt-1 whitespace-pre-wrap break-words text-labelToken leading-relaxed text-secondary-text">
              {notice.content}
            </p>
          ) : null}

          {notice.items.length > 0 ? (
            <div className="mt-2 space-y-1.5">
              {notice.items.slice(0, 4).map((item, index) => (
                <div key={`${item.title}-${index}`} className="rounded-lg bg-surface/50 px-2 py-1.5">
                  <div className="flex min-w-0 items-center justify-between gap-2">
                    {item.title ? (
                      <span className="min-w-0 break-words text-labelToken font-medium text-foreground">
                        {item.title}
                      </span>
                    ) : <span />}
                    {item.date ? (
                      <span className="shrink-0 text-microToken text-muted-text">{item.date}</span>
                    ) : null}
                  </div>
                  {item.content ? (
                    <p className="mt-0.5 whitespace-pre-wrap break-words text-caption leading-relaxed text-muted-text">
                      {item.content}
                    </p>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}

          <div className="mt-2 flex items-center justify-between gap-2">
            {link ? (
              <a
                href={link}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-caption font-medium text-cyan hover:underline"
              >
                {notice.link_text || t('membership.open')}
                <ExternalLink className="h-3 w-3" aria-hidden="true" />
              </a>
            ) : <span />}
            <button
              type="button"
              onClick={() => void loadNotice()}
              disabled={isRefreshing}
              title={t('membership.refresh')}
              aria-label={t('membership.refresh')}
              className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-text hover:bg-surface hover:text-foreground disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${isRefreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default MembershipNotice;
