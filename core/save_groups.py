"""Build a story checkpoint and its gallery as one managed result group."""
from pathlib import Path
import os
import re
import shutil
import time
import uuid


def publish_directory(stage, destination, progress):
    deadline = time.monotonic() + 3
    while True:
        progress("group-publish", 98)
        try:
            stage.rename(destination)
            return
        except PermissionError as error:
            # Windows scanners may temporarily withhold delete sharing. Keep
            # the complete staged group private until the rename succeeds.
            if os.name != "nt" or getattr(error, "winerror", None) not in (5, 32, 33) or time.monotonic() >= deadline:
                raise
            time.sleep(.05)


def status(core, game_id):
    import save_manager
    import gallery_support
    game = core.get_game(game_id)
    files = sorted((p for p in save_manager.inventory(core, game) if p.name == "persistent"),
                   key=lambda p: ("save-groups" in p.parts, len(p.parts), str(p).casefold()))
    identical = {}
    for path in files:
        stat = path.stat()
        digest = core.digest(path)
        if digest in identical:
            identical[digest]["aliases"].append(str(path))
        else:
            identical[digest] = {"path": str(path), "sha256": digest, "size": stat.st_size,
                                 "modified": stat.st_mtime, "aliases": []}
    details = list(identical.values())
    return {"sources": [row["path"] for row in details], "sourceDetails": details, "fields": len(core.selected_fields(game)), "support": gallery_support.support(core, game),
            "groups": sorted([core.read_json(p) for p in (core.game_work(game) / "save-groups").glob("*/result.json")],
                             key=lambda row: row.get("createdAt", ""), reverse=True)}


def published_result(core, game_id, job_id):
    game = core.get_game(game_id)
    directory = core.game_work(game) / "save-groups" / job_id
    if str(directory) not in game.get("knownSaveRoots", []):
        return None
    result = core.read_json(directory / "result.json")
    return result if result and result["id"] == job_id else None


def build(core, game_id, path="", sha256="", edits=None, target="", description="", page=None, position=None,
          gallery=False, gallery_only=False, persistent_path="", keys=None, unlock_seen=True, unlock_replays=False,
          acknowledge=False, acknowledge_runtime=False, job_id="", progress=lambda *a: None, keep_source_slot=False):
    import runtime_initialization
    import runtime_manager
    import slot_layout
    import save_manager
    game = core.get_game(game_id)
    if job_id:
        from jobs import _valid_id
        if not _valid_id(job_id):
            raise core.SaveToolError("Invalid job identifier", code="job-invalid")
        if (existing := published_result(core, game_id, job_id)):
            return existing
    if not acknowledge:
        raise core.SaveToolError("请确认创建及备份操作。 / Confirm save creation.", code="confirmation-required")
    if keep_source_slot and (gallery_only or not path or not target or page is not None or position is not None
                             or not re.fullmatch(r"\d+-\d+(?:-[A-Za-z0-9_]+)?\.save", Path(path).name)):
        raise core.SaveToolError("请使用有读档位置的普通编号槽位。 / Select a numbered source slot and a load position.")
    if not gallery_only and not keep_source_slot:
        layout = slot_layout.layout(core, game_id)
        if not layout["count"]:
            raise core.SaveToolError("请先确认每页槽位数量。 / Confirm slots per page first.", code="slot-layout-required")
        if layout["naming"] != "standard":
            raise core.SaveToolError("尚未确认此游戏的槽位命名。 / Slot naming is unconfirmed.", code="slot-naming-unknown")
    source_status = status(core, game_id)
    sources = source_status["sources"]
    # Group derivatives should not make a previously unambiguous original ambiguous.
    originals = [p for p in sources if "save-groups" not in Path(p).parts]
    if not persistent_path:
        candidates = originals or sources
        sibling = str(Path(path).parent / "persistent") if path else ""
        associated = next((row["path"] for row in source_status["sourceDetails"]
                           if sibling == row["path"] or sibling in row["aliases"]), "")
        if associated in candidates:
            persistent_path = associated
        elif len(candidates) == 1:
            persistent_path = candidates[0]
        elif gallery and len(candidates) > 1:
            raise core.SaveToolError("请选择画廊记录来源。 / Choose the gallery source.", code="gallery-source-required")
    if persistent_path:
        persistent_path = str(save_manager.resolve_file(core, game, persistent_path))
    needs_engine = not path and not gallery_only or gallery and not persistent_path
    if needs_engine and not acknowledge_runtime:
        raise core.SaveToolError("请允许运行游戏脚本以初始化存档。 / Allow game script execution.", code="runtime-consent-required")
    root = core.game_work(game) / "save-groups"
    stage = root / ("pending-" + uuid.uuid4().hex)
    stage.mkdir(parents=True)
    old_roots = list(game.get("knownSaveRoots", []))
    original_source = path
    generated = None
    destination = None
    committed = False
    persistent_hash = core.digest(Path(persistent_path)) if persistent_path else ""
    try:
        # Snapshot only stable user sources, before temporary roots are visible.
        snapshot = core.backup_game(game_id, "组合生成前 · 自动快照") if original_source or persistent_path else None
        if needs_engine:
            progress("runtime-prepare", 1)
            runtime_manager.prepare(core, game_id, lambda s, p: progress(s, p * .2))
            generated = runtime_initialization.create(core, game_id, acknowledge_runtime=True, defer_publish=True,
                        progress=lambda s, p: progress(s, 20 + p * .35))
            if not path and (not gallery_only or not persistent_path):
                path = generated["path"]
            if gallery and not persistent_path:
                persistent_path = str(Path(generated["session"]) / "saves/persistent")
                if not Path(persistent_path).is_file():
                    raise core.SaveToolError("引擎未生成全局记录。 / Engine did not create global data.")
        progress("group-stage", 58)
        if path:
            source = Path(path)
            if original_source:
                source = save_manager.resolve_file(core, game, path)
                if core.digest(source) != sha256:
                    raise core.SaveToolError("原存档已变化，请重新读取。 / Source save changed.", code="save-changed")
            native_suffix = generated["slotSuffix"] if generated and source == Path(generated["path"]) else None
            name = source.name if keep_source_slot else slot_layout.allocate(
                core, game_id, source=source, page=page, position=position, suffix=native_suffix)
            source_stage = stage / "source"
            source_stage.mkdir()
            copied = source_stage / source.name
            shutil.copy2(source, copied)
            built = core.workbench._build_slot(game_id, str(copied), core.digest(copied), edits=edits or [],
                      target=target, slot=name, description=description, acknowledge=True, editor_key=True, stage=stage)
            copied.unlink()
            source_stage.rmdir()
        else:
            built = None
        gallery_file = None
        if gallery:
            game = core.get_game(game_id)
            base = Path(persistent_path)
            selected = core.selected_fields(game, keys)
            if not selected and not unlock_seen and not unlock_replays:
                raise core.SaveToolError("没有受支持的解锁项目。 / No supported gallery items.")
            raw = core.modify_persistent(game, base, selected, unlock_seen, unlock_replays, editor_key=True)
            if generated and base == Path(generated["session"]) / "saves/persistent":
                # Send a sparse engine-native object. Default merge keeps existing
                # fields when incoming timestamps are absent/zero.
                temporary = stage / "persistent"
                temporary.write_bytes(raw)
                value, _ = core.load_persistent(temporary)
                changed = {f["key"] for f in selected}
                if unlock_seen:
                    changed.add("_seen_images")
                if unlock_replays:
                    changed.add("_seen_ever")
                for key in list(vars(value)):
                    if key not in changed | {"_changed"}:
                        delattr(value, key)
                value._changed = {key: value._changed[key] for key in changed}
                raw = core.sign_persistent(core.persistent_dumps(value), b"", stage / "never-device-keys", editor_key=True)
            gallery_file = stage / "persistent"
            gallery_file.write_bytes(raw)
            core.load_persistent(gallery_file)
        progress("group-validate", 90)
        if built:
            core.workbench.read_slot(Path(built["path"]))
        if original_source and core.digest(Path(original_source)) != sha256:
            raise core.SaveToolError("原存档已变化，请重新读取。 / Source save changed.", code="save-changed")
        if persistent_hash and core.digest(Path(persistent_path)) != persistent_hash:
            raise core.SaveToolError("画廊来源已变化，请重新读取。 / Gallery source changed.", code="save-changed")
        progress("group-publish", 98)
        identity = job_id or uuid.uuid4().hex
        destination = root / identity
        publish_directory(stage, destination, progress)
        result = {"id": identity, "createdAt": core.now(), "path": str(destination / Path(built["path"]).name) if built else "",
                  "paths": [str(destination / Path(built["path"]).name)] if built else [],
                  "persistentPath": str(destination / "persistent") if gallery_file else "",
                  "gallery": "generated" if gallery_file else "not-requested", "story": "generated" if built else "not-requested",
                  "signing": "editor", "trustConfirmation": "load-editor-signed-slot-first", "backup": snapshot}
        core.write_json(destination / "result.json", result)
        current = core.get_game(game_id)
        current["knownSaveRoots"] = list(dict.fromkeys(old_roots + [str(destination)]))
        core.scan_saves(current)
        core.put_game(current)
        committed = True
        return result
    finally:
        if not committed:
            if stage.exists():
                shutil.rmtree(stage)
            if destination and destination.exists():
                shutil.rmtree(destination)
            current = core.get_game(game_id)
            current["knownSaveRoots"] = old_roots
            core.scan_saves(current)
            core.put_game(current)
        if generated:
            # Keep diagnostics, but don't expose the intermediary initialized slot.
            current = core.get_game(game_id)
            current["knownSaveRoots"] = [p for p in current.get("knownSaveRoots", []) if not str(p).startswith(generated["session"])]
            core.scan_saves(current)
            core.put_game(current)
