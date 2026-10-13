import type React from 'react';
import type { ReportDetails as ReportDetailsType, ReportLanguage } from '../../types/analysis';
import { Badge, Card } from '../common';
import { getReportText } from '../../utils/reportLanguage';

type BoardStatus = 'leading' | 'lagging';

type BoardSignal = {
  status: BoardStatus;
  changePct?: number;
};

type BoardSignalMaps = {
  sectors: Map<string, BoardSignal>;
  concepts: Map<string, BoardSignal>;
};

type PreparedBoard = {
  key: string;
  name: string;
  signal?: BoardSignal;
};

const normalizeBoardName = (value?: string): string =>
  (value || '').trim().replace(/\s+/g, ' ');

const normalizeBoardType = (value?: string): 'sector' | 'concept' | null => {
  const normalized = (value || '').trim().toLowerCase();
  if (!normalized) return null;
  if (normalized === 'sector' || normalized === '板块') return 'sector';
  if (normalized === 'concept' || normalized === '概念') return 'concept';
  return null;
};

const buildRankingSignalMap = (
  rankings?: ReportDetailsType['sectorRankings'],
): Map<string, BoardSignal> => {
  const signalMap = new Map<string, BoardSignal>();
  if (!rankings) return signalMap;
  // 防御畸形榜单载荷：top/bottom 可能缺失或非数组，一律按空数组处理（fails open）
  const top = Array.isArray(rankings.top) ? rankings.top : [];
  const bottom = Array.isArray(rankings.bottom) ? rankings.bottom : [];
  top.forEach((item) => {
    const boardName = normalizeBoardName(item?.name);
    if (!boardName) return;
    signalMap.set(boardName, { status: 'leading', changePct: item?.changePct });
  });
  bottom.forEach((item) => {
    const boardName = normalizeBoardName(item?.name);
    if (!boardName || signalMap.has(boardName)) return;
    signalMap.set(boardName, { status: 'lagging', changePct: item?.changePct });
  });
  return signalMap;
};

const buildBoardSignalMaps = (details?: ReportDetailsType): BoardSignalMaps => ({
  sectors: buildRankingSignalMap(details?.sectorRankings),
  concepts: buildRankingSignalMap(details?.conceptRankings),
});

const resolveBoardSignal = (
  board: { name?: string; type?: string },
  signalMaps: BoardSignalMaps,
): BoardSignal | undefined => {
  const boardName = normalizeBoardName(board.name);
  if (!boardName) return undefined;
  const boardType = normalizeBoardType(board.type);
  if (boardType === 'sector') return signalMaps.sectors.get(boardName);
  if (boardType === 'concept') return signalMaps.concepts.get(boardName);
  const sectorSignal = signalMaps.sectors.get(boardName);
  const conceptSignal = signalMaps.concepts.get(boardName);
  if (sectorSignal && !conceptSignal) return sectorSignal;
  if (conceptSignal && !sectorSignal) return conceptSignal;
  return undefined;
};

const buildPreparedRelatedBoards = (
  boards: ReportDetailsType['belongBoards'],
  signalMaps: BoardSignalMaps,
): PreparedBoard[] => {
  if (!Array.isArray(boards)) return [];
  return boards.reduce<PreparedBoard[]>((acc, board, index) => {
    const boardName = normalizeBoardName(board?.name);
    if (!boardName) return acc;
    acc.push({
      key: `${boardName}-${board?.code || index}`,
      name: boardName,
      signal: resolveBoardSignal(board, signalMaps),
    });
    return acc;
  }, []);
};

interface RelatedBoardsSectionProps {
  details?: ReportDetailsType;
  language?: ReportLanguage;
}

/**
 * 关联板块独立区块 — 渲染于狙击点位下方，全宽等宽，精确 2 行高度
 */
export const RelatedBoardsSection: React.FC<RelatedBoardsSectionProps> = ({
  details,
  language = 'zh',
}) => {
  const text = getReportText(language);
  const relatedBoards = (Array.isArray(details?.belongBoards) ? details!.belongBoards : []).filter(
    (board) => normalizeBoardName(board?.name).length > 0,
  );
  const boardSignals = buildBoardSignalMaps(details);
  const preparedBoards = buildPreparedRelatedBoards(relatedBoards, boardSignals);

  if (preparedBoards.length === 0) return null;

  const getPriceChangeStyle = (changePct: number | undefined): React.CSSProperties | undefined => {
    if (changePct === undefined || changePct === null) return undefined;
    if (changePct > 0) return { color: 'var(--home-price-up)' };
    if (changePct < 0) return { color: 'var(--home-price-down)' };
    return undefined;
  };

  const formatChangePct = (changePct: number | undefined): string => {
    // 防御畸形载荷：changePct 可能是字符串（如 '-2.5%'），parseFloat 可安全解析
    const num = typeof changePct === 'number' ? changePct : parseFloat(String(changePct));
    if (!Number.isFinite(num)) return '--';
    const sign = num > 0 ? '+' : '';
    return `${sign}${num.toFixed(2)}%`;
  };

  const getBoardStatusLabel = (status: BoardStatus): string =>
    status === 'leading' ? text.leadingBoard : text.laggingBoard;

  const getBoardStatusVariant = (status: BoardStatus): 'success' | 'danger' =>
    status === 'leading' ? 'success' : 'danger';

  const renderBoardChip = (board: PreparedBoard) => (
    <div key={board.key} className="inline-flex h-7 shrink-0 items-center gap-2 text-sm">
      <span className="home-accent-chip px-2 py-0.5 text-xs font-medium">{board.name}</span>
      {board.signal && (
        <Badge
          variant={getBoardStatusVariant(board.signal.status)}
          className="home-board-status-badge shadow-none"
        >
          {getBoardStatusLabel(board.signal.status)}
        </Badge>
      )}
      {board.signal &&
        board.signal.changePct !== undefined &&
        board.signal.changePct !== null && (
          <span className="text-xs font-mono" style={getPriceChangeStyle(board.signal.changePct)}>
            {formatChangePct(board.signal.changePct)}
          </span>
        )}
    </div>
  );

  return (
    <Card variant="bordered" padding="sm" className="home-panel-card min-w-0 max-w-full text-left">
      <section aria-label={text.relatedBoards} className="min-w-0 max-w-full">
        <div className="mb-3 flex min-w-0 items-baseline gap-2">
          <span className="label-uppercase">{text.boardLinkage}</span>
          <h3 className="mt-0.5 text-base font-semibold text-foreground">{text.relatedBoards}</h3>
        </div>
        {/* 精确 2 行且不出现「半个 chip」：每个 chip 行固定 h-7(28px) + gap-y-2(8px)，
            容器 max-h-16(64px) = 28×2 + 8 —— 裁剪线正好落在行边界上；
            超过 2 行时由容器滚动（overflow-y-auto），不会把第三行裁掉一半。 */}
        <div className="home-related-board-list flex max-h-16 w-full min-w-0 flex-wrap items-start gap-x-2 gap-y-2 overflow-y-auto custom-scrollbar pr-1">
          {preparedBoards.map(renderBoardChip)}
        </div>
      </section>
    </Card>
  );
};
