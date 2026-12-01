import { useEffect, useRef, useState } from 'react';
import { Files, LoaderCircle, ShieldCheck } from 'lucide-react';
import { api } from './api';
import { Modal } from './Motion';
import { useText } from './i18n';
import type { Game } from './types';

type Entry = { path: string; name: string; kind: string; sha256: string; size: number };
export function SaveDeleteDialog({ game, path, clear, onClose, onDeleted }: {
  game: Game; path: string; clear: boolean; onClose: () => void; onDeleted: (paths: string[]) => Promise<void>;
}) {
  const t = useText(), [files, setFiles] = useState<Entry[]>([]), [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [retry, setRetry] = useState(0);
  const flight = useRef(false);
  useEffect(() => {
    let active = true; setLoading(true); setError('');
    api<Entry[]>('list_save_files', { game_id: game.id }).then(rows => {
      if (active) setFiles(rows.filter(f => f.kind === 'slot' && (clear || f.path === path)));
    }).catch(e => { if (active) setError(String(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [game.id, path, clear, retry]);
  async function submit() {
    if (flight.current) return;
    flight.current = true; setBusy(true); setError('');
    try {
      await api('manage_save_files', { game_id: game.id, operation: clear ? 'clear' : 'delete',
        entries: files.map(f => ({ path: f.path, sha256: f.sha256 })) });
    } catch (e) { setError(String(e)); setBusy(false); flight.current = false; return; }
    // A refresh failure must not leave a successful deletion ready for resubmission.
    try { await onDeleted(files.map(f => f.path)); } finally { onClose(); }
  }
  return <Modal title={clear ? t('清空全部存档', 'Clear all story saves') : t('删除当前存档', 'Delete current save')} disabled={busy} onClose={onClose}>
    <div className="modal-body save-operation-body">
      <p>{t(`将删除 ${files.length} 个剧情槽位，请先退出游戏。`, `Delete ${files.length} story slots. Close the game first.`)}</p>
      <p className="quiet-note"><ShieldCheck size={15}/>{t('操作前创建一次完整备份并校验，可从备份记录恢复。', 'Creates one verified backup before this operation. Restore from backups.')}</p>
      {clear && <p className="quiet-note">{t('包括自动与快速存档，保留画廊记录与签名密钥。', 'Includes auto and quick saves; keeps gallery data and signing keys.')}</p>}
      {game.platform === 'android' && <p className="quiet-note">{t('仅删除本地工作副本，设备上的存档不变。', 'Deletes local working copies only. Device saves remain intact.')}</p>}
      {loading ? <LoaderCircle className="spin" size={20}/> : <ul className="save-operation-files">{files.map(f => <li key={f.path}><Files size={14}/><span><b>{f.name}</b><small>{f.path}</small></span></li>)}</ul>}
      {!loading && !files.length && !error && <p>{t('没有可删除的剧情槽位', 'No story slots to delete')}</p>}
      {error && <div className="operation-error" role="alert">{error}<button className="text-button" disabled={busy} onClick={() => setRetry(n => n + 1)}>{t('刷新列表', 'Refresh list')}</button></div>}
    </div>
    <div className="modal-footer"><button className="button" disabled={busy} onClick={onClose}>{t('取消', 'Cancel')}</button><button className="button danger" disabled={loading || busy || !!error || !files.length} onClick={() => void submit()}>
      {busy && <LoaderCircle className="spin" size={15}/>} {t('备份并删除', 'Back up & delete')}
    </button></div>
  </Modal>;
}
