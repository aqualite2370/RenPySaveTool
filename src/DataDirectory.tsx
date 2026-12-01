import { flushAllDrafts } from './editorDrafts';
import { useState } from 'react';
import { api, choosePath } from './api';
import { useText } from './i18n';
import { runTask, type Task } from './tasks';
import type { Bootstrap } from './types';
export function DataDirectory({ data, refresh, notify }: { data: Bootstrap; refresh: () => Promise<unknown>; notify: (message: string, error?: boolean) => void }) {
  const t = useText(), [destination, setDestination] = useState(''), [task, setTask] = useState<Task | null>(null), [busy, setBusy] = useState(false);
  async function migrate(source_path = '') {
    setBusy(true);
    try { await flushAllDrafts(); const result = await runTask('migrate_data', { destination, source_path }, setTask); if (result) { await refresh(); notify(t('迁移完成，已逐文件校验。原目录保留。', 'Migration verified. The original folder is retained.')); } }
    catch (e) { notify(String(e), true); } finally { setBusy(false); }
  }
  return <div className="data-directory">
    <div className="setting-row"><div><b>{t('数据目录', 'Data directory')}</b><p>{data.dataDir}</p></div><button className="button small-button" onClick={() => void api('open_path')}>{t('打开', 'Open')}</button></div>
    {data.storage?.legacySource && <div className="setting-row"><div><b>{t('发现旧数据', 'Legacy data found')}</b><p>{data.storage.legacySource}</p></div><button className="button" disabled={busy || !destination.trim()} onClick={() => void migrate(data.storage!.legacySource)}>{t('迁入旧数据', 'Import legacy data')}</button></div>}
    {data.storage?.writable === false && <p className="operation-error">{t('当前目录不可写。请选择可写目录后继续。', 'This folder is not writable. Choose a writable folder to continue.')}</p>}
    <label className="form-label">{t('迁移到空目录', 'Migrate to an empty folder')}<div className="input-action"><input value={destination} disabled={busy} onChange={e => setDestination(e.target.value)} placeholder={data.storage?.defaultDir || '…/data'}/><button className="button" disabled={busy} onClick={async () => { const path = await choosePath('directory'); if (path) setDestination(path); }}>{t('浏览', 'Browse')}</button></div></label>
    <div className="device-buttons"><button className="button" disabled={!destination.trim() || busy} onClick={() => void migrate()}>{t('复制、校验并切换', 'Copy, verify & switch')}</button>{data.storage?.migrationAvailable && <button className="text-button" disabled={busy} onClick={() => setDestination(data.storage!.defaultDir)}>{t('使用安装目录 / data', 'Use installation / data')}</button>}</div>
    {task && <div className="task-progress"><progress max={100} value={task.progress}/><span>{task.stage} · {Math.round(task.progress || 0)}% · {task.state}</span>{busy && <button className="text-button" onClick={() => void api('job_status', { identity: task.id, cancel: true })}>{t('取消', 'Cancel')}</button>}</div>}
  </div>;
}
