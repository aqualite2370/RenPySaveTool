"""Versioned editor drafts. Draft files are local to the active data directory."""
import hashlib
import json
import os
import re
import uuid
from pathlib import Path


def source_path(core, value):
    if not value:
        return ""
    import storage
    return str(storage.remap(core, value).resolve())


def _folder(core, game_id):
    return core.game_work(core.get_game(game_id)) / "drafts"


def _key(path, digest):
    return hashlib.sha256((os.path.normcase(path) + "\0" + digest).encode("utf-8")).hexdigest()


def list_drafts(core, game_id):
    drafts = []
    for file in _folder(core, game_id).glob("*.json"):
        draft = core.read_json(file)
        if not isinstance(draft, dict) or draft.get("schema") != 1:
            raise core.SaveToolError("无法读取草稿版本。 / Unsupported draft version.", code="draft-version")
        drafts.append(draft | {"path": source_path(core, draft["path"])})
    return sorted(drafts, key=lambda item: item["updatedAt"], reverse=True)


def _location(core, game_id, path, sha256):
    if not isinstance(path, str) or not isinstance(sha256, str) or (
        bool(path) != bool(sha256) or sha256 and not re.fullmatch("[a-f0-9]{64}", sha256)
    ):
        raise core.SaveToolError("草稿来源无效。 / Invalid draft source.", code="draft-invalid")
    path = source_path(core, path)
    return path, _folder(core, game_id) / (_key(path, sha256) + ".json")


def _check_revision(core, file, expected):
    current = core.read_json(file)
    if (current["revision"] if current else None) != expected:
        raise core.SaveToolError(
            "草稿已在另一个窗口修改，请重新打开再确认。 / The draft changed in another window. Reopen it to review.",
            code="draft-conflict",
        )


def _valid_snapshot(snapshot):
    return (
        isinstance(snapshot, dict) and set(snapshot) == {"fields", "target"}
        and isinstance(snapshot["target"], str) and isinstance(snapshot["fields"], dict)
        and all(isinstance(value, str) for value in snapshot["fields"].values())
    )


def write(core, game_id, path, sha256, revision, snapshot, history, pending_job=None):
    path, file = _location(core, game_id, path, sha256)
    if (
        not _valid_snapshot(snapshot) or not isinstance(history, list)
        or len(history) > 50 or not all(_valid_snapshot(item) for item in history)
        or pending_job is not None and (not isinstance(pending_job, str) or not re.fullmatch("[a-f0-9]{32}", pending_job))
    ):
        raise core.SaveToolError("草稿内容无效。 / Invalid draft contents.", code="draft-invalid")
    _check_revision(core, file, revision)
    record = {
        "schema": 1, "path": path, "sha256": sha256, "revision": uuid.uuid4().hex,
        "snapshot": snapshot, "history": history, "pendingJob": pending_job, "updatedAt": core.now(),
    }
    if len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > 1_500_000:
        raise core.SaveToolError("草稿超过存储上限。 / Draft exceeds the storage limit.", code="draft-too-large")
    core.write_json(file, record)
    return record


def delete(core, game_id, path, sha256, revision):
    _, file = _location(core, game_id, path, sha256)
    _check_revision(core, file, revision)
    file.unlink(missing_ok=True)
    return {"deleted": True}


def remap_copied(core, folder, remap_path):
    """Rekey migrated drafts while preserving user text and undo snapshots."""
    for file in folder.glob("*.json"):
        draft = core.read_json(file)
        if not isinstance(draft, dict) or draft.get("schema") != 1:
            continue
        path = remap_path(draft["path"])
        if path == draft["path"]:
            continue
        destination = folder / (_key(path, draft["sha256"]) + ".json")
        if destination != file and destination.exists():
            raise core.SaveToolError("草稿路径在迁移后冲突。 / Draft paths conflict after migration.", code="draft-conflict")
        core.write_json(destination, draft | {"path": path})
        if destination != file:
            file.unlink()
