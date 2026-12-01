const EVENT = 'rpsb:open-device';
export const openDevice = () => document.dispatchEvent(new CustomEvent(EVENT));
export const onOpenDevice = (listener: () => void) => {
  document.addEventListener(EVENT, listener);
  return () => document.removeEventListener(EVENT, listener);
};
