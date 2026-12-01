import { ApiError, command } from './api';

export type Task<T = unknown> = { id: string; state: 'queued' | 'running' | 'complete' | 'cancelled' | 'failed' | 'missing' | 'unconfirmed'; stage: string; progress: number; result?: T; error?: string; code?: string; details?: unknown };

export const newTaskId = () => crypto.randomUUID().replaceAll('-', '');

export async function resumeTask<T>(identity: string, update: (task: Task<T>) => void): Promise<T | undefined> {
  for (;;) {
    const task = await command('job_status', { identity }) as Task<T>;
    update(task);
    if (task.state === 'complete') return task.result;
    if (task.state === 'cancelled') return;
    if (task.state === 'unconfirmed') throw new ApiError('任务状态暂未确认，请重新检查。 / Task status unconfirmed. Check again.', 'job-unconfirmed');
    if (task.state === 'failed' || task.state === 'missing') throw new ApiError(task.error || '任务记录不可用。 / Task status unavailable.', task.code || `job-${task.state}`, task.details);
    await new Promise(resolve => setTimeout(resolve, 650));
  }
}

export async function runTask<T>(operation: string, args: Record<string, unknown>, update: (task: Task<T>) => void, identity?: string): Promise<T | undefined> {
  const job = await command('start_job', { operation, args, identity });
  update({ ...job, state: 'queued', stage: 'queued', progress: 0 });
  return resumeTask(job.id, update);
}

export type TrackedTask = { id: string; operation: string };

export function readTrackedTask(key: string): TrackedTask | null {
  try {
    const value = JSON.parse(localStorage.getItem(key) || 'null');
    return typeof value?.id === 'string' && typeof value?.operation === 'string' ? value : null;
  } catch { return null; }
}

export async function trackTask<T>(key: string, tracked: TrackedTask, update: (task: Task<T>) => void,
  args?: Record<string, unknown>): Promise<T | undefined> {
  localStorage.setItem(key, JSON.stringify(tracked));
  const clear = () => { if (readTrackedTask(key)?.id === tracked.id) localStorage.removeItem(key); };
  try {
    const result = args ? await runTask<T>(tracked.operation, args, update, tracked.id) : await resumeTask<T>(tracked.id, update);
    clear();
    return result;
  } catch (error) {
    // Transport failure, an unknown publication, and a missing heartbeat keep the original ID.
    if (error instanceof ApiError && !['job-unconfirmed', 'job-publication-unknown'].includes(error.code)) clear();
    throw error;
  }
}
