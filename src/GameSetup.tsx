import { useRef, useState } from 'react';
import { ArrowRight, FolderOpen, Smartphone, Folder, Check, SkipForward } from 'lucide-react';
import { api, choosePath } from './api';
import { useText } from './i18n';
import { Modal } from './Motion';
import type { Game, TransferRequest } from './types';



export function GameSetup({ game, onDone, onDismiss, notify, onTransfer }: { game: Game; onTransfer: (request: TransferRequest) => void; onDone: () => Promise<unknown>; onDismiss: () => void; notify: (text: string, error?: boolean) => void }) {
  const t = useText(), [open, setOpen] = useState(true), trigger = useRef<HTMLElement | null>(null);
  const [path, setPath] = useState(game.saveLocations[0]?.path || ''), [busy, setBusy] = useState(false);
  trigger.current ||= document.activeElement as HTMLElement;
  async function save() {
    if (!path.trim()) return;
    setBusy(true);
    try { await api('configure_save', { game_id: game.id, path: path.trim() }); await onDone(); setOpen(false); notify(t('存档位置已设置', 'Save location set')); }
    catch (error) { notify(String(error), true); }
    finally { setBusy(false); }
  }
  async function browse() { const value = await choosePath('directory'); if (value) setPath(value); }
  function dismiss() { setOpen(false); onDismiss(); }
  return open ? <Modal title={t('设置存档位置', 'Set save location')} onClose={dismiss} trigger={trigger.current}>
    <div className="modal-body game-setup">
      <div className="setup-option"><span><Folder size={19}/></span><div><b>{t('已有存档目录', 'Existing save folder')}</b><p>{t('选择后自动收录并备份现有存档。', 'Index and back up existing saves automatically.')}</p></div></div>
      <div className="setup-path"><input value={path} onChange={event => setPath(event.target.value)} placeholder={t('游戏存档目录…', 'Save folder…')} aria-label={t('存档目录', 'Save folder')}/><button className="button" onClick={() => void browse()}><FolderOpen size={16}/>{t('浏览', 'Browse')}</button></div>
      <button className="setup-mobile" onClick={() => { setOpen(false); onTransfer({ route: 'direct', direction: 'import' }); }}><Smartphone size={19}/><span>{t('从手机读取', 'Read from phone')}</span><ArrowRight size={15}/></button>
      {<button className="setup-mobile" onClick={() => { setOpen(false); onTransfer({ route: 'sync', direction: 'import' }); }}><ArrowRight size={19}/><span>{t('通过 Sync 导入手机存档 · 无需 USB', 'Import phone saves with Sync · no USB')}</span><ArrowRight size={15}/></button>}
    </div>
    <div className="modal-footer"><button className="button subtle" onClick={dismiss}><SkipForward size={15}/>{t('跳过', 'Skip')}</button><button className="button primary" disabled={!path.trim() || busy} onClick={() => void save()}>{busy ? '…' : <Check size={16}/>} {t('保存', 'Save')}</button></div>
  </Modal> : null;
}
