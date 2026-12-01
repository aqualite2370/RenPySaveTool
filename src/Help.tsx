import { MessageCircle } from 'lucide-react';
import { useText } from './i18n';
import { Modal } from './Motion';

export function Help() {
  const t = useText();
  return <div className="modal-body help-copy">
    <div className="help-intro">
      <p>{t("请先点击左上角的导入游戏 （需要是Ren'Py 引擎开发的哦）", "First, click Import game in the upper left (it needs to be a Ren'Py game).")}</p>
      <p>{t('就能直接编辑啦！ 是不是很简单~', "Then you're ready to edit! Simple, right?")}</p>
      <p>{t('编辑完成后可以直接生成存档一键回写捏', 'When finished, build a save and write it back in one click.')}</p>
    </div>
    <button className="help-community-button" onClick={event => document.dispatchEvent(new CustomEvent('rpsb:help-qq', { detail: { trigger: event.currentTarget } }))}>
      <MessageCircle size={17}/><span>{t('加入 QQ 群', 'Join the QQ group')}</span><small>135397938</small>
    </button>
  </div>;
}

export function QqDialog({ onClose, trigger }: { onClose: () => void; trigger: HTMLElement | null }) {
  const t = useText();
  return <Modal title={t('加入 QQ 群', 'Join the QQ group')} onClose={onClose} trigger={trigger} wide>
    <div className="modal-body help-copy">
      <figure className="help-qr"><img src="/agentvn-qq-qrcode.jpg" alt={t('AgentVN QQ 群二维码，群号 135397938', 'AgentVN QQ group QR code, group 135397938')} width="1284" height="2283"/><figcaption>{t('扫码加入群聊', 'Scan to join the group')}</figcaption></figure>
    </div>
  </Modal>;
}
