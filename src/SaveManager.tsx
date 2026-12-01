import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeftRight, ArrowDownToLine, ArrowUpFromLine, Check, Copy, Database, ExternalLink, FileClock, FilePenLine, Files, FolderOpen, History, LoaderCircle, LockKeyhole, RefreshCw, Search, ShieldCheck, Trash2, Usb, X } from 'lucide-react';
import { api, choosePath, command } from './api';
import { useText } from './i18n';
import { RichSelect } from './RichSelect';
import { AnimatedDetails, Modal, navigateContainer } from './Motion';
import { SlotPicker, type SlotChoice } from './SlotPicker';

import type { Backup, Game, TransferRequest } from './types';

type SaveFile = {
  path: string; name: string; directory: string; relative: string; kind: 'slot' | 'persistent' | 'backup' | 'keys';
  size: number; modified: number; sha256: string; protected: boolean; metadata: Record<string, string | number | boolean | null>;
  error: string; signed: boolean | null; thumbnail: string;
};
type Details = Pick<SaveFile, 'path' | 'sha256' | 'metadata' | 'error' | 'signed' | 'thumbnail'>;
type Action = { operation: 'delete' | 'clear' | 'rename' | 'duplicate' | 'export' | 'zip'; files: SaveFile[] };
const size = (n: number) => n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`;

export function SaveManager({ game, revision, disabled, notify, onChanged, onImport, onDevice, onLink, onExportAll, onBackup, onEdit, onTransfer, backups }: {
  game: Game; revision: number; disabled: boolean; notify: (message: string, error?: boolean) => void;
  onChanged: () => Promise<unknown>; onImport: () => void; onDevice: () => void; onLink: () => void;
  onTransfer: (request: TransferRequest) => void; backups: Backup[]; onExportAll: () => void; onBackup: () => void; onEdit: (path: string) => void;
}) {
  const t = useText();
  const [files, setFiles] = useState<SaveFile[]>([]), [loading, setLoading] = useState(true), [loadError, setLoadError] = useState('');
  const [selection, setSelection] = useState<Record<string, string>>({}), [query, setQuery] = useState(''), [filter, setFilter] = useState('all'), [sort, setSort] = useState('recent');
  const [detailPath, setDetailPath] = useState(''), [detail, setDetail] = useState<Details | null>(null), [detailBusy, setDetailBusy] = useState(false);
  const [action, setAction] = useState<Action | null>(null), [destination, setDestination] = useState(''), [ack, setAck] = useState(false);
  const [slotChoice, setSlotChoice] = useState<SlotChoice>({}), [slotReady, setSlotReady] = useState(false);
  const [working, setWorking] = useState(false), [actionError, setActionError] = useState(''), [undo, setUndo] = useState<Backup | null>(null);
  useEffect(() => { if (undo && !backups.some(b => b.id === undo.id)) setUndo(null); }, [backups, undo]);
  const loadSeq = useRef(0), detailSeq = useRef(0), inFlight = useRef(false);
  const busy = disabled || working || loading;
  const refresh = useCallback(async () => {
    const sequence = ++loadSeq.current;
    setLoading(true); setLoadError('');
    try {
      const data = await api<SaveFile[]>('list_save_files', { game_id: game.id });
      if (sequence !== loadSeq.current) return;
      setFiles(data);
      setSelection(old => Object.fromEntries(data.filter(file => old[file.path] === file.sha256 && !file.protected).map(file => [file.path, file.sha256])));
      setDetailPath(old => data.some(file => file.path === old) ? old : '');
    } catch (error) { if (sequence === loadSeq.current) setLoadError(String(error)); }
    finally { if (sequence === loadSeq.current) setLoading(false); }
  }, [game.id]);
  useEffect(() => { void refresh(); return () => { loadSeq.current++; }; }, [refresh, revision, game.lastScanned]);
  useEffect(() => {
    const sequence = ++detailSeq.current;
    setDetail(null); setDetailBusy(false);
    if (!detailPath) return;
    setDetailBusy(true);
    api<Details>('save_file_details', { game_id: game.id, path: detailPath })
      .then(value => { if (sequence === detailSeq.current) setDetail(value); })
      .catch(error => { if (sequence === detailSeq.current) notify(String(error), true); })
      .finally(() => { if (sequence === detailSeq.current) setDetailBusy(false); });
    return () => { detailSeq.current++; };
  }, [detailPath, game.id, revision]);
  const visible = useMemo(() => files.filter(file => (filter === 'all' || file.kind === filter) &&
    `${file.path} ${file.metadata._save_name || ''}`.toLowerCase().includes(query.toLowerCase())).sort((a, b) =>
    sort === 'name' ? a.name.localeCompare(b.name) : sort === 'size' ? b.size - a.size : b.modified - a.modified), [files, filter, query, sort]);
  const selected = files.filter(file => selection[file.path] === file.sha256 && !file.protected);
  const selectable = visible.filter(file => !file.protected), allSelected = !!selectable.length && selectable.every(file => selection[file.path] === file.sha256);
  const previewFile = files.find(file => file.path === detailPath);
  const kind = (file: SaveFile) => ({ slot: t('剧情槽位', 'Story slot'), persistent: 'persistent', backup: t('历史副本', 'Previous copy'), keys: t('签名密钥', 'Signing keys') })[file.kind];
  const date = (value: number) => new Date(value * 1000).toLocaleString(document.documentElement.lang, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  function toggle(file: SaveFile) { setSelection(old => { const next = { ...old }; if (next[file.path]) delete next[file.path]; else next[file.path] = file.sha256; return next; }); }
  const previewSource = useRef<HTMLElement | null>(null);
  function openPreview(file: SaveFile, source: HTMLElement) {
    if (detailPath) { setDetailPath(file.path); previewSource.current = source; return; }
    previewSource.current = source;
    document.querySelectorAll<HTMLElement>('[data-preview-origin]').forEach(element => delete element.dataset.previewOrigin);
    source.dataset.previewOrigin = 'true';
    navigateContainer(() => setDetailPath(file.path), '[data-preview-origin="true"]', '.save-detail', 'save-container');
  }
  function closePreview() {
    const source = previewSource.current;
    if (!source?.isConnected) { setDetailPath(''); return; }
    source.dataset.previewOrigin = 'true';
    navigateContainer(() => setDetailPath(''), '.save-detail', '[data-preview-origin="true"]', 'save-container');
  }
  function begin(operation: Action['operation'], chosen: SaveFile[]) {
    setAction({ operation, files: chosen }); setAck(false); setActionError(''); setDestination('');
    setSlotChoice({}); setSlotReady(false);
  }
  async function sync() { await refresh(); await onChanged(); }
  async function submit() {
    if (!action || inFlight.current) return;
    inFlight.current = true; setWorking(true); setActionError('');
    try {
      const entries = action.files.map(file => ({ path: file.path, sha256: file.sha256 }));
      if (action.operation === 'export') {
        await command('export_save_package', { game_id: game.id, destination,
          paths: action.files.filter(file => file.kind === 'slot').map(file => file.path),
          expected_hashes: Object.fromEntries(entries.map(file => [file.path, file.sha256])),
          persistent_path: action.files.find(file => file.kind === 'persistent')?.path, acknowledge_persistent: ack });
        notify(t('存档包已导出。', 'Save package exported.'));
      } else if (action.operation === 'zip') {
        await api('export_save_selection', { game_id: game.id, entries, destination });
        notify(t('所选存档已导出。', 'Selected saves exported.'));
      } else {
        const allocated = ['rename', 'duplicate'].includes(action.operation)
          ? await api<{ name: string }>('allocate_slot', { game_id: game.id, source: action.files[0]?.path, ...slotChoice }) : null;
        const result = await api<{ backup: Backup }>('manage_save_files', {
          game_id: game.id, operation: action.operation, entries, name: allocated?.name || '', acknowledge_persistent: ack,
        });
        setUndo(result.backup); setSelection({});
        notify(t('操作已完成，原件已备份。', 'Operation complete. Originals backed up.'));
      }
      setAction(null);
      await sync();
    } catch (error) { setActionError(String(error instanceof Error ? error.message : error)); }
    finally { setWorking(false); inFlight.current = false; }
  }
  async function undoChange() {
    if (!undo || inFlight.current) return;
    inFlight.current = true; setWorking(true);
    try {
      await api('undo_save_change', { game_id: game.id, backup_id: undo.id });
      setUndo(null); await sync(); notify(t('已撤销，后续新建的存档已保留。', 'Undone. Later saves were preserved.'));
    } catch (error) { notify(String(error), true); }
    finally { setWorking(false); inFlight.current = false; }
  }
  async function browseExport() {
    try { const path = await choosePath('zip-export'); if (path) setDestination(path); } catch (error) { setActionError(String(error)); }
  }
  const persistentRisk = action?.operation === 'delete' && action.files.some(file => file.kind === 'persistent');
  const titles = { delete: t('删除存档', 'Delete saves'), clear: t('清空全部存档', 'Clear all story saves'), rename: t('重命名槽位', 'Rename slot'), duplicate: t('复制槽位', 'Duplicate slot'), export: t('导出存档包', 'Export save package'), zip: t('导出普通 ZIP', 'Export plain ZIP') };
  const packageFiles = selected.filter(file => file.kind === 'slot' || file.kind === 'persistent');
  const nameConflicts = packageFiles.filter(file => packageFiles.some(other => other !== file && other.name.toLowerCase() === file.name.toLowerCase()));
  const packageReady = !nameConflicts.length && packageFiles.length === selected.length && packageFiles.filter(file => file.kind === 'persistent').length <= 1;
  const exporting = action?.operation === 'export' || action?.operation === 'zip';
  const exportPersistent = action?.operation === 'export' && action.files.some(file => file.kind === 'persistent');
  const deleting = action?.operation === 'delete' || action?.operation === 'clear';
  return <section className="save-manager" aria-label={t('存档文件管理', 'Save file manager')} aria-busy={working}>
    <div className="save-manager-heading"><div><h2>{t('存档文件', 'Save files')}</h2><span className="caption">{files.length} {t('个文件', 'files')} · {size(files.reduce((n, file) => n + file.size, 0))}</span></div>
      <div className="save-heading-actions"><button className="button small-button" disabled={busy} onClick={() => onTransfer({ route: game.platform === 'windows' ? 'local' : game.analysis?.syncSupport?.adbFree ? 'sync' : 'direct', localAction: 'write', direction: 'export' })}><ArrowLeftRight size={15}/>{t('同步与分享', 'Sync & share')}</button>
        <button className="button primary small-button" disabled={busy} onClick={onImport}><ArrowDownToLine size={15}/>{t('导入存档', 'Import saves')}</button></div>
    </div>
    <div className="save-command-row">
      <AnimatedDetails className="save-more-actions" summary={t('更多操作', 'More actions')}><div className="browse-actions">
        <button className="button subtle small-button" disabled={busy} onClick={onLink}><FolderOpen size={15}/>{t('关联目录', 'Link folder')}</button>
        <button className="button subtle small-button" disabled={busy} onClick={onBackup}><ShieldCheck size={15}/>{t('立即备份', 'Back up')}</button>
        <button className="button subtle small-button" disabled={busy || !files.length} onClick={() => onTransfer({ route: 'local', direction: 'export', paths: files.filter(f => f.kind === 'slot').map(f => f.path) })}><ArrowUpFromLine size={15}/>{t('导出存档包', 'Export package')}</button>
        <button className="button subtle small-button" disabled={busy || !selected.length} onClick={() => begin('zip', selected)}>{t('导出原始文件 ZIP', 'Export raw files as ZIP')}</button>
        <button className="button danger small-button" disabled={busy || !files.some(f => f.kind === 'slot')} onClick={() => begin('clear', files.filter(f => f.kind === 'slot'))}><Trash2 size={15}/>{t('清空全部存档', 'Clear all story saves')}</button>
      </div></AnimatedDetails>
      <button className="icon-button" disabled={busy} aria-label={t('刷新存档列表', 'Refresh saves')} onClick={() => void refresh()}><RefreshCw size={15} className={loading ? 'spin' : ''}/></button>
    </div>
    {game.platform === 'android' && <p className="save-scope"><Database size={13}/>{t('本地工作副本 · 删除不会移除设备上的存档', 'Local working copies · deleting here leaves device saves intact')}</p>}
    {undo && <div className="save-undo" role="status"><ShieldCheck size={17}/><div><b>{t('原件已保留', 'Originals preserved')}</b><small>{undo.id}</small></div>
      <button className="button small-button" disabled={busy} onClick={() => void undoChange()}><History size={14}/>{t('撤销操作', 'Undo')}</button>
      <button className="icon-button" aria-label={t('收起撤销提示', 'Dismiss undo notice')} onClick={() => setUndo(null)}><X size={15}/></button></div>}
    <div className="save-filters"><label className="search"><Search size={15}/><input aria-label={t('搜索存档', 'Search saves')} placeholder={t('文件名或存档标题', 'Filename or save title')} value={query} onChange={event => setQuery(event.target.value)}/></label>
      <RichSelect value={filter} aria-label={t('文件类型', 'File type')} onChange={event => setFilter(event.target.value)}>
        <option value="all">{t('全部类型', 'All types')}</option><option value="slot">{t('剧情槽位', 'Story slots')}</option><option value="persistent">persistent</option><option value="backup">{t('历史副本', 'Previous copies')}</option><option value="keys">{t('签名密钥', 'Signing keys')}</option>
      </RichSelect>
      <RichSelect value={sort} aria-label={t('排序方式', 'Sort order')} onChange={event => setSort(event.target.value)}><option value="recent">{t('最近修改', 'Recently modified')}</option><option value="name">{t('按文件名', 'Filename')}</option><option value="size">{t('按文件大小', 'File size')}</option></RichSelect>
    </div>
    <div className="save-selection-bar" data-selected={selected.length > 0}>
      <label><input type="checkbox" disabled={busy || !selectable.length} checked={allSelected} ref={node => { if (node) node.indeterminate = !allSelected && selectable.some(file => !!selection[file.path]); }}
        onChange={() => setSelection(old => { const next = { ...old }; selectable.forEach(file => { if (allSelected) delete next[file.path]; else next[file.path] = file.sha256; }); return next; })}/><span>{selected.length ? t(`已选择 ${selected.length} 项`, `${selected.length} selected`) : t('选择文件', 'Select files')}</span></label>
      {selected.length > 0 && <div className="save-batch-actions"><button className="text-button" disabled={busy} onClick={() => setSelection({})}>{t('清除', 'Clear')}</button><button className="button small-button" disabled={busy || !packageReady} onClick={() => begin('export', packageFiles)}><ArrowUpFromLine size={14}/>{t('导出存档包', 'Export save package')}</button><button className="button danger small-button" disabled={busy} onClick={() => begin('delete', selected)}><Trash2 size={14}/>{t('删除', 'Delete')}</button></div>}
    </div>
    {nameConflicts.length > 0 && <div className="draft-notice"><b>{t('同名文件每组只能选一份', 'Select one copy of each filename')}</b>{nameConflicts.map(file => <button type="button" className="text-button selectable-path" title={file.path} key={file.path} onClick={() => toggle(file)}>{t('取消选择', 'Deselect')} · {file.path}</button>)}</div>}
    {loadError ? <div className="save-empty"><p role="alert">{loadError}</p><button className="button" onClick={() => void refresh()}>{t('重试', 'Retry')}</button></div> :
      loading && !files.length ? <div className="save-empty"><LoaderCircle className="spin" size={22}/><p>{t('读取存档文件', 'Reading save files')}</p></div> :
      !visible.length ? <div className="save-empty"><Files size={25} strokeWidth={1.2}/><p>{files.length ? t('没有匹配的文件', 'No matching files') : t('尚未导入存档', 'No saves imported')}</p>{!files.length && <button className="button" disabled={busy} onClick={onImport}><ArrowDownToLine size={15}/>{t('导入存档', 'Import saves')}</button>}</div> :
      <div className={`save-file-layout ${previewFile ? 'has-preview' : ''}`}>
        <div className="save-file-list">{visible.map(file => <div className="save-file-row" key={file.path} data-selected={!!selection[file.path]} data-active={detailPath === file.path}>
          <input type="checkbox" aria-label={t(`选择 ${file.relative}`, `Select ${file.relative}`)} disabled={file.protected || busy} checked={!!selection[file.path]} onChange={() => toggle(file)}/>
          <button className="save-file-summary" onClick={event => openPreview(file, event.currentTarget)} aria-label={t(`预览 ${file.relative}`, `Preview ${file.relative}`)} aria-expanded={detailPath === file.path}>
            <span className={`save-file-icon ${file.kind}`}>{file.protected ? <LockKeyhole size={18}/> : file.kind === 'persistent' ? <Database size={18}/> : file.kind === 'backup' ? <FileClock size={18}/> : <Files size={18}/>}</span>
            <span><b>{file.name}{file.protected && <LockKeyhole size={12}/>}</b><span>{String(file.metadata._save_name || kind(file))}</span><small title={file.path}>{file.directory}</small></span>
            <span className="save-file-time"><time>{date(file.modified)}</time><small>{size(file.size)}{file.error ? ` · ${t('未解析', 'Unparsed')}` : ''}</small></span>
          </button>
          <div className="save-row-actions">{file.kind === 'slot' && <button className="icon-button" aria-label={t(`编辑 ${file.relative}`, `Edit ${file.relative}`)} disabled={busy} onClick={() => onEdit(file.path)}><FilePenLine size={15}/></button>}
            {!file.protected && <button className="icon-button danger" aria-label={t(`删除 ${file.relative}`, `Delete ${file.relative}`)} disabled={busy} onClick={() => begin('delete', [file])}><Trash2 size={15}/></button>}</div>
        </div>)}</div>
        {previewFile && <aside className="save-detail" aria-label={t('文件预览', 'File preview')}>
          <div className="save-detail-heading"><b>{t('文件预览', 'File preview')}</b><button className="icon-button" aria-label={t('关闭文件预览', 'Close file preview')} onClick={closePreview}><X size={16}/></button></div>
          <div className="save-detail-content" key={previewFile.path}>
            {detailBusy ? <div className="save-thumbnail"><LoaderCircle className="spin" size={20}/></div> : detail?.thumbnail ? <img className="save-thumbnail" src={detail.thumbnail} alt={t('存档截图', 'Save screenshot')}/> : <div className="save-thumbnail"><Files size={29} strokeWidth={1}/><span>{t('无截图', 'No screenshot')}</span></div>}
            <h3>{previewFile.name}</h3><p>{String(previewFile.metadata._save_name || kind(previewFile))}</p>
            <dl><dt>{t('修改时间', 'Modified')}</dt><dd>{date(previewFile.modified)}</dd><dt>{t('大小', 'Size')}</dt><dd>{size(previewFile.size)}</dd>
              <dt>{t('签名', 'Signature')}</dt><dd>{previewFile.kind !== 'slot' ? '—' : previewFile.signed ? t('已包含 · 未验证', 'Present · not verified') : t('无签名 · 未验证', 'Absent · not verified')}</dd>
              <dt>{t('文件路径', 'File path')}</dt><dd className="selectable-path">{previewFile.path}</dd><dt>SHA-256</dt><dd className="save-hash">{detail?.sha256 || previewFile.sha256}</dd></dl>
            <div className="save-detail-actions">{previewFile.kind === 'slot' && <>
              <button className="button primary small-button" disabled={busy} onClick={() => onEdit(previewFile.path)}><FilePenLine size={14}/>{t('在工作台编辑', 'Edit in workbench')}</button>
              <button className="button small-button" disabled={busy} onClick={() => begin('duplicate', [previewFile])}><Copy size={14}/>{t('复制槽位', 'Duplicate')}</button>
              <button className="button small-button" disabled={busy} onClick={() => begin('rename', [previewFile])}><FilePenLine size={14}/>{t('重命名', 'Rename')}</button></>}
              <button className="button small-button" onClick={() => void api('open_path', { path: previewFile.directory }).catch(error => notify(String(error), true))}><ExternalLink size={14}/>{t('打开目录', 'Open folder')}</button></div>
            {previewFile.protected && <p className="quiet-note"><ShieldCheck size={14}/>{t('签名密钥受保护', 'Signing keys are protected')}</p>}
          </div>
        </aside>}
      </div>}
    {action && <Modal title={titles[action.operation]} disabled={working} onClose={() => setAction(null)}>
      <div className="modal-body save-operation-body">
        {deleting ? <>
          <p>{t(`将删除 ${action.files.length} 个文件。请先退出游戏。`, `Delete ${action.files.length} files. Close the game first.`)}</p>
          <p className="quiet-note"><ShieldCheck size={15}/>{t('操作前创建一次完整备份并校验，完成后可撤销。', 'Creates one verified backup before this operation. Undo is available.')}</p>
          {action.operation === 'clear' && <p className="quiet-note">{t('包括自动与快速存档，保留画廊记录与签名密钥。', 'Includes auto and quick saves; keeps gallery data and signing keys.')}</p>}
          {game.platform === 'android' && <p className="quiet-note">{t('仅删除本地工作副本，设备上的存档不变。', 'Only local working copies will be deleted. Device saves remain intact.')}</p>}
        </> : exporting ? <label className="form-label">{t('ZIP 输出路径', 'ZIP output path')}<input aria-label={t("ZIP 输出路径", "ZIP output path")} autoFocus value={destination} onChange={event => setDestination(event.target.value)} placeholder="D:\\Exports\\saves.zip"/><button className="button small-button" disabled={working} onClick={() => void browseExport()}><FolderOpen size={15}/>{t('选择位置', 'Choose location')}</button></label> :
          <SlotPicker gameId={game.id} value={slotChoice} onChange={setSlotChoice} onReady={setSlotReady} disabled={working}/>}
        <ul className="save-operation-files">{action.files.map(file => <li key={file.path}><Files size={14}/><span><b>{file.name}</b><small>{file.path}</small></span></li>)}</ul>
        {exportPersistent && <label className="save-risk"><input type="checkbox" checked={ack} disabled={working} onChange={event => setAck(event.target.checked)}/><span>{t('确认导出画廊及全局记录。', 'Confirm exporting gallery and global data.')}</span></label>}
        {persistentRisk && <label className="save-risk"><input type="checkbox" checked={ack} disabled={working} onChange={event => setAck(event.target.checked)}/><span>{t('我了解删除 persistent 会重置画廊解锁、全局记录及部分偏好。', 'I understand deleting persistent can reset gallery unlocks, global records and preferences.')}</span></label>}
        {actionError && <p className="save-action-error" role="alert">{actionError}</p>}
      </div>
      <div className="modal-footer"><button className="button subtle" data-modal-close disabled={working} onClick={() => setAction(null)}>{t('取消', 'Cancel')}</button>
        <button className={`button ${deleting ? 'danger' : 'primary'}`} disabled={working || (!!persistentRisk || !!exportPersistent) && !ack || exporting && !destination.trim() || ['rename', 'duplicate'].includes(action.operation) && !slotReady} onClick={() => void submit()}>
          {working ? <LoaderCircle size={15} className="spin"/> : deleting ? <Trash2 size={15}/> : <Check size={15}/>}
          {working ? t('正在处理', 'Working') : deleting ? t('备份并删除', 'Back up & delete') : t('确认', 'Confirm')}
        </button></div>
    </Modal>}
  </section>;
}
