import { useEffect, useState } from 'react';
import { LockKeyhole, LoaderCircle, ArrowLeftRight, Package } from 'lucide-react';
import { api } from './api';
import { runTask, type Task } from './tasks';
import { AnimatedDetails } from './Motion';
import { RichSelect } from './RichSelect';
import { useText } from './i18n';
import { RuntimeSetup, type RuntimeCapability } from './RuntimeSetup';
import type { Game, GallerySupport, SaveGroup, TransferRequest } from './types';

export function GalleryPanel({ game, onChanged, onTransfer, notify }: { game: Game; onChanged: () => Promise<unknown>; onTransfer: (request: TransferRequest) => void; notify: (text: string, error?: boolean) => void }) {
  const t = useText();
  const [sources, setSources] = useState<string[]>([]), [source, setSource] = useState('');
  const [keys, setKeys] = useState(() => game.analysis?.fields.filter(f => f.selected && f.supported !== false).map(f => f.key) || []);
  const [replays, setReplays] = useState(false), [seen, setSeen] = useState(true), [ack, setAck] = useState(false), [runtimeAck, setRuntimeAck] = useState(false);
  const [building, setBusy] = useState(false), [task, setTask] = useState<Task | null>(null), [result, setResult] = useState<SaveGroup | null>(null), [error, setError] = useState('');
  const [runtime, setRuntime] = useState<RuntimeCapability | null>(null), [preparing, setPreparing] = useState(false);
  const [support, setSupport] = useState<GallerySupport | null>(game.analysis?.gallerySupport || null);
  const busy = building || preparing;
  useEffect(() => { let active = true; setSource(''); setSupport(game.analysis?.gallerySupport || null); api<{ sources: string[]; support: GallerySupport }>('gallery_status', { game_id: game.id }).then(v => { if (active) { setSupport(v.support); const originals = v.sources.filter(p => !/[\\/]save-groups[\\/]/.test(p)); const values = originals.length ? originals : v.sources; setSources(values); setSource(old => values.length === 1 ? values[0] : values.includes(old) ? old : ''); } }).catch(e => { if (active) setError(String(e)); }); return () => { active = false; }; }, [game.id, game.saveCount, game.lastScanned, game.analysis?.analyzedAt]);
  async function build() {
    setBusy(true); setError('');
    try {
      const data = await runTask<SaveGroup>('build_save_group', { game_id: game.id, gallery: true, gallery_only: true, persistent_path: source, keys, unlock_seen: seen, unlock_replays: replays, acknowledge: ack, acknowledge_runtime: runtimeAck }, setTask);
      if (data) { setResult(data); await onChanged(); notify(t('解锁记录已生成', 'Gallery data created')); }
    } catch (e) { setError(String(e instanceof Error ? e.message : e)); } finally { setBusy(false); }
  }
  return <section className="gallery-simple">
    <div className="section-label"><h2>{t('画廊解锁', 'Unlock gallery')}</h2><span className="tag">{support?.buttonCount ? `${support.buttonCount} ${t('个画廊入口', 'gallery entries')}` : keys.length ? `${keys.length} ${t('个自定义字段', 'custom fields')}` : t('待确认画廊', 'Gallery unconfirmed')}</span></div>
    {!!support?.imageNames.length && <p className="quiet-note">{t('此游戏按图像浏览记录解锁。', 'This game unlocks images through viewing history.')}</p>}
    {support && !support.buttonCount && !support.imageNames.length && !game.analysis?.fields.length && <p className="compact-warning">{t('未识别到画廊条件。标记图像已看过不保证游戏有画廊。', 'No gallery conditions detected. Marking images as seen does not mean the game has a gallery.')}</p>}
    {!!support && !!(support.conditionCount + support.dynamicCount) && <p className="compact-warning">{t('存在额外或动态条件，不能保证全部解锁。', 'Additional or dynamic conditions may keep some entries locked.')}</p>}
    {sources.length ? <label className="form-label">{t('记录来源', 'Source data')}<RichSelect value={source} disabled={busy} onChange={e => setSource(e.target.value)}><option value="">{t('选择来源', 'Choose source')}</option>{sources.map(p => <option key={p} value={p}>{p}</option>)}</RichSelect></label> : <div className="gallery-source-empty"><span>{t('暂无全局记录', 'No persistent data yet')}</span><button className="button" disabled={busy} onClick={() => onTransfer({ route: game.analysis?.syncSupport?.adbFree ? 'sync' : 'local', direction: 'import' })}>{t('导入已有记录', 'Import existing data')}</button><RuntimeSetup gameId={game.id} onChange={setRuntime} onBusyChange={setPreparing} disabled={building}/><label className="check-line"><input type="checkbox" checked={runtimeAck} disabled={busy} onChange={e => setRuntimeAck(e.target.checked)}/>{t('我信任此游戏，允许运行脚本创建记录', 'I trust this game; run its scripts to create initial data')}</label></div>}
    <label className="check-line"><input type="checkbox" checked={seen} disabled={busy} onChange={e => setSeen(e.target.checked)}/>{support?.imageNames.length ? t('解锁画廊图像', 'Unlock gallery images') : t('标记图像已看过', 'Mark images as seen')}</label>
    <label className="check-line"><input type="checkbox" checked={replays} disabled={busy} onChange={e => setReplays(e.target.checked)}/>{t('同时解锁回想与章节', 'Also unlock replays and chapters')}</label>
    <AnimatedDetails summary={t('高级选项', 'Advanced')}>
      <div className="field-list">{game.analysis?.fields.map(f => <label className="field-row" key={f.key}><input type="checkbox" disabled={f.supported === false || busy} checked={keys.includes(f.key)} onChange={e => setKeys(v => e.target.checked ? [...v, f.key] : v.filter(k => k !== f.key))}/><div><code>{f.key}</code><small>{f.source}:{f.line}</small></div><span>{f.supported === false ? t('需适配', 'Unsupported') : f.confidence === 'high' ? t('条件匹配', 'Condition matched') : t('名称匹配', 'Name matched')}</span></label>)}</div>
      {game.analysis?.warnings.map((w, i) => <p className="quiet-note" key={i}>{w}</p>)}
      {game.analysis?.bonusSupport?.gates.map(g => <p className="compact-warning" key={g.field}>{g.state === 'missing-content' ? t('缺少目标内容，不修改此入口。', 'Target content is missing; this gate is unchanged.') : t('独立全局记录需要专门适配。', 'Separate global data requires an adapter.')} <code>{g.screen}</code></p>)}
    </AnimatedDetails>
    <label className="check-line"><input type="checkbox" disabled={busy} checked={ack} onChange={e => setAck(e.target.checked)}/>{t('确认生成画廊及全局记录，原件保留', 'Create gallery and global data; keep the originals')}</label>
    <button className="button primary" disabled={busy || !ack || !source && (!runtimeAck || !runtime?.available && !runtime?.downloadable) || !seen && !replays && !keys.length} onClick={() => void build()}>{busy ? <LoaderCircle size={16} className="spin"/> : <LockKeyhole size={16}/>} {t('生成解锁记录', 'Create gallery data')}</button>
    {building && task && <div role="status"><progress max={100} value={task.progress}/><span>{Math.round(task.progress)}% · {task.stage}</span><button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消', 'Cancel')}</button></div>}
    {error && <p className="operation-error" role="alert">{error}</p>}
    {result && <div className="gallery-result"><b>{t('已生成解锁记录', 'Gallery data is ready')}</b><div className="browse-actions"><button className="button primary" onClick={() => onTransfer({ route: game.platform === 'windows' ? 'local' : game.analysis?.syncSupport?.adbFree ? 'sync' : 'direct', localAction: 'write', direction: 'export', group: result })}><ArrowLeftRight size={16}/>{t('同步到游戏', 'Sync to game')}</button><button className="button" onClick={() => onTransfer({ route: 'local', direction: 'export', group: result })}><Package size={16}/>{t('导出存档包', 'Export save package')}</button></div></div>}
  </section>;
}
