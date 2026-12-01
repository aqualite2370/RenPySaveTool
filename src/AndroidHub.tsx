import { useEffect, useRef, useState } from 'react';
import { ArrowDownToLine, ArrowRight, Check, Download, LoaderCircle, RefreshCw, ShieldCheck, Smartphone, Usb } from 'lucide-react';
import { api, ApiError } from './api';
import { useText } from './i18n';
import { Modal, AnimatedDetails } from './Motion';
import { RichSelect } from './RichSelect';
import { newTaskId, readTrackedTask, runTask, trackTask, type Task, type TrackedTask } from './tasks';
import type { Adb, Game, TransferRequest } from './types';

type Version = { package?: string; versionName?: string; versionCode?: string };
type Installed = Version & { package: string; parallel: boolean; versionState: string };
type Match = { gameId: string; name: string; package: string; local: Version; installed: Installed[]; error: string };
type Inventory = { serial: string; games: Match[]; packages: string[] };
type DeviceApp = { package: string; state: 'confirmed' | 'probable' | 'no-features' | 'unknown'; evidence: string[]; reason: string; split: boolean; importable: boolean };
type Discovery = { serial: string; apps: DeviceApp[] };
type Target = { id: string; remote: string; private: boolean; writable: boolean; cleanup: boolean };
type CheckResult = { package: string; local: Version; remote: Version; versionState: string; running: boolean; targets: Target[]; signatures: { path: string; state: string; reason: string }[]; canWrite: boolean };
type Deployment = { path: string; package: string; installed: boolean; launched: boolean; slots: string[]; runtimeLoad: string };
export function AndroidHub({ games, onOpen, onRefresh, notify, onTransfer }: {
  games: Game[]; onTransfer: (gameId: string, request: TransferRequest) => void; onOpen: (id: string) => void; onRefresh: () => Promise<unknown>; notify: (text: string, error?: boolean) => void;
}) {
  const t = useText(), [adb, setAdb] = useState<Adb | null>(null), [serial, setSerial] = useState('');
  const [inventory, setInventory] = useState<Inventory | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [task, setTask] = useState<Task | null>(null), [query, setQuery] = useState(''), [showApps, setShowApps] = useState(false);
  const [discovery, setDiscovery] = useState<Discovery | null>(null), [appFilter, setAppFilter] = useState('games');
  const [discovering, setDiscovering] = useState(false);
  const [deviceRevision, setDeviceRevision] = useState(0), currentSerial = useRef('');
  currentSerial.current = serial;
  const [selected, setSelected] = useState<Match | null>(null), [packageName, setPackageName] = useState(''), [check, setCheck] = useState<CheckResult | null>(null);
  const [slots, setSlots] = useState<{ path: string; name: string }[]>([]), [chosen, setChosen] = useState<string[]>([]), [target, setTarget] = useState('');
  const [mode, setMode] = useState('parallel'), [acknowledge, setAcknowledge] = useState(false), [deployment, setDeployment] = useState<Deployment | null>(null);
  const checkRequest = useRef(0), active = useRef(false);
  const deployKey = 'renpy-save-tool.android-deploy';
  const [pendingDeploy, setPendingDeploy] = useState(() => readTrackedTask(deployKey));
  const [deployUnknown, setDeployUnknown] = useState(false);
  async function deploy(previous?: TrackedTask) {
    if (!previous && !selected) return;
    const tracked = previous ?? { id: newTaskId(), operation: 'android_deploy' };
    setPendingDeploy(tracked); setDeployUnknown(false);
    try {
      const value = await trackTask<Deployment>(deployKey, tracked, setTask,
        previous ? undefined : { game_id: selected!.gameId, serial, paths: chosen, mode });
      if (value) {
        setDeployment(value); await onRefresh();
        notify(t('已安装。请在游戏主菜单确认导入。', 'Installed. Confirm import at the game main menu.'));
      }
    } catch (error) {
      setDeployUnknown(error instanceof ApiError && error.code === 'job-publication-unknown');
      throw error;
    } finally { setPendingDeploy(readTrackedTask(deployKey)); }
  }
  const version = (value?: Version) => value?.versionName ? `${value.versionName} · ${value.versionCode || '—'}` : value?.versionCode || t('未知', 'Unknown');
  async function action<T>(operation: () => Promise<T>) {
    if (active.current) return;
    active.current = true; setBusy(true); setError(''); setTask(null);
    try { return await operation(); } catch (error) { setError(String(error instanceof Error ? error.message : error)); }
    finally { active.current = false; setBusy(false); }
  }
  async function refreshDevices() {
    await action(async () => {
      const value = await api<Adb>('adb_devices'); setAdb(value);
      setSerial(previous => value.devices.some(device => device.serial === previous && device.status === 'device') ? previous : '');
      setDeviceRevision(value => value + 1);
    });
  }
  useEffect(() => { setInventory(null); setDiscovery(null); setCheck(null); checkRequest.current++; }, [serial]);
  const gameKey = games.filter(game => game.platform === 'android').map(game => game.id).join('/');
  useEffect(() => { if (serial) void scan(); }, [serial, gameKey, deviceRevision]);
  async function scan() {
    if (!serial) return;
    const expected = serial;
    await action(async () => {
      const value = await runTask<Inventory>('android_inventory', { serial }, setTask);
      if (value && value.serial === expected && currentSerial.current === expected) setInventory(value);
    });
  }
  async function discoverApps() {
    if (!serial) return;
    const expected = serial;
    await action(async () => {
      setDiscovering(true); setShowApps(true);
      try {
        const result = await runTask<Discovery>('android_scan_apps', { serial: expected }, setTask);
        if (result && result.serial === expected && currentSerial.current === expected) setDiscovery(result);
      } finally { setDiscovering(false); }
    });
  }
  async function open(match: Match) {
    setSelected(match); setSlots([]); setCheck(null); setDeployment(null); setChosen([]); setAcknowledge(false); setMode('parallel'); setError(''); setTask(null);
    const packageValue = match.installed.find(app => !app.parallel)?.package || match.installed[0]?.package || match.package;
    setPackageName(packageValue);
    try { setSlots(await api('list_slots', { game_id: match.gameId })); } catch (error) { setError(String(error)); }
  }
  useEffect(() => {
    if (!selected || !serial || !selected.installed.some(app => app.package === packageName)) return;
    const id = ++checkRequest.current; setCheck(null); setTarget('');
    api<CheckResult>('android_check', { game_id: selected.gameId, serial, package: packageName }).then(value => {
      if (id !== checkRequest.current) return;
      setCheck(value); setTarget(value.targets.find(target => target.writable && target.cleanup)?.id || '');
    }).catch(error => { if (id === checkRequest.current) setError(String(error)); });
    return () => { checkRequest.current++; };
  }, [selected, serial, packageName]);
  const selectedInstalled = selected?.installed.some(app => app.package === packageName);
  const signaturesReady = check && chosen.every(path => check.signatures.some(row => row.path === path && row.state === 'available'));
  const ready = !!check && !check.running && !!target && !!chosen.length && signaturesReady && (check.versionState === 'same' || acknowledge);
  const androidGames = games.filter(game => game.platform === 'android');
  const listed = (inventory?.games || []).filter(game => game.name.toLowerCase().includes(query.toLowerCase()));
  const appRows: DeviceApp[] = discovery?.apps || (inventory?.packages || []).map(packageValue => ({ package: packageValue, state: 'unknown', evidence: [], reason: '', split: false, importable: false }));
  const visibleApps = appRows.filter(app => app.package.toLowerCase().includes(query.toLowerCase()) && (!discovery || appFilter === 'all' || app.state === 'confirmed' || app.state === 'probable'));
  const appState = (state: DeviceApp['state']) => state === 'confirmed' ? t('Ren’Py 特征已确认', 'Ren’Py features confirmed') : state === 'probable' ? t('疑似 Ren’Py', 'Likely Ren’Py') : state === 'no-features' ? t('未发现特征', 'No features found') : t('未确认', 'Unverified');
  return <section className="android-hub" aria-label={t('连接安卓设备', 'Connect Android device')}>
    {pendingDeploy && <div className="draft-notice" role="status"><span>{t('有一项安装结果待确认。', 'An installation result is pending confirmation.')}</span>
      <button className="text-button" disabled={busy} onClick={() => void action(() => deploy(pendingDeploy))}>{t('检查安装结果', 'Check installation result')}</button>
      {deployUnknown && <button className="text-button" onClick={() => { if (window.confirm(t('确认已核对设备上的安装状态？', 'Have you checked the installation on the device?'))) { localStorage.removeItem(deployKey); setPendingDeploy(null); } }}>{t('已核对，允许重试', 'Checked, allow retry')}</button>}
    </div>}
    <div className="android-hub-heading"><span className="android-hub-symbol"><Usb size={24} strokeWidth={1.4}/></span><div><h2>{t('连接安卓设备', 'Connect Android device')}</h2></div><div className="android-hub-actions">{serial && <button className="text-button" disabled={busy} onClick={() => setSerial('')}>{t('取消选择', 'Deselect')}</button>}<button className="button" disabled={busy} onClick={() => void refreshDevices()}><RefreshCw size={15} className={busy ? 'spin' : ''}/>{t('检测设备', 'Find devices')}</button></div></div>
    {adb?.devices.length ? <div className="android-devices">{adb.devices.map(device => <button key={device.serial} disabled={busy || device.status !== 'device'} aria-pressed={serial === device.serial} className={`android-device ${serial === device.serial ? 'active' : ''}`} onClick={() => setSerial(device.serial)}><Smartphone size={19}/><span><b>{device.model}</b><small>{device.serial} · {device.status === 'device' ? (serial === device.serial ? t('已选择', 'Selected') : t('点击连接', 'Select to connect')) : device.status === 'unauthorized' ? t('请在手机上允许 USB 调试', 'Allow USB debugging on the phone') : t('设备离线', 'Offline')}{/^emulator-|sdk.gphone|emulator/i.test(`${device.serial} ${device.model}`) ? ` · ${t('模拟器', 'Emulator')}` : ''}</small></span>{serial === device.serial && <Check size={15}/>}</button>)}</div> : <div className="android-connect-empty"><Smartphone size={22}/><span>{adb?.available === false ? t('未找到 ADB，请安装 Android SDK Platform-Tools 并将其加入 PATH。', 'Install Android SDK Platform-Tools and add platform-tools to PATH.') : !adb ? t('连接手机并开启 USB 调试，然后点击「检测设备」。', 'Connect a phone with USB debugging enabled, then choose Find devices.') : t('未检测到设备，请检查 USB 连接与调试授权。', 'No devices found. Check the USB connection and debugging authorization.')}</span></div>}
    {serial && <><div className="android-game-toolbar"><span>{t('资料库游戏', 'Library games')} <small>{inventory?.games.length ?? androidGames.length}</small></span><label className="search"><input aria-label={t('搜索设备游戏', 'Search device games')} value={query} onChange={event => setQuery(event.target.value)} placeholder={t('搜索游戏或应用…', 'Search games or apps…')}/></label><button className="text-button" disabled={busy} onClick={() => void scan()}>{t('重新匹配', 'Match again')}</button><button className="button small-button" disabled={busy} onClick={() => void discoverApps()}><Smartphone size={15}/>{t('识别 Ren’Py 游戏', 'Find Ren’Py games')}</button><button className="text-button" onClick={() => setShowApps(value => !value)}>{showApps ? t('收起应用', 'Hide apps') : t('手机应用', 'Device apps')}</button></div>
      {listed.length ? <div className="android-game-list">{listed.map(match => <div className="android-game-row" key={match.gameId}><span className="android-game-icon"><Smartphone size={19}/></span><div className="android-game-name"><b>{match.name}</b><small>{match.package || '—'}</small></div><div className="android-game-version"><small>{t('本机 APK', 'Local APK')}</small><span>{version(match.local)}</span></div><div className="android-game-status"><span className={`tag ${match.installed.some(app => app.versionState === 'same') ? 'green' : 'warm'}`}>{!match.installed.length ? t('未安装', 'Not installed') : match.installed.some(app => app.versionState === 'same') ? t('版本一致', 'Same version') : match.installed.some(app => app.versionState === 'different') ? t('版本不同', 'Different version') : t('版本未知', 'Version unknown')}</span><small>{match.installed.length ? version(match.installed[0]) : t('可安装并导入槽位', 'Install with selected slots')}</small></div><button className="button small-button" disabled={busy || !!match.error} onClick={() => onTransfer(match.gameId, { route: 'direct', direction: 'import', serial })}>{t('存档管理', 'Manage saves')}</button><AnimatedDetails summary={t('更多', 'More')}><button className="button small-button" disabled={busy || !!match.error} onClick={() => void open(match)}>{match.installed.length ? t('检查存档', 'Check saves') : t('安装与导入', 'Install & import')}<ArrowRight size={14}/></button></AnimatedDetails></div>)}</div> : <p className="quiet-note">{busy ? t('正在检索设备上的游戏…', 'Matching installed games…') : t('先导入 APK，或从手机应用中读取游戏。', 'Import an APK, or read a game from device apps.')}</p>}
      {showApps && <div className="android-discovery">
        <div className="android-discovery-heading"><span>{discovery ? t(`已检查 ${discovery.apps.length} 个应用`, `${discovery.apps.length} apps checked`) : t('点击「识别 Ren’Py 游戏」检查已安装应用。', 'Choose Find Ren’Py games to inspect installed apps.')}</span>{discovery && <RichSelect aria-label={t('应用筛选', 'Filter apps')} value={appFilter} onChange={event => setAppFilter(event.target.value)}><option value="games">{t('Ren’Py 与疑似游戏', 'Ren’Py & likely games')}</option><option value="all">{t('所有已检查应用', 'All inspected apps')}</option></RichSelect>}</div>
        {discovery && !visibleApps.length && <p className="quiet-note">{t('没有匹配的结果，可切换到所有应用查看检测详情。', 'No matching results. Choose all apps for detection details.')}</p>}
        <div className="android-app-list">{visibleApps.map(app => <div key={app.package}><div className="android-app-identity"><code>{app.package}</code>{discovery && <span className={`tag ${app.state === 'confirmed' ? 'green' : ''}`}>{appState(app.state)}</span>}{!!app.evidence.length && <small>{app.evidence.join(' · ')}</small>}{app.reason && <small>{app.reason}</small>}</div><button className="text-button" disabled={busy || (!!discovery && !app.importable)} onClick={() => void action(async () => { const expected = serial; const imported = await runTask<Game>('android_import', { serial: expected, package: app.package }, setTask); if (imported) { await onRefresh(); if (currentSerial.current === expected) { notify(t('设备游戏已导入', 'Device game imported')); onOpen(imported.id); } } })}><ArrowDownToLine size={14}/>{t('读取 APK', 'Read APK')}</button></div>)}</div>
      </div>}
    </>}
    {error && !selected && <p className="operation-error" role="alert">{error}</p>}
    {busy && !selected && task && <div className="task-progress" role="status"><progress max={100} value={task.progress}/><span>{discovering ? t('识别已安装应用', 'Inspecting installed apps') : task.stage} · {Math.round(task.progress)}%</span><button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消', 'Cancel')}</button></div>}
    {selected && <Modal wide title={selected.name} disabled={busy} onClose={() => { setSelected(null); setError(''); checkRequest.current++; }}>
      <div className="modal-body android-deployment">
        <div className="android-package-summary"><ShieldCheck size={19}/><div><b>{t('设备安装与存档', 'Device installation & saves')}</b><small>{serial} · {selected.package} · {version(selected.local)}</small></div><button className="text-button" disabled={busy} onClick={() => { setSelected(null); onOpen(selected.gameId); }}>{t('打开编辑器', 'Open editor')}<ArrowRight size={14}/></button></div>
        {!!selected.installed.length && <label className="form-label">{t('设备游戏', 'Installed game')}<RichSelect aria-label={t('设备游戏', 'Installed game')} value={packageName} disabled={busy} onChange={event => { setPackageName(event.target.value); setAcknowledge(false); }}>{selected.installed.map(app => <option key={app.package} value={app.package}>{app.package} · {version(app)}{app.parallel ? t(' · 独立副本', ' · Parallel copy') : ''}</option>)}</RichSelect></label>}
        {selectedInstalled && !check && !error && <p className="quiet-note"><LoaderCircle className="spin" size={15}/>{t('检查目录、签名与游戏进程…', 'Checking directories, signatures and game process…')}</p>}
        {check && <div className="android-check-grid"><div><small>{t('版本', 'Version')}</small><b>{check.versionState === 'same' ? t('一致', 'Same') : check.versionState === 'different' ? t('不同', 'Different') : t('未确认', 'Unverified')}</b></div><div><small>{t('游戏进程', 'Game process')}</small><b>{check.running ? t('运行中 · 请退出', 'Running · close first') : t('已退出', 'Stopped')}</b></div><div><small>{t('可写目录', 'Writable directories')}</small><b>{check.targets.filter(target => target.writable && target.cleanup).length}</b></div><div><small>{t('真实读档', 'In-game loading')}</small><b>{t('未验证', 'Unverified')}</b></div></div>}
        <fieldset className="apk-slot-list" disabled={busy}><legend>{t('选择存档（最多 12 个）', 'Select saves (up to 12)')}</legend>{slots.map(slot => <label key={slot.path}><input type="checkbox" checked={chosen.includes(slot.path)} onChange={event => setChosen(value => event.target.checked ? [...value, slot.path].slice(0, 12) : value.filter(path => path !== slot.path))}/><span>{slot.name}</span>{check && <small className={check.signatures.find(row => row.path === slot.path)?.state === 'available' ? 'signature-ready' : ''}>{check.signatures.find(row => row.path === slot.path)?.state === 'available' ? t('签名可用', 'Signature accepted') : t('签名未通过 / 未验证', 'Signature rejected / unverified')}</small>}</label>)}{!slots.length && <p>{t('在工作台创建或导入存档后，可选择安装与导入。', 'Create or import a save in the workbench before installing with saves.')}</p>}</fieldset>
        {check && !!chosen.length && check.signatures.filter(row => chosen.includes(row.path) && row.state !== 'available').map(row => <p className="risk-note" key={row.path}>{row.reason || t('尚未找到可写目录，可使用独立 APK 导入。', 'No writable directory. Use parallel APK import.')}</p>)}
        {check && <button className="button" disabled={busy} onClick={() => { const id = selected.gameId; setSelected(null); onTransfer(id, { route: 'direct', direction: 'export', serial }); }}>{t('存档导入与同步', 'Import & sync saves')}</button>}
        <div className="android-install"><h3>{t('安装并导入存档', 'Install & import saves')}</h3><RichSelect aria-label={t('安装模式', 'Installation mode')} value={mode} disabled={busy} onChange={event => setMode(event.target.value)}><option value="parallel">{t('独立副本并存', 'Independent parallel copy')}</option><option value="original">{t('保留原包名', 'Keep original package')}</option></RichSelect>
          <p className="quiet-note">{t('安装后启动游戏，首次主菜单导入；保留已有槽位，不自动读档。', 'Launches after installation; imports at the first main menu. Existing slots are preserved; no automatic load.')}</p>
          {mode === 'original' && <p className="risk-note">{t('重签名 APK 通常不能覆盖原版，不会卸载原游戏。', 'A re-signed APK usually cannot update the original. The original game will not be uninstalled.')}</p>}
          <button className="button primary" disabled={busy || !chosen.length || !!deployment?.installed || !!pendingDeploy} onClick={() => void action(() => deploy())}><Download size={16}/>{t('一键安装并导入', 'Install & import')}</button>
        </div>
        {busy && task && <div className="task-progress" role="status"><progress max={100} value={task.progress}/><span>{task.stage} · {Math.round(task.progress)}%</span>{!['installing-device'].includes(task.stage) && <button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消', 'Cancel')}</button>}</div>}
        {deployment && <div className="apk-receipt"><b>{deployment.installed ? t('安装成功', 'Installed') : t('未安装', 'Not installed')}</b><p>{deployment.package}</p><p>{t('启动', 'Launch')}: {deployment.launched ? t('已确认前台进程', 'Foreground process confirmed') : t('未确认', 'Unverified')}</p><p>{t('导入与真实读档：请在游戏内确认', 'Import and loading: verify in game')}</p><small>{deployment.path}</small></div>}
        {error && <p className="operation-error" role="alert">{error}</p>}
      </div>
    </Modal>}
  </section>;
}
