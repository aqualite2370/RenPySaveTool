import type { DraftRecord, DraftSnapshot, DraftSource } from './editorDrafts';
import type { SaveGroup } from './types';
import type { Task } from './tasks';

export type Variable = { id: string; name: string; type: string; value: string | number | boolean | null; category: string; editable: boolean };
export type Inspection = DraftSource & { variables: Variable[]; rollbackCount: number; current: string; resumeKind?: 'label' | 'statement'; signed: boolean; rootCount: number };
type Game = { game_id: string };
type DraftIdentity = Game & DraftSource & { revision: string | null };

export type CoreCommands = {
  list_edit_drafts: { args: Game; result: DraftRecord[] };
  write_edit_draft: { args: DraftIdentity & { snapshot: DraftSnapshot; history: DraftSnapshot[]; pending_job: string | null }; result: DraftRecord };
  delete_edit_draft: { args: DraftIdentity; result: { deleted: boolean } };
  inspect_slot: { args: Game & { path: string }; result: Inspection };
  export_save_package: { args: Game & { paths: string[]; destination: string; expected_hashes?: Record<string, string>; persistent_path?: string; acknowledge_persistent?: boolean }; result: { path: string; slots: string[]; includeKeys: boolean } };
  import_save_package: { args: Game & { path: string; overwrite: boolean; acknowledge: boolean }; result: { imported: string[]; skipped: { name: string; reason: string }[] } };
  start_job: { args: { operation: string; args: Record<string, unknown>; identity?: string }; result: { id: string } };
  job_status: { args: { identity: string; cancel?: boolean }; result: Task };
  build_save_group: { args: Game & Partial<DraftSource> & {
    edits?: { id: string; value: unknown }[]; target?: string; page?: number; position?: number; keep_source_slot?: boolean;
    description?: string; gallery?: boolean; persistent_path?: string; keys?: string[];
    acknowledge: boolean; acknowledge_runtime?: boolean;
  }; result: SaveGroup };
};
