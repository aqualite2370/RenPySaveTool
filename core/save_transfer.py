"""Move reviewed saves between the editor, phones and shareable packages.

Every device write is preceded by a target backup when the original can be
read, is re-signed with the target device's own key, and is read back. Files
that Android does not expose remain reported as skipped, never as copied.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import uuid
import zipfile


PACKAGE_FORMAT = "renpy-save-package/1"

def merge_global(core, original, incoming):
    """Update timestamped fields in a copy, preserving unrelated target data."""
    existing, signatures = core.load_persistent(original)
    value, _ = core.load_persistent(incoming)
    current = dict(getattr(existing, "_changed", {}) or {})
    for key, timestamp in (getattr(value, "_changed", {}) or {}).items():
        if key == "_changed" or not hasattr(value, key) or timestamp <= current.get(key, 0):
            continue
        new = getattr(value, key)
        previous = getattr(existing, key, None)
        if isinstance(previous, dict) and isinstance(new, dict):
            new = {**previous, **new}
        elif isinstance(previous, set) and isinstance(new, set):
            new = previous | new
        elif isinstance(previous, list) and isinstance(new, list):
            new = previous + [v for v in new if v not in previous]
        setattr(existing, key, new)
        current[key] = timestamp
    existing._changed = current
    return core.persistent_dumps(existing), signatures


def write_receipt(core, game, job_id, result):
    if job_id:
        try:
            core.write_json(core.game_work(game) / "transfers" / f"{job_id}.json", result)
        except OSError:
            # A live worker can still persist its generic completion record.
            pass
    return result


def check_job_id(core, job_id):
    from jobs import _valid_id
    if job_id and not _valid_id(job_id):
        raise core.SaveToolError("Invalid job identifier", code="job-invalid")


def write_local(core, game_id, paths, directory, persistent_path="", acknowledge_persistent=False,
                overwrite=False, acknowledge=False, job_id=""):
    """Apply a reviewed group to an explicitly chosen Windows save directory."""
    import backup_management
    import save_manager
    check_job_id(core, job_id)
    game = core.get_game(game_id)
    if game["platform"] != "windows":
        raise core.SaveToolError("Android 请使用 Sync 或 ADB。 / Use Sync or ADB for Android.")
    if not acknowledge:
        raise core.SaveToolError("请退出游戏并确认写入。 / Close the game and confirm.", code="confirmation-required")
    folder = Path(directory).absolute()
    if not folder.is_dir() or any(backup_management.linked(p) for p in (folder, *folder.parents)):
        raise core.SaveToolError("请选择已有且不包含链接的存档目录。 / Choose an existing save folder without links.")
    folder = folder.resolve()
    protected = [Path(core.backup_root()).resolve(), *(Path(p).resolve() for p in core.registry().get("previousBackupRoots", [])),
                 Path(core.storage.APP_DIR).resolve() / "tools", core.DATA.resolve() / "runtimes"]
    if any(folder == p or folder.is_relative_to(p) for p in protected):
        raise core.SaveToolError("不能向工具资源或备份目录写入。 / Cannot write into resources or backups.")
    pending, sources = [], {}
    for path in paths:
        source = core.workbench.slot_path(game, path)
        core.workbench.read_slot(source)
        target = folder / _name(source.name)
        if source.resolve() == target.resolve() or target.exists() and not overwrite:
            raise core.SaveToolError("目标槽位已存在，请选择空位或确认覆盖。 / Target slot already exists.", code="slot-conflict")
        if target.exists() and backup_management.linked(target):
            raise core.SaveToolError("目标文件包含链接。 / Target file is a link.")
        sources[source] = core.digest(source)
        # The editor signature remains intact; the game asks for trust if needed.
        pending.append((target, source.read_bytes()))
    if persistent_path:
        if not acknowledge_persistent:
            raise core.SaveToolError("请确认写入画廊记录。 / Confirm gallery transfer.", code="confirmation-required")
        incoming = save_manager.resolve_file(core, game, persistent_path)
        if incoming.name != "persistent":
            raise core.SaveToolError("画廊记录无效。 / Invalid gallery data.")
        core.load_persistent(incoming)
        sources[incoming] = core.digest(incoming)
        target = folder / "persistent"
        if target.exists():
            if backup_management.linked(target) or target.resolve() == incoming.resolve():
                raise core.SaveToolError("画廊目标无效。 / Invalid gallery destination.")
            raw, _ = merge_global(core, target, incoming)
            data = core.sign_persistent(raw, b"", editor_key=True)
        else:
            data = incoming.read_bytes()
        pending.append((target, data))
    if not pending or len({p.name.casefold() for p, _ in pending}) != len(pending):
        raise core.SaveToolError("请选择名称唯一的存档。 / Select saves with unique names.")
    originals = {p: p.read_bytes() if p.exists() else None for p, _ in pending}
    game["knownSaveRoots"] = list(dict.fromkeys(game.get("knownSaveRoots", []) + [str(folder)]))
    core.scan_saves(game)
    core.put_game(game)
    backup = core.backup_game(game_id, "本地写入前 · 自动快照") if any(v is not None for v in originals.values()) else None
    if any(core.digest(p) != digest for p, digest in sources.items()) or any(
            (p.read_bytes() if p.exists() else None) != original for p, original in originals.items()):
        raise core.SaveToolError("存档已变化，请重新读取。 / Saves changed; reload first.", code="save-changed")
    written = []
    try:
        for target, data in pending:
            written.append(target)
            core.atomic_write(target, data)
            if core.digest(target) != hashlib.sha256(data).hexdigest():
                raise core.SaveToolError("写入校验失败。 / Write verification failed.")
    except BaseException:
        for target in reversed(written):
            if originals[target] is None:
                target.unlink(missing_ok=True)
            else:
                core.atomic_write(target, originals[target])
        raise
    result = {"paths": [str(p) for p in written], "backup": backup, "runtime": "unverified", "signing": "editor"}
    write_receipt(core, game, job_id, result)
    core.scan_saves(game)
    core.put_game(game)
    return result


def _name(value):
    name = PurePosixPath(str(value).replace("\\", "/")).name
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", name):
        raise ValueError(f"Unsupported slot name: {name}")
    return name


def _device_root(core, serial, package):
    import compatibility
    targets = compatibility.device_targets(core, serial, package)
    target = next((row for row in targets if row["writable"] and row["cleanup"]), None)
    if not target:
        raise core.SaveToolError("目标设备没有可写的存档目录。 / No writable save directory on the target device.")
    return target


def _source_entries(core, serial, package, names=None, include_persistent=False):
    entries = [entry for entry in core.remote_files(serial, package) if entry["name"].endswith(".save") or include_persistent and entry["name"] == "persistent"]
    if names is not None:
        wanted = {_name(name) for name in names}
        entries = [entry for entry in entries if entry["name"] in wanted]
        missing = wanted - {entry["name"] for entry in entries}
        if missing:
            raise core.SaveToolError("源设备没有这些槽位：" + ", ".join(sorted(missing)))
    if not entries:
        raise core.SaveToolError("源设备没有可读取的存档。 / No readable saves on the source device.", code="adb-extract-failed")
    return entries


def _pull(core, serial, package, entry, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if entry["private"]:
        content = core.adb(["exec-out", "run-as", package, "cat", entry["remote"]], serial, binary=True)
        if not content.strip():
            raise core.SaveToolError("源设备返回了空文件。 / The source device returned an empty file.")
        core.atomic_write(destination, content)
    else:
        core.adb(["pull", entry["remote"], str(destination)], serial)


def _push(core, serial, package, entry, local):
    if entry["private"]:
        temporary = f"/data/local/tmp/renpy-save-{uuid.uuid4().hex}.tmp"
        core.adb(["push", str(local), temporary], serial)
        try:
            core.adb(["shell", "run-as", package, "sh", "-c", f"'cat {temporary} > {entry['remote']}'"], serial)
        finally:
            core.adb(["shell", "rm", "-f", temporary], serial, check=False)
    else:
        core.adb(["push", str(local), entry["remote"]], serial)
    readback = core.adb((["exec-out", "run-as", package, "cat", entry["remote"]] if entry["private"] else ["exec-out", "cat", entry["remote"]]), serial, binary=True)
    if hashlib.sha256(readback).hexdigest() != hashlib.sha256(local.read_bytes()).hexdigest():
        raise core.SaveToolError("设备回读哈希不一致，已停止。 / Device read-back hash mismatch.")


def device_to_device(core, game_id, source_serial, source_package, target_serial, target_package, names=None, overwrite=False, acknowledge=False, paths=None, persistent_path="", acknowledge_persistent=False, job_id=""):
    """Copy A → B (or phone → editor when target_serial is empty)."""
    check_job_id(core, job_id)
    if source_serial == target_serial:
        raise core.SaveToolError("源设备和目标设备相同。 / Source and target are the same device.")
    if source_package:
        core.valid_package(source_package)
    target_package = core.valid_package(target_package)
    if source_serial and core.adb(["shell", "pidof", source_package], source_serial, check=False).strip():
        raise core.SaveToolError("请先退出源设备上的游戏。 / Close the game on the source device.")
    if target_serial and core.adb(["shell", "pidof", target_package], target_serial, check=False).strip():
        raise core.SaveToolError("请先退出目标设备上的游戏。 / Close the game on the target device.")
    if overwrite and not acknowledge:
        raise core.SaveToolError("覆盖目标槽位前需要确认。 / Confirm overwriting target slots first.")

    game = core.get_game(game_id)
    allowed_packages = {game.get("packageName"), game.get("packageName", "") + ".rpsb"}
    if game.get("packageName") and (target_package not in allowed_packages or (source_serial and source_package not in allowed_packages)):
        raise core.SaveToolError("设备包名与此游戏不匹配。 / Device package does not match this game.")
    local_files = []
    if source_serial:
        try:
            entries = _source_entries(core, source_serial, source_package, names, include_persistent=not target_serial)
        except core.SaveToolError as error:
            raise core.SaveToolError(str(error), code="adb-extract-failed", details=getattr(error, "details", None)) from error
    else:
        if paths is not None:
            local_files = [core.workbench.slot_path(game, path) for path in paths]
        else:
            slots = core.workbench.list_slots(game_id)
            wanted = {_name(name) for name in names} if names is not None else {row["name"] for row in slots}
            for name in sorted(wanted):
                matches = [Path(row["path"]) for row in slots if row["name"] == name]
                if len(matches) != 1:
                    raise core.SaveToolError("本地槽位缺失或重名，请按完整路径选择。 / Missing or ambiguous local slot.")
                local_files.extend(matches)
        if (not local_files and not persistent_path) or len({_name(p.name) for p in local_files}) != len(local_files):
            raise core.SaveToolError("请选择名称唯一的本地槽位。 / Select local slots with unique names.")
        entries = []
    work = core.game_work(game)
    stage = work / ("transfer-" + uuid.uuid4().hex[:10])
    skipped = []
    copied = []
    try:
        for file in local_files:
            raw = file.read_bytes()
            core.workbench.read_slot(io.BytesIO(raw))
            core.atomic_write(stage / file.name, raw)
            copied.append(file.name)
        for entry in entries:
            try:
                _pull(core, source_serial, source_package, entry, stage / entry["name"])
                copied.append(entry["name"])
            except core.SaveToolError as error:
                skipped.append({"name": entry["name"], "reason": str(error)})
        if not copied and not persistent_path:
            raise core.SaveToolError("源设备没有可读取的槽位。 / No readable source slots.", code="adb-extract-failed")

        if not target_serial:
            # Phone → editor workspace.
            target = work / "device-saves"
            target.mkdir(parents=True, exist_ok=True)
            core.backup_game(game_id, "同步到编辑器前 · 本地快照")
            written = []
            for name in copied:
                if (target / name).exists() and not overwrite:
                    skipped.append({"name": name, "reason": "local slot exists"})
                    continue
                core.atomic_write(target / name, (stage / name).read_bytes())
                written.append(name)
            game["knownSaveRoots"] = list(dict.fromkeys(game.get("knownSaveRoots", []) + [str(target)]))
            core.scan_saves(game)
            core.put_game(game)
            return write_receipt(core, game, job_id, {"direction": "device-to-editor", "copied": written, "skipped": skipped, "paths": [str(target / name) for name in written]})

        target = _device_root(core, target_serial, target_package)
        target_names = {entry["name"] for entry in core.remote_files(target_serial, target_package)}
        backup_dir = work / ("transfer-backup-" + uuid.uuid4().hex[:10])
        pending = []
        if persistent_path:
            if source_serial or not acknowledge_persistent:
                raise core.SaveToolError("请确认发送本地画廊记录。 / Confirm gallery transfer.")
            import save_manager
            persistent = save_manager.resolve_file(core, game, persistent_path)
            if persistent.name != "persistent":
                raise core.SaveToolError("画廊文件无效。 / Invalid gallery file.")
            remote_entry = {"remote": target["remote"] + "/persistent", "private": target["private"], "name": "persistent"}
            original = backup_dir / "persistent"
            try:
                _pull(core, target_serial, target_package, remote_entry, original)
                merged, _ = merge_global(core, original, persistent)
                remote_keys = {**remote_entry, "remote": target["remote"] + "/security_keys.txt"}
                keyfile = stage / "device-signing-keys.txt"
                _pull(core, target_serial, target_package, remote_keys, keyfile)
                raw = core.sign_persistent(merged, b"device-key-required", keyfile, editor_key=False)
                local = stage / "persistent"
                core.atomic_write(local, raw)
                import compatibility
                compatibility.verify_device_signature(core, local, remote_entry, target_serial, target_package)
                pending.append(("persistent", remote_entry, local))
            except Exception as error:
                raise core.SaveToolError("不能安全读取、备份或合并设备画廊记录，请通过 Sync 同步。 / Cannot safely merge device gallery data; use Sync.", code="adb-gallery-unavailable", details=str(error)) from error
        for name in copied:
            local = stage / name
            remote_entry = {"remote": target["remote"] + "/" + name, "private": target["private"], "name": name}
            if name in target_names:
                if not overwrite:
                    skipped.append({"name": name, "reason": "target slot exists"})
                    continue
                try:
                    _pull(core, target_serial, target_package, remote_entry, backup_dir / name)
                except core.SaveToolError as error:
                    raise core.SaveToolError("无法备份目标槽位 " + name + "，已停止覆盖。 / Could not back up target slot.")
            # The signature must be accepted by the target, not the source.
            import compatibility
            core.atomic_write(local, compatibility.resign_for_device(core, local, remote_entry, target_serial, target_package))
            compatibility.verify_device_signature(core, local, remote_entry, target_serial, target_package)
            pending.append((name, remote_entry, local))
        # All existing target originals were backed up before the first write.
        if backup_dir.exists():
            core.write_json(backup_dir / "manifest.json", {
                "gameId": game_id, "serial": target_serial, "package": target_package,
                "createdAt": core.now(), "files": [
                    {"name": file.name, "sha256": core.digest(file), "size": file.stat().st_size}
                    for file in backup_dir.iterdir() if file.suffix == ".save" or file.name == "persistent"
                ]})
        written = []
        attempted = []
        try:
            for name, remote_entry, local in pending:
                if core.adb(["shell", "pidof", target_package], target_serial, check=False).strip():
                    raise core.SaveToolError("目标游戏已启动，停止写入。 / Target game started; write stopped.")
                attempted.append((name, remote_entry))
                _push(core, target_serial, target_package, remote_entry, local)
                written.append(name)
        except Exception as error:
            failures = []
            for name, remote_entry in reversed(attempted):
                try:
                    original = backup_dir / name
                    if original.is_file():
                        _push(core, target_serial, target_package, remote_entry, original)
                    else:
                        core.adb((["shell", "run-as", target_package, "rm", "-f", remote_entry["remote"]] if remote_entry["private"] else ["shell", "rm", "-f", remote_entry["remote"]]), target_serial)
                except Exception as rollback_error:
                    failures.append(str(rollback_error))
            raise core.SaveToolError("写入失败，已尝试恢复原件。 / Write failed; originals restored where possible.", code="adb-write-failed",
                                    details={"cause": str(error), "backup": str(backup_dir), "rollbackFailures": failures}) from error
        receipt = {"direction": "device-to-device" if source_serial else "editor-to-device",
                   "copied": written, "skipped": skipped, "backup": str(backup_dir) if backup_dir.exists() else "",
                   "runtime": "unverified", "serial": target_serial, "package": target_package,
                   "createdAt": core.now()}
        return write_receipt(core, game, job_id or uuid.uuid4().hex, receipt)
    finally:
        import shutil
        shutil.rmtree(stage, ignore_errors=True)


def export_package(core, game_id, paths, destination, include_keys=False, persistent_path="", acknowledge_persistent=False, expected_hashes=None):
    target = Path(destination).with_suffix(".zip")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise core.SaveToolError("目标文件已存在，请选择新的文件名。 / Destination already exists.")
    temporary = target.with_name("." + target.stem + "-" + uuid.uuid4().hex + ".zip")
    try:
        result = _export_package(core, game_id, paths, temporary, include_keys, persistent_path, acknowledge_persistent, expected_hashes)
        with zipfile.ZipFile(temporary) as archive:
            if archive.testzip():
                raise core.SaveToolError("存档包校验失败。 / Save package validation failed.")
        if os.name == "nt":
            # Windows rename refuses an existing destination, including a race.
            temporary.rename(target)
        else:
            os.link(temporary, target)
        return result | {"path": str(target)}
    finally:
        temporary.unlink(missing_ok=True)


def _export_package(core, game_id, paths, destination, include_keys=False, persistent_path="", acknowledge_persistent=False, expected_hashes=None):
    """Write a shareable package, intentionally separate from verified backups."""
    game = core.get_game(game_id)
    files = []
    for path in paths:
        source = core.workbench.slot_path(game, path)
        files.append((source, _name(source.name), path))
    if persistent_path:
        if not acknowledge_persistent:
            raise core.SaveToolError("请确认导出画廊及全局记录。 / Confirm exporting global data.")
        import save_manager
        persistent = save_manager.resolve_file(core, game, persistent_path)
        if persistent.name != "persistent":
            raise core.SaveToolError("请选择画廊记录。 / Select gallery data.")
        files.append((persistent, "persistent", persistent_path))
    if not files:
        raise core.SaveToolError("请选择至少一个槽位。 / Select at least one slot.")
    if len({name.casefold() for _, name, _ in files}) != len(files):
        raise core.SaveToolError("存在同名槽位，请只选择一份。 / Select only one copy of each slot.", code="slot-conflict")
    target = Path(destination)
    if target.suffix.lower() != ".zip":
        target = target.with_suffix(".zip")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise core.SaveToolError("目标文件已存在，请选择新的文件名。 / Destination already exists.")
    manifest = {"format": PACKAGE_FORMAT, "createdAt": core.now(), "game": game["name"], "appPackage": game.get("packageName", ""), "slots": []}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for source, name, requested in files:
            raw = source.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if expected_hashes is not None and expected_hashes.get(requested) != digest:
                raise core.SaveToolError("来源已变化，请刷新后重新选择。 / Source changed; refresh and select again.", code="save-changed")
            if name == "persistent":
                core.bounded_decompress(raw)
            else:
                core.workbench.read_slot(io.BytesIO(raw))
            record = {"name": name, "sha256": digest, "size": len(raw), "file": "saves/" + name}
            if name == "persistent":
                manifest["persistent"] = record
            else:
                manifest["slots"].append(record)
            archive.writestr("saves/" + name, raw)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        if include_keys:
            # Compatibility for callers explicitly requesting a private archive.
            keys = next((source.parent / "security_keys.txt" for source, _, _ in files
                         if (source.parent / "security_keys.txt").is_file()), None)
            if keys:
                archive.writestr("security_keys.txt", keys.read_bytes())
    return {"path": str(target), "slots": [name for _, name, _ in files if name != "persistent"], "includeKeys": bool(include_keys)}


def import_package(core, game_id, path, overwrite=False, acknowledge=False):
    """Validate the entire package before touching originals; keys are never imported."""
    game = core.get_game(game_id)
    source = Path(path)
    if not source.is_file():
        raise core.SaveToolError("存档包不存在。 / Package not found.")
    work = core.game_work(game) / "device-saves"
    imported, skipped, pending = [], [], []
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > 2000 or len({e.filename.casefold() for e in entries}) != len(entries) or sum(e.file_size for e in entries) > 160 * 1024**2:
            raise core.SaveToolError("存档包过大或包含重复路径。 / Invalid package structure.")
        if "manifest.json" not in archive.namelist() or archive.getinfo("manifest.json").file_size > 1024**2:
            raise core.SaveToolError("不是 Ren'Py 存档包。 / Not a Ren'Py save package.")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("format") != PACKAGE_FORMAT:
            raise core.SaveToolError("存档包格式不受支持。 / Unsupported package format.")
        if manifest.get("appPackage") and game.get("packageName") and manifest["appPackage"] != game["packageName"]:
            raise core.SaveToolError("存档包属于其他游戏。 / Package belongs to another game.")
        items = [(item, False) for item in manifest.get("slots", [])]
        if manifest.get("persistent"):
            items.append((manifest["persistent"], True))
        names = set()
        for item, global_data in items:
            name = "persistent" if global_data else _name(item.get("name"))
            if name in names:
                raise core.SaveToolError("槽位重复。 / Duplicate save.")
            names.add(name)
            entry = "saves/" + name
            if entry not in archive.namelist():
                skipped.append({"name": name, "reason": "missing file"})
                continue
            raw = archive.read(entry)
            if hashlib.sha256(raw).hexdigest() != item.get("sha256"):
                skipped.append({"name": name, "reason": "hash mismatch"})
                continue
            try:
                if global_data:
                    core.bounded_decompress(raw)
                else:
                    core.workbench.read_slot(io.BytesIO(raw))
            except Exception:
                skipped.append({"name": name, "reason": "not parseable"})
                continue
            target = work / name
            if target.exists() and not overwrite:
                skipped.append({"name": name, "reason": "slot exists"})
                continue
            if target.exists() and not acknowledge:
                raise core.SaveToolError("导入会覆盖本地槽位，请确认。 / Confirm replacing local slots.")
            pending.append((target, raw))
        if manifest.get("persistent") and any(row["reason"] != "slot exists" for row in skipped):
            raise core.SaveToolError("组合存档包校验失败，未导入任何文件。 / Group validation failed; no files imported.",
                                    code="package-invalid", details=skipped)
    if pending:
        work.mkdir(parents=True, exist_ok=True)
        game["knownSaveRoots"] = list(dict.fromkeys(game.get("knownSaveRoots", []) + [str(work)]))
        core.scan_saves(game)
        core.put_game(game)
        core.backup_game(game_id, "导入存档包前 · 本地快照")
        originals = [(p, p.read_bytes() if p.exists() else None) for p, _ in pending]
        try:
            for target, raw in pending:
                core.atomic_write(target, raw)
                imported.append(str(target))
        except Exception:
            for target, raw in originals:
                if raw is None:
                    target.unlink(missing_ok=True)
                else:
                    core.atomic_write(target, raw)
            raise
    core.scan_saves(game)
    core.put_game(game)
    return {"imported": imported, "skipped": skipped}
