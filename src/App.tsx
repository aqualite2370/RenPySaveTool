import { useDraftCloseGuard } from './editorDrafts';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import {
  ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUpFromLine, BookOpen, Check, CheckCheck,
  ChevronDown, ChevronRight, CircleHelp, Clock3, Code2, Copy, Database, Ellipsis,
  ExternalLink, FileArchive, FileCode2, FilePlus2, Files, Folder, FolderOpen,
  HardDrive, History, Image, LayoutGrid, List, LoaderCircle, LockKeyhole, Monitor,
  MoreHorizontal, Plus, RefreshCw, Search, Settings2, ShieldCheck, Smartphone,
  Sparkles, Terminal, Unplug, Usb, X, Trash2,
} from 'lucide-react';
import { api, choosePath } from './api';
import { Workbench } from './Workbench';
import { DataDirectory } from './DataDirectory';
import { RichSelect } from './RichSelect';
import { SaveManager } from './SaveManager';
import { AndroidHub } from './AndroidHub';
import { GameSetup } from './GameSetup';
import { TransferPanel } from './TransferPanel';
import { GalleryPanel } from './GalleryPanel';
import { Help, QqDialog } from './Help';
import { AnimatedDetails, Modal, Toast, usePageMotion, navigateContainer } from './Motion';
import { runTask, type Task } from './tasks';
import { LocaleContext, localizedError } from './i18n';
import { tx, setTranslationLocale } from './translations';
import type { Adb, Backup, Bootstrap, Device, Field, Game, Settings, TransferRequest } from './types';

type View = 'library' | 'backups' | 'settings';
type Tab = 'workbench' | 'unlock' | 'saves';
type PathIntent = 'import' | 'saveDir' | 'backupRoot';
type Notice = { message: string; error?: boolean };
const initial: Bootstrap = { games: [], backups: [], settings: { adbPath: '', backupRoot: '', theme: 'light' }, dataDir: '', version: '0.3.2', adbAvailable: false };
const bytes = (n: number) => n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : n >= 1024 ? `${(n / 1024).toFixed(1)} KB` : `${n} B`;
const date = (value?: string) => value ? new Intl.DateTimeFormat(document.documentElement.lang === 'en' ? 'en-GB' : 'zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value)) : tx("尚无记录");
const platform = (game: Game) => game.platform === 'android' ? 'Android' : 'Windows';

function Brand({ small = false }: { small?: boolean }) {
  return <span className={`brand-mark ${small ? 'small' : ''}`} aria-hidden="true"><svg viewBox="0 0 40 40" fill="none"><path d="M20 14v4c0 3-9 3-9 7m9-7c0 3 9 3 9 7" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/><rect x="16" y="5" width="8" height="9" rx="2.5" fill="currentColor"/><rect x="7" y="25" width="8" height="9" rx="2.5" stroke="currentColor" strokeWidth="2"/><rect x="25" y="25" width="8" height="9" rx="2.5" fill="currentColor" opacity=".65"/></svg></span>;
}

const iconCache = new Map<string, Promise<string>>();
function useGameIcon(game: Game) {
  const [icon, setIcon] = useState('');
  useEffect(() => {
    let alive = true;
    setIcon('');
    const key = `${game.id}/${game.analysis?.analyzedAt || game.importedAt}`;
    if (!iconCache.has(key)) iconCache.set(key, api<{ dataUrl: string }>('game_icon', { game_id: game.id }).then(value => value.dataUrl).catch(() => { iconCache.delete(key); return ''; }));
    iconCache.get(key)!.then(value => { if (alive) setIcon(value); });
    return () => { alive = false; };
  }, [game.id, game.analysis?.analyzedAt, game.importedAt]);
  return icon;
}
function GameIcon({ game }: { game: Game }) {
  const icon = useGameIcon(game);
  return icon ? <img src={icon} alt="" onError={event => { event.currentTarget.style.display = 'none'; }}/> : <BookOpen size={13}/>;
}
function Cover({ game, compact = false }: { game: Game; compact?: boolean }) {
  const icon = useGameIcon(game);
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [icon]);
  const seed = [...game.name].reduce((sum, c) => sum + c.charCodeAt(0), 0) % 4;
  if (icon && !failed) return <div className={`cover game-artwork ${compact ? 'compact' : ''}`} aria-hidden="true"><img className="cover-artwork-backdrop" src={icon} alt=""/><img className="cover-game-icon" src={icon} alt="" onError={() => setFailed(true)}/></div>;
  return <div className={`cover cover-${seed} ${compact ? 'compact' : ''}`} aria-hidden="true">
    <div className="cover-orbit orbit-one"/><div className="cover-orbit orbit-two"/>
    <div className="cover-hill hill-back"/><div className="cover-hill hill-front"/>
    <span className="cover-number">{game.platform === 'android' ? 'A' : 'W'} / {String(seed + 1).padStart(2, '0')}</span>
    <BookOpen className="cover-book" strokeWidth={.8}/>
  </div>;
}

function Tag({ children, tone = '' }: { children: ReactNode; tone?: string }) {
  return <span className={`tag ${tone}`}>{children}</span>;
}

function Empty({ icon = <Files/>, title, children }: { icon?: ReactNode; title: string; children: ReactNode }) {
  return <div className="empty"><span className="empty-icon">{icon}</span><h3>{title}</h3><div>{children}</div></div>;
}

function Toggle({ checked, onChange, label, disabled = false }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return <button type="button" role="switch" aria-checked={checked} aria-label={label} className="toggle" disabled={disabled} data-on={checked} onClick={() => onChange(!checked)}><span/></button>;
}

export function App() {
  const mainRef = useRef<HTMLElement>(null);
  const [data, setData] = useState<Bootstrap>(initial);
  const [importedPath, setImportedPath] = useState('');
  const [slotRevision, setSlotRevision] = useState(0);
  const [ready, setReady] = useState(false);
  const [view, setView] = useState<View>('library');
  const [selected, setSelected] = useState('');
  const [tab, setTab] = useState<Tab>('workbench');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [listView, setListView] = useState(false);
  const [busy, setBusy] = useState('');
  const [importTask, setImportTask] = useState<Task<Game> | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [pathIntent, setPathIntent] = useState<PathIntent | null>(null);
  const [inputPath, setInputPath] = useState('');
  const [transfer, setTransfer] = useState<TransferRequest | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState<Backup | null>(null);
  const [confirm, setConfirm] = useState<Backup | null>(null);
  const [dragging, setDragging] = useState(false);
  const [showHelp, setShowHelp] = useState(false), [showQq, setShowQq] = useState(false), qqTrigger = useRef<HTMLElement | null>(null);
  const [setupGame, setSetupGame] = useState(() => new URLSearchParams(location.search).get('setup') || '');
  const game = data.games.find(g => g.id === selected);
  const locale = data.settings.locale || 'zh';
  setTranslationLocale(locale);
  useDraftCloseGuard(locale === 'en' ? 'The draft could not be saved. Exit anyway?' : '草稿尚未写入。仍要退出吗？');
  usePageMotion(mainRef, `${view}:${selected}:${tab}`);
  const currentBackups = data.backups.filter(b => !selected || b.gameId === selected);

  const notify = useCallback((message: string, error = false) => setNotice({ message, error }), []);
  useEffect(() => { if (!notice) return; const timer = setTimeout(() => setNotice(null), notice.error ? 10000 : 4500); return () => clearTimeout(timer); }, [notice]);
  const refresh = useCallback(async () => { const state = await api<Bootstrap>('bootstrap'); setData(state); setReady(true); return state; }, []);
  useEffect(() => {
    if (!showHelp) return;
    const open = (event: Event) => { qqTrigger.current = (event as CustomEvent<{ trigger: HTMLElement }>).detail?.trigger || document.activeElement as HTMLElement; setShowQq(true); };
    document.addEventListener('rpsb:help-qq', open);
    return () => document.removeEventListener('rpsb:help-qq', open);
  }, [showHelp]);
  useEffect(() => { refresh().catch(error => { notify(String(error), true); setReady(true); }); }, [refresh, notify]);
  useEffect(() => {
    if (!selected || setupGame || !game) return;
    if (!sessionStorage.getItem('renpy-save-tool.setup-offered') && !game.saveCount && !game.saveLocations.length) {
      sessionStorage.setItem('renpy-save-tool.setup-offered', '1');
      setSetupGame(selected);
    }
  }, [selected, setupGame, game]);
  useEffect(() => {
    document.documentElement.dataset.theme = data.settings.theme;
    delete document.documentElement.dataset.reduceMotion;
    document.documentElement.lang = locale === 'en' ? 'en' : 'zh-CN';
    document.title = tx("Ren'Py 存档工具");
  }, [data.settings]);

  async function run<T>(label: string, operation: () => Promise<T>, success?: string): Promise<T | undefined> {
    if (busy) return;
    setBusy(label);
    try { const value = await operation(); await refresh(); if (success) notify(success); return value; }
    catch (error) { notify(error instanceof Error ? error.message : String(error), true); }
    finally { setBusy(''); setImportTask(null); }
  }

  const importPath = useCallback(async (path: string) => {
    setBusy(tx("正在读取游戏与脚本"));
    try {
      const imported = await runTask<Game>('import_game', { path }, setImportTask);
      if (!imported) return;
      await refresh(); setSelected(imported.id); setView('library'); setTab('workbench'); setPathIntent(null); setInputPath(''); setImportedPath('');
      notify(imported.saveCount ? tx(`已导入 ${imported.name}，原始存档已自动备份。`) : tx(`已导入 ${imported.name}。`));
    } catch (error) { notify(error instanceof Error ? error.message : String(error), true); }
    finally { setBusy(''); setImportTask(null); }
  }, [refresh, notify]);

  useEffect(() => {
    if (!isTauri()) return;
    let stop: (() => void) | undefined;
    import('@tauri-apps/api/webview').then(async ({ getCurrentWebview }) => {
      stop = await getCurrentWebview().onDragDropEvent(event => {
        if (event.payload.type === 'over') setDragging(true);
        else if (event.payload.type === 'leave') setDragging(false);
        else if (event.payload.type === 'drop') { setDragging(false); if (event.payload.paths[0]) void importPath(event.payload.paths[0]); }
      });
    });
    return () => stop?.();
  }, [importPath]);

  function openTransfer(request: TransferRequest = {}) { setSetupGame(''); setView('library'); setTab('saves'); setTransfer(request); }

  function openPathDialog(intent: PathIntent) { setInputPath(''); setPathIntent(intent); }
  async function browse(directory = false) {
    const kind = directory ? 'directory' : pathIntent === 'import' ? 'game' : 'directory';
    const path = await choosePath(kind);
    if (path) setInputPath(path);
  }

  async function submitPath() {
    if (!inputPath.trim() || !pathIntent) return;
    if (pathIntent === 'import') { await importPath(inputPath); return; }
    const result = await run(tx("正在处理存档"), async () => {
      if (pathIntent === 'saveDir') return api('configure_save', { game_id: selected, path: inputPath });
      return api('update_settings', { [pathIntent]: inputPath });
    }, pathIntent === 'saveDir' ? tx("已关联存档目录，并备份找到的存档。") : tx("已完成。"));
    if (result) setPathIntent(null);
  }

  async function restore(backup: Backup) {
    setConfirm(null);
    const result = await run(tx("正在校验并恢复存档"), () => api<{ message: string }>('restore_backup', { game_id: backup.gameId, backup_id: backup.id }));
    if (result) { setSlotRevision(value => value + 1); notify(result.message); }
  }
  async function updateSetting(patch: Partial<Settings>) {
    await run(tx("正在保存偏好"), () => api('update_settings', patch as Record<string, unknown>));
  }
  const visibleGames = data.games.filter(g => (filter === 'all' || g.platform === filter) && g.name.toLowerCase().includes(query.toLowerCase()));
  const totalSize = data.backups.reduce((sum, backup) => sum + backup.size, 0);
  const title = { library: tx("游戏资料库"), backups: tx("备份记录"), settings: tx("偏好设置") }[view];

  return <LocaleContext.Provider value={locale}><div className="app" onDragOver={e => { e.preventDefault(); }} onDrop={e => { e.preventDefault(); const path = e.dataTransfer.getData('text/plain'); if (path) void importPath(path); }}>
    <aside className="sidebar">
      <button className="brand" aria-label={tx("Ren'Py 存档工具")} onClick={() => { setView('library'); setSelected(''); }}><Brand/><span className="brand-name">Ren'Py<small>{tx("存档工具")}</small></span></button>
      <div className="sidebar-section">{tx("工作空间")}</div>
      <nav aria-label={tx("主导航")}>
        <button className={view === 'library' ? 'nav-item active' : 'nav-item'} onClick={() => { setView('library'); }}><BookOpen size={18}/><span>{tx("游戏资料库")}</span><em>{data.games.length.toString().padStart(2, '0')}</em></button>
        <button className={view === 'backups' ? 'nav-item active' : 'nav-item'} onClick={() => { setView('backups'); setSelected(''); }}><History size={18}/><span>{tx("备份记录")}</span>{data.backups.length > 0 && <em>{data.backups.length.toString().padStart(2, '0')}</em>}</button>
      </nav>
      <div className="sidebar-line"/>
      <div className="sidebar-section">{tx("最近导入")}</div>
      <div className="recent-games">{data.games.slice(-4).reverse().map(g => <button key={g.id} className={`recent-game ${g.id === selected && view === 'library' ? 'current' : ''}`} onClick={() => { setSelected(g.id); setView('library'); setTab('workbench'); }}><span className={`mini-cover mini-${[...g.name].reduce((a, c) => a + c.charCodeAt(0), 0) % 4}`}><GameIcon game={g}/></span><span>{g.name}</span></button>)}{!data.games.length && <span className="recent-placeholder">{tx("导入后在这里快速访问")}</span>}</div>
      <div className="sidebar-bottom">

        <button className={`nav-item ${view === 'settings' ? 'active' : ''}`} onClick={() => setView('settings')}><Settings2 size={17}/><span>{tx("偏好设置")}</span></button>

      </div>
    </aside>

    <div className="workspace">
      <header className="topbar"><div className="breadcrumbs"><span>{tx("Ren'Py 存档工具")}</span><ChevronRight size={13}/><span>{title}</span>{view === 'library' && game && <><ChevronRight size={13}/><b>{game.name}</b></>}</div><div className="topbar-right"><button className="language-button" disabled={!!busy} onClick={() => void updateSetting({ locale: locale === 'zh' ? 'en' : 'zh' })}>{locale === 'zh' ? 'English' : tx("简体中文")}</button><button className="icon-button" aria-label={tx("使用说明")} onClick={() => setShowHelp(true)}><CircleHelp size={18}/></button></div></header>
      {data.storage && (data.storage.legacySource || !data.storage.writable) && view !== 'settings' && <div className="storage-banner"><span>{data.storage.writable ? tx("旧数据可迁移到安装目录") : tx("数据目录不可写，请选择其他目录")}</span><button className="text-button" onClick={() => setView('settings')}>{tx("设置数据目录")}<ArrowRight size={14}/></button></div>}
      {busy && <div className="task-bar" role="status"><LoaderCircle size={14} className="spin"/><span>{busy}</span>{importTask && <><span>{Math.round(importTask.progress)}%</span><button className="text-button" onClick={() => void api('job_status', { identity: importTask.id, cancel: true })}>{tx("取消")}</button></>}<span className="task-shimmer"/></div>}
      <main ref={mainRef} className={game && view === 'library' ? `main detail-main ${tab === 'workbench' ? 'workbench-main' : ''}` : 'main'}>
        {view === 'library' && !game && <>
          <div className="page-heading"><div><h1>{tx("Ren'Py 存档工具")}<span>{data.games.length}</span></h1></div><button className="button primary" disabled={!!busy} onClick={() => openPathDialog('import')}><Plus size={17}/>{tx("导入游戏")}</button></div>
          <AnimatedDetails className="library-android-entry" summary={locale === 'en' ? 'Connect Android device' : '连接安卓设备'}><AndroidHub onTransfer={(id, request) => { setSelected(id); setView('library'); setTab('saves'); setTransfer(request); }} games={data.games} onRefresh={refresh} notify={notify} onOpen={id => { setSelected(id); setView('library'); setTab('workbench'); }}/></AnimatedDetails>
          <div className="library-toolbar"><div className="segmented" aria-label={tx("平台筛选")}>{[['all', tx("全部游戏")], ['windows', 'Windows'], ['android', 'Android']].map(([key, text]) => <button key={key} className={filter === key ? 'selected' : ''} onClick={() => setFilter(key)}>{text}</button>)}</div><div className="toolbar-right"><label className="search"><Search size={15}/><input aria-label={tx("搜索游戏")} placeholder={tx("搜索游戏…")} value={query} onChange={e => setQuery(e.target.value)}/><kbd>⌕</kbd></label><div className="view-switch"><button className={!listView ? 'selected' : ''} aria-label={tx("卡片视图")} onClick={() => setListView(false)}><LayoutGrid size={16}/></button><button className={listView ? 'selected' : ''} aria-label={tx("列表视图")} onClick={() => setListView(true)}><List size={17}/></button></div></div></div>
          {!ready ? <Empty icon={<LoaderCircle className="spin"/>} title={tx("正在打开工作空间")}><p>{tx("读取本地游戏与备份记录")}</p></Empty> : visibleGames.length ? <div className={`game-grid ${listView ? 'list-layout' : ''}`}>{visibleGames.map((g, i) => <button key={g.id} className="game-card" data-game-card={g.id} style={{ animationDelay: `${Math.min(i, 5) * 40}ms` }} onClick={() => navigateContainer(() => { setSelected(g.id); setTab('workbench'); }, `[data-game-card="${g.id}"]`, `[data-editor-game="${g.id}"]`, 'game-container')}><Cover game={g}/><div className="game-card-body"><div className="game-card-meta"><span>{g.platform === 'android' ? <Smartphone size={13}/> : <Monitor size={13}/>} {platform(g)}</span><span>{g.engine}</span></div><h2 title={g.name}>{g.name}</h2><div className="game-card-footer"><span className={g.saveCount ? 'saved-indicator' : ''}>{g.saveCount ? <><span className="status-dot"/>{g.saveCount}{tx("个存档")}</> : <><Folder size={13}/>{tx("等待关联存档")}</>}</span><ArrowRight size={16}/></div></div></button>)}<button className="add-card" onClick={() => openPathDialog('import')}><span><Plus size={22}/></span><b>{tx("导入游戏")}</b><small>{tx("APK、EXE 或游戏目录")}</small></button></div> : query || filter !== 'all' ? <Empty icon={<Search/>} title={tx("没有找到对应游戏")}><p>{tx("换个平台或搜索词试试。")}</p></Empty> : <div className="welcome"><button className="button primary" onClick={() => openPathDialog('import')}><Plus size={16}/>{tx("选择游戏")}</button><span className="welcome-hint">{tx("支持 .apk、.exe 和游戏安装目录")}</span>
          </div>}

        </>}

        {view === 'library' && game && <>
          <div className="detail-heading"><button className="back-link" onClick={() => navigateContainer(() => setSelected(''), `[data-editor-game="${game.id}"]`, `[data-game-card="${game.id}"]`, 'game-container')}><ArrowLeft size={15}/>{tx("资料库")}</button><div className="detail-tools"><button className="button subtle small-button" disabled={!!busy} onClick={() => void run(tx("正在重新分析游戏"), () => runTask<Game>('analyze_game', { game_id: selected }, setImportTask), tx("脚本与存档状态已更新。"))}><RefreshCw size={14}/>{tx("重新检索")}</button><button className="icon-button" aria-label={tx("打开游戏目录")} onClick={() => void run(tx("正在打开目录"), () => api('open_path', { game_id: selected }))}><FolderOpen size={17}/></button></div></div>
          <section className="game-overview" data-editor-game={game.id}><Cover game={game} compact/><div className="overview-info"><div className="overview-tags"><Tag>{game.platform === 'android' ? <Smartphone size={12}/> : <Monitor size={12}/>} {platform(game)}</Tag><Tag>{game.engine}</Tag>{game.patchInstalled && <Tag tone="warm">{tx("启动补丁已安装")}</Tag>}</div><h1>{game.name}</h1><p title={game.sourcePath}>{game.sourcePath}</p><div className="overview-stats"><span><FileCode2 size={14}/>{game.analysis?.scriptCount || 0}{tx("份脚本")}</span><i/><span><Image size={14}/>{game.analysis?.images.length || 0}{tx("个图像声明")}</span><i/><span><ShieldCheck size={14}/>{game.lastBackup ? tx("原始存档已备份") : tx("写入前自动备份")}</span></div></div></section>
          <div className={tab === 'workbench' ? 'detail-columns graph-layout' : 'detail-columns'}><div className="detail-content"><div className="tabs" role="tablist">{([['workbench', tx("剧情与存档"), <Database size={15}/>], ['unlock', tx("画廊解锁"), <LockKeyhole size={15}/>], ['saves', tx("存档管理"), <Files size={15}/>]] as const).map(([key, text, icon]) => <button role="tab" aria-selected={tab === key} key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>{icon}{text}</button>)}</div>
            {tab === 'workbench' && <Workbench key={selected} game={game} notify={notify} onRefresh={refresh} importedPath={importedPath} onSourceHandled={() => setImportedPath('')} slotRevision={slotRevision} onImport={() => openTransfer({ route: 'local', direction: 'import' })} onDevice={() => openTransfer({ route: 'direct', direction: 'import' })} onSettings={() => setSetupGame(game.id)} onTransfer={openTransfer}/>}
            {tab === 'unlock' && <div className="tab-content"><GalleryPanel key={game.id} game={game} onChanged={refresh} onTransfer={openTransfer} notify={notify}/></div>}
            {tab === 'saves' && <div className="tab-content" key="saves"><SaveManager key={game.id} game={game} revision={slotRevision} disabled={!!busy} notify={notify}
              onChanged={async () => { setSlotRevision(value => value + 1); await refresh(); }} onImport={() => openTransfer({ route: 'local', direction: 'import' })}
              onDevice={() => openTransfer({ route: 'direct', direction: 'import' })}
              onLink={() => openPathDialog('saveDir')} onExportAll={() => openTransfer({ route: 'local', direction: 'export' })}
              onTransfer={openTransfer} backups={currentBackups}
              onBackup={() => void run(tx("正在备份原始存档"), () => api('backup_game', { game_id: selected }), tx("存档已备份并完成校验。"))}
              onEdit={path => { setImportedPath(path); setSlotRevision(value => value + 1); setTab('workbench'); }}/>
              <div className="section-label backup-section-label"><h3>{tx("这个游戏的备份")}</h3><span className="caption">{currentBackups.length}{tx("份快照")}</span></div><BackupList backups={currentBackups} busy={!!busy} onRestore={setConfirm} onDelete={setDeleteConfirm} onOpen={path => void run(tx("正在打开备份目录"), () => api('open_path', { path }))}/></div>}
          </div><aside className="inspector"><div className="save-count"><span>{game.saveCount.toString().padStart(2, '0')}</span><small>{tx("个存档")}</small><div className={`save-count-icon ${game.saveCount ? 'green' : ''}`}><Files size={19} strokeWidth={1.4}/></div></div><div className="inspector-actions"><button className="button" onClick={() => setSetupGame(game.id)}><Folder size={15}/>{tx("存档位置")}</button>{game.platform === 'android' && <button className="button" onClick={() => openTransfer({ route: 'direct', direction: 'import' })}><Smartphone size={15}/>{tx("连接手机")}</button>}</div>{game.saveLocations.map(loc => <button className="location-row" key={loc.path} title={loc.path} onClick={() => void run(tx("正在打开存档目录"), () => api('open_path', { path: loc.path }))}><Folder size={14}/><span>{loc.path.split(/[\\/]/).slice(-2).join(' / ')}</span><ExternalLink size={12}/></button>)}{currentBackups[0] ? <button className="inspector-backup" onClick={() => setTab('saves')}><ShieldCheck size={14}/><span>{date(currentBackups[0].createdAt)}</span><ChevronRight size={14}/></button> : <p className="inspector-backup empty">{tx("尚无备份")}</p>}</aside></div>
        </>}

        {view === 'backups' && <><div className="page-heading"><div><h1>{tx("备份记录")}<span>{data.backups.length}</span></h1></div><button className="button" onClick={() => void run(tx("正在打开备份目录"), () => api('open_path', { path: data.settings.backupRoot || `${data.dataDir}/backups` }))}><FolderOpen size={16}/>{tx("打开备份目录")}</button></div><div className="backup-summary"><div><ShieldCheck size={21}/><span><b>{data.backups.length}</b>{tx("份独立快照")}</span></div><div><Database size={21}/><span><b>{bytes(totalSize)}</b>{tx("本地备份大小")}</span></div><div><CheckCheck size={21}/><span><b>SHA-256</b>{tx("恢复前逐文件校验")}</span></div></div><BackupList backups={data.backups} busy={!!busy} showGame onRestore={setConfirm} onDelete={setDeleteConfirm} onOpen={path => void run(tx("正在打开备份目录"), () => api('open_path', { path }))}/></>}

        {view === 'settings' && <><div className="page-heading"><div><h1>{tx("偏好设置")}</h1></div></div><div className="settings-panel"><div className="settings-section"><h2>{tx("数据目录")}</h2><DataDirectory data={data} refresh={refresh} notify={notify}/></div><div className="settings-section"><h2><ShieldCheck size={17}/>{tx("备份与工作空间")}</h2><div className="setting-row"><div><b>{tx("备份位置")}</b><p>{data.settings.backupRoot || `${data.dataDir}/backups`}</p><small>{tx("更改后，新备份会写入此处；原目录中的备份继续保留。")}</small></div><button className="button small-button" onClick={() => openPathDialog('backupRoot')}>{tx("选择目录")}</button></div><div className="setting-row"><div><b>{tx("本地数据")}</b><p>{data.dataDir}</p></div><button className="icon-button" aria-label={tx("打开数据目录")} onClick={() => void run(tx("正在打开数据目录"), () => api('open_path'))}><ExternalLink size={16}/></button></div></div><div className="settings-section"><h2><Settings2 size={17}/>{tx("外观与交互")}</h2><div className="setting-row"><div><b>{tx("深色外观")}</b></div><Toggle disabled={!!busy} checked={data.settings.theme === 'dark'} label={tx("深色外观")} onChange={v => void updateSetting({ theme: v ? 'dark' : 'light' })}/></div></div><div className="about-row"><Brand small/><span>{tx("Ren'Py 存档工具")}<small>{data.version}</small></span><button className="text-button" onClick={() => setShowHelp(true)}>{tx("使用说明")}<ArrowRight size={13}/></button></div></div></>}
      </main>
    </div>

    <Toast notice={notice} locale={locale} onClose={() => setNotice(null)}/>
    {dragging && <div className="drop-overlay"><FilePlus2 size={36}/><h2>{tx("导入游戏")}</h2><p>{tx("APK、EXE 或游戏安装目录")}</p></div>}
    {pathIntent && <Modal disabled={!!busy} title={{ import: tx("导入游戏"), saveDir: tx("关联存档目录"),    backupRoot: tx("选择备份位置") }[pathIntent]} onClose={() => !busy && setPathIntent(null)}><div className="modal-body">{pathIntent === 'import' && <div className="import-visual"><span><FileArchive size={22}/></span><div><b>{tx("APK / EXE / 游戏目录")}</b></div><Tag>Ren’Py</Tag></div>}<label className="form-label">{pathIntent === 'import' ? tx("游戏路径") : tx("文件或目录路径")}<input autoFocus placeholder={pathIntent === 'import' ? tx("粘贴 APK、EXE 或安装目录的完整路径") : tx("粘贴完整路径，或使用下方按钮选择")} value={inputPath} onChange={e => setInputPath(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') void submitPath(); }}/></label><div className="browse-actions"><button className="button" onClick={() => void browse(pathIntent === 'saveDir' || pathIntent === 'backupRoot')}><FolderOpen size={15}/>{pathIntent === 'import' ? tx("选择文件") : pathIntent === 'saveDir' || pathIntent === 'backupRoot' ? tx("选择目录") : tx("浏览")}</button>{pathIntent === 'import' && <button className="button subtle" onClick={() => void browse(true)}><Folder size={15}/>{tx("选择安装目录")}</button>}</div>{!isTauri() && <p className="quiet-note"><CircleHelp size={14}/>{tx("浏览器预览中请粘贴完整路径；桌面版本支持系统文件选择器。")}</p>}</div><div className="modal-footer"><span>{busy ? <><LoaderCircle size={14} className="spin"/>{busy}</> : <><ShieldCheck size={14}/>{tx("所有处理均在本机完成")}</>}</span><button className="button primary" disabled={!inputPath.trim() || !!busy} onClick={() => void submitPath()}>{busy ? tx("正在处理…") : pathIntent === 'import' ? tx("导入游戏") : tx("确认")}<ArrowRight size={15}/></button></div></Modal>}
    {confirm && <Modal disabled={!!busy} title={tx("恢复这份存档快照")} onClose={() => setConfirm(null)}><div className="modal-body"><p className="confirm-description">{tx(`将恢复「${confirm.gameName}」在 ${date(confirm.createdAt)} 保存的文件。请先退出游戏。`)}</p></div><div className="modal-footer"><button className="button subtle" disabled={!!busy} onClick={() => setConfirm(null)}>{tx("取消")}</button><button className="button primary" disabled={!!busy} onClick={() => void restore(confirm)}><ShieldCheck size={15}/>{tx("备份并恢复")}</button></div></Modal>}
    {deleteConfirm && <Modal title={tx('永久删除备份')} disabled={!!busy} onClose={() => setDeleteConfirm(null)}><div className="modal-body"><p>{deleteConfirm.gameName} · {date(deleteConfirm.createdAt)}</p><p>{deleteConfirm.fileCount} {tx('个文件')} · {bytes(deleteConfirm.size)}</p><p className="compact-warning">{tx('永久删除后无法撤销。')}</p></div><div className="modal-footer"><button className="button" onClick={() => setDeleteConfirm(null)}>{tx('取消')}</button><button className="button danger" disabled={!!busy} onClick={() => void run(tx('正在删除备份'), async () => { await api('delete_backup', { game_id: deleteConfirm.gameId, backup_id: deleteConfirm.id, manifest_sha256: deleteConfirm.manifestHash, acknowledge: true }); setDeleteConfirm(null); }, tx('备份已永久删除'))}><Trash2 size={15}/>{tx('永久删除')}</button></div></Modal>}
    {transfer && game && <TransferPanel key={`${game.id}:${transfer.route}:${transfer.direction}:${transfer.group?.id || ''}`} game={game} request={transfer} onClose={() => setTransfer(null)} onChanged={async () => { setSlotRevision(v => v + 1); await refresh(); }} notify={notify} onEdit={p => { setImportedPath(p); setSlotRevision(v => v + 1); setTab('workbench'); }}/>}
    {setupGame && data.games.find(g => g.id === setupGame) && <GameSetup game={data.games.find(g => g.id === setupGame)!} notify={notify} onDismiss={() => setSetupGame('')} onTransfer={request => { setSetupGame(''); openTransfer(request); }} onDone={async () => { await refresh(); setSetupGame(''); }}/>}
    {showHelp && <Modal title={tx("使用说明~")} onClose={() => setShowHelp(false)} disabled={showQq}><Help/></Modal>}
    {showQq && <QqDialog trigger={qqTrigger.current} onClose={() => setShowQq(false)}/>}
  </div></LocaleContext.Provider>;
}

function BackupList({ backups, busy, showGame = false, onRestore, onDelete, onOpen }: { backups: Backup[]; busy: boolean; showGame?: boolean; onRestore: (backup: Backup) => void; onDelete: (backup: Backup) => void; onOpen: (path: string) => void }) {
  if (!backups.length) return <Empty icon={<ShieldCheck/>} title={tx("还没有备份记录")}><p>{tx("导入已有存档，或执行第一次写入时，将自动创建快照。")}</p></Empty>;
  return <div className="backup-list">{backups.map(backup => <div className="backup-row" key={`${backup.gameId}-${backup.id}`}><span className="backup-icon"><History size={17}/></span><div className="backup-info"><b>{showGame ? backup.gameName : tx(backup.reason)}</b><small>{showGame ? backup.reason : date(backup.createdAt)} · {backup.fileCount}{tx("个文件 ·")}{bytes(backup.size)}</small></div>{showGame && <time>{date(backup.createdAt)}</time>}<button className="icon-button" aria-label={tx(`打开备份 ${backup.id}`)} onClick={() => onOpen(backup.path)}><FolderOpen size={15}/></button><button className="button small-button" disabled={busy} onClick={() => onRestore(backup)}><History size={13}/>{tx("恢复")}</button><button className="icon-button danger" disabled={busy} aria-label={tx("删除备份")} onClick={() => onDelete(backup)}><Trash2 size={15}/></button></div>)}</div>;
}
