import { useEffect, useState } from 'react';
import { Check, Download, ExternalLink, LoaderCircle, RefreshCw } from 'lucide-react';
import { api } from './api';
import { runTask, type Task } from './tasks';
import { useText } from './i18n';

export type RuntimeCapability = {
  available: boolean; downloadable?: boolean; engineVersion: string;
  sdkPath: string; reason: string; officialDownloadUrl?: string;
};

export function RuntimeSetup({ gameId, onChange, onBusyChange, disabled = false }: {
  gameId: string;
  onChange: (value: RuntimeCapability | null) => void;
  onBusyChange: (value: boolean) => void;
  disabled?: boolean;
}) {
  const t = useText();
  const [runtime, setRuntime] = useState<RuntimeCapability | null>(null);
  const [checking, setChecking] = useState(true), [preparing, setPreparing] = useState(false);
  const [error, setError] = useState(''), [attempt, setAttempt] = useState(0);
  const [task, setTask] = useState<Task | null>(null), [cancelling, setCancelling] = useState(false);
  useEffect(() => {
    let active = true;
    setChecking(true); setRuntime(null); setError(''); onChange(null);
    api<RuntimeCapability>('runtime_capability', { game_id: gameId }).then(value => {
      if (active) { setRuntime(value); onChange(value); }
    }).catch(e => { if (active) setError(String(e instanceof Error ? e.message : e)); })
      .finally(() => { if (active) setChecking(false); });
    return () => { active = false; };
  }, [gameId, attempt, onChange]);
  async function prepare() {
    setPreparing(true); onBusyChange(true); setError(''); setTask(null); setCancelling(false);
    try {
      const result = await runTask('prepare_runtime', { game_id: gameId }, setTask);
      if (result) {
        const value = await api<RuntimeCapability>('runtime_capability', { game_id: gameId });
        setRuntime(value); onChange(value);
      }
    } catch (e) { setError(String(e instanceof Error ? e.message : e)); }
    finally { setPreparing(false); onBusyChange(false); setCancelling(false); }
  }
  async function cancel() {
    if (!task) return;
    setCancelling(true);
    try { await api('job_status', { identity: task.id, cancel: true }); }
    catch (e) { setError(String(e instanceof Error ? e.message : e)); setCancelling(false); }
  }
  async function official() {
    try { await api('open_runtime_download', { game_id: gameId }); }
    catch (e) { setError(String(e instanceof Error ? e.message : e)); }
  }
  const stage = task?.stage === 'runtime-download' ? t('下载中', 'Downloading')
    : task?.stage === 'runtime-verify' ? t('校验中', 'Verifying')
    : task?.stage === 'runtime-extract' ? t('解压中', 'Extracting')
    : task?.stage === 'runtime-publish' ? t('安装中', 'Installing') : t('准备中', 'Preparing');
  return <div className="runtime-setup" aria-busy={checking || preparing}>
    <div className="section-label"><b>{t('引擎运行时', 'Engine runtime')}</b><span>{runtime?.engineVersion || (checking ? t('检测中', 'Checking') : t('未识别', 'Unknown'))}</span></div>
    {checking ? <span className="runtime-status"><LoaderCircle className="spin" size={15}/>{t('检测中', 'Checking')}</span>
      : runtime?.available ? <span className="runtime-status ready"><Check size={15}/>{t('已就绪', 'Ready')}</span>
      : <div className="runtime-actions">
        {runtime?.downloadable && <button className="button small-button" disabled={disabled || preparing} onClick={() => void prepare()}><Download size={15}/>{error ? t('重试下载', 'Retry download') : t('下载匹配运行时', 'Download matching runtime')}</button>}
        {runtime?.officialDownloadUrl && <button className="text-button" disabled={disabled || preparing} onClick={() => void official()}><ExternalLink size={14}/>{t('官方下载', 'Official download')}</button>}
        {!runtime && <button className="button small-button" disabled={disabled} onClick={() => setAttempt(n => n + 1)}><RefreshCw size={14}/>{t('重新检测', 'Check again')}</button>}
      </div>}
    {!checking && runtime && !runtime.available && !runtime.downloadable && <p className="compact-warning">{runtime.engineVersion ? t('此版本尚未适配，可查看官方下载。下载后不会自动启用。', 'This version is not supported yet. Official downloads do not enable it automatically.') : t('未识别到完整引擎版本，请重新解析游戏。', 'Engine version is unknown. Analyze the game again.')}</p>}
    {preparing && <div className="runtime-progress" role="status">
      <progress max={100} value={task?.progress || 0}/>
      <div><span>{cancelling ? t('正在取消', 'Cancelling') : stage} · {Math.round(task?.progress || 0)}%</span><button className="text-button" disabled={!task || cancelling} onClick={() => void cancel()}>{t('取消下载', 'Cancel download')}</button></div>
    </div>}
    {error && <p className="operation-error" role="alert">{error}</p>}
  </div>;
}
