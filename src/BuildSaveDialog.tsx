import { useEffect, useRef } from 'react';
import { AlertTriangle, ArrowDownToLine, LoaderCircle, X } from 'lucide-react';
import { useText } from './i18n';
import { RichSelect } from './RichSelect';
import { RuntimeSetup, type RuntimeCapability } from './RuntimeSetup';
import { SlotPicker, type SlotChoice } from './SlotPicker';
import type { Inspection } from './coreCommands';
import type { Task } from './tasks';

type Props = {
  gameId: string; hasStory: boolean; inspection: Inspection | null; draftCount: number;
  target: string; targetName: string; busy: string; buildBusy: boolean; runtimePreparing: boolean;
  sourceSlotName: string; keepSourceSlot: boolean; setKeepSourceSlot: (keep: boolean) => void;
  slotChoice: SlotChoice; slotReady: boolean; setSlotChoice: (value: SlotChoice) => void;
  setSlotReady: (ready: boolean) => void; setAutoSlotCount: (count?: number) => void;
  description: string; setDescription: (value: string) => void;
  gallery: boolean; setGallery: (value: boolean) => void;
  gallerySource: string; gallerySources: string[]; setGallerySource: (path: string) => void;
  ack: boolean; setAck: (value: boolean) => void; runtimeAck: boolean; setRuntimeAck: (value: boolean) => void;
  runtime: RuntimeCapability | null; setRuntime: (value: RuntimeCapability | null) => void;
  setRuntimePreparing: (value: boolean) => void; runtimeTask: Task | null;
  onBuild: () => void; onClose: () => void; onCancelTask: (identity: string) => void;
};

export function BuildSaveDialog({ gameId, hasStory, inspection, draftCount, target, targetName, busy, buildBusy,
  sourceSlotName, keepSourceSlot, setKeepSourceSlot,
  runtimePreparing, slotChoice, slotReady, setSlotChoice, setSlotReady, setAutoSlotCount, description, setDescription,
  gallery, setGallery, gallerySource, gallerySources, setGallerySource, ack, setAck, runtimeAck, setRuntimeAck,
  runtime, setRuntime, setRuntimePreparing, runtimeTask, onBuild, onClose, onCancelTask }: Props) {
  const t = useText();
  const sameSlot = !!sourceSlotName && keepSourceSlot;
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return (
    <dialog ref={dialog} className="build-dialog" onCancel={e => { e.preventDefault(); if (!busy && !runtimePreparing) onClose(); }} aria-label={t('生成新存档', 'Build a new save')}>
      <div className="modal-header"><h2>{t('生成新存档', 'Build a new save')}</h2><button className="icon-button" disabled={!!busy || runtimePreparing} onClick={() => onClose()} aria-label={t('关闭', 'Close')}><X size={17}/></button></div>
      <div className="modal-body">
        {sourceSlotName && <label className="form-label">
          {t('目标槽位', 'Destination slot')}
          <RichSelect aria-label={t('目标槽位', 'Destination slot')} disabled={buildBusy} value={sameSlot ? 'same' : 'new'} onChange={e => {
            setSlotReady(false);
            setKeepSourceSlot(e.target.value === 'same');
          }}>
            <option value="same">{t('沿用当前槽位', 'Keep current slot')} · {sourceSlotName}</option>
            <option value="new">{t('选择空槽位', 'Use an empty slot')}</option>
          </RichSelect>
        </label>}
        {sameSlot ? <p className="quiet-note">{t('生成同名副本供同步或导出。导入游戏后，从原槽位读取。', 'Builds a same-name copy for transfer. After importing it, load the original slot in the game.')}</p>
          : <SlotPicker gameId={gameId} value={slotChoice} onChange={setSlotChoice} onReady={setSlotReady} onAutoCount={setAutoSlotCount} disabled={buildBusy}/>}
        <label className="form-label">{t('存档名称', 'Save name')}<input disabled={buildBusy} value={description} onChange={e => setDescription(e.target.value)}/></label>
        {inspection ? <>
          <div className="build-summary"><span>{t('修改字段', 'Edited fields')}<b>{draftCount}</b></span><span>{t('剧情位置', 'Story position')}<code>{targetName || t('保留原位置', 'Keep original')}</code></span></div>
          <div className="risk-note"><AlertTriangle size={17}/><p>{t('新存档清空回退历史；原槽位保留并先备份。', 'Rebuild clears rollback history; the source slot is kept and backed up.')}</p></div>
          {(inspection.resumeKind === 'label' || (!!target && !target.startsWith('@stmt:'))) && <p className="compact-warning">{t('标签入口可能重新执行赋值，覆盖修改的数值。优先选择对白语句。', 'Label entry may reset edited values. Prefer a dialogue checkpoint.')}</p>}
          <p className="quiet-note">{t('使用编辑器签名，首次读档在游戏内确认信任。', 'Confirm trust for the editor signature on first load.')}</p>
        </> : <>
          {target && <div className="build-summary"><span>{t('剧情位置', 'Story position')}<code>{targetName}</code></span></div>}
          <div className="risk-note"><AlertTriangle size={17}/><p>{t('在独立副本运行游戏脚本，保存首个对白或选项位置。脚本使用当前用户权限，工作目录不是安全沙箱。', 'Runs game scripts in a working copy and saves at the first dialogue or choice. Scripts run with your account privileges; the copy is not a security sandbox.')}</p></div>
          <p className="quiet-note">{t('使用编辑器签名，首次读档需在游戏内确认信任。后续剧情可能重新设置角色与道具数值。', 'Uses the editor signing key; confirm trust on first load. Later story initialization may reset stats and items.')}</p>
        </>}
        {(!inspection || gallery && !gallerySources.length) && <RuntimeSetup gameId={gameId} onChange={setRuntime} onBusyChange={setRuntimePreparing} disabled={!!busy}/>}
        <label className="check-line"><input type="checkbox" checked={gallery} disabled={buildBusy} onChange={e => setGallery(e.target.checked)}/>{t('同时解锁画廊', 'Also unlock the gallery')}</label>
        {gallery && gallerySources.length > 1 && <label className="form-label">{t('画廊来源', 'Gallery source')}<RichSelect value={gallerySource} disabled={buildBusy} onChange={e => setGallerySource(e.target.value)}><option value="">{t('选择来源目录', 'Choose source folder')}</option>{gallerySources.map(p => <option key={p} value={p}>{p}</option>)}</RichSelect></label>}
        {gallery && !gallerySources.length && inspection && <label className="check-line"><input type="checkbox" checked={runtimeAck} disabled={buildBusy} onChange={e => setRuntimeAck(e.target.checked)}/>{t('我信任此游戏，允许运行脚本创建画廊记录', 'I trust this game; run its scripts to initialize gallery data')}</label>}
        <label className="check-line"><input type="checkbox" checked={ack} disabled={buildBusy} onChange={e => setAck(e.target.checked)}/>{inspection ? t('已退出游戏，理解上述风险', 'The game is closed; I understand these risks') : t('我信任此游戏，允许在电脑运行其脚本', 'I trust this game and allow its scripts to run on this computer')}</label>
        {busy && runtimeTask && <div role="status"><progress max={100} value={runtimeTask.progress}/><span>{Math.round(runtimeTask.progress)}% · {runtimeTask.stage}</span></div>}
      </div>
      <div className="modal-footer"><button className="button" disabled={runtimePreparing || !!busy && !runtimeTask} onClick={() => { if (busy && runtimeTask) onCancelTask(runtimeTask.id); else onClose(); }}>{t('取消', 'Cancel')}</button><button className="button primary" disabled={!ack || !(sameSlot || slotReady) || buildBusy || !hasStory || ((!inspection || gallery && !gallerySources.length) && !runtime?.available && !runtime?.downloadable) || gallery && gallerySources.length > 1 && !gallerySource || gallery && !gallerySources.length && !!inspection && !runtimeAck} onClick={() => onBuild()}>{buildBusy ? <LoaderCircle className="spin" size={15}/> : <ArrowDownToLine size={15}/>} {inspection ? t('备份并生成', 'Back up & build') : t('创建起始存档', 'Create starting save')}</button></div>
    </dialog>
  );
}
