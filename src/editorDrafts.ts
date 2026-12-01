import { useEffect, useSyncExternalStore } from 'react';
import { command } from './api';
import { isTauri } from '@tauri-apps/api/core';
import { getCurrentWindow } from '@tauri-apps/api/window';

export type DraftSnapshot = { fields: Record<string, string>; target: string };
export type DraftSource = { path: string; sha256: string };
export type DraftRecord = DraftSource & {
  schema: 1; revision: string; snapshot: DraftSnapshot; history: DraftSnapshot[];
  pendingJob: string | null; updatedAt: string;
};
type Entry = DraftSource & {
  gameId: string; revision: string | null; snapshot: DraftSnapshot; history: DraftSnapshot[];
  pendingJob: string | null; updatedAt: string; dirty: boolean; error: string;
  timer?: ReturnType<typeof setTimeout>; flight?: Promise<void>;
  group?: { field: string; time: number }; version: number; removed?: boolean;
};

const entries = new Map<string, Entry>();
const listeners = new Set<() => void>();
let change = 0;
export const emptySource: DraftSource = { path: '', sha256: '' };
export const emptySnapshot: DraftSnapshot = { fields: {}, target: '' };
const key = (gameId: string, source: DraftSource) => JSON.stringify([gameId, source.path.toLowerCase(), source.sha256]);
function emit() { change++; listeners.forEach(listener => listener()); }
function subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; }

export function draftEntry(gameId: string, source: DraftSource) {
  const entry = entries.get(key(gameId, source));
  return entry?.removed ? undefined : entry;
}

export function gameDrafts(gameId: string) {
  return [...entries.values()].filter(entry => entry.gameId === gameId && !entry.removed)
    .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
}

export async function loadDrafts(gameId: string) {
  const rows = await command('list_edit_drafts', { game_id: gameId });
  if (!Array.isArray(rows)) return;
  const seen = new Set(rows.map(row => key(gameId, row)));
  for (const [id, entry] of entries) {
    if (entry.gameId === gameId && !seen.has(id) && !entry.dirty && !entry.flight) entries.delete(id);
  }
  for (const row of rows) {
    const id = key(gameId, row);
    const local = entries.get(id);
    if (!local?.dirty && !local?.flight) entries.set(id, { ...row, gameId, dirty: false, error: '', version: 0 });
  }
  emit();
}

function getOrCreate(gameId: string, source: DraftSource) {
  const id = key(gameId, source);
  let entry = entries.get(id);
  if (!entry) {
    entry = { ...source, gameId, snapshot: emptySnapshot, history: [], revision: null,
      pendingJob: null, updatedAt: '', dirty: false, error: '', version: 0 };
    entries.set(id, entry);
  }
  entry.removed = false;
  return entry;
}

export function flushDraft(entry: Entry): Promise<void> {
  clearTimeout(entry.timer);
  if (entry.flight) return entry.flight;
  if (!entry.dirty) return Promise.resolve();
  entry.error = '';
  entry.flight = (async () => {
    while (entry.dirty) {
      const version = entry.version;
      const args = { game_id: entry.gameId, path: entry.path, sha256: entry.sha256, revision: entry.revision };
      try {
        if (entry.removed) {
          if (entry.revision) await command('delete_edit_draft', args);
          entry.revision = null;
        } else {
          const saved = await command('write_edit_draft', {
            ...args, snapshot: entry.snapshot, history: entry.history, pending_job: entry.pendingJob,
          });
          entry.revision = saved.revision;
        }
        if (version === entry.version) entry.dirty = false;
      } catch (error) {
        entry.error = error instanceof Error ? error.message : String(error);
        break;
      }
      if (entry.removed && !entry.dirty) entries.delete(key(entry.gameId, entry));
    }
  })().finally(() => { entry.flight = undefined; emit(); });
  emit();
  return entry.flight;
}

function schedule(entry: Entry, delay = 250) {
  entry.version++;
  entry.dirty = true;
  entry.updatedAt = new Date().toISOString();
  clearTimeout(entry.timer);
  entry.timer = setTimeout(() => { void flushDraft(entry); }, delay);
  emit();
}

export function updateDraft(gameId: string, source: DraftSource, update: (snapshot: DraftSnapshot) => DraftSnapshot, field?: string) {
  const current = draftEntry(gameId, source);
  if (current?.pendingJob) return;
  const before = current?.snapshot ?? emptySnapshot;
  const after = update(before);
  if (before.target === after.target && JSON.stringify(before.fields) === JSON.stringify(after.fields)) return;
  const entry = getOrCreate(gameId, source);
  const time = Date.now();
  if (!field || entry.group?.field !== field || time - entry.group.time >= 750) {
    entry.history = [...entry.history, before].slice(-50);
  }
  entry.group = field ? { field, time } : undefined;
  entry.snapshot = after;
  schedule(entry);
}

export function endDraftGroup(gameId: string, source: DraftSource) {
  const entry = draftEntry(gameId, source);
  if (entry) entry.group = undefined;
}

export function undoDraft(gameId: string, source: DraftSource) {
  const entry = draftEntry(gameId, source);
  const snapshot = entry?.history.at(-1);
  if (!entry || !snapshot || entry.pendingJob) return;
  entry.snapshot = snapshot;
  entry.history = entry.history.slice(0, -1);
  entry.group = undefined;
  schedule(entry);
}

export async function persistPending(gameId: string, source: DraftSource, job: string | null) {
  const entry = getOrCreate(gameId, source);
  entry.group = undefined;
  entry.pendingJob = job;
  schedule(entry);
  await flushDraft(entry);
  if (entry.error) throw new Error(entry.error);
}

export async function discardDraft(entry: Entry) {
  entry.removed = true;
  schedule(entry);
  await flushDraft(entry);
  if (entry.error) { entry.removed = false; emit(); throw new Error(entry.error); }
}

export async function reloadConflictedDraft(entry: Entry) {
  await entry.flight;
  clearTimeout(entry.timer);
  entries.delete(key(entry.gameId, entry));
  emit();
  await loadDrafts(entry.gameId);
}

export async function flushAllDrafts() {
  const pending = [...entries.values()].filter(entry => entry.dirty || entry.flight);
  await Promise.all(pending.map(flushDraft));
  const failure = pending.find(entry => entry.error);
  if (failure) throw new Error(failure.error);
}

export function useDraftUpdates() {
  useSyncExternalStore(subscribe, () => change);
}

export function useDraftCloseGuard(message: string) {
  useEffect(() => {
    let active = true;
    let closing = false;
    let unlisten: (() => void) | undefined;
    const pending = () => [...entries.values()].filter(entry => entry.dirty || entry.flight);
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (closing || !pending().length) return;
      pending().forEach(entry => { void flushDraft(entry); });
      event.preventDefault();
      event.returnValue = '';
    };
    if (isTauri()) {
      const windowHandle = getCurrentWindow();
      void windowHandle.onCloseRequested(async event => {
        if (closing) { event.preventDefault(); return; }
        if (!pending().length) return;
        event.preventDefault();
        closing = true;
        await Promise.all(pending().map(flushDraft));
        try {
          if (!pending().length || window.confirm(message)) await windowHandle.destroy();
        } finally { closing = false; }
      }).then(stop => { if (active) unlisten = stop; else stop(); })
        .catch(() => { if (active) window.addEventListener('beforeunload', beforeUnload); });
    } else window.addEventListener('beforeunload', beforeUnload);
    return () => { active = false; unlisten?.(); window.removeEventListener('beforeunload', beforeUnload); };
  }, [message]);
}
