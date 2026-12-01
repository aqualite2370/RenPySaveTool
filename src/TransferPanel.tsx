import { useEffect, useRef, useState } from 'react';
import { ArrowLeftRight, Download, Upload, RefreshCw, FolderOpen, LoaderCircle, Package } from 'lucide-react';
import { api, ApiError, choosePath } from './api';
import { useText } from './i18n';
import { AnimatedDetails, Modal } from './Motion';
import { newTaskId, readTrackedTask, runTask, trackTask, type Task, type TrackedTask } from './tasks';
import { RichSelect } from './RichSelect';
import type { Adb, Game, TransferRequest } from './types';

type File = { path: string; name: string; kind: string; size: number; modified: number; sha256: string };
const SYNC_LIMIT = 10 * 1024 * 1024;
type Side = { kind: 'editor' | 'device'; serial?: string };
type BatchResult = { state: string; totalBatches: number; remainingPaths: string[]; error: string; receiptPath: string;
  batches: { syncId: string; index: number; slots: string[]; persistentIncluded: boolean; createdAt: string; expiresInSeconds: number }[] };
export function TransferPanel({ game, request = {}, onClose, onChanged, notify, onEdit }: {
  game: Game; request?: TransferRequest; onClose: () => void; onChanged: () => Promise<unknown>;
  notify: (text: string, error?: boolean) => void; onEdit?: (path: string) => void;
}) {
  const t = useText(), [route, setRoute] = useState<'local' | 'direct' | 'sync'>(request.route || 'local');
  const [direction, setDirection] = useState<'import' | 'export'>(request.direction || 'import');
  const [files, setFiles] = useState<File[]>([]), [chosen, setChosen] = useState<string[]>(request.group?.paths || request.paths || []);
  const [persistent, setPersistent] = useState(request.group?.persistentPath || '');
  const [adb, setAdb] = useState<Adb | null>(null), [source, setSource] = useState<Side>({ kind: 'device', serial: request.serial }), [target, setTarget] = useState<Side>({ kind: 'editor' });
  const [busy, setBusy] = useState(false), [task, setTask] = useState<Task | null>(null), [error, setError] = useState(''), [errorCode, setErrorCode] = useState(''), [extractFailed, setExtractFailed] = useState(false);
  const [importSkipped, setImportSkipped] = useState<{ name: string; reason: string }[]>([]);
  const [result, setResult] = useState(''), [imported, setImported] = useState(''), [path, setPath] = useState(''), [code, setCode] = useState(''), [uploaded, setUploaded] = useState('');
  const [batchResults, setBatchResults] = useState<BatchResult[]>([]);
  const [overwrite, setOverwrite] = useState(false), [ack, setAck] = useState(false), [trust, setTrust] = useState(false), [galleryAck, setGalleryAck] = useState(false);
  const [support, setSupport] = useState(game.analysis?.syncSupport), [deviceError, setDeviceError] = useState('');
  const [importMode, setImportMode] = useState<'package' | 'legacy'>('package');
  const [localMode, setLocalMode] = useState<string>(request.localAction || 'package');
  const [destination, setDestination] = useState(game.saveLocations.find(l => !/[\\/](?:save-groups|device-saves|runtime-sessions)[\\/]/.test(l.path + '/'))?.path || '');
  const [packageDestination, setPackageDestination] = useState('');
  const [closedGame, setClosedGame] = useState(false);
  const flight = useRef(false);
  const taskKey = `renpy-save-tool.transfer.${game.id}`;
  const [pending, setPending] = useState(() => readTrackedTask(taskKey));
  async function transferTask<T>(operation: string, args?: Record<string, unknown>, previous?: TrackedTask) {
    const tracked = previous ?? { id: newTaskId(), operation };
    setPending(tracked);
    try { return await trackTask<T>(taskKey, tracked, setTask, args); }
    finally { setPending(readTrackedTask(taskKey)); }
  }
  const slots = files.filter(f => f.kind === 'slot'), globalFiles = files.filter(f => f.name === 'persistent');
  const selectedSlots = slots.filter(f => chosen.includes(f.path));
  const allSelected = slots.length > 0 && selectedSlots.length === slots.length;
  const selectionBytes = selectedSlots.reduce((total, file) => total + file.size, 0)
    + (globalFiles.find(f => f.path === persistent)?.size || 0) + new TextEncoder().encode(game.saveDirectory || '').length;
  const syncExport = route === 'sync' && direction === 'export';
  const sizeExceeded = syncExport && selectionBytes > SYNC_LIMIT;
  const countExceeded = syncExport && selectedSlots.length > 100;
  const duplicateNames = new Set(selectedSlots.map(f => f.name)).size !== selectedSlots.length;
  const oversized = [...selectedSlots, ...globalFiles.filter(f => f.path === persistent)].filter(f => f.size + new TextEncoder().encode(game.saveDirectory || '').length > SYNC_LIMIT);
  function selectRecentWithinLimit() {
    let bytes = (globalFiles.find(f => f.path === persistent)?.size || 0) + new TextEncoder().encode(game.saveDirectory || '').length;
    const paths: string[] = [], names = new Set<string>();
    for (const file of [...slots].sort((a, b) => b.modified - a.modified || a.path.localeCompare(b.path))) {
      if (paths.length >= 100 || names.has(file.name) || bytes + file.size > SYNC_LIMIT) continue;
      paths.push(file.path); names.add(file.name); bytes += file.size;
    }
    setChosen(paths);
  }
  async function refreshFiles() {
    const rows = await api<File[]>('list_save_files', { game_id: game.id });
    // The gallery status groups identical mirrors without deleting their files.
    const gallery = await api<{ sources: string[]; sourceDetails?: { path: string; aliases: string[] }[] }>('gallery_status', { game_id: game.id });
    setFiles(rows.filter(f => f.name !== 'persistent' || gallery.sources.includes(f.path)));
    setChosen(old => old.filter(p => rows.some(f => f.kind === 'slot' && f.path === p)));
    setPersistent(old => gallery.sourceDetails?.find(f => f.path === old || f.aliases.includes(old))?.path
      || (gallery.sources.includes(old) ? old : ''));
  }
  useEffect(() => { void refreshFiles().catch(e => setError(String(e))); }, [game.id]);
  useEffect(() => { if (request.direction === 'export') { setSource({ kind: 'editor' }); setTarget({ kind: 'device', serial: request.serial }); } }, []);
  async function refreshDevices() { setDeviceError(''); try { setAdb(await api<Adb>('adb_devices')); } catch (e) { setDeviceError(String(e)); } }
  useEffect(() => { if (route === 'direct' && !adb) void refreshDevices(); }, [route]);
  async function action(fn: () => Promise<void>, _extraction = false) {
    if (flight.current) return;
    flight.current = true; setBusy(true); setTask(null); setError(''); setErrorCode(''); setExtractFailed(false); setResult(''); setImportSkipped([]);
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); setErrorCode(e instanceof ApiError ? e.code : 'operation-failed'); setExtractFailed(e instanceof ApiError && e.code === 'adb-extract-failed'); }
    finally { flight.current = false; setBusy(false); }
  }
  async function changed(paths: string[]) { await refreshFiles(); await onChanged(); setImported(paths.find(p => p.endsWith('.save')) || ''); }
  async function localImport() {
    const args = { game_id: game.id, path, overwrite: overwrite && ack, acknowledge: ack };
    if (importMode === 'package') {
      const data = await api<{ imported: string[]; skipped: { name: string; reason: string }[] }>('import_save_package', args);
      await changed(data.imported);
      setImportSkipped(data.skipped);
      setResult(t(`已导入 ${data.imported.length} 个，跳过 ${data.skipped.length} 个`, `Imported ${data.imported.length}, skipped ${data.skipped.length}`));
    } else {
      const data = await api<{ paths: string[]; skipped?: { name: string; reason: string }[]; count?: number }>('import_save', { ...args, report_skipped: true });
      await changed(data.paths);
      const skipped = data.skipped ?? [], count = data.count ?? data.paths.length;
      setImportSkipped(skipped);
      setResult(t(`已导入 ${count} 个，跳过 ${skipped.length} 个`, `Imported ${count}, skipped ${skipped.length}`));
    }
  }
  async function syncDownload(previous?: TrackedTask) {
    const data = await transferTask<{ imported: string[]; skipped: { name: string; reason: string }[] }>('sync_download', previous ? undefined : { game_id: game.id, sync_id: code, acknowledge: trust, overwrite: overwrite && ack }, previous);
    if (!data) return;
    await changed(data.imported); setResult(t(`已导入 ${data.imported.length} 个文件`, `Imported ${data.imported.length} files`));
    if (data.skipped.length) setError(data.skipped.map(s => `${s.name}: ${s.reason}`).join(' · '));
  }
  async function syncUpload(batch = false, previous?: TrackedTask) {
    // Keep earlier usable codes visible if a subsequent operation fails.
    const data = await transferTask<{ syncId: string } & BatchResult>('sync_upload', previous ? undefined : { game_id: game.id, paths: chosen, persistent_path: persistent, acknowledge: trust, acknowledge_persistent: galleryAck, batch }, previous);
    if (!data) return;
    if (Array.isArray(data.batches)) {
      setBatchResults(old => [...old, data]);
      setResult(t(`已上传 ${data.batches.length} / ${data.totalBatches} 批，请在游戏内逐个下载。`, `Uploaded ${data.batches.length} / ${data.totalBatches} batches. Download each in game.`));
      if (data.state !== 'complete') {
        setError(data.error); setChosen(data.remainingPaths);
        if (data.batches.some(b => b.persistentIncluded)) { setPersistent(''); setGalleryAck(false); }
      }
    } else { setUploaded(data.syncId); setResult(t('在游戏中选择 Download Sync 并输入此码', 'Choose Download Sync in the game and enter this code')); }
  }
  async function transfer(previous?: TrackedTask) {
    const fromPhone = source.kind === 'device';
    if (!previous && (fromPhone && !source.serial || target.kind === 'device' && !target.serial)) throw new ApiError(t('请选择设备', 'Choose a device'), 'device-required');
    const data = await transferTask<{ copied: string[]; paths?: string[]; skipped: { name: string; reason: string }[] }>('android_transfer', previous ? undefined : {
      game_id: game.id, source_serial: fromPhone ? source.serial : '', source_package: game.packageName,
      target_serial: target.kind === 'device' ? target.serial : '', target_package: game.packageName,
      paths: fromPhone ? undefined : chosen, overwrite, acknowledge: ack, persistent_path: fromPhone ? '' : persistent, acknowledge_persistent: galleryAck,
    }, previous);
    if (!data) return;
    await changed(data.paths || []); setResult(t(`已同步 ${data.copied.length} 个文件`, `Synced ${data.copied.length} files`));
    if (data.skipped.length) setError(data.skipped.map(s => `${s.name}: ${s.reason}`).join(' · '));
  }
  async function exportPackage() {
    const destination = packageDestination.trim();
    const expected_hashes = Object.fromEntries(files.filter(file => chosen.includes(file.path) || file.path === persistent).map(file => [file.path, file.sha256]));
    const data = await api<{ path: string }>('export_save_package', { game_id: game.id, paths: chosen, destination, expected_hashes, persistent_path: persistent, acknowledge_persistent: galleryAck });
    setResult(t('存档包已导出', 'Save package exported')); notify(data.path);
  }
  async function writeLocal(previous?: TrackedTask) {
    const data = await transferTask('write_local_saves', previous ? undefined : { game_id: game.id, paths: chosen, directory: destination, persistent_path: persistent, acknowledge_persistent: galleryAck, overwrite, acknowledge: closedGame && (!overwrite || ack) }, previous);
    if (!data) return;
    await onChanged(); setResult(t('已写入并校验，请在游戏内读取新槽位', 'Written and verified. Load the new slot in game.'));
  }
  async function checkPending() {
    if (!pending) return;
    if (pending.operation === 'sync_upload') await syncUpload(false, pending);
    if (pending.operation === 'sync_download') await syncDownload(pending);
    if (pending.operation === 'android_transfer') await transfer(pending);
    if (pending.operation === 'write_local_saves') await writeLocal(pending);
  }
  const devices = adb?.devices || [];
  const showFiles = direction === 'export' && route !== 'direct' || route === 'direct' && source.kind === 'editor';
  const canSync = !!support && !['disabled', 'unknown'].includes(support.state) &&
    ['both-entrypoints', 'one-direction-only'].includes(support.reason) &&
    (direction === 'import' ? support.upload : support.download);
  const syncReasons: Record<string, string> = {
    'game-disables-sync': t('游戏已禁用 Sync', 'Sync is disabled by this game'),
    'custom-or-dynamic-server': t('使用自定义或动态服务器，暂不支持', 'Custom or dynamic servers are unsupported'),
    'dynamic-enable-condition': t('启用条件无法静态确认', 'The enable condition cannot be verified statically'),
    'unknown-save-directory': t('尚未识别存档目录标识', 'The save directory identifier is unknown'),
    'one-direction-only': t('游戏只提供单向入口，当前方向不可用', 'The game only provides one direction; this direction is unavailable'),
    'protocol-only': t('未找到游戏内同步按钮', 'No in-game Sync controls found'),
    'no-entrypoint': t('未找到游戏内 Sync 入口', 'No in-game Sync entry found'),
  };
  function side(value: Side, set: (side: Side) => void, label: string) { return <label className="form-label">{label}<RichSelect disabled={busy} value={value.kind === 'editor' ? 'editor' : value.serial || ''} onChange={e => set(e.target.value === 'editor' ? { kind: 'editor' } : { kind: 'device', serial: e.target.value })}><option value="">{t('选择设备', 'Choose device')}</option><option value="editor">{t('本机编辑器', 'Editor')}</option>{devices.map(d => <option key={d.serial} value={d.serial} disabled={d.status !== 'device'}>{d.model} · {d.status === 'device' ? t('已连接', 'Connected') : d.status === 'unauthorized' ? t('请在手机允许 USB 调试', 'Authorize USB debugging') : d.status}</option>)}</RichSelect></label>; }
  return <Modal wide title={t('存档导入与同步', 'Import & sync saves')} onClose={onClose} disabled={busy}>
    <div className="modal-body transfer-panel">
      <div className="segmented transfer-routes">{[['local', t('本地文件', 'Local files')], ['sync', "Ren’Py Sync"], ['direct', 'ADB']].map(([key, text]) => <button key={key} disabled={busy} className={route === key ? 'selected' : ''} onClick={() => { setRoute(key as typeof route); setError(''); setExtractFailed(false); }}>{text}</button>)}</div>
      {route !== 'direct' && <div className="segmented"><button disabled={busy} className={direction === 'import' ? 'selected' : ''} onClick={() => setDirection('import')}>{t('导入到编辑器', 'Import to editor')}</button><button disabled={busy} className={direction === 'export' ? 'selected' : ''} onClick={() => setDirection('export')}>{t('导出到游戏', 'Export to game')}</button></div>}
      {route === 'local' && direction === 'import' && <>
        <label className="form-label">{t('导入类型', 'Import type')}<RichSelect value={importMode} disabled={busy} onChange={e => { setImportMode(e.target.value === 'package' ? 'package' : 'legacy'); setPath(''); }}><option value="package">{t('Ren’Py 存档包（ZIP）', 'Ren’Py save package (ZIP)')}</option><option value="legacy">{t('单个存档、目录或普通 ZIP', 'Save file, folder or plain ZIP')}</option></RichSelect></label>
        <label className="form-label">{t('导入路径', 'Import path')}<input value={path} disabled={busy} onChange={e => setPath(e.target.value)} placeholder={t('选择文件或粘贴完整路径', 'Choose a file or paste its full path')}/></label>
        <div className="browse-actions"><button className="button" disabled={busy} onClick={() => void choosePath(importMode === 'package' ? 'package-import' : 'save').then(v => { if (v) setPath(v); })}><FolderOpen size={15}/>{t('选择文件', 'Choose file')}</button>{importMode === 'legacy' && <button className="button" disabled={busy} onClick={() => void choosePath('directory').then(v => { if (v) setPath(v); })}><FolderOpen size={15}/>{t('选择目录', 'Choose folder')}</button>}</div></>}
      {route === 'local' && direction === 'export' && game.platform === 'windows' && <><label className="form-label">{t('导出方式', 'Export method')}<RichSelect disabled={busy} value={localMode} onChange={e => setLocalMode(e.target.value)}><option value="write">{t('写入游戏存档目录', 'Write to game save folder')}</option><option value="package">{t('导出存档包', 'Export save package')}</option></RichSelect></label>{localMode === 'write' && <><label className="form-label">{t('目标存档目录', 'Destination save folder')}<input value={destination} disabled={busy} onChange={e => setDestination(e.target.value)}/></label><button className="button small-button" disabled={busy} onClick={() => void choosePath('directory').then(v => { if (v) setDestination(v); })}><FolderOpen size={15}/>{t('选择目录', 'Choose folder')}</button><label className="check-line"><input type="checkbox" checked={closedGame} onChange={e => setClosedGame(e.target.checked)}/>{t('游戏已退出，确认备份并写入', 'The game is closed; back up and write')}</label></>}</>}
      {route === 'local' && direction === 'export' && (game.platform !== 'windows' || localMode === 'package') &&
        <label className="form-label">{t('存档包输出路径', 'Save package output path')}<div className="input-action">
          <input value={packageDestination} disabled={busy} onChange={event => setPackageDestination(event.target.value)}/>
          <button type="button" className="button small-button" disabled={busy} onClick={() => void choosePath('zip-export').then(value => { if (value) setPackageDestination(value); }).catch(error => setError(String(error)))}><FolderOpen size={15}/>{t('选择位置', 'Choose location')}</button>
        </div></label>}
      {route === 'sync' && <>
        {!canSync && <div className="sync-support"><span>{!support ? t('尚未检测 Sync', 'Sync has not been checked') : syncReasons[support.reason] || t('需要重新检测 Sync', 'Check Sync support again')}</span><button className="button small-button" disabled={busy} onClick={() => void action(async () => { const g = await runTask<Game>('analyze_game', { game_id: game.id }, setTask); if (g) { setSupport(g.analysis?.syncSupport); await onChanged(); } })}><RefreshCw size={14}/>{t('重新检测', 'Check again')}</button></div>}
        {direction === 'import' ? <><p>{t('在游戏内选择 Upload Sync，将同步码填在这里。无需 USB。', 'Choose Upload Sync in the game, then enter its code here. No USB needed.')}</p><label className="form-label">{t('同步码', 'Sync code')}<input value={code} placeholder="XXXXX-XXXXX" maxLength={11} disabled={busy} onChange={e => setCode(e.target.value.toUpperCase())}/></label><label className="check-line"><input type="checkbox" checked={trust} onChange={e => setTrust(e.target.checked)}/>{t('这是我自己生成或信任来源的同步码', 'I created this code or trust its source')}</label></> : <label className="check-line"><input type="checkbox" checked={trust} onChange={e => setTrust(e.target.checked)}/>{t('同意上传至 Ren’Py Sync', 'Upload to Ren’Py Sync')}</label>}
      </>}
      {route === 'direct' && <><div className="section-label"><span>ADB</span><button className="button small-button" disabled={busy} onClick={() => void refreshDevices()}><RefreshCw size={14}/>{t('刷新设备', 'Refresh devices')}</button></div><div className="transfer-row">{side(source, setSource, t('来源', 'Source'))}<button className="icon-button" disabled={busy} aria-label={t('交换方向', 'Swap direction')} onClick={() => { setSource(target); setTarget(source); }}><ArrowLeftRight size={17}/></button>{side(target, setTarget, t('目标', 'Destination'))}</div>{deviceError && <p className="operation-error">{deviceError}</p>}{adb && !devices.length && <p>{t('连接设备并在手机上允许 USB 调试，然后刷新。', 'Connect a device, authorize USB debugging, then refresh.')}</p>}</>}
      {showFiles && <><div className="transfer-selection">
        <label><input type="checkbox" aria-label={t('全选存档', 'Select all saves')} disabled={busy || !slots.length} checked={allSelected}
          ref={node => { if (node) node.indeterminate = !allSelected && selectedSlots.length > 0; }}
          onChange={() => setChosen(allSelected ? [] : slots.map(f => f.path))}/>{allSelected ? t('取消全选', 'Deselect all') : t('全选', 'Select all')}</label>
        <output aria-live="polite" className={sizeExceeded || countExceeded ? 'over-limit' : ''}>{t(`已选 ${selectedSlots.length} / ${slots.length}`, `${selectedSlots.length} / ${slots.length} selected`)} · {(selectionBytes / 1024 ** 2).toFixed(2)}{syncExport ? ' / 10 MiB' : ' MiB'}</output>
      </div>
      {syncExport && <div className="transfer-selection-tools"><button type="button" className="text-button" disabled={busy || !slots.length} onClick={selectRecentWithinLimit}>{t('按容量选择最近存档', 'Select recent saves within limit')}</button><small>{t('每次最多 100 个槽位 · 可分批传输', 'Up to 100 slots per code · transfer in batches')}</small></div>}
      <div className="transfer-slots">{slots.map(f => <label key={f.path} title={f.path}><input type="checkbox" disabled={busy} checked={chosen.includes(f.path)} onChange={e => setChosen(v => e.target.checked ? [...new Set([...v, f.path])] : v.filter(p => p !== f.path))}/>{f.name}</label>)}{!slots.length && <span>{t('暂无剧情槽位', 'No story saves')}</span>}</div>
      {sizeExceeded && <p className="compact-warning" role="alert">{t('已超过本次 Sync 的 10 MiB 容量，请减少选择或分批传输。', 'Over the 10 MiB Sync budget. Select fewer files or transfer in batches.')}</p>}
      {countExceeded && <p className="compact-warning" role="alert">{t('每个同步码最多携带 100 个槽位，请分批传输。', 'Each code supports up to 100 slots. Transfer in batches.')}</p>}
      {syncExport && oversized.length > 0 && <p className="compact-warning" role="alert">{t('以下单个文件超限，不能拆分，请改用存档包或 ADB：', 'These files individually exceed the limit. Use a save package or ADB: ')}{oversized.map(f => f.name).join(' · ')}</p>}
      {duplicateNames && <p className="compact-warning" role="alert">{t('选中了同名槽位，请只保留一个来源。', 'Duplicate slot names selected. Keep one source per name.')}</p>}
      {globalFiles.length > 0 && <label className="form-label">{t('画廊记录', 'Gallery data')}<RichSelect value={persistent} disabled={busy} onChange={e => { setPersistent(e.target.value); setGalleryAck(false); }}><option value="">{t('不附带', 'Do not include')}</option>{globalFiles.map(f => <option key={f.path} value={f.path}>{f.path}</option>)}</RichSelect></label>}{persistent && <label className="check-line"><input type="checkbox" checked={galleryAck} onChange={e => setGalleryAck(e.target.checked)}/>{t('同时发送画廊及全局记录', 'Include gallery and global data')}</label>}</>}
      <AnimatedDetails summary={t('更多选项', 'More options')}><label className="check-line"><input type="checkbox" disabled={busy} checked={overwrite} onChange={e => setOverwrite(e.target.checked)}/>{t('覆盖同名槽位', 'Overwrite same-name saves')}</label>{overwrite && <label className="check-line"><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)}/>{t('确认覆盖，原件先备份', 'Confirm overwrite; back up originals first')}</label>}</AnimatedDetails>
      {busy && task && <div role="status"><progress max={100} value={task.progress}/><span>{Math.round(task.progress)}% · {task.stage}</span><button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消', 'Cancel')}</button></div>}
      {extractFailed && <div className="transfer-recovery" role="alert"><b>{t('提取存档文件失败啦…', 'Could not extract the saves…')}</b><p>{t('如果游戏支持上传／下载云存档，您可以通过 Sync 管线获取存档哦。', 'If the game supports cloud uploads and downloads, use Sync to import your saves.')}</p><button className="button primary" onClick={() => { setRoute('sync'); setDirection('import'); setExtractFailed(false); setError(''); }}>{t('通过 Sync 导入', 'Import with Sync')}</button><AnimatedDetails summary={t('查看详情', 'View details')}><p>{error}</p><small>{errorCode}</small></AnimatedDetails></div>}
      {error && !extractFailed && <p className="operation-error" role="alert">{error}</p>}
      {errorCode === 'adb-gallery-unavailable' && <button className="button" onClick={() => { setRoute('sync'); setDirection('export'); setError(''); setErrorCode(''); }}>{t('通过 Sync 同步', 'Sync with Ren’Py Sync')}</button>}
      {pending && <div className="draft-notice" role="status"><span>{t('有一项传输结果待确认。', 'A transfer result is pending confirmation.')}</span>
        <button className="text-button" disabled={busy} onClick={() => void action(checkPending)}>{t('检查传输结果', 'Check transfer result')}</button>
        {errorCode === 'job-publication-unknown' && <button className="text-button" onClick={() => {
          if (window.confirm(t('已检查目标位置或同步结果，允许开始新任务？', 'Have you checked the destination or Sync result and want to start a new task?'))) {
            localStorage.removeItem(taskKey); setPending(null);
          }
        }}>{t('已核对，允许重试', 'Checked, allow retry')}</button>}
      </div>}
      {importSkipped.length > 0 && <ul className="save-operation-files">{importSkipped.map((row, index) => <li key={index}><span>{row.name} · {row.reason === 'slot exists' ? t('同名文件已存在', 'File already exists') : row.reason}</span></li>)}</ul>}
      {result && <p className="transfer-result">{result}</p>}{uploaded && <output className="transfer-sync-code">{uploaded}</output>}
      {batchResults.map((batchResult, index) => <div key={index} className="sync-batch-results" aria-label={t('分批同步码', 'Batch sync codes')}>
        {batchResult.batches.map(batch => <div className="sync-batch-result" key={batch.syncId}><div><b>{t(`第 ${batch.index} 批`, `Batch ${batch.index}`)}</b><small>{batch.slots.length} {t('个槽位', 'slots')}{batch.persistentIncluded ? t(' · 含画廊', ' · gallery included') : ''} · {t('有效期至', 'Expires at')} {new Date(new Date(batch.createdAt).getTime() + batch.expiresInSeconds * 1000).toLocaleTimeString()}</small></div><output className="transfer-sync-code">{batch.syncId}</output><AnimatedDetails summary={t('文件', 'Files')}><ul>{batch.slots.map(name => <li key={name}>{name}</li>)}</ul></AnimatedDetails></div>)}
        {batchResult.remainingPaths.length > 0 && <p>{t(`剩余 ${batchResult.remainingPaths.length} 个槽位未上传`, `${batchResult.remainingPaths.length} slots not uploaded`)}</p>}
        <button className="text-button" onClick={() => void api('open_path', { path: batchResult.receiptPath }).catch(e => setError(String(e)))}>{t('查看传输记录', 'Open transfer record')}</button>
      </div>)}
      {imported && onEdit && <button className="button" onClick={() => { onClose(); onEdit(imported); }}>{t('编辑此存档', 'Edit this save')}</button>}
      {direction === 'export' && (route === 'sync' || route === 'local' && localMode === 'write') && <AnimatedDetails summary={t('首次读档提示', 'First load')}><p>{t('首次读取新槽位时，请在游戏内确认信任。若画廊没有更新，确认信任后再次下载同一个同步码。设备密钥保持原样。', 'Confirm trust when loading the new story slot for the first time. If the gallery is unchanged, download the same sync code again after trusting the save. Device keys stay intact.')}</p></AnimatedDetails>}
    </div>
    <div className="modal-footer"><button className="button subtle" disabled={busy} onClick={onClose}>{t('关闭', 'Close')}</button>
      {syncExport && <button className="button" disabled={busy || !!pending || !canSync || !trust || duplicateNames || !!oversized.length || selectedSlots.length > 2000 || !selectedSlots.length && !persistent || !!persistent && !galleryAck} onClick={() => void action(() => syncUpload(true))}>{t('分批生成同步码', 'Create batch sync codes')}</button>}
      <button className="button primary" disabled={busy || !!pending || sizeExceeded || countExceeded || showFiles && duplicateNames || route === 'local' && direction === 'import' && !path.trim() || route === 'local' && direction === 'export' && (localMode === 'write' ? !destination.trim() || !closedGame || overwrite && !ack : !packageDestination.trim()) || route === 'sync' && (!canSync || !trust || direction === 'import' && !code.trim()) || showFiles && (!selectedSlots.length && !persistent || !!persistent && !galleryAck)} onClick={() => void action(route === 'direct' ? transfer : route === 'sync' ? direction === 'import' ? syncDownload : () => syncUpload() : direction === 'import' ? localImport : localMode === 'write' ? writeLocal : exportPackage, route === 'direct' && source.kind === 'device')}>
        {busy ? <LoaderCircle size={15} className="spin"/> : direction === 'import' ? <Download size={15}/> : <Upload size={15}/>}{route === 'direct' ? t('开始同步', 'Sync now') : route === 'sync' ? direction === 'import' ? t('下载到编辑器', 'Download to editor') : t('生成同步码', 'Create sync code') : direction === 'import' ? t('导入', 'Import') : localMode === 'write' ? t('备份并写入', 'Back up & write') : t('导出存档包', 'Export package')}
      </button></div>
  </Modal>;
}
