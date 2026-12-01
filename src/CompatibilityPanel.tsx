import { useEffect, useRef, useState } from 'react';
import { Check, FolderOpen, LoaderCircle, ShieldCheck, X } from 'lucide-react';
import { api } from './api';
import { useText } from './i18n';
import { RichSelect } from './RichSelect';
import { AnimatedDetails } from './Motion';
import { runTask, type Task } from './tasks';
import type { Adb, Game } from './types';
type Target = { id: string; remote: string; private: boolean; writable: boolean; cleanup: boolean };
type Report = { items: { key: string; state: string; reason: string }[]; targets: Target[]; tools: { ready: boolean; buildTools: string; java: string; links: string[] } };
type Receipt = { path: string; original: string; package: string; sha256: string; slots: string[]; mode: string; verification: string; installed: boolean; launched: boolean; importConfirmed?: boolean };
export function CompatibilityPanel({ game, path, onClose, notify }: { game: Game; path: string; onClose: () => void; notify: (message: string, error?: boolean) => void }) {
  const t = useText(), ref = useRef<HTMLDialogElement>(null);
  const [serial, setSerial] = useState(''), [adb, setAdb] = useState<Adb | null>(null);
  const [report, setReport] = useState<Report | null>(null), [target, setTarget] = useState(''), [busy, setBusy] = useState(false);
  const [mode, setMode] = useState('parallel'), [receipt, setReceipt] = useState<Receipt | null>(null), [task, setTask] = useState<Task<Receipt> | null>(null);
  const [toolPath, setToolPath] = useState(''), [javaPath, setJavaPath] = useState(''), [error, setError] = useState('');
  const [slots, setSlots] = useState<{ name: string; path: string }[]>([]), [selected, setSelected] = useState<string[]>(path ? [path] : []);
  const active = task?.state === 'running' || task?.state === 'queued';
  useEffect(() => {
    ref.current?.showModal();
    api<Adb>('adb_devices').then(setAdb).catch(e => setError(String(e)));
    api<{ name: string; path: string }[]>('list_slots', { game_id: game.id }).then(setSlots).catch(e => setError(String(e)));
    return () => ref.current?.close();
  }, []);
  async function action<T>(fn: () => Promise<T>) {
    setBusy(true); setError('');
    try { return await fn(); } catch (e) { setError(String(e instanceof Error ? e.message : e)); } finally { setBusy(false); }
  }
  async function detect() {
    await action(async () => {
      const value = await api<Report>('detect_compatibility', { game_id: game.id, path, serial });
      setReport(value); setTarget(value.targets.find(v => v.writable && v.cleanup)?.id || '');
      setToolPath(value.tools.buildTools); setJavaPath(value.tools.java);
    });
  }
  useEffect(() => { void detect(); }, [serial]);
  const names: Record<string, string> = { format: t('格式可解析', 'Format parsing'), fields: t('基础字段可修改', 'Field editing'), signature: t('签名可生成', 'Save signing'), read: t('目录可读取', 'Directory reading'), write: t('目录可写入', 'Directory writing'), newSlot: t('可新增槽位', 'New save slots'), apk: t('APK 可重打包', 'APK rebuilding'), runtime: t('游戏真实读档', 'In-game load'), cleanup: t('探测清理', 'Probe cleanup') };
  const states: Record<string, string> = { available: t('可用', 'Available'), limited: t('受限', 'Limited'), unavailable: t('不可用', 'Unavailable'), unverified: t('未验证', 'Unverified') };
  return <dialog ref={ref} className="modal compatibility-modal wide" onCancel={event => { event.preventDefault(); if (!busy && !active) onClose(); }} aria-label={t('兼容性与 APK', 'Compatibility & APK')}>
    <div className="modal-header"><h2>{t('兼容性与 APK', 'Compatibility & APK')}</h2><button className="icon-button" disabled={busy || active} onClick={onClose} aria-label={t('关闭', 'Close')}><X size={18}/></button></div>
    <div className="modal-body">
      {game.platform === 'android' && <label className="form-label">{t('设备', 'Device')}<RichSelect aria-label={t('设备', 'Device')} value={serial} disabled={busy || active} onChange={e => { setReport(null); setSerial(e.target.value); }}><option value="">{t('仅检测本机', 'Local checks only')}</option>{adb?.devices.filter(d => d.status === 'device').map(d => <option key={d.serial} value={d.serial}>{d.model} · {d.serial}</option>)}</RichSelect></label>}
      <div className="compatibility-list">{report?.items.map(item => <div key={item.key} className="capability-row"><span><b>{names[item.key] || item.key}</b><small>{item.reason}</small></span><span className={`capability-state ${item.state}`}>{states[item.state]}</span></div>)}</div>
      {error && <p className="operation-error" role="alert">{error}</p>}
      {game.platform === 'android' && <>
        {!!report?.targets.length && <div className="device-association"><label className="form-label">{t('写回目标目录', 'Device destination')}<RichSelect value={target} onChange={e => setTarget(e.target.value)} aria-label={t('写回目标目录', 'Device destination')}><option value="">{t('选择目录', 'Select directory')}</option>{report.targets.map(v => <option key={v.id} disabled={!v.writable || !v.cleanup} value={v.id}>{v.private ? 'run-as · ' : ''}{v.remote}</option>)}</RichSelect></label><button className="button" disabled={!target || !path || busy || active} onClick={() => void action(async () => { await api('associate_device_target', { game_id: game.id, serial, target_id: target, paths: [path] }); notify(t('已关联目标。写回时将备份原件并核对签名。', 'Destination mapped. Writeback backs up originals and checks signatures.')); })}>{t('关联所选存档', 'Map selected save')}</button></div>}
        <div className="apk-build-section"><h3>{t('构建修改版 APK', 'Build modified APK')}</h3>
          <RichSelect aria-label={t('APK 模式', 'APK mode')} value={mode} disabled={busy || active} onChange={e => setMode(e.target.value)}><option value="parallel">{t('独立副本并存', 'Independent parallel copy')}</option><option value="original">{t('保留原包名', 'Keep original package')}</option></RichSelect>
          {mode === 'original' && <p className="risk-note">{t('重签名后通常不能覆盖官方签名的已安装版本。不会自动卸载原游戏；请先自行备份。', 'A re-signed APK usually cannot update an installation signed by the publisher. Installation never uninstalls the original game. Back up first.')}</p>}
          <fieldset className="apk-slot-list" disabled={busy || active}><legend>{t('注入槽位（最多 12 个）', 'Included slots (up to 12)')}</legend>{slots.map(slot => <label key={slot.path}><input type="checkbox" checked={selected.includes(slot.path)} onChange={e => setSelected(old => e.target.checked ? [...old, slot.path].slice(0, 12) : old.filter(p => p !== slot.path))}/>{slot.name}</label>)}{!slots.length && <p>{t('请先导入基础 .save', 'Import a source .save first')}</p>}</fieldset>
          <p className="quiet-note">{t('首次进入主菜单时导入；已有槽位保留，不自动读档。真实读档需在游戏内验证。', 'Imports on first main menu. Existing slots are preserved; saves are not loaded automatically. Verify loading inside the game.')}</p>
          {!report?.tools.ready && <div className="build-tool-config"><label className="form-label">Android Build Tools<input value={toolPath} onChange={e => setToolPath(e.target.value)} placeholder="…/build-tools/36.0.0"/></label><label className="form-label">Java<input value={javaPath} onChange={e => setJavaPath(e.target.value)} placeholder="…/bin/java.exe"/></label><button className="button" onClick={() => void action(async () => { await api('update_settings', { androidBuildTools: toolPath, javaPath }); await detect(); })}>{t('保存工具路径', 'Save tool paths')}</button><div className="tool-links">{report?.tools.links.map((url, i) => <a key={url} href={url} target="_blank" rel="noreferrer">{['Android SDK', 'apksigner', 'JDK'][i]}</a>)}</div></div>}
          <button className="button primary" disabled={!report?.tools.ready || !selected.length || busy || active} onClick={() => void action(async () => { setReceipt(null); const value = await runTask<Receipt>('build_apk', { game_id: game.id, paths: selected, mode }, setTask); if (value) setReceipt(value); })}>{busy || active ? <LoaderCircle className="spin" size={16}/> : <ShieldCheck size={16}/>} {t('校验并构建', 'Verify & build')}</button>
          {task && <div className="task-progress" role="status"><progress max={100} value={task.progress}/><span>{task.stage} · {Math.round(task.progress || 0)}% · {task.state}</span>{active && <button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消任务', 'Cancel task')}</button>}</div>}
        </div>
        {receipt && <div className="apk-receipt"><h3><Check size={17}/>{t('构建校验通过', 'Build verified')}</h3><dl><dt>{t('原包', 'Original')}</dt><dd>{receipt.original}</dd><dt>{t('目标包名', 'Target package')}</dt><dd>{receipt.package}</dd><dt>{t('槽位', 'Slots')}</dt><dd>{receipt.slots.join(', ')}</dd><dt>SHA-256</dt><dd>{receipt.sha256}</dd><dt>{t('输出', 'Output')}</dt><dd>{receipt.path}</dd></dl><AnimatedDetails summary={t('APK 签名校验', 'APK signature verification')}><pre>{receipt.verification}</pre></AnimatedDetails>
          <div className="device-buttons"><button className="button" onClick={() => void api('open_path', { path: receipt.path })}><FolderOpen size={16}/>{t('打开目录', 'Open folder')}</button><button className="button" disabled={!serial || busy} onClick={() => void action(async () => setReceipt(await api<Receipt>('install_apk', { game_id: game.id, path: receipt.path, serial })))}>{receipt.installed ? t('重新安装', 'Install again') : t('安装到设备', 'Install on device')}</button><button className="button" disabled={!receipt.installed || !serial || busy} onClick={() => void action(async () => setReceipt(await api<Receipt>('install_apk', { game_id: game.id, path: receipt.path, serial, launch: true })))}>{t('单独启动', 'Launch separately')}</button></div><p className="quiet-note">{t('安装', 'Installed')}: {String(receipt.installed)} · {t('启动进程', 'Launch process')}: {String(receipt.launched)} · {t('真实读档', 'In-game loading')}: {t('未验证', 'Unverified')}</p>
        </div>}
      </>}
    </div><div className="modal-footer"><span>{busy && <LoaderCircle className="spin" size={15}/>}</span><button className="button" disabled={busy || active} onClick={() => void detect()}>{t('重新检测', 'Check again')}</button></div>
  </dialog>;
}
