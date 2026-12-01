import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ReactFlow, Background, Controls, MiniMap, Handle, Position, MarkerType, applyNodeChanges, type ReactFlowInstance, type Node, type Edge, type NodeProps, type NodeChange } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { AlertTriangle, ArrowDownToLine, Check, GitBranch, LoaderCircle, LockKeyhole, LocateFixed, RefreshCw, Save, Search, Settings2, Trash2, X } from 'lucide-react';
import { api, ApiError, command } from './api';
import { newTaskId, resumeTask, runTask, type Task } from './tasks';
import { discardDraft, draftEntry, emptySnapshot, emptySource, endDraftGroup, flushDraft, gameDrafts,
  loadDrafts, persistPending, reloadConflictedDraft, undoDraft, updateDraft, useDraftUpdates, type DraftSource } from './editorDrafts';
import type { Inspection, CoreCommands } from './coreCommands';
import { VariableEditor, type Slot } from './VariableEditor';
import { BuildSaveDialog } from './BuildSaveDialog';
import { RichSelect } from './RichSelect';
import { AnimatedDetails } from './Motion';
import { useStoryTerms } from './storyTerms';
import { CompatibilityPanel } from './CompatibilityPanel';
import { useText } from './i18n';
import type { Game, SaveGroup, TransferRequest } from './types';
import { type SlotChoice } from './SlotPicker';
import { SaveDeleteDialog } from './SaveDeleteDialog';
import { type RuntimeCapability } from './RuntimeSetup';
import { layoutGraph } from './graphLayout';
import { branchColors, branchKey, branchStroke } from './branchColors';

type StoryNode = { id: string; kind: 'label' | 'menu'; label: string; source: string; line: number; target: string; parameters: boolean; assignments: { variable: string; operation: string; expression: string; line: number }[]; dynamic: boolean };
type StoryEdge = { id: string; source: string; target: string; kind: string; condition: string };
type Story = { nodes: StoryNode[]; edges: StoryEdge[]; unresolved: number; warnings: string[] };
type StoryPosition = { id: string; kind: string; line: number; source: string; label: string };
type Point = { id: string; title: string; target: string; anchor?: string; source?: string; edits: { id: string; value: unknown }[]; position: { x: number; y: number } };
type Workspace = { positions: Record<string, { x: number; y: number }>; allPositions?: Record<string, { x: number; y: number }>; points: Point[]; links: { source: string; target: string; id: string }[] };
type GraphData = { title: string; subtitle: string; kind: string; count: number; active: boolean; locked?: boolean; distant?: boolean };
type Preview = { node: string; language: string; languages: string[]; entries: { line: number; kind: string; speaker: string; text: string; original: string; translated: boolean; anchor: string }[]; total: number; next: number | null };

function StoryCard({ data }: NodeProps<Node<GraphData>>) {
  const t = useText(), term = useStoryTerms();
  return <div className={`story-node ${data.kind} ${data.active ? 'chosen' : ''} ${data.locked ? 'unconfirmed' : ''} ${data.distant ? 'distant' : ''}`} title={data.locked ? t('未确认经过', 'Passage unconfirmed') : undefined}>
    <Handle type="target" position={Position.Left}/>
    {data.locked && <LockKeyhole className="node-lock" size={15} aria-label={t('未确认经过', 'Passage unconfirmed')}/>}
    <div className="node-kind"><span/>{data.kind === 'point' ? t('存档点', 'SAVE POINT') : data.kind === 'menu' ? t('分支', 'BRANCH') : term('label')}<small>{data.count > 0 ? data.count : ''}</small></div>
    <b>{data.title}</b><code>{data.subtitle}</code>
    <Handle type="source" position={Position.Right}/>
  </div>;
}
const nodeTypes = { story: StoryCard };
const activeBuilds = new Map<string, Promise<SaveGroup | undefined>>();

export function Workbench({ game, notify, onRefresh, onImport, onDevice, onSettings, importedPath, onSourceHandled, slotRevision, onTransfer }: { game: Game; notify: (message: string, error?: boolean) => void; onRefresh: () => Promise<unknown>; onImport: () => void; onDevice: () => void; onSettings: () => void; onTransfer: (request: TransferRequest) => void; importedPath?: string; onSourceHandled: () => void; slotRevision?: number }) {
  const t = useText(), term = useStoryTerms();
  const [story, setStory] = useState<Story>({ nodes: [], edges: [], unresolved: 0, warnings: [] });
  const [workspace, setWorkspace] = useState<Workspace>({ positions: {}, points: [], links: [] });
  const [slots, setSlots] = useState<Slot[]>([]);
  const [path, setPath] = useState('');
  const [sourceError, setSourceError] = useState('');
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [nodes, setNodes] = useState<Node<GraphData>[]>([]);
  const [selected, setSelected] = useState('start');
  const [focus, setFocus] = useState('start');
  const [storySearch, setStorySearch] = useState('');
  const [variableSearch, setVariableSearch] = useState('');
  const [category, setCategory] = useState('all');
  useDraftUpdates();
  const source = inspection ?? emptySource;
  const entry = draftEntry(game.id, source);
  const { fields: draft, target } = entry?.snapshot ?? emptySnapshot;
  const edit = (patch: (before: typeof emptySnapshot) => typeof emptySnapshot, field?: string) => {
    if (!path || inspection) updateDraft(game.id, source, patch, field);
  };
  const setTarget = (next: string) => {
    if (!draftsReady || busy || entry?.pendingJob || next === target) return;
    edit(before => ({ ...before, target: next }));
    setLastBuilt('');
    setBuiltGroup(null);
  };
  const setField = (id: string, value: string, original: string, group = false) => edit(before => {
    const fields = { ...before.fields };
    if (value === original) delete fields[id]; else fields[id] = value;
    return { ...before, fields };
  }, group ? id : undefined);
  const canUndo = !!entry?.history.length && !entry.pendingJob && (!path || !!inspection);
  const [draftsReady, setDraftsReady] = useState(false);
  const [draftsError, setDraftsError] = useState('');
  const [viewedDraft, setViewedDraft] = useState<DraftSource | null>(null);
  const [variablesOnly, setVariablesOnly] = useState(() => localStorage.getItem('renpy-save-tool.variables-only') === 'true');
  const sourceKey = `renpy-save-tool.source.${game.id}`;
  const workbenchRef = useRef<HTMLElement>(null);
  const appliedImport = useRef('');
  const selectedPath = useRef('');
  const firstSlotLoad = useRef(true);
  const recovering = useRef(new Set<string>());
  const finishedJobs = useRef(new Set<string>());
  const [busy, setBusy] = useState('');
  const [labelPositions, setLabelPositions] = useState<StoryPosition[]>([]);
  const [slotChoice, setSlotChoice] = useState<SlotChoice>({}), [slotReady, setSlotReady] = useState(false);
  const [autoSlotCount, setAutoSlotCount] = useState<number>();
  const [gallery, setGallery] = useState(false), [runtimeAck, setRuntimeAck] = useState(false);
  const [gallerySources, setGallerySources] = useState<string[]>([]), [gallerySource, setGallerySource] = useState('');
  const [builtGroup, setBuiltGroup] = useState<SaveGroup | null>(null);
  const [description, setDescription] = useState('');
  const [ack, setAck] = useState(false);
  const [buildOpen, setBuildOpen] = useState(false);
  const [keepSourceSlot, setKeepSourceSlot] = useState(false);
  const [deleteMode, setDeleteMode] = useState<'single' | 'clear' | null>(null);
  const [runtime, setRuntime] = useState<RuntimeCapability | null>(null);
  const [runtimePreparing, setRuntimePreparing] = useState(false);
  const buildBusy = !!busy || runtimePreparing || !!entry?.pendingJob;
  const [runtimeTask, setRuntimeTask] = useState<Task<{ path: string }> | null>(null);
  const [showMore, setShowMore] = useState(100);
  const [lastBuilt, setLastBuilt] = useState('');
  const [mode, setMode] = useState<'nearby' | 'all'>('nearby');
  const [allLayout, setAllLayout] = useState<Record<string, { x: number; y: number }>>({});
  const [history, setHistory] = useState<{ visited: string[]; currentLabel: string } | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null), [previewOpen, setPreviewOpen] = useState(false), [previewBusy, setPreviewBusy] = useState(false);
  const [previewMounted, setPreviewMounted] = useState(false);
  const [previewLanguage, setPreviewLanguage] = useState(() => localStorage.getItem('renpy-save-tool.preview.language') || 'auto');
  const [previewLanguages, setPreviewLanguages] = useState<string[]>([]);
  const [previewScope, setPreviewScope] = useState<'dialogue' | 'all'>('dialogue');
  const previewScroll = useRef<HTMLDivElement>(null);
  const [compatOpen, setCompatOpen] = useState(false), [distant, setDistant] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState(() => Number(localStorage.getItem('renpy-save-tool.variables.width')) || 360);
  const flowRef = useRef<ReactFlowInstance<Node<GraphData>, Edge> | null>(null), graphRef = useRef<HTMLDivElement>(null), readSequence = useRef(0), previewSequence = useRef(0);
  const [flowReady, setFlowReady] = useState(false);
  const workspaceLoaded = useRef(false);
  const pointStructure = workspace.points.map(point => `${point.id}:${point.target}`).join('|');
  useEffect(() => {
    if (previewOpen) { setPreviewMounted(true); return; }
    const immediate = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timer = setTimeout(() => setPreviewMounted(false), immediate ? 0 : 140);
    return () => clearTimeout(timer);
  }, [previewOpen]);
  useEffect(() => {
    if (!buildOpen) return;
    let alive = true;
    setRuntime(null);
    api<{ sources: string[] }>('gallery_status', { game_id: game.id }).then(v => { if (alive) { const originals = v.sources.filter(p => !/[\\/]save-groups[\\/]/.test(p)); const list = originals.length ? originals : v.sources; setGallerySources(list); setGallerySource(list.length === 1 ? list[0] : ''); } }).catch(e => notify(String(e), true));
    return () => { alive = false; };
  }, [buildOpen, inspection, game.id]);

  const execute = async <T,>(label: string, action: () => Promise<T>): Promise<T | undefined> => {
    setBusy(label);
    try { return await action(); } catch (e) { notify(String(e instanceof Error ? e.message : e), true); } finally { setBusy(''); }
  };
  const refreshSlots = useCallback(async () => { const data = await api<Slot[]>('list_slots', { game_id: game.id }); setSlots(data); return data; }, [game.id]);
  useEffect(() => {
    let alive = true;
    setBusy(t('解析剧情树', 'Parsing story graph'));
    Promise.all([api<Story>('story_graph', { game_id: game.id }), api<Workspace>('get_workspace', { game_id: game.id })])
      .then(([s, w]) => { if (alive) { setStory(s); setWorkspace(w); workspaceLoaded.current = true; const start = s.nodes.find(n => n.id === 'start')?.id || s.nodes[0]?.id || ''; setFocus(start); setSelected(start); } })
      .catch(e => notify(String(e), true)).finally(() => { if (alive) setBusy(''); });
    return () => { alive = false; };
  }, [game.id, refreshSlots]);
  useEffect(() => {
    if (!story.nodes.length) return;
    const worker = new Worker(new URL('./graph.worker.ts', import.meta.url), { type: 'module' });
    worker.onmessage = event => setAllLayout(event.data);
    worker.postMessage({ nodes: [...story.nodes, ...workspace.points.map(point => ({ id: point.id }))], edges: [...story.edges, ...workspace.points.map(point => ({ source: point.target, target: point.id }))] });
    return () => worker.terminate();
  }, [story, pointStructure]);
  useEffect(() => {
    let alive = true;
    Promise.all([refreshSlots(), loadDrafts(game.id)]).then(([list]) => {
      if (!alive) return;
      setDraftsReady(true); setDraftsError('');
      const initial = firstSlotLoad.current;
      firstSlotLoad.current = false;
      const remembered = initial ? localStorage.getItem(sourceKey) : selectedPath.current;
      const requested = importedPath && importedPath !== appliedImport.current && list.find(slot => slot.path === importedPath);
      if (importedPath) { appliedImport.current = importedPath; onSourceHandled(); } else appliedImport.current = '';
      const matchingDraft = gameDrafts(game.id).find(row => list.some(slot => slot.path === row.path && !slot.error));
      const next = requested ? requested.path : remembered === '' ? '' :
        list.find(slot => slot.path === remembered)?.path ?? matchingDraft?.path ?? list.find(slot => !slot.error)?.path ?? '';
      if (initial || requested || next !== selectedPath.current || next && !inspection) void readSlot(next);
    }).catch(error => { if (alive) setDraftsError(String(error)); });
    return () => { alive = false; };
  }, [game.id, game.saveCount, importedPath, slotRevision, refreshSlots]);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || event.isComposing || event.keyCode === 229 ||
          event.key.toLowerCase() !== 'z' || !canUndo || buildOpen || compatOpen || deleteMode ||
          document.querySelector('dialog[open], [aria-modal="true"]')) return;
      const control = event.target instanceof HTMLElement ? event.target : null;
      if (!control || control !== document.body && !workbenchRef.current?.contains(control)) return;
      if (control.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])') &&
          !control.closest('[data-draft-input]')) return;
      event.preventDefault();
      if (!event.repeat) undoDraft(game.id, source);
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [canUndo, game.id, source, buildOpen, compatOpen, deleteMode]);
  useEffect(() => {
    if (!workspaceLoaded.current) return;
    const timer = setTimeout(() => { void api('save_workspace', { game_id: game.id, workspace }).catch(e => notify(String(e), true)); }, 700);
    return () => clearTimeout(timer);
  }, [workspace, game.id]);

  const nearby = useMemo(() => {
    const visible = new Set<string>([focus]);
    let frontier = [focus];
    for (let depth = 0; depth < 2; depth++) {
      const next: string[] = [];
      for (const edge of story.edges) {
        if (frontier.includes(edge.source) && !visible.has(edge.target)) { visible.add(edge.target); next.push(edge.target); }
        if (frontier.includes(edge.target) && !visible.has(edge.source)) { visible.add(edge.source); next.push(edge.source); }
        if (visible.size >= 65) break;
      }
      frontier = next;
    }
    if (visible.size < 2) story.nodes.slice(0, 8).forEach(n => visible.add(n.id));
    return story.nodes.filter(n => visible.has(n.id)).slice(0, 65);
  }, [story, focus]);
  const visibleNodes = mode === 'all' ? story.nodes : nearby;
  const nearbyLayout = useMemo(() => layoutGraph({ nodes: [...nearby, ...workspace.points.filter(point => nearby.some(node => node.id === point.target)).map(point => ({ id: point.id }))], edges: [...story.edges, ...workspace.points.map(point => ({ source: point.target, target: point.id }))], root: focus }), [nearby, story.edges, focus, pointStructure]);
  useEffect(() => {
    const fixedLayout = mode === 'all' ? allLayout : nearbyLayout;
    const visited = new Set(history?.visited || []);
    const built: Node<GraphData>[] = visibleNodes.map(n => {
      return { id: n.id, type: 'story', draggable: false, position: fixedLayout[n.id] || { x: 0, y: 0 }, data: { title: n.label, subtitle: `${n.source}:${n.line}`, kind: n.kind, count: n.assignments.length, active: selected === n.id, locked: !!history && !visited.has(n.id), distant } };
    });
    workspace.points.filter(p => visibleNodes.some(n => n.id === p.target)).forEach(p => { built.push({ id: p.id, type: 'story', draggable: false, position: fixedLayout[p.id] || { x: (fixedLayout[p.target]?.x || 0) + 320, y: fixedLayout[p.target]?.y || 0 }, data: { title: p.title, subtitle: p.target, kind: 'point', count: p.edits.length, active: selected === p.id, distant } }); });
    setNodes(built);
  }, [visibleNodes, workspace, selected, allLayout, nearbyLayout, mode, history, distant]);
  useEffect(() => {
    if (!flowReady || !nodes.length || mode === 'all' && !Object.keys(allLayout).length) return;
    const frame = requestAnimationFrame(() => {
      const start = allLayout.start || allLayout[story.nodes[0]?.id];
      if (mode === 'all' && start) void flowRef.current?.setCenter(start.x + 300, start.y + 80, { zoom: .85, duration: 0 });
      else void flowRef.current?.fitView({ padding: .18, maxZoom: .85, duration: 0 });
    });
    return () => cancelAnimationFrame(frame);
  }, [mode, focus, flowReady, allLayout]);
  const routeColors = useMemo(() => branchColors(story), [story]);
  const edges: Edge[] = useMemo(() => {
    const ids = new Set(nodes.map(n => n.id));
    const groups = new Map<string, StoryEdge[]>();
    story.edges.forEach(e => { const key = `${e.source}|${e.target}`; groups.set(key, [...(groups.get(key) || []), e]); });
    return [...Array.from(groups.values()).map(group => { const e = group[0]; return { ...e, label: group.length > 1 ? `${term(e.kind)} · ${group.length}` : e.condition ? `${term(e.kind)} · ${e.condition.slice(0, 25)}` : term(e.kind), type: 'smoothstep', style: { stroke: branchStroke(routeColors.get(branchKey(e.source, e.target)) ?? 0) } }; }), ...workspace.points.map(p => ({ id: `p-${p.id}`, source: p.target, target: p.id, label: t('存档点', 'Save point'), type: 'smoothstep', style: { stroke: branchStroke(1), strokeDasharray: '4 4' } })), ...workspace.links.map(e => ({ ...e, label: t('关联', 'Link'), style: { stroke: branchStroke(0), strokeDasharray: '3 5' } }))].filter(e => ids.has(e.source) && ids.has(e.target));
  }, [story.edges, nodes, workspace, routeColors, t]);
  const displayEdges = useMemo<Edge[]>(() => edges.map(edge => {
    const active = edge.source === selected || edge.target === selected;
    const color = edge.style?.stroke || branchStroke(0);
    return { ...edge, label: distant ? undefined : edge.label, zIndex: active ? 3 : 0,
      markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color },
      style: { ...edge.style, stroke: color, strokeWidth: active ? 2.2 : 1.5, opacity: active ? 1 : .82 },
      };
  }), [edges, distant, selected]);
  const selectedPoint = workspace.points.find(p => p.id === selected);
  const selectedNode = story.nodes.find(n => n.id === (selectedPoint?.target || selected));
  const legalTarget = !!selectedNode && selectedNode.kind === 'label' && !selectedNode.parameters && !selectedNode.id.startsWith('_') && !['start', 'main_menu', 'splashscreen'].includes(selectedNode.id);
  const canSetTarget = legalTarget && draftsReady && !busy && !entry?.pendingJob && (!path || !!inspection);
  const currentPreview = preview?.node === selectedNode?.id ? preview : null;
  const previewEntries = currentPreview?.entries.filter(entry => previewScope === 'all' || ['dialogue', 'narration', 'option'].includes(entry.kind)) || [];
  useEffect(() => { if (previewScroll.current) previewScroll.current.scrollTop = 0; }, [selectedNode?.id, previewLanguage, previewScope]);
  useEffect(() => {
    const sequence = ++previewSequence.current;
    if (!selectedNode || !previewOpen) return;
    setPreview(null);
    setPreviewBusy(true);
    api<Preview>('node_preview', { game_id: game.id, node_id: selectedNode.id, language: previewLanguage }).then(value => { if (sequence === previewSequence.current) { setPreview(value); setPreviewLanguages(value.languages); } }).catch(error => { if (sequence === previewSequence.current) notify(String(error), true); }).finally(() => { if (sequence === previewSequence.current) setPreviewBusy(false); });
    return () => { previewSequence.current++; };
  }, [selectedNode?.id, previewOpen, game.id, previewLanguage]);
  async function morePreview() {
    if (currentPreview?.next == null || !selectedNode) return;
    const sequence = previewSequence.current; setPreviewBusy(true);
    try { const result = await api<Preview>('node_preview', { game_id: game.id, node_id: selectedNode.id, offset: currentPreview.next, language: previewLanguage }); if (sequence === previewSequence.current) setPreview(old => old?.node === result.node ? { ...result, entries: [...old.entries, ...result.entries] } : old); }
    catch (e) { notify(String(e), true); } finally { if (sequence === previewSequence.current) setPreviewBusy(false); }
  }
  function locate(id: string) {
    if (!id) return;
    setSelected(id); if (mode === 'nearby') setFocus(id);
    const position = (mode === 'all' ? allLayout[id] : nearbyLayout[id]) || nodes.find(n => n.id === id)?.position;
    if (position && mode === 'all') void flowRef.current?.setCenter(position.x + 105, position.y + 55, { zoom: .9, duration: document.documentElement.dataset.reduceMotion === 'true' ? 0 : 220 });
  }
  useEffect(() => {
    let alive = true; setLabelPositions([]);
    if (selectedNode?.kind === 'label') api<StoryPosition[]>('story_positions', { game_id: game.id, label: selectedNode.id }).then(p => { if (alive) setLabelPositions(p); }).catch(e => { if (alive) notify(String(e), true); });
    return () => { alive = false; };
  }, [selectedNode?.id, game.id]);
  const positions = labelPositions[0]?.label === selectedNode?.id ? labelPositions : [];
  const targetPosition = positions.find(p => p.id === target);
  const [resolvedPosition, setResolvedPosition] = useState<StoryPosition | null>(null);
  useEffect(() => {
    if (!target.startsWith('@stmt:') || targetPosition || resolvedPosition?.id === target) return;
    let alive = true;
    api<StoryPosition | null>('story_position', { game_id: game.id, target })
      .then(position => { if (alive) setResolvedPosition(position); })
      .catch(error => { if (alive) notify(String(error), true); });
    return () => { alive = false; };
  }, [game.id, target, targetPosition, resolvedPosition]);
  const loadPosition = targetPosition || (resolvedPosition?.id === target ? resolvedPosition : undefined);
  const targetName = loadPosition ? `${loadPosition.label}:${loadPosition.line} · ${term(loadPosition.kind)}`
    : target.startsWith('@stmt:') ? t('所选语句位置', 'Selected statement') : target;
  const sourceSlotName = slots.find(slot => slot.path === path)?.name || '';
  const canKeepSourceSlot = !!inspection && !!target && /^\d+-\d+(?:-[A-Za-z0-9_]+)?\.save$/.test(sourceSlotName);
  const variables = (inspection?.variables || []).filter(v => (category === 'all' || v.category === category || category === 'changed' && v.id in draft) && v.name.toLowerCase().includes(variableSearch.toLowerCase()));
  const edits = () => Object.entries(draft).map(([id, value]) => {
    const v = inspection?.variables.find(x => x.id === id);
    if (!v) throw new Error(t('变量已失效，请重新读取。', 'Read this save again; its fields changed.'));
    let converted: unknown = value;
    if (v.type === 'bool') converted = value === 'true';
    else if (v.type === 'int' || v.type === 'float') {
      converted = Number(value);
      if (!value.trim() || !Number.isFinite(converted) || v.type === 'int' && !Number.isSafeInteger(converted)) throw new Error(`${v.name}: ${t('请输入有效数值', 'Enter a valid number')}`);
    }
    return { id, value: converted };
  });
  function applyPoint(point: Point, base: DraftSource) {
    updateDraft(game.id, base, () => ({ target: point.anchor || point.target,
      fields: Object.fromEntries(point.edits.map(edit => [edit.id, String(edit.value)])) }));
  }
  async function readSlot(p: string, point?: Point) {
    const sequence = ++readSequence.current;
    selectedPath.current = p; localStorage.setItem(sourceKey, p);
    endDraftGroup(game.id, source);
    if (entry?.dirty) void flushDraft(entry);
    setPath(p); setInspection(null); setSourceError(''); setHistory(null); setAck(false);
    if (!p) { if (point) applyPoint(point, emptySource); return; }
    setBusy(t('读取存档', 'Reading save'));
    try {
      const result = await command('inspect_slot', { game_id: game.id, path: p });
      if (sequence !== readSequence.current) return;
      setInspection(result);
      if (point) applyPoint(point, result);
      api<{ visited: string[]; currentLabel: string }>('slot_history', { game_id: game.id, path: p })
        .then(value => { if (sequence === readSequence.current) setHistory(value); })
        .catch(error => { if (sequence === readSequence.current) notify(String(error), true); });
    } catch (error) {
      if (sequence === readSequence.current) {
        const message = error instanceof Error ? error.message : String(error);
        setSourceError(message); notify(message, true);
      }
    } finally {
      if (sequence === readSequence.current) setBusy('');
    }
  }
  function openBuild() {
    setAck(false);
    setSlotChoice({});
    setSlotReady(false);
    setAutoSlotCount(undefined);
    setKeepSourceSlot(canKeepSourceSlot);
    setBuildOpen(true);
  }
  async function saveWorkspace() {
    await execute(t('保存工作区', 'Saving workspace'), async () => {
      await api('save_workspace', { game_id: game.id, workspace }); notify(t('存档点与工作区已保存。', 'Save points and workspace saved.'));
    });
  }
  async function settleBuild(base: DraftSource, identity: string, args?: CoreCommands['build_save_group']['args']) {
    if (recovering.current.has(identity)) return;
    recovering.current.add(identity);
    finishedJobs.current.add(identity);
    let task: Task<SaveGroup> | undefined;
    const progress = (value: Task<SaveGroup>) => { task = value; setRuntimeTask(value); };
    try {
      let active = activeBuilds.get(identity);
      if (!active) {
        active = (async () => {
          try {
            const result = args ? await runTask<SaveGroup>('build_save_group', args, progress, identity)
              : await resumeTask<SaveGroup>(identity, progress);
            const current = draftEntry(game.id, base);
            if (current?.pendingJob === identity) {
              if (result?.path) {
                try { await discardDraft(current); } catch (error) { notify(String(error), true); }
              } else if (task?.state === 'cancelled') await persistPending(game.id, base, null);
            }
            return result;
          } catch (error) {
            if ((task?.state === 'failed' || task?.state === 'missing') && draftEntry(game.id, base)?.pendingJob === identity) {
              await persistPending(game.id, base, null).catch(failure => notify(String(failure), true));
            }
            throw error;
          }
        })().finally(() => activeBuilds.delete(identity));
        activeBuilds.set(identity, active);
      }
      const result = await active;
      if (result?.path) {
        setBuildOpen(false); setLastBuilt(result.path); setBuiltGroup(result);
        notify(t('新存档已生成。', 'New save generated.'));
        void refreshSlots().catch(error => notify(String(error), true));
        void onRefresh().catch(error => notify(String(error), true));
      }
    } catch (error) {
      if (error instanceof ApiError && error.code === 'job-missing') {
        notify(t('生成任务未启动，草稿已保留。', 'The build did not start. Your draft was kept.'));
      } else notify(error instanceof Error ? error.message : String(error), true);
    } finally { recovering.current.delete(identity); setRuntimeTask(null); }
  }
  const drafts = gameDrafts(game.id);
  const pendingJobs = drafts.flatMap(row => row.pendingJob ? [row.pendingJob] : []).join(',');
  useEffect(() => {
    if (!draftsReady) return;
    for (const row of gameDrafts(game.id)) {
      if (row.pendingJob && !finishedJobs.current.has(row.pendingJob)) void settleBuild(row, row.pendingJob);
    }
  }, [draftsReady, pendingJobs]);
  const staleDrafts = drafts.filter(row => row.path && (row.path === path
    ? inspection ? row.sha256 !== inspection.sha256 : !!sourceError || !slots.some(slot => slot.path === row.path && !slot.error)
    : !slots.some(slot => slot.path === row.path && !slot.error)));
  const viewing = viewedDraft && draftEntry(game.id, viewedDraft);
  async function build() {
    await execute(t('备份并生成', 'Backing up and building'), async () => {
      const sameSlot = canKeepSourceSlot && keepSourceSlot;
      const args = { game_id: game.id, path: source.path, sha256: source.sha256, edits: inspection ? edits() : [], target,
        ...(sameSlot ? { keep_source_slot: true } : slotChoice), description, gallery, persistent_path: gallerySource,
        keys: game.analysis?.fields.filter(field => field.selected && field.supported !== false).map(field => field.key),
        acknowledge: ack, acknowledge_runtime: !inspection ? ack : runtimeAck };
      if (!sameSlot && autoSlotCount && slotChoice.page === undefined) await api('confirm_slot_layout', { game_id: game.id, count: autoSlotCount });
      const identity = newTaskId();
      finishedJobs.current.add(identity);
      try { await persistPending(game.id, source, identity); }
      catch (error) { await persistPending(game.id, source, null).catch(() => {}); throw error; }
      await settleBuild(source, identity, args);
    });
  }
  const onNodesChange = (changes: NodeChange<Node<GraphData>>[]) => {
    setNodes(ns => applyNodeChanges(changes.filter(change => change.type !== 'position'), ns));
  };

  return <section className="workbench" ref={workbenchRef}>
    <div className="workbench-toolbar"><div><GitBranch size={16}/><b>{t('剧情与存档', 'Story & saves')}</b><span>{story.nodes.length} {t('节点', 'nodes')} · {story.edges.length} {t('连线', 'edges')}</span></div><div><button className="button small-button" onClick={onSettings}><Settings2 size={15}/>{t('设置', 'Settings')}</button><button className="button small-button" onClick={() => setCompatOpen(true)}>{t("检测兼容性", "Compatibility")}</button><button className="button small-button" disabled={!!busy} onClick={() => void saveWorkspace()}><Save size={14}/>{t('保存剧情标记与布局', 'Save story markers & layout')}</button><button className="button primary small-button" disabled={!story.nodes.length || !!busy || !draftsReady || !!entry?.pendingJob || (!!path && !inspection)} onClick={openBuild}><ArrowDownToLine size={14}/>{t('生成存档', 'Build save')}</button></div></div>
    <div className="draft-toolbar">
      <button className="button small-button" aria-pressed={variablesOnly} onClick={() => { setVariablesOnly(!variablesOnly); localStorage.setItem('renpy-save-tool.variables-only', String(!variablesOnly)); }}>{variablesOnly ? t('显示剧情图', 'Show story graph') : t('仅显示变量', 'Variables only')}</button>
      <span role="status">{entry?.pendingJob ? t('生成结果待确认', 'Awaiting build result') : entry?.error ? t('草稿保存失败', 'Draft save failed') : entry?.dirty ? t('正在保存草稿…', 'Saving draft…') : entry && t('草稿已保存', 'Draft saved')}</span>
      {target && <div className="load-position" role="status">
        <LocateFixed size={14}/><span>{t('生成后的读档位置', 'Load position after building')}</span>
        <code title={targetName}>{targetName}</code>
        <button className="text-button" disabled={!!busy || !!entry?.pendingJob} onClick={() => setTarget('')}>{t('清除', 'Clear')}</button>
      </div>}
    </div>
    {draftsError && <p role="alert" className="operation-error">{draftsError}<button className="text-button" onClick={() => void loadDrafts(game.id).then(() => { setDraftsReady(true); setDraftsError(''); void readSlot(path || slots.find(slot => !slot.error)?.path || ''); }).catch(error => setDraftsError(String(error)))}>{t('重试', 'Retry')}</button></p>}
    {drafts.filter(row => row.pendingJob).map(row => <div className="draft-notice" key={row.pendingJob}>
      <span>{row.path.split(/[\\/]/).pop() || t('起始存档', 'Starting save')}</span>
      <button className="text-button" onClick={() => { if (row.pendingJob) void settleBuild(row, row.pendingJob); }}>{t('检查生成结果', 'Check build result')}</button>
    </div>)}
    {drafts.filter(row => row.error).map(row => <div className="draft-notice" role="alert" key={row.path + row.sha256}>
      <span>{row.error}</span><button className="text-button" onClick={() => void flushDraft(row)}>{t('重试保存', 'Retry saving')}</button>
      <button className="text-button" onClick={() => { if (window.confirm(t('舍弃当前未写入的编辑并重新加载？', 'Discard unwritten edits and reload?'))) void reloadConflictedDraft(row).catch(error => notify(String(error), true)); }}>{t('重新加载草稿', 'Reload drafts')}</button>
    </div>)}
    {staleDrafts.map(row => <div className="draft-notice" key={row.path + row.sha256}>
      <span>{t('草稿来源已变化或找不到', 'Draft source changed or is missing')} · {row.path.split(/[\\/]/).pop()}</span>
      <button className="text-button" onClick={() => setViewedDraft(row)}>{t('查看草稿', 'View draft')}</button>
      <button className="text-button" onClick={() => void navigator.clipboard.writeText(JSON.stringify(row.snapshot, null, 2)).then(() => notify(t('草稿已复制', 'Draft copied'))).catch(error => notify(String(error), true))}>{t('复制草稿', 'Copy draft')}</button>
      <button className="text-button danger" disabled={!!row.pendingJob} onClick={() => { if (window.confirm(t('丢弃这份草稿？', 'Discard this draft?'))) void discardDraft(row).catch(error => notify(String(error), true)); }}>{t('丢弃草稿', 'Discard draft')}</button>
    </div>)}
    {viewing && <div className="draft-notice draft-view"><pre>{JSON.stringify(viewing.snapshot, null, 2)}</pre><button className="text-button" onClick={() => setViewedDraft(null)}>{t('关闭查看', 'Close draft')}</button></div>}
    <div className={`workbench-grid ${variablesOnly ? 'variables-only' : ''}`} style={{ gridTemplateColumns: variablesOnly ? 'minmax(0, 1fr)' : `minmax(0, 1fr) 8px min(${sidebarWidth}px, 45%)` }}>
      <div className="story-pane">
        <label className="search story-search"><Search size={14}/><input aria-label={t('搜索剧情标签', 'Search story labels')} placeholder={t('搜索标签、脚本文件…', 'Find label or script…')} value={storySearch} onChange={e => setStorySearch(e.target.value)}/></label>
        {storySearch && <div className="story-results">{story.nodes.filter(n => `${n.label} ${n.source}`.toLowerCase().includes(storySearch.toLowerCase())).slice(0, 40).map(n => <button key={n.id} onClick={() => { locate(n.id); setPreviewOpen(true); setStorySearch(''); }}><code>{n.label}</code><small>{n.source}:{n.line}</small></button>)}</div>}
        <div className="graph-canvas" ref={graphRef}>
          <div className="graph-mode segmented">{(['nearby', 'all'] as const).map(key => <button key={key} className={mode === key ? 'selected' : ''} onClick={() => setMode(key)}>{key === 'all' ? t('全部节点', 'All nodes') : t('相邻节点', 'Nearby')}</button>)}<button aria-label={t('定位当前存档', 'Locate current save')} disabled={!history?.currentLabel} onClick={() => locate(history?.currentLabel || '')}><LocateFixed size={16}/></button></div>
          <ReactFlow nodesDraggable={false} nodesConnectable={false} connectOnClick={false} nodes={nodes} edges={displayEdges} onInit={instance => { flowRef.current = instance; setFlowReady(true); }} onMoveEnd={(_, viewport) => setDistant(viewport.zoom < .4)} onlyRenderVisibleElements nodeTypes={nodeTypes} onNodesChange={onNodesChange} fitView fitViewOptions={{ padding: .25, maxZoom: .9 }} minZoom={.005} maxZoom={1.6} ariaLabelConfig={{ 'controls.ariaLabel': t('画布控制', 'Canvas controls'), 'controls.zoomIn.ariaLabel': t('放大', 'Zoom in'), 'controls.zoomOut.ariaLabel': t('缩小', 'Zoom out'), 'controls.fitView.ariaLabel': t('适应画布', 'Fit view'), 'minimap.ariaLabel': t('缩略图', 'Mini map') }} onNodeClick={(_, n) => { setSelected(n.id); setPreviewOpen(true); const p = workspace.points.find(x => x.id === n.id); if (p && window.confirm(t('应用此存档点记录的变量和剧情位置？', 'Apply the variables and story position recorded by this save point?'))) { if (p.source && (p.source !== path || !inspection)) void readSlot(p.source, p); else applyPoint(p, source); } }} onNodeDoubleClick={(_, n) => { if (mode === 'nearby' && story.nodes.some(x => x.id === n.id)) setFocus(n.id); }} onConnect={connection => { if (connection.source && connection.target) setWorkspace(w => ({ ...w, links: [...w.links, { source: connection.source!, target: connection.target!, id: crypto.randomUUID() }] })); }} onEdgeDoubleClick={(_, edge) => setWorkspace(w => ({ ...w, links: w.links.filter(e => e.id !== edge.id) }))} deleteKeyCode={null}>
            <Background color="#99a8b744" gap={20} size={1}/><Controls showInteractive={false}/><MiniMap pannable zoomable onClick={(_, position) => { void flowRef.current?.setCenter(position.x, position.y, { zoom: flowRef.current.getZoom(), duration: 0 }); }} onNodeClick={(event, node) => { event.stopPropagation(); locate(node.id); }} nodeColor={n => n.data.kind === 'point' ? '#8aad98' : '#9eb1c6'} style={{ width: 180, height: 120 }} offsetScale={12} maskColor="rgba(125,145,165,.14)" maskStrokeColor="#527ba0" maskStrokeWidth={2}/>
          </ReactFlow>
          {previewMounted && (<aside className={`node-preview ${previewOpen ? '' : 'closing'}`} aria-hidden={!previewOpen} inert={!previewOpen} aria-label={t('节点预览', 'Node preview')}>
          <div className="preview-top"><span>{t('节点预览', 'Node preview')}</span><button className="icon-button" aria-label={t('收起预览', 'Close preview')} onClick={event => { event.currentTarget.blur(); setPreviewOpen(false); }}><X size={17}/></button></div><div className="preview-content" ref={previewScroll}>
          <div className="section-label load-position-heading">
            <h3>{selectedPoint ? t('存档点', 'Save point') : selectedNode?.label || t('选择节点', 'Select a node')}</h3>
            <button className="button small-button" disabled={!canSetTarget} onClick={() => {
              if (selectedNode) setTarget(targetPosition?.id || selectedNode.id);
            }}><LocateFixed size={13}/>{t('设为读档位置', 'Set load position')}</button>
          </div>
          {selectedPoint && <div className="point-controls"><input aria-label={t('存档点名称', 'Save point name')} value={selectedPoint.title} onChange={e => setWorkspace(w => ({ ...w, points: w.points.map(p => p.id === selected ? { ...p, title: e.target.value } : p) }))}/><button className="icon-button" aria-label={t('删除存档点', 'Delete save point')} onClick={() => { setWorkspace(w => ({ ...w, points: w.points.filter(p => p.id !== selected) })); setSelected(selectedPoint.target); }}><Trash2 size={15}/></button><button className="text-button" onClick={() => { try { const values = edits(); setWorkspace(w => ({ ...w, points: w.points.map(p => p.id === selected ? { ...p, edits: values, source: inspection ? path : p.source } : p) })); notify(t('已记录当前修改。', 'Current edits recorded.')); } catch (e) { notify(String(e), true); } }}>{t('记录当前数值', 'Capture edits')}</button></div>}
          {selectedNode && <code className="source-line">{selectedNode.source}:{selectedNode.line}</code>}<AnimatedDetails className="preview-actions" summary={t('存档位置与事件', 'Save position & events')}>{selectedNode && <><div className="target-control"><label><input type="checkbox" checked={target === selectedNode.id || !!targetPosition && targetPosition.label === selectedNode.id} disabled={selectedNode.kind !== 'label' || selectedNode.parameters || ['start', 'main_menu', 'splashscreen'].includes(selectedNode.id) || selectedNode.id.startsWith('_')} onChange={e => setTarget(e.target.checked ? selectedNode.id : '')}/>{t('设为读档位置', 'Use as load position')}</label>{target && <button className="text-button" onClick={() => setTarget('')}>{t('保留原位置', 'Keep original position')}</button>}</div>{selectedNode.dynamic && <p className="compact-warning">{t('含动态跳转，静态连线不完整。', 'Dynamic jumps: static edges are incomplete.')}</p>}<AnimatedDetails className="preview-structure" summary={t("状态与路径", "State & paths")}><div className="assignment-list">{selectedNode.assignments.map((a, i) => <code key={i}>{a.variable} {a.operation} {a.expression}</code>)}{story.edges.filter(e => e.source === selectedNode.id).map(e => <button className="branch-link" key={e.id} onClick={() => { locate(e.target); }}><code>{term(e.kind)} → {e.target}{e.source === e.target ? ` (${t('循环', 'loop')})` : ''}</code><small>{e.condition}</small></button>)}</div></AnimatedDetails></>}
          {selectedNode?.kind === 'label' && positions.length > 0 && !selectedNode.id.startsWith('_') && !selectedNode.parameters && !['start', 'splashscreen', 'main_menu'].includes(selectedNode.id) && <label className="statement-picker">{t('语句位置', 'Statement position')}<RichSelect aria-label={t('语句位置', 'Statement position')} value={targetPosition?.id || ''} onChange={e => { const anchor = e.target.value; setTarget(anchor || selectedNode.id);  }}><option value="">{t('标签入口', 'Label entry')}</option>{positions.map(p => <option key={p.id} value={p.id}>{p.line} · {term(p.kind)}</option>)}</RichSelect></label>}
          {target && <div className="risk-note"><AlertTriangle size={14}/><span>{t('跳转会绕过前置剧情；请检查角色、道具和任务条件。', 'Relocation skips earlier events. Check character, inventory, and quest prerequisites.')} <code>{targetName}</code></span></div>}
        </AnimatedDetails><div className="preview-options"><div className="preview-language"><RichSelect aria-label={t('对白语言', 'Dialogue language')} value={previewLanguage} onChange={event => { setPreviewLanguage(event.target.value); localStorage.setItem('renpy-save-tool.preview.language', event.target.value); }}><option value="auto">{t('中文优先', 'Prefer Chinese')}</option><option value="original">{t('原文', 'Original')}</option>{previewLanguages.map(language => <option key={language} value={language}>{/chinese|schinese|^zh$/i.test(language) ? `中文 · ${language}` : language}</option>)}</RichSelect></div><div className="preview-scope segmented"><button className={previewScope === 'dialogue' ? 'selected' : ''} onClick={() => setPreviewScope('dialogue')}>{t('对白与选项', 'Dialogue & choices')}</button><button className={previewScope === 'all' ? 'selected' : ''} onClick={() => setPreviewScope('all')}>{t('全部语句', 'All statements')}</button></div></div><div className="preview-statements" key={`${selectedNode?.id}/${previewLanguage}`}>{previewEntries.map((entry, index) => <button className={`preview-statement ${entry.kind} ${target === entry.anchor && entry.anchor ? 'active' : ''}`} key={`${entry.line}-${index}`} disabled={!entry.anchor || !legalTarget} onClick={() => { setTarget(entry.anchor);  }}><small>{entry.line} · {entry.speaker || term(entry.kind)}</small><span title={entry.translated ? entry.original : undefined}>{entry.text}</span>{preview?.language !== 'original' && !entry.translated && ['dialogue', 'narration', 'option'].includes(entry.kind) && <small className="untranslated-label">{t('原文 · 未找到译文', 'Original · no translation found')}</small>}</button>)}{previewBusy && <div className="preview-loading"><LoaderCircle className="spin" size={17}/></div>}{preview?.next != null && <button className="button small-button" disabled={previewBusy} onClick={() => void morePreview()}>{t('继续加载', 'Load more')} · {preview.total - preview.entries.length}</button>}{preview && !previewEntries.length && <p className="quiet-note">{(preview.next != null ? t('本页暂无对白，可继续加载', 'No dialogue on this page; load more') : t('此节点没有匹配的预览语句', 'No matching statements in this node'))}</p>}</div></div></aside>)}
          {busy && <div className="graph-status"><LoaderCircle className="spin" size={14}/>{busy}</div>}
        </div>
        <div className="graph-caption"><span>{t('箭头表示跳转方向 · 拖动画布 · 滚轮缩放', 'Arrows show direction · Drag canvas · Scroll to zoom')}</span><span>{visibleNodes.length}/{story.nodes.length}</span></div>

      </div>
      <div className="pane-resizer" role="separator" aria-label={t('调整变量栏宽度', 'Resize variables panel')} aria-orientation="vertical" aria-valuemin={280} aria-valuemax={620} aria-valuenow={sidebarWidth} tabIndex={0} onKeyDown={e => { if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { const width = Math.max(280, Math.min(620, sidebarWidth + (e.key === 'ArrowLeft' ? 20 : -20))); setSidebarWidth(width); localStorage.setItem('renpy-save-tool.variables.width', String(width)); } }} onPointerDown={event => { const element = event.currentTarget; element.setPointerCapture(event.pointerId); const start = event.clientX, width = sidebarWidth; const move = (e: PointerEvent) => setSidebarWidth(Math.max(280, Math.min(620, width + start - e.clientX))); const end = (e: PointerEvent) => { const next = Math.max(280, Math.min(620, width + start - e.clientX)); localStorage.setItem('renpy-save-tool.variables.width', String(next)); element.removeEventListener('pointermove', move); element.removeEventListener('pointerup', end); element.removeEventListener('pointercancel', end); }; element.addEventListener('pointermove', move); element.addEventListener('pointerup', end); element.addEventListener('pointercancel', end); }}/>
      <VariableEditor path={path} slots={slots} inspection={inspection} variables={variables}
        draft={draft} target={target} pending={!!entry?.pendingJob} canUndo={canUndo} busy={busy} sourceError={sourceError}
        draftsReady={draftsReady} buildOpen={buildOpen} android={game.platform === 'android'}
        category={category} variableSearch={variableSearch} showMore={showMore} setCategory={setCategory}
        setVariableSearch={setVariableSearch} setShowMore={setShowMore} setField={setField}
        onImport={onImport} onDevice={onDevice} onRead={readSlot} onDelete={setDeleteMode}
        onRefreshSource={() => void refreshSlots().then(() => readSlot(path)).catch(error => notify(String(error), true))}
        onStartBlank={() => { void readSlot(''); openBuild(); setKeepSourceSlot(false); setDescription(''); }}
        onEndGroup={() => endDraftGroup(game.id, source)} onUndo={() => undoDraft(game.id, source)}
        onReset={() => edit(() => emptySnapshot)}/>
    </div>
    <div className="workbench-notes"><span><AlertTriangle size={13}/>{t('灰色锁：此槽位未确认经过 · 回退记录不是完整历史', 'Gray lock: passage unconfirmed for this slot · Rollback is not a complete history')}</span>{lastBuilt && <span className="built-path"><Check size={13}/><code>{lastBuilt}</code></span>}</div>
    {builtGroup && <div className="build-result-actions"><button className="button primary" onClick={() => onTransfer({ route: game.platform === 'windows' ? 'local' : game.analysis?.syncSupport?.adbFree ? 'sync' : 'direct', localAction: 'write', direction: 'export', group: builtGroup })}>{t('同步到游戏', 'Sync to game')}</button><button className="button" onClick={() => onTransfer({ route: 'local', direction: 'export', group: builtGroup })}>{t('导出存档包', 'Export save package')}</button></div>}
    {compatOpen && <CompatibilityPanel game={game} path={path} onClose={() => setCompatOpen(false)} notify={notify}/>}
    {deleteMode && <SaveDeleteDialog game={game} path={path} clear={deleteMode === 'clear'} onClose={() => setDeleteMode(null)} onDeleted={async deleted => {
      if (deleted.includes(path)) await readSlot('');
      if (deleted.includes(lastBuilt)) { setLastBuilt(''); setBuiltGroup(null); }
      try { const list = await refreshSlots(); if (deleted.includes(path)) await readSlot(list[0]?.path || ''); await onRefresh(); }
      catch (error) { notify(t('删除已完成，请刷新存档列表。', 'Deletion completed. Refresh the save list.') + ' ' + String(error), true); return; }
      notify(t('存档已删除，已创建一次备份。', 'Saves deleted. One backup created.'));
    }}/>}
    {buildOpen && <BuildSaveDialog gameId={game.id} hasStory={!!story.nodes.length}
      inspection={inspection} draftCount={Object.keys(draft).length} target={target} targetName={targetName}
      sourceSlotName={canKeepSourceSlot ? sourceSlotName : ''} keepSourceSlot={keepSourceSlot} setKeepSourceSlot={setKeepSourceSlot}
      busy={busy} buildBusy={buildBusy} runtimePreparing={runtimePreparing} slotChoice={slotChoice} slotReady={slotReady}
      setSlotChoice={setSlotChoice} setSlotReady={setSlotReady} setAutoSlotCount={setAutoSlotCount}
      description={description} setDescription={setDescription} gallery={gallery} setGallery={setGallery}
      gallerySource={gallerySource} gallerySources={gallerySources} setGallerySource={setGallerySource}
      ack={ack} setAck={setAck} runtimeAck={runtimeAck} setRuntimeAck={setRuntimeAck}
      runtime={runtime} setRuntime={setRuntime} setRuntimePreparing={setRuntimePreparing} runtimeTask={runtimeTask}
      onBuild={() => void build()} onClose={() => setBuildOpen(false)}
      onCancelTask={identity => void command('job_status', { identity, cancel: true }).catch(error => notify(String(error), true))}/>}
  </section>;
}
