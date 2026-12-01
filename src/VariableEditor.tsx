import { ArrowDownToLine, FilePlus2, RefreshCw, Search, Sparkles, Trash2, Undo2, Usb, X } from 'lucide-react';
import { AnimatedDetails } from './Motion';
import { RichSelect } from './RichSelect';
import { useText } from './i18n';
import type { Inspection, Variable } from './coreCommands';

export type Slot = { path: string; name: string; metadata: { _save_name?: string; _version?: string }; error: string };

type Props = {
  path: string; slots: Slot[]; inspection: Inspection | null; variables: Variable[];
  draft: Record<string, string>; target: string; pending: boolean; canUndo: boolean;
  busy: string; sourceError: string; draftsReady: boolean; buildOpen: boolean; android: boolean;
  category: string; variableSearch: string; showMore: number;
  setCategory: (value: string) => void; setVariableSearch: (value: string) => void;
  setShowMore: (value: number) => void;
  setField: (id: string, value: string, original: string, group?: boolean) => void;
  onImport: () => void; onDevice: () => void; onRefreshSource: () => void;
  onRead: (path: string) => void; onDelete: (mode: 'single' | 'clear') => void;
  onStartBlank: () => void; onEndGroup: () => void; onUndo: () => void; onReset: () => void;
};

export function VariableEditor({ path, slots, inspection, variables, draft, target, pending, canUndo,
  busy, sourceError, draftsReady, buildOpen, android, category, variableSearch, showMore, setCategory,
  setVariableSearch, setShowMore, setField, onImport, onDevice, onRefreshSource, onRead,
  onDelete, onStartBlank, onEndGroup, onUndo, onReset }: Props) {
  const t = useText();
  return (<aside className="variables-pane">
        <div className="section-label"><h3>{t('基础存档', 'Source save')}</h3><button className="icon-button" aria-label={t('刷新存档', 'Refresh saves')} onClick={() => onRefreshSource()}><RefreshCw size={14}/></button></div>
        <RichSelect aria-label={t('选择基础存档', 'Select source save')} className="slot-select" disabled={!draftsReady || buildOpen} value={path} onChange={e => onRead(e.target.value)}><option value="">{t('选择 .save 槽位', 'Select a .save slot')}</option>{slots.map(s => <option key={s.path} value={s.path}>{s.name}{s.metadata._save_name ? ` · ${s.metadata._save_name}` : ''}</option>)}</RichSelect>
        <div className="slot-import-actions"><button className="button small-button" onClick={onImport}><FilePlus2 size={15}/>{t('导入已有存档', 'Import existing saves')}</button>{android && <button className="button small-button" onClick={onDevice}><Usb size={15}/>{t('从设备读取', 'Read device')}</button>}</div>
        {slots.length > 0 && <AnimatedDetails summary={t('管理槽位', 'Manage slots')}><div className="slot-delete-actions"><button className="text-button danger" disabled={!!busy || !path} onClick={() => onDelete('single')}><Trash2 size={14}/>{t('删除当前存档', 'Delete current save')}</button><button className="text-button danger" disabled={!!busy} onClick={() => onDelete('clear')}>{t('清空全部存档', 'Clear all story saves')}</button></div></AnimatedDetails>}
        {(!slots.some(slot => !slot.error) || !!sourceError) && <button className="blank-save-action" onClick={onStartBlank}><Sparkles size={17}/><span><b>{t('新建起始存档', 'Start from a blank save')}</b><small>{t('无需游戏先运行', 'No save required')}</small></span><ArrowDownToLine size={15}/></button>}
        {inspection ? <>
          <div className="slot-info"><span>{inspection.variables.length} {t('字段', 'fields')}</span><span>{inspection.signed ? t('带签名', 'Signed') : t('无签名', 'Unsigned')}</span><code title={inspection.current}>{inspection.current}</code></div>
          <label className="search variable-search"><Search size={14}/><input aria-label={t('搜索变量', 'Search variables')} placeholder={t('角色、金币、道具…', 'Character, gold, item…')} value={variableSearch} onChange={e => { setVariableSearch(e.target.value); setShowMore(100); }}/></label>
          <div className="variable-filters">{[['all', t('全部', 'All')], ['character', t('角色', 'Stats')], ['inventory', t('库存', 'Items')], ['changed', `${t('修改', 'Edits')} ${Object.keys(draft).length}`]].map(([k, label]) => <button key={k} className={category === k ? 'selected' : ''} onClick={() => { setCategory(k); setShowMore(100); }}>{label}</button>)}</div>
          <div className="variable-list">{variables.slice(0, showMore).map(v => <div key={v.id} className={`variable-row ${v.id in draft ? 'changed' : ''}`}><label title={v.name} htmlFor={`v-${v.id}`}><code>{v.name}</code><small>{v.type}{v.id in draft ? ` · ${t('原值', 'was')} ${String(v.value).slice(0, 30)}` : ''}</small></label>{v.type === 'bool' ? <RichSelect id={`v-${v.id}`} disabled={!v.editable || pending} value={draft[v.id] ?? String(v.value)} onChange={e => setField(v.id, e.target.value, String(v.value))}><option value="false">False</option><option value="true">True</option></RichSelect> : <input id={`v-${v.id}`} data-draft-input disabled={!v.editable || pending} type="text" inputMode={v.type === 'int' || v.type === 'float' ? 'decimal' : 'text'} value={draft[v.id] ?? String(v.value ?? '')} onBlur={() => onEndGroup()} onChange={e => setField(v.id, e.target.value, String(v.value ?? ''), true)}/>} {v.id in draft && <button className="icon-button" aria-label={t('撤销字段修改', 'Revert field')} disabled={pending} onClick={() => setField(v.id, String(v.value ?? ''), String(v.value ?? ''))}><X size={12}/></button>}</div>)}{variables.length > showMore && <button className="text-button load-more" onClick={() => setShowMore(showMore + 100)}>{t('继续显示', 'Show more')} ({variables.length - showMore})</button>}{!variables.length && <div className="inline-empty">{t('没有匹配字段', 'No matching fields')}</div>}</div>
          <div className="variable-footer"><span>{Object.keys(draft).length} {t('项修改', 'edits')}</span><button className="button small-button" onClick={() => onUndo()} disabled={!canUndo} aria-keyshortcuts="Control+Z" title="Ctrl+Z"><Undo2 size={14}/>{t('撤回上一步', 'Undo last change')}</button><button className="text-button" disabled={(!Object.keys(draft).length && !target) || pending} onClick={() => onReset()}>{t('撤销全部', 'Reset edits')}</button></div>
        </> : <div className="variable-empty"><FilePlus2 size={24}/><span>{sourceError || t('选择存档后编辑字段', 'Select a save to edit fields')}</span></div>}
        {!inspection && canUndo && <button className="button small-button" onClick={() => onUndo()} disabled={!canUndo} aria-keyshortcuts="Control+Z" title="Ctrl+Z"><Undo2 size={14}/>{t('撤回上一步', 'Undo last change')}</button>}
      </aside>);
}
