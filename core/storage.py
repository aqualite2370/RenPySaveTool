"""Portable data location and copy-first, verified migration."""
import os
import shutil
import sys
import uuid
from pathlib import Path


APP_DIR = Path(os.environ.get("RENPY_SAVE_APP_DIR", str(Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1])))
POINTER = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "RenPySaveTool" / "location.json"
LEGACY = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Folio"
OLD_POINTER = POINTER.parent.parent / "RenPySaveBuilder" / "location.json"


def initial_data():
    import json
    explicit = os.environ.get("RENPY_SAVE_DATA_DIR")
    if explicit:
        candidate = Path(explicit)
        return (candidate / "library.json").resolve().parent if (candidate / "library.json").is_file() else candidate.resolve()
    try:
        location = json.loads(POINTER.read_text("utf-8"))
        candidate = APP_DIR / "data" if location.get("useInstallData") else Path(location["dataDir"])
    except (OSError, ValueError, KeyError):
        candidate = APP_DIR / "data"
    # MSIX can redirect an existing file while leaving its parent path unresolved.
    return (candidate / "library.json").resolve().parent if (candidate / "library.json").is_file() else candidate.resolve()


def remap(core, value):
    path = Path(value).resolve()
    # Only managed data paths move. External game installations retain their paths.
    for item in core.registry().get("pathAliases", []):
        old = Path(item["from"]).resolve()
        if path.is_relative_to(old):
            return Path(item["to"]).resolve() / path.relative_to(old)
    return path


def describe(core):
    probe = core.DATA if core.DATA.exists() else core.DATA.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    file = probe / (".rpsb-write-probe-" + uuid.uuid4().hex)
    writable = False
    try:
        with file.open("xb") as handle:
            handle.write(b"probe")
        writable = file.read_bytes() == b"probe"
    except OSError:
        pass
    finally:
        try:
            file.unlink(missing_ok=True)
        except OSError:
            writable = False
    legacy = legacy_source()
    return {
        "defaultDir": str(APP_DIR / "data"), "legacyDir": str(LEGACY),
        "legacySource": str(legacy) if legacy and legacy != core.DATA.resolve() else "",
        "migrationAvailable": core.DATA.resolve() != (APP_DIR / "data").resolve(),
        "writable": writable,
    }


def legacy_source():
    """Discover an upgrade source without choosing AppData as active storage."""
    import json
    candidates = [LEGACY]
    try:
        candidates.insert(0, Path(json.loads(OLD_POINTER.read_text("utf-8"))["dataDir"]))
    except (OSError, ValueError, KeyError):
        pass
    return next(((path / "library.json").resolve().parent for path in candidates if (path / "library.json").is_file()), None)


def migrate(core, destination, progress=lambda *a: None, source_path=""):
    source = core.DATA.resolve()
    if source_path:
        requested = Path(source_path).resolve()
        if requested != legacy_source():
            raise core.SaveToolError("旧数据目录已变化，请刷新后重试。 / Legacy data changed; refresh and retry.")
        source = requested
    source_aliases = [source]
    if (LEGACY / "library.json").is_file() and (LEGACY / "library.json").resolve().parent == source:
        source_aliases.append(LEGACY)
    target = Path(destination.strip().strip('"')).expanduser().resolve()
    if source == target:
        return {"path": str(target)}
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise core.SaveToolError("新旧数据目录不能互相包含。 / Data folders cannot contain one another.")
    if target.exists() and any(target.iterdir()):
        raise core.SaveToolError("请选择空目录，避免覆盖现有数据。 / Choose an empty folder.")
    target.parent.mkdir(parents=True, exist_ok=True)
    files = [p for p in source.rglob("*") if p.is_file() and p.name != "core.lock" and not p.is_relative_to(source / "jobs")]
    if any(p.is_symlink() for p in source.rglob("*")):
        raise core.SaveToolError("数据目录包含符号链接，已停止迁移。 / Symbolic links are unsupported.")
    required = sum(p.stat().st_size for p in files)
    if shutil.disk_usage(target.parent).free < required + 32 * 1024**2:
        raise core.SaveToolError("目标磁盘空间不足。 / Not enough free disk space.")
    stage = target.parent / (target.name + ".migration-" + uuid.uuid4().hex[:8])
    stage.mkdir()
    try:
        return _copy_and_switch(core, source, source_aliases, target, stage, files, required, progress)
    finally:
        # Only our unique staging directory is removed. Originals and committed data remain.
        if stage.exists():
            shutil.rmtree(stage)


def _copy_and_switch(core, source, source_aliases, target, stage, files, required, progress):
    hashes = {}
    for index, file in enumerate(files):
        progress("copy", index / max(1, len(files)) * 85)
        copy = stage / file.relative_to(source)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, copy)
        hashes[file] = core.digest(copy)
        if core.digest(file) != hashes[file]:
            raise core.SaveToolError("迁移校验失败，原目录保持不变。 / Migration verification failed.")
    state = core.read_json(stage / "library.json", core.registry())
    def rewrite(value):
        if isinstance(value, dict):
            return {k: rewrite(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rewrite(v) for v in value]
        if isinstance(value, str):
            for original in source_aliases:
                if value == str(original) or value.startswith(str(original) + os.sep):
                    return str(target / Path(value).relative_to(original))
        return value
    state = rewrite(state)
    state["pathAliases"] = [{**a, "to": str(target)} for a in state.get("pathAliases", [])] + [{"from": str(original), "to": str(target)} for original in source_aliases]
    core.write_json(stage / "library.json", state)
    # Workspace source references also follow the copied saves. Backup manifests stay immutable.
    for file in stage.glob("games/*/workspace.json"):
        core.write_json(file, rewrite(core.read_json(file)))
    import edit_drafts
    for folder in stage.glob("games/*/drafts"):
        edit_drafts.remap_copied(core, folder, rewrite)
    for file in stage.glob("games/*/apk-builds/*/receipt.json"):
        core.write_json(file, rewrite(core.read_json(file)))
    progress("commit", 95)
    if any(not file.is_file() or core.digest(file) != hash_value for file, hash_value in hashes.items()):
        raise core.SaveToolError("源数据在迁移期间变化，未切换目录。 / Source changed during migration.")
    if target.exists():
        target.rmdir()
    stage.rename(target)
    core.write_json(POINTER, {"dataDir": str(target), "useInstallData": target == (APP_DIR / "data").resolve()})
    core.DATA = target
    return {"path": str(target), "sourceRetained": str(source), "files": len(files), "bytes": required}
