"""File management with verified snapshots, optimistic checks and scoped undo."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import zipfile


def roots(core, game):
    candidates = [Path(location["path"]) for location in game["saveLocations"]]
    candidates.extend(Path(path) for path in game.get("knownSaveRoots", []))
    candidates.append(core.game_work(game) / "device-saves" if game["platform"] == "android" else Path(game["gameDir"]) / "saves")
    if game.get("customSaveDir"):
        candidates.append(Path(game["customSaveDir"]))
    if game["platform"] == "windows" and game.get("saveDirectory"):
        candidates.append(core.safe_child(Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "RenPy", game["saveDirectory"]))
    return list(dict.fromkeys(path.resolve() for path in candidates))


def category(path):
    if path.name == "security_keys.txt":
        return "keys"
    if path.suffix.lower() == ".save":
        return "slot"
    if path.name == "persistent" or path.suffix.lower() == ".persistent":
        return "persistent"
    return "backup"


def inventory(core, game):
    return list(dict.fromkeys(path.resolve() for root in roots(core, game) for path in core.save_files(root)))


def resolve_file(core, game, path):
    source = Path(path).expanduser()
    if source.is_symlink() or not source.is_file() or source.resolve() not in inventory(core, game):
        raise core.SaveToolError("请选择这个游戏的现有存档文件。 / Select an existing save file belonging to this game.")
    return source.resolve()


def metadata(path, thumbnail=False):
    result = {"metadata": {}, "error": "", "signed": None, "thumbnail": ""}
    if path.suffix.lower() != ".save":
        return result
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 100 or len({entry.filename for entry in entries}) != len(entries):
                raise ValueError("Invalid archive")
            if "json" in archive.namelist() and archive.getinfo("json").file_size < 1024 * 1024:
                data = json.loads(archive.read("json"))
                if isinstance(data, dict):
                    # Metadata is untrusted text, never HTML or executable values.
                    result["metadata"] = {key: value for key, value in data.items() if type(value) in (str, int, float, bool, type(None))}
            result["signed"] = "signatures" in archive.namelist() and archive.getinfo("signatures").file_size > 0
            if thumbnail and "screenshot.png" in archive.namelist() and archive.getinfo("screenshot.png").file_size <= 2 * 1024**2:
                image = archive.read("screenshot.png")
                if image.startswith(b"\x89PNG\r\n\x1a\n") and len(image) >= 24:
                    width, height = struct.unpack(">II", image[16:24])
                    if 0 < width <= 4096 and 0 < height <= 4096:
                        result["thumbnail"] = "data:image/png;base64," + base64.b64encode(image).decode()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError):
        result["error"] = "unsupported"
    return result


def list_files(core, game_id):
    game = core.get_game(game_id)
    result = []
    for path in inventory(core, game):
        try:
            stat = path.stat()
            root = next(root for root in roots(core, game) if path.is_relative_to(root))
            result.append({"path": str(path), "name": path.name, "directory": str(path.parent),
                           "relative": path.relative_to(root).as_posix(), "kind": category(path),
                           "size": stat.st_size, "modified": stat.st_mtime, "sha256": core.digest(path),
                           "protected": path.name == "security_keys.txt", **metadata(path)})
        except FileNotFoundError:
            continue
    return sorted(result, key=lambda entry: (-entry["modified"], entry["path"]))


def details(core, game_id, path):
    file = resolve_file(core, core.get_game(game_id), path)
    return {"path": str(file), "sha256": core.digest(file), **metadata(file, True)}


def checked(core, game, entries):
    if not isinstance(entries, list) or not entries or len(entries) > 2000:
        raise core.SaveToolError("请选择存档文件。 / Select save files.")
    sources = {}
    for entry in entries:
        path = resolve_file(core, game, entry["path"])
        if category(path) == "keys":
            raise core.SaveToolError("签名密钥受保护，不能删除或改名。 / Signing keys are protected.")
        if not re.fullmatch(r"[a-f0-9]{64}", entry.get("sha256", "")) or core.digest(path) != entry["sha256"]:
            raise core.SaveToolError("存档发生变化，请刷新后重试。 / Save changed; refresh before continuing.")
        sources[str(path)] = entry["sha256"]
    return sources


def mapping_path(core, game):
    return core.game_work(game) / "device-map.json"


def update_mapping(core, game, mapping, deleted, created):
    if not mapping:
        return
    updated = dict(mapping)
    local_root = core.game_work(game) / "device-saves"
    updated["files"] = [entry for entry in mapping.get("files", []) if str(core.safe_child(local_root, entry["local"]).resolve()) not in deleted]
    for source, destination in created:
        entry = next((entry for entry in mapping["files"] if core.safe_child(local_root, entry["local"]).resolve() == Path(source)), None)
        if entry:
            from pathlib import PurePosixPath
            updated["files"].append({**entry, "name": Path(destination).name,
                                     "local": Path(destination).relative_to(local_root.resolve()).as_posix(),
                                     "remote": str(PurePosixPath(entry["remote"]).with_name(Path(destination).name)), "generated": True})
    core.write_json(mapping_path(core, game), updated)


def change(core, game_id, operation, entries, name="", acknowledge_persistent=False):
    game = core.get_game(game_id)
    if operation not in ("delete", "clear", "rename", "duplicate"):
        raise core.SaveToolError("Unknown save operation")
    sources = checked(core, game, entries)
    def check_clear():
        if operation == "clear" and (any(category(Path(p)) != "slot" for p in sources) or
                set(sources) != {str(p) for p in inventory(core, game) if category(p) == "slot"}):
            raise core.SaveToolError("槽位列表已变化，请刷新后重新确认清空。 / Slot list changed; refresh and confirm again.",
                                    code="save-set-changed")
    check_clear()
    if any(category(Path(path)) == "persistent" for path in sources) and not acknowledge_persistent:
        raise core.SaveToolError("删除持久化存档会重置画廊与偏好，请确认风险。 / Confirm the persistent reset risk.")
    created = []
    if operation not in ("delete", "clear"):
        if len(sources) != 1 or category(Path(next(iter(sources)))) != "slot":
            raise core.SaveToolError("仅剧情槽位支持复制和改名。 / Only story slots can be duplicated or renamed.")
        # Slot names are engine-visible filenames; no path segments or reserved Windows names.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}\.save", name) or name.split(".")[0].upper() in ("CON", "PRN", "AUX", "NUL", *[f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10)]):
            raise core.SaveToolError("使用字母、数字、短横线或下划线，并以 .save 结尾。 / Use letters, numbers, hyphens or underscores ending in .save.")
        source = next(iter(sources))
        destination = Path(source).with_name(name)
        if destination.exists() or destination.is_symlink():
            raise core.SaveToolError("槽位已存在，请使用其他名称。 / Slot exists; choose another name.")
        created = [(source, str(destination))]
    reason = {"delete": "删除存档前 · 自动快照", "clear": "清空存档前 · 自动快照", "rename": "改名存档前 · 自动快照", "duplicate": "复制存档前 · 自动快照"}[operation]
    backup = core.backup_game(game_id, reason)
    game = core.get_game(game_id)
    snapshot = Path(backup["path"])
    manifest = core.read_json(snapshot / "manifest.json")
    records = {str(Path(record["original"]).resolve()): record for record in manifest["files"]}
    if any(path not in records or records[path]["sha256"] != expected for path, expected in sources.items()):
        raise core.SaveToolError("备份期间存档发生变化，已停止操作。 / Save changed during backup.")
    mapping = core.read_json(mapping_path(core, game), {})
    deleted = list(sources) if operation in ("delete", "clear", "rename") else []
    manifest["management"] = {"operation": operation, "sources": sources, "deleted": deleted,
                               "created": [{"path": destination, "sha256": sources[source]} for source, destination in created],
                               "mapping": mapping, "state": "pending"}
    core.write_json(snapshot / "manifest.json", manifest)
    removed, written = [], []
    try:
        check_clear()
        for path, expected in sources.items():
            if core.digest(Path(path)) != expected:
                raise core.SaveToolError("存档发生变化，已停止操作。 / Save changed.")
        for source, destination in created:
            data = core.safe_child(snapshot, records[source]["relative"]).read_bytes()
            with Path(destination).open("xb") as handle:
                written.append(destination)
                handle.write(data)
            if core.digest(Path(destination)) != sources[source]:
                raise core.SaveToolError("复制校验失败。 / Copy verification failed.")
        for path in deleted:
            if core.digest(Path(path)) != sources[path]:
                raise core.SaveToolError("存档发生变化，已停止操作。 / Save changed.")
            Path(path).unlink()
            removed.append(path)
        update_mapping(core, game, mapping, deleted, created)
        manifest["management"]["state"] = "complete"
        core.write_json(snapshot / "manifest.json", manifest)
    except Exception:
        for path in removed:
            core.atomic_write(Path(path), core.safe_child(snapshot, records[path]["relative"]).read_bytes())
        for path in written:
            Path(path).unlink(missing_ok=True)
        if mapping:
            core.write_json(mapping_path(core, game), mapping)
        manifest["management"]["state"] = "failed"
        core.write_json(snapshot / "manifest.json", manifest)
        raise
    game["lastAction"] = reason.split("前")[0] + " · 已备份"
    core.scan_saves(game)
    core.put_game(game)
    return {"backup": backup, "changed": len(sources), "created": [destination for _, destination in created]}


def undo(core, game_id, backup_id):
    game = core.get_game(game_id)
    backup = next((entry for entry in core.list_backups(game_id) if entry["id"] == backup_id), None)
    if not backup:
        raise core.SaveToolError("Backup not found")
    snapshot = Path(backup["path"])
    manifest = core.read_json(snapshot / "manifest.json")
    action = manifest.get("management")
    if not action or action.get("state") != "complete" or action.get("undone"):
        raise core.SaveToolError("此操作已撤销或没有可撤销记录。 / No pending operation to undo.")
    allowed = roots(core, game)
    records = {str(Path(record["original"]).resolve()): record for record in manifest["files"]}
    for path, expected in action["sources"].items():
        target = core.storage.remap(core, path)
        if not any(target.is_relative_to(root) for root in allowed):
            raise core.SaveToolError("Invalid restore target")
        record = records[path]
        file = core.safe_child(snapshot, record["relative"])
        if core.digest(file) != expected or expected != record["sha256"]:
            raise core.SaveToolError("备份校验未通过。 / Backup integrity check failed.")
    for path in action["deleted"]:
        if core.storage.remap(core, path).exists():
            raise core.SaveToolError("目标已有新存档，撤销不会覆盖它。 / A new save occupies the target; undo cannot overwrite it.")
    for created in action["created"]:
        file = core.storage.remap(core, created["path"])
        if not any(file.is_relative_to(root) for root in allowed) or file.is_symlink() or not file.is_file() or core.digest(file) != created["sha256"]:
            raise core.SaveToolError("新槽位发生变化，已停止撤销。 / Created slot changed; undo stopped.")
    safety = core.backup_game(game_id, "撤销文件操作前 · 自动快照")
    game = core.get_game(game_id)
    restored, removed_created = [], []
    current = core.read_json(mapping_path(core, game), {})
    try:
        for path in action["deleted"]:
            target = core.storage.remap(core, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                restored.append(target)
                handle.write(core.safe_child(snapshot, records[path]["relative"]).read_bytes())
        for created in action["created"]:
            target = core.storage.remap(core, created["path"])
            if core.digest(target) != created["sha256"]:
                raise core.SaveToolError("Created slot changed; undo stopped.")
            target.unlink()
            removed_created.append(created)
        # Merge only affected entries, preserving mappings created after this operation.
        previous = action.get("mapping", {})
        if current and previous:
            local_root = core.game_work(game) / "device-saves"
            created_paths = {str(core.storage.remap(core, entry["path"])) for entry in action["created"]}
            entries = [entry for entry in current["files"] if str(core.safe_child(local_root, entry["local"]).resolve()) not in created_paths]
            deleted_paths = {str(core.storage.remap(core, path)) for path in action["deleted"]}
            existing = {entry["local"] for entry in entries}
            entries += [entry for entry in previous["files"] if entry["local"] not in existing and str(core.safe_child(local_root, entry["local"]).resolve()) in deleted_paths]
            core.write_json(mapping_path(core, game), {**current, "files": entries})
        action["undone"] = True
        core.write_json(snapshot / "manifest.json", manifest)
    except Exception:
        for file in restored:
            file.unlink(missing_ok=True)
        for created in removed_created:
            target = core.storage.remap(core, created["path"])
            if not target.exists():
                record = records[next(iter(action["sources"]))]
                core.atomic_write(target, core.safe_child(snapshot, record["relative"]).read_bytes())
        if current:
            core.write_json(mapping_path(core, game), current)
        raise
    core.scan_saves(game)
    game["lastAction"] = "已撤销存档文件操作"
    core.put_game(game)
    return {"backup": safety}


def export_selected(core, game_id, entries, destination):
    game = core.get_game(game_id)
    sources = checked(core, game, entries)
    target = Path(destination.strip().strip('"')).expanduser().resolve()
    if target.suffix.lower() != ".zip":
        raise core.SaveToolError("请选择 .zip 输出路径。 / Choose a .zip output path.")
    if target.exists():
        raise core.SaveToolError("输出文件已存在，请选择其他路径。 / Export file already exists.")
    if any(target.is_relative_to(root) for root in roots(core, game)):
        raise core.SaveToolError("请将归档导出到存档目录之外。 / Export outside save folders.")
    target.parent.mkdir(parents=True, exist_ok=True)
    names = set()
    owned = False
    try:
        with target.open("xb") as handle:
            owned = True
            with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as archive:
                for index, (source, expected) in enumerate(sources.items()):
                    data = Path(source).read_bytes()
                    if hashlib.sha256(data).hexdigest() != expected:
                        raise core.SaveToolError("存档发生变化，请刷新。 / Save changed; refresh.")
                    name = Path(source).name
                    relative = name if name not in names else f"mirror-{index}/{name}"
                    names.add(name)
                    archive.writestr(relative, data)
    except Exception:
        if owned:
            target.unlink(missing_ok=True)
        raise
    return {"path": str(target), "count": len(sources)}
