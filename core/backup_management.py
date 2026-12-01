"""Delete only a reviewed, managed snapshot; never follow filesystem links."""
import os
from pathlib import Path
import re
import shutil


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def delete(core, game_id, backup_id, manifest_sha256, acknowledge=False):
    if not acknowledge:
        raise core.SaveToolError("请确认永久删除，删除后无法撤销。 / Confirm permanent deletion.", code="confirmation-required")
    if not all(isinstance(value, str) and re.fullmatch(r"[\w-]+", value) for value in (game_id, backup_id)):
        raise core.SaveToolError("备份编号无效。 / Invalid backup identifier.")
    matches = [b for b in core.list_backups(game_id) if b["id"] == backup_id and b.get("manifestHash") == manifest_sha256]
    if len(matches) != 1:
        raise core.SaveToolError("备份发生变化，请刷新后重试。 / Backup changed; refresh first.", code="backup-changed")
    snapshot = Path(matches[0]["path"])
    allowed = [Path(core.backup_root()), *map(Path, core.registry().get("previousBackupRoots", []))]
    root = next((r for r in allowed if snapshot.absolute() == (r / game_id / backup_id).absolute()), None)
    if root is None:
        raise core.SaveToolError("备份路径不属于受管理目录。 / Unmanaged backup path.")
    # Check every ancestor as well as every descendant, including junctions.
    for candidate in (snapshot, *snapshot.parents):
        if linked(candidate):
            raise core.SaveToolError("不能删除包含链接的备份目录。 / Linked backup directories are not supported.")
    for folder, directories, files in os.walk(snapshot, followlinks=False):
        for name in directories + files:
            if linked(Path(folder) / name):
                raise core.SaveToolError("备份包含链接，已停止删除。 / Backup contains a link.")
    manifest = snapshot / "manifest.json"
    if core.digest(manifest) != manifest_sha256:
        raise core.SaveToolError("备份发生变化，请刷新后重试。 / Backup changed.", code="backup-changed")
    metadata = core.read_json(manifest)
    if metadata.get("gameId") != game_id or metadata.get("id") != backup_id:
        raise core.SaveToolError("备份清单与目录不匹配。 / Backup identity mismatch.")
    manifest_bytes = manifest.read_bytes()
    try:
        shutil.rmtree(snapshot)
    except OSError as error:
        if snapshot.is_dir() and not linked(snapshot):
            core.atomic_write(manifest, manifest_bytes)
        remaining = sum(1 for p in snapshot.rglob("*") if p.is_file() and p.name != "manifest.json") if snapshot.exists() else 0
        raise core.SaveToolError(
            f"备份未完全删除，剩余 {remaining} 个文件。 / Deletion incomplete; {remaining} files remain.",
            code="backup-delete-incomplete", details={"remainingFiles": remaining, "cause": str(error)}) from error
    state = core.registry()
    game = next((g for g in state["games"] if g["id"] == game_id), None)
    if game:
        remaining = core.list_backups(game_id)
        game["lastBackup"] = remaining[0]["createdAt"] if remaining else None
        core.put_game(game)
    return {"deleted": backup_id}
