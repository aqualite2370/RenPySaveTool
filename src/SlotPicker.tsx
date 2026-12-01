import { useEffect, useState } from 'react';
import { api } from './api';
import { RichSelect } from './RichSelect';
import { useText } from './i18n';
import { LoaderCircle } from 'lucide-react';

type Layout = { count: number; columns: number; source: string; naming: string; needsConfirmation: boolean; occupied: { page: number; position: number; name: string; title: string }[] };
export type SlotChoice = { page?: number; position?: number };
export function SlotPicker({ gameId, value, onChange, onReady, onAutoCount, disabled }: { gameId: string; value: SlotChoice; onChange: (value: SlotChoice) => void; onReady: (ready: boolean) => void; onAutoCount?: (count?: number) => void; disabled: boolean }) {
  const t = useText(), [layout, setLayout] = useState<Layout | null>(null), [error, setError] = useState('');
  const [count, setCount] = useState(''), [lastPage, setLastPage] = useState(9), [loading, setLoading] = useState(true), [request, setRequest] = useState(0);
  const manual = value.page !== undefined, page = value.page ?? lastPage;
  useEffect(() => {
    let alive = true;
    setLoading(true); setLayout(null); setError('');
    api<Layout>('slot_layout', { game_id: gameId }).then(v => { if (alive) setLayout(v); })
      .catch(e => { if (alive) setError(String(e)); }).finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [gameId, request]);
  useEffect(() => {
    const free = !!value.position && value.position >= 1 && value.position <= (layout?.count || 0)
      && !layout?.occupied.some(s => s.page === page && s.position === value.position);
    const autoCount = !manual && layout?.needsConfirmation && onAutoCount && count ? Number(count) : undefined;
    onAutoCount?.(autoCount);
    onReady(!loading && layout?.naming === 'standard' && (!!layout.count || !!autoCount) && (!manual || !layout.needsConfirmation && free));
  }, [layout, loading, manual, page, value.position, count, onReady, onAutoCount]);
  async function confirm() {
    try { setLayout(await api<Layout>('confirm_slot_layout', { game_id: gameId, count: Number(count) })); setError(''); } catch (e) { setError(String(e)); }
  }
  return <div className="slot-picker">
    <label className="form-label">{t('存档位置', 'Save position')}<RichSelect disabled={disabled} value={manual ? 'manual' : 'auto'} onChange={e => { onChange(e.target.value === 'manual' ? { page } : {}); }}>
      <option value="auto">{t('自动选择空槽位', 'Choose an empty slot automatically')}</option><option value="manual">{t('指定页码与槽位', 'Choose page and slot')}</option>
    </RichSelect></label>
    {layout?.needsConfirmation && <p className="quiet-note">{t('打开游戏的保存页面，数出一页上的槽位数量。', 'Open the game’s save screen and count the slots on one page.')}</p>}
    {layout?.needsConfirmation && <div className="slot-count-confirm"><label className="form-label">{t('每页槽位数量', 'Slots per page')}<RichSelect value={count} disabled={disabled} onChange={e => setCount(e.target.value)}><option value="">{t('请确认游戏的存档布局', 'Confirm the game save layout')}</option>{Array.from({ length: 24 }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</RichSelect></label>{(manual || !onAutoCount) && <button className="button" disabled={!count || disabled} onClick={() => void confirm()}>{t('确认', 'Confirm')}</button>}</div>}
    {manual && !!layout?.count && !layout.needsConfirmation && <label className="form-label">{t('页码', 'Page')}<RichSelect value={String(page)} disabled={disabled} onChange={e => { const next = Number(e.target.value); setLastPage(next); onChange({ page: next }); }}>{Array.from({ length: 99 }, (_, i) => <option key={i} value={i + 1}>{t(`第 ${i + 1} 页`, `Page ${i + 1}`)}</option>)}</RichSelect></label>}
    {loading && <div className="slot-layout-status" role="status"><LoaderCircle size={15} className="spin"/>{t('正在读取槽位…', 'Reading slots…')}</div>}
    {layout?.naming === 'unknown' && <p className="compact-warning">{t('此游戏的槽位命名尚未确认，暂不能生成。', 'Slot naming is unconfirmed; creation is unavailable.')}</p>}
    {manual && !!layout?.count && !layout.needsConfirmation && layout.naming === 'standard' && <div className="slot-grid" role="group" aria-label={t('槽位', 'Slots')} style={{ gridTemplateColumns: `repeat(${Math.min(4, layout.columns || 3)}, minmax(0, 1fr))` }}>{Array.from({ length: layout.count }, (_, i) => { const occupied = layout.occupied.find(s => s.page === page && s.position === i + 1); return <button type="button" aria-pressed={value.position === i + 1} className={`slot-cell ${value.position === i + 1 ? 'selected' : ''}`} key={i} disabled={disabled || !!occupied} onClick={() => onChange({ page, position: i + 1 })}><b>{i + 1}</b><small>{occupied ? occupied.title || t('已占用', 'Occupied') : t('空槽位', 'Empty')}</small></button>; })}</div>}
    {error && <div className="operation-error" role="alert">{error}<button type="button" className="text-button" disabled={disabled} onClick={() => setRequest(n => n + 1)}>{t('重试', 'Retry')}</button></div>}
  </div>;
}
