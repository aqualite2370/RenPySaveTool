import { invoke, isTauri } from '@tauri-apps/api/core';
import { tx } from './translations';
import type { CoreCommands } from './coreCommands';

export class ApiError extends Error {
  constructor(message: string, public code = 'operation-failed', public details?: unknown) { super(message); }
}

export async function api<T>(command: string, args: Record<string, unknown> = {}): Promise<T> {
  const request = { command, args };
  const response = isTauri()
    ? await invoke<{ ok: boolean; data: T; error: string; code?: string; details?: unknown }>('core', { request })
    : await fetch('/api/core', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-RenPySaveTool-Client': 'local' }, body: JSON.stringify(request) }).then(r => r.json());
  if (!response.ok) throw new ApiError(response.error || tx('操作未完成，请稍后重试。'), response.code, response.details);
  return response.data;
}

export function command<K extends keyof CoreCommands>(name: K, args: CoreCommands[K]['args']) {
  return api<CoreCommands[K]['result']>(name, args);
}

export async function choosePath(kind: 'game' | 'directory' | 'save' | 'adb' | 'zip-export' | 'patch-export' | 'package-import'): Promise<string | null> {
  if (!isTauri()) return null;
  const { open, save } = await import('@tauri-apps/plugin-dialog');
  if (kind.endsWith('export')) {
    return await save({ defaultPath: kind === 'patch-export' ? 'zz_renpy_save_gallery.rpy' : 'renpy-saves.zip', filters: [{ name: kind === 'patch-export' ? tx('Ren’Py 脚本') : tx('存档归档'), extensions: [kind === 'patch-export' ? 'rpy' : 'zip'] }] });
  }
  const path = await open({ multiple: false, directory: kind === 'directory', filters: kind === 'game' ? [{ name: tx('游戏程序'), extensions: ['exe', 'apk'] }] : kind === 'adb' ? [{ name: 'ADB', extensions: ['exe'] }] : kind === 'package-import' ? [{ name: tx('存档包'), extensions: ['zip'] }] : undefined });
  return typeof path === 'string' ? path : null;
}
