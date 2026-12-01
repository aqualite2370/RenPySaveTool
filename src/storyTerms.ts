import { useText } from './i18n';

// UI terminology only. Game expressions, anchors and source text stay intact.
const terms: Record<string, [string, string]> = {
  label: ['剧情标签', 'Label'], point: ['存档点', 'Save point'],
  dialogue: ['对白', 'Dialogue'], say: ['对白', 'Dialogue'], narration: ['旁白', 'Narration'],
  option: ['选项', 'Choice'], menu: ['分支选项', 'Menu'], event: ['事件', 'Event'],
  if: ['条件判断', 'If'], elif: ['其他条件', 'Else if'], else: ['否则', 'Else'],
  jump: ['跳转', 'Jump'], call: ['调用剧情', 'Call'], return: ['返回', 'Return'],
  next: ['顺序继续', 'Continue'], '$': ['赋值／表达式', 'Assignment / expression'],
  python: ['Python 语句', 'Python'], init: ['初始化', 'Initialize'],
  show: ['显示', 'Show'], hide: ['隐藏', 'Hide'], scene: ['切换场景', 'Scene'],
  with: ['转场', 'Transition'], play: ['播放', 'Play'], stop: ['停止', 'Stop'],
  pause: ['暂停', 'Pause'], voice: ['语音', 'Voice'], screen: ['界面', 'Screen'],
  define: ['定义', 'Define'], default: ['默认值', 'Default'], image: ['图像', 'Image'],
  transform: ['变换', 'Transform'], pass: ['空语句', 'Pass'], while: ['循环条件', 'While'],
  userstatement: ['自定义语句', 'Custom statement'], endtranslate: ['译文结束', 'End translation'],
  translate: ['翻译块', 'Translation'], window: ['对话窗口', 'Dialogue window'],
};

export function useStoryTerms() {
  const t = useText();
  return (kind: string) => {
    const pair = terms[kind.toLowerCase()];
    return pair ? t(...pair) : kind;
  };
}
