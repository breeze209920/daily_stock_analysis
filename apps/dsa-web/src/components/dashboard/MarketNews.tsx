import React from 'react';
import { Newspaper, ExternalLink, Clock } from 'lucide-react';
import { Card } from '../common/Card';
import { uiText } from '../../i18n/translate';

export interface MarketNewsItem {
  title?: string;
  snippet?: string;
  source?: string;
  published_date?: string;
  url?: string;
}

interface MarketNewsProps {
  news: MarketNewsItem[];
  className?: string;
}

export const MarketNews: React.FC<MarketNewsProps> = ({ news, className = '' }) => {
  if (!news || news.length === 0) return null;

  return (
    <Card variant="glass" className={`p-5 mt-4 ${className}`}>
      <div className="flex items-center gap-2 mb-4">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-500/10 text-blue-500 ring-1 ring-blue-500/20">
          <Newspaper className="h-4 w-4" />
        </div>
        <h3 className="text-lg font-semibold text-foreground">{uiText('auto.components.945')}</h3>
        <span className="ml-2 text-xs text-secondary-text bg-secondary rounded-full px-2 py-0.5">
          {uiText('auto.components.946')}
        </span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {news.slice(0, 6).map((item, index) => (
          <a
            key={index}
            href={item.url || undefined}
            target="_blank"
            rel="noopener noreferrer"
            className="group relative flex flex-col justify-between rounded-xl border border-border/50 bg-surface/50 p-4 transition-all duration-300 hover:-translate-y-1 hover:border-blue-500/30 hover:bg-surface hover:shadow-[0_8px_24px_-12px_rgba(59,130,246,0.3)] focus:outline-none focus:ring-2 focus:ring-blue-500/40"
          >
            {/* 渐变悬浮光效 */}
            <div className="absolute inset-0 -z-10 rounded-xl bg-gradient-to-br from-blue-500/0 via-transparent to-purple-500/0 opacity-0 transition-opacity duration-300 group-hover:from-blue-500/5 group-hover:to-purple-500/5 group-hover:opacity-100" />
            
            <div>
              <h4 className="line-clamp-2 text-sm font-medium leading-snug text-foreground group-hover:text-blue-500 transition-colors">
                {item.title || uiText('auto.components.947')}
              </h4>
              {item.snippet && (
                <p className="mt-2 line-clamp-3 text-xs leading-relaxed text-secondary-text">
                  {item.snippet}
                </p>
              )}
            </div>

            <div className="mt-4 flex items-center justify-between border-t border-border/30 pt-3 text-caption text-muted-text">
              <div className="flex items-center gap-2">
                <span className="font-medium text-secondary-text">{item.source || uiText('auto.components.948')}</span>
                {item.published_date && (
                  <span className="flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    {item.published_date}
                  </span>
                )}
              </div>
              <ExternalLink className="h-3 w-3 opacity-0 transition-opacity duration-300 group-hover:opacity-100 group-hover:text-blue-500" />
            </div>
          </a>
        ))}
      </div>
    </Card>
  );
};
