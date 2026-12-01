import { Children, isValidElement, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Search } from 'lucide-react';
import { useText } from './i18n';

type Props = {
  value?: string; onChange: (event: { target: { value: string } }) => void;
  children: ReactNode; className?: string; id?: string; disabled?: boolean;
  'aria-label'?: string;
};
export function RichSelect({ value = '', onChange, children, className = '', id, disabled, 'aria-label': label }: Props) {
  const t = useText(), listId = useId();
  const options = Children.toArray(children).flatMap(child => isValidElement<{ value: string; children: ReactNode; disabled?: boolean }>(child)
    ? [{ value: String(child.props.value), label: Children.toArray(child.props.children).join(''), disabled: child.props.disabled }] : []);
  const trigger = useRef<HTMLButtonElement>(null), popup = useRef<HTMLDivElement>(null), search = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false), [query, setQuery] = useState(''), [active, setActive] = useState(0);
  const [keyboard, setKeyboard] = useState(false);
  const [box, setBox] = useState({ top: 0, left: 0, width: 240, height: 320 });
  const filtered = options.filter(o => o.label.toLowerCase().includes(query.toLowerCase()));
  const close = (focus = true) => { setOpen(false); if (focus) trigger.current?.focus(); };
  const choose = (index: number) => { const option = filtered[index]; if (option && !option.disabled) { onChange({ target: { value: option.value } }); close(); } };
  useLayoutEffect(() => {
    if (!open) return;
    const position = () => {
      const rect = trigger.current!.getBoundingClientRect(), below = innerHeight - rect.bottom - 12, above = rect.top - 12;
      const height = Math.min(360, Math.max(below, above), 56 + Math.min(options.length, 7) * 40);
      const width = Math.min(innerWidth - 24, Math.max(rect.width, 250));
      setBox({ width, height, left: Math.max(12, Math.min(rect.left, innerWidth - width - 12)), top: below >= height || below >= above ? rect.bottom + 6 : Math.max(8, rect.top - height - 6) });
    };
    position();
    const panel = popup.current;
    panel?.showPopover();
    search.current?.focus();
    const outside = (event: PointerEvent) => { if (!popup.current?.contains(event.target as globalThis.Node) && !trigger.current?.contains(event.target as globalThis.Node)) close(false); };
    const scroll = (event: Event) => { if (!popup.current?.contains(event.target as globalThis.Node)) position(); };
    window.addEventListener('resize', position); document.addEventListener('scroll', scroll, true); document.addEventListener('pointerdown', outside, true);
    return () => { panel?.hidePopover(); window.removeEventListener('resize', position); document.removeEventListener('scroll', scroll, true); document.removeEventListener('pointerdown', outside, true); };
  }, [open]);
  useEffect(() => { popup.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' }); }, [active]);
  function show(fromKeyboard = false) { setKeyboard(fromKeyboard); setQuery(''); setActive(Math.max(0, options.findIndex(o => o.value === value))); setOpen(true); }
  return <>
    <button type="button" id={id} ref={trigger} className={`rich-select ${className}`} disabled={disabled} role="combobox" aria-label={label} aria-controls={listId} aria-expanded={open} aria-haspopup="listbox" onClick={() => open ? close() : show()} onKeyDown={e => { if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) { e.preventDefault(); show(true); } }}>
      <span>{options.find(o => o.value === value)?.label || t('请选择', 'Select')}</span><ChevronDown size={15} className={open ? 'rotated' : ''}/>
    </button>
    {open && createPortal(<div ref={popup} popover="manual" className={`rich-popover ${keyboard ? 'keyboard-open' : ''}`} style={{ top: box.top, left: box.left, width: box.width, height: box.height }} onKeyDown={e => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
      if (e.key === 'Tab') close(false);
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const direction = e.key === 'ArrowDown' ? 1 : -1;
        setActive(a => {
          for (let next = a + direction; next >= 0 && next < filtered.length; next += direction) if (!filtered[next].disabled) return next;
          return a;
        });
      }
      if (e.key === 'Enter') { e.preventDefault(); choose(active); }
    }}>
      <label className="rich-search"><Search size={15}/><input ref={search} aria-label={t('搜索选项', 'Search options')} value={query} placeholder={t('搜索…', 'Search…')} onChange={e => { setQuery(e.target.value); setActive(0); }} role="searchbox" aria-activedescendant={`${listId}-${active}`}/></label>
      <div role="listbox" id={listId} aria-label={label} className="rich-options">
        {filtered.map((o, i) => <button type="button" role="option" aria-selected={o.value === value} disabled={o.disabled} tabIndex={-1} id={`${listId}-${i}`} data-index={i} key={o.value} className={i === active ? 'focused' : ''} onPointerMove={() => setActive(i)} onClick={() => choose(i)}><span>{o.label}</span>{o.value === value && <Check size={15}/>}</button>)}
        {!filtered.length && <span className="rich-no-results">{t('无匹配选项', 'No matching options')}</span>}
      </div>
    </div>, trigger.current?.closest('dialog') || document.body)}
  </>;
}
