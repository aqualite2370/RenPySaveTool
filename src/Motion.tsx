import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { flushSync } from 'react-dom';
import { Check, ChevronRight, CircleHelp, X } from 'lucide-react';
import { useText, localizedError } from './i18n';
import { tx } from './translations';

const instant = () => matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.input === 'keyboard';

type Rect = { left: number; top: number; width: number; height: number };
export function containerFrames(from: Rect, to: Rect, radius = 11) {
  const top = Math.max(0, (to.height - from.height) / 2), side = Math.max(0, (to.width - from.width) / 2);
  const dx = from.left + from.width / 2 - to.left - to.width / 2;
  const dy = from.top + from.height / 2 - to.top - to.height / 2;
  return [
    { clipPath: `inset(${top}px ${side}px round 6px)`, transform: `translate3d(${dx}px,${dy}px,0)` },
    { clipPath: `inset(0px 0px round ${radius}px)`, transform: 'translate3d(0,0,0)' },
  ];
}
export const MOTION = { duration: 720, fast: 260, exit: 440 } as const;
export function motionOptions(duration: number = MOTION.duration): KeyframeAnimationOptions {
  return { duration, easing: getComputedStyle(document.documentElement).getPropertyValue('--ease-drawer').trim() || 'cubic-bezier(.32,.72,0,1)', fill: 'both' };
}
export function motionIsInstant() { return instant(); }

type Transition = { ready: Promise<void>; finished: Promise<void>; skipTransition: () => void };
let navigation: Transition | null = null;
let navigationElements: HTMLElement[] = [];
/** Shared snapshots keep the shell continuous without scaling the live controls. */
export function navigateContainer(update: () => void, before: string, after: string, name: 'game-container' | 'save-container') {
  const doc = document as Document & { startViewTransition?: (update: () => void) => Transition };
  const source = document.querySelector<HTMLElement>(before);
  if (instant() || !doc.startViewTransition || !source || !source.getBoundingClientRect().width) { update(); return; }
  navigation?.skipTransition();
  navigationElements.forEach(element => element.style.removeProperty('view-transition-name'));
  const touched: HTMLElement[] = [];
  navigationElements = touched;
  function mark(element: HTMLElement | null, shared: string) {
    if (!element) return;
    element.style.setProperty('view-transition-name', shared);
    touched.push(element);
  }
  document.documentElement.dataset.containerNavigation = 'true';
  mark(source, name);
  if (name === 'game-container') mark(source.querySelector('.cover'), 'game-artwork');
  let destination: HTMLElement | null = null;
  const transition = doc.startViewTransition(() => {
    touched.forEach(element => element.style.removeProperty('view-transition-name'));
    flushSync(update);
    destination = document.querySelector<HTMLElement>(after);
    mark(destination, name);
    if (name === 'game-container') mark(destination?.querySelector('.cover') || null, 'game-artwork');
  });
  navigation = transition;
  transition.ready.catch(() => {});
  transition.finished.catch(() => {}).finally(() => {
    if (navigation !== transition) return;
    touched.forEach(element => element.style.removeProperty('view-transition-name'));
    delete document.documentElement.dataset.containerNavigation;
    navigation = null;
  });
}

export function usePageMotion(ref: RefObject<HTMLElement | null>, scene: string) {
  useEffect(() => {
    const pointer = () => { document.documentElement.dataset.input = 'pointer'; };
    const keyboard = () => { document.documentElement.dataset.input = 'keyboard'; };
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('keydown', keyboard, true);
    return () => { document.removeEventListener('pointerdown', pointer, true); document.removeEventListener('keydown', keyboard, true); };
  }, []);
  useLayoutEffect(() => {
    if (instant() || !ref.current || document.documentElement.dataset.containerNavigation === 'true') return;
    const easing = getComputedStyle(document.documentElement).getPropertyValue('--ease-drawer').trim();
    const animation = ref.current.animate([{ opacity: .55, transform: 'translateY(9px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: MOTION.exit, easing });
    return () => animation.cancel();
  }, [scene]);
}

export function Modal({ children, title, onClose, wide = false, disabled = false, trigger }: {
  children: ReactNode; title: string; onClose: () => void; wide?: boolean; disabled?: boolean; trigger?: HTMLElement | null;
}) {
  const t = useText(), id = useId(), ref = useRef<HTMLDialogElement>(null), reading = useRef<HTMLDivElement>(null), origin = useRef<HTMLDivElement>(null);
  const animations = useRef<Animation[]>([]), source = useRef<HTMLElement | null>(null);
  const closeRef = useRef(onClose), closingRef = useRef(false);
  const openingRect = useRef<Rect | null>(null);
  closeRef.current = onClose;
  const [closing, setClosing] = useState(false);
  function cancelMotions() {
    animations.current.forEach(animation => animation.cancel());
    animations.current = [];
    if (ref.current) delete ref.current.dataset.morph;
  }
  function morph(from: Rect, to: Rect) {
    const node = ref.current!;
    node.dataset.morph = 'true';
    animations.current = [
      node.animate(containerFrames(from, to), motionOptions()),
      reading.current!.animate([
        { opacity: 0, transform: 'translateY(8px)', offset: 0 },
        { opacity: 0, transform: 'translateY(8px)', offset: .24 },
        { opacity: 1, transform: 'translateY(0)', offset: 1 },
      ], motionOptions()),
      origin.current!.animate([{ opacity: 1 }, { opacity: 0, offset: .42 }, { opacity: 0 }], motionOptions()),
    ];
    return animations.current[0];
  }
  useLayoutEffect(() => {
    const node = ref.current, previous = trigger || document.activeElement as HTMLElement | null;
    if (!node) return;
    source.current = previous;
    closingRef.current = false;
    node.showModal();
    if (!instant() && previous?.isConnected && typeof previous.getBoundingClientRect === 'function') {
      const from = previous.getBoundingClientRect(), to = node.getBoundingClientRect();
      if (from.width > 0 && from.height > 0 && from.bottom > 0 && from.top < innerHeight) {
        openingRect.current = to;
        origin.current!.textContent = (previous.getAttribute('aria-label') || previous.textContent || '').trim().slice(0, 72);
        const animation = morph(from, to);
        animation.finished.then(() => {
          if (!closingRef.current && animations.current[0] === animation) cancelMotions();
        }).catch(() => {});
      }
    }
    const settle = () => {
      cancelMotions();
      if (closingRef.current) closeRef.current();
    };
    const preference = matchMedia('(prefers-reduced-motion: reduce)');
    const reduce = () => { if (preference.matches) settle(); };
    window.addEventListener('resize', settle);
    preference.addEventListener('change', reduce);
    return () => {
      cancelMotions();
      window.removeEventListener('resize', settle); preference.removeEventListener('change', reduce);
      node.close();
      if (previous?.isConnected && !previous.closest('[inert]')) previous.focus({ preventScroll: true });
    };
  }, []);
  function close() {
    if (disabled || closingRef.current) return;
    if (instant()) { onClose(); return; }
    closingRef.current = true;
    const node = ref.current!, trigger = source.current;
    const from = trigger?.isConnected ? trigger.getBoundingClientRect() : null;
    // Finished entrances release their fill styles. Remeasure the live shell:
    // async results and expanded sections may have changed its centered bounds.
    if (from && from.width > 0 && from.height > 0 && from.bottom > 0 && from.top < innerHeight) {
      let animation = animations.current[0];
      const opening = openingRect.current;
      if (!animation || !opening || Math.abs(node.offsetHeight - opening.height) > 1 || Math.abs(node.offsetWidth - opening.width) > 1) {
        cancelMotions();
        const to = node.getBoundingClientRect();
        animation = morph(from, to);
        animations.current.forEach(item => { item.currentTime = Number(item.effect!.getTiming().duration); item.pause(); });
      }
      setClosing(true);
      animations.current.forEach(item => { item.updatePlaybackRate(-1.1); item.play(); });
      animation.finished.then(() => { if (closingRef.current && animations.current[0] === animation) closeRef.current(); }).catch(() => {});
    } else {
      cancelMotions();
      setClosing(true);
      const animation = node.animate([{ opacity: 1, transform: 'translateY(0)' }, { opacity: 0, transform: 'translateY(5px)' }], motionOptions(MOTION.fast));
      animations.current = [animation];
      animation.finished.then(() => closeRef.current()).catch(() => {});
    }
  }
  return <dialog ref={ref} className={`modal ${wide ? 'wide' : ''}`} data-closing={closing} aria-labelledby={id} inert={disabled || undefined}
    onClickCapture={event => { if ((event.target as Element).closest('[data-modal-close]')) { event.preventDefault(); event.stopPropagation(); close(); } }}
    onCancel={event => { event.preventDefault(); close(); }} onClick={event => {
      if (event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) close();
    }}>
    <div ref={reading} className="modal-reading">
      <div className="modal-header"><h2 id={id}>{title}</h2><button className="icon-button" disabled={disabled} onClick={close} aria-label={t('关闭', 'Close')}><X size={18}/></button></div>
      {children}
    </div>
    <div ref={origin} className="modal-origin" aria-hidden="true"/>
  </dialog>;
}

/** Keep native disclosure semantics and reverse from the current visible height. */
export function AnimatedDetails({ summary, children, className = '', defaultOpen = false }: {
  summary: ReactNode; children: ReactNode; className?: string; defaultOpen?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultOpen), [mounted, setMounted] = useState(defaultOpen);
  const detail = useRef<HTMLDetailsElement>(null), content = useRef<HTMLDivElement>(null), inner = useRef<HTMLDivElement>(null);
  const animation = useRef<Animation | null>(null), desired = useRef(defaultOpen);
  useEffect(() => () => { animation.current?.cancel(); }, []);
  function toggle() {
    const node = content.current!;
    const from = node.getBoundingClientRect().height, next = !desired.current;
    desired.current = next;
    animation.current?.cancel();
    flushSync(() => { setExpanded(next); setMounted(true); });
    if (instant()) { setMounted(next); node.style.removeProperty('height'); return; }
    const to = next ? inner.current!.getBoundingClientRect().height : 0;
    const motion = node.animate([{ height: `${from}px`, opacity: from ? 1 : 0 }, { height: `${to}px`, opacity: next ? 1 : 0 }], {
      duration: MOTION.fast, easing: getComputedStyle(document.documentElement).getPropertyValue('--ease-drawer').trim(), fill: 'both',
    });
    animation.current = motion;
    motion.finished.then(() => {
      if (animation.current !== motion) return;
      flushSync(() => setMounted(next));
      motion.cancel(); animation.current = null;
    }).catch(() => {});
  }
  return <details ref={detail} className={`animated-details ${className}`} open={mounted} data-expanded={expanded}>
    <summary aria-expanded={expanded} onClick={event => { event.preventDefault(); toggle(); }}><ChevronRight className="disclosure-arrow" size={13}/>{summary}</summary>
    <div ref={content} className="disclosure-content" inert={!expanded}><div ref={inner} className="disclosure-inner">{children}</div></div>
  </details>;
}

export function Toast({ notice, locale, onClose }: { notice: { message: string; error?: boolean } | null; locale: 'zh' | 'en'; onClose: () => void }) {
  const [content, setContent] = useState(notice);
  useEffect(() => {
    if (notice) { setContent(notice); return; }
    const timer = setTimeout(() => setContent(null), 180);
    return () => clearTimeout(timer);
  }, [notice]);
  if (!content) return null;
  return <div className={`toast ${content.error ? 'error' : ''}`} data-closing={!notice} role={content.error ? 'alert' : 'status'}>
    {content.error ? <CircleHelp size={18}/> : <Check size={18}/>}<span>{content.error ? localizedError(content.message, locale) : tx(content.message)}</span>
    <button className="icon-button" aria-label={tx('关闭提示')} onClick={onClose}><X size={15}/></button>
  </div>;
}
