import { createContext, useContext } from 'react';

export type Locale = 'zh' | 'en';
export const LocaleContext = createContext<Locale>('zh');
export const useText = () => {
  const locale = useContext(LocaleContext);
  return (zh: string, en: string) => locale === 'en' ? en : zh;
};

export function localizedError(message: string, locale: Locale) {
  if (locale !== 'en' || !/[\u3400-\u9fff]/.test(message)) return message;
  const bilingual = message.match(/\s\/\s([^\u3400-\u9fff]+)$/);
  if (bilingual) return bilingual[1];
  const rules: [RegExp, string][] = [
    [/签名.*密钥/, 'The save is signed, but its signing key is unavailable. Pull the original save and security keys from the same device.'],
    [/游戏仍.*运行/, 'The game is still running. Close it before writing saves.'],
    [/发生变化/, 'The source save changed. Close the game, then read the slot again.'],
    [/槽位已存在/, 'This slot already exists. Choose a new slot name.'],
    [/数值类型|类型.*匹配/, 'The value does not match the original field type or supported range.'],
    [/节点不能|剧情标签/, 'Choose a regular story label without parameters. Start and internal labels cannot be used.'],
    [/请选择这个游戏/, 'Select a .save file imported for this game.'],
    [/无法解析/, 'This save format could not be parsed. Custom object reducers or unsupported engine versions may need an adapter.'],
    [/未能读取存档/, 'No accessible saves found. Run the game first; private Android storage requires run-as or a rooted emulator.'],
    [/没有找到 persistent/, 'No persistent file found. Run the game once or import an existing save.'],
    [/路径不存在/, 'The path does not exist. Select an APK, EXE, or game directory.'],
    [/校验.*失败|校验未通过/, 'Integrity verification failed. No restore was applied.'],
    [/请先从设备读取/, 'Read the original saves from this device before writing back.'],
    [/没有找到 Ren/, "No Ren'Py game directory found. Select the complete game installation."],
    [/至少选择/, 'Select at least one field or unlock option.'],
  ];
  return rules.find(([pattern]) => pattern.test(message))?.[1] || `Operation failed. ${message.replace(/[\u3400-\u9fff，。；：「」、《》]+/g, ' ').trim() || 'Check the selected path, save format, device permissions, and available signing keys.'}`;
}
