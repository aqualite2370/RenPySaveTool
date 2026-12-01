"""Opt-in initialization by a matching real engine, in a separate working copy.

This executes the selected game's scripts with the user's explicit consent.
The work folder isolates saves and keys; it is not a security sandbox.
"""
import ast
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time
import uuid
import zipfile


def engine_version(game):
    if game["platform"] == "android":
        with zipfile.ZipFile(game["sourcePath"]) as apk:
            if "assets/private.mp3" not in apk.namelist():
                return ""
            entry = apk.getinfo("assets/private.mp3")
            if entry.file_size > 64 * 1024**2:
                return ""
            with tarfile.open(fileobj=io.BytesIO(apk.read(entry)), mode="r:*") as archive:
                try:
                    entry = archive.getmember("renpy/vc_version.pyc")
                except KeyError:
                    return ""
                if entry.size > 64 * 1024:
                    return ""
                # Marshal places the next string type marker directly after the
                # version (e.g. ...26051504z); it is not a text word boundary.
                match = re.search(rb"(?<![0-9.])(8\.\d+\.\d+\.\d+)(?![0-9.])", archive.extractfile(entry).read())
                return match[1].decode("ascii") if match else ""
    source = Path(game["sourcePath"])
    return sdk_version(source.parent)


def sdk_version(folder):
    version = Path(folder) / "renpy/vc_version.py"
    if not version.is_file() or version.stat().st_size > 64 * 1024:
        return ""
    try:
        for node in ast.parse(version.read_text("utf-8")).body:
            if isinstance(node, ast.Assign) and any(isinstance(n, ast.Name) and n.id == "version" for n in node.targets):
                value = ast.literal_eval(node.value)
                return value if isinstance(value, str) and re.fullmatch(r"8\.\d+\.\d+\.\d+", value) else ""
    except (OSError, SyntaxError, ValueError):
        pass
    return ""


def capability(core, game_id, sdk_path=""):
    game = core.get_game(game_id)
    version = engine_version(game)
    candidates = []
    if sdk_path:
        candidates.append(Path(sdk_path.strip().strip('"')))
    else:
        import runtime_manager
        managed = runtime_manager.runtime_folder(core, version)
        if managed:
            candidates.append(managed)
        if game["platform"] == "windows":
            candidates.append(Path(game["sourcePath"]).parent)
    chosen = None
    for candidate in candidates:
        if sdk_version(candidate) != version or not version:
            continue
        executable = candidate / "renpy.exe"
        if game["platform"] == "windows" and candidate == Path(game["sourcePath"]).parent:
            executable = Path(game["sourcePath"])
        if executable.is_file() and (candidate / "renpy").is_dir():
            chosen = (candidate.resolve(), executable.resolve())
            break
    import runtime_manager
    return {"available": chosen is not None, "downloadable": version in runtime_manager.catalog(core), "engineVersion": version,
            "officialDownloadUrl": runtime_manager.official_download_url(version),
            "sdkPath": str(chosen[0]) if chosen else "", "executable": str(chosen[1]) if chosen else "",
            "reason": "ready" if chosen else "engine-version-unknown" if not version else "matching-sdk-required",
            "executesGameCode": True, "securitySandbox": False}


def initializer_script():
    return '''# RenPy Save Tool: opt-in real-engine initialization
init 999 python:
    config.performance_test = False
    config.autosave_on_choice = False
    config.autosave_on_quit = False
    config.autosave_frequency = 0
    def _rps_init_label(name, *args):
        if name == "start":
            renpy.session["_rps_init_started"] = True
    config.label_callbacks.append(_rps_init_label)
    def _rps_init_fail(message):
        import os, json
        with open(os.path.join(config.savedir, "runtime-result.json"), "w", encoding="utf-8") as out:
            json.dump({"ok": False, "error": message}, out)
        raise renpy.game.QuitException()
    def _rps_init_interact(self, *args, **kwargs):
        import os, json
        context = renpy.game.context()
        if context.current is None:
            _rps_init_fail("Engine raised an exception; see traceback.txt")
        node = renpy.game.script.lookup(context.current)
        started = renpy.session.get("_rps_init_started", False)
        kind = type(node).__name__
        if started and not renpy.context()._main_menu and kind in ("Say", "TranslateSay", "Menu") and not kwargs.get("trans_pause"):
            if len(renpy.game.contexts) != 1:
                _rps_init_fail("First interaction is in a nested context")
            # A normal rendered interaction creates a rollback boundary. Since
            # rendering is skipped here, ask the real engine to capture one at
            # this statement instead of retaining the earlier start label.
            renpy.game.log.begin(force=True)
            renpy.save("rps-initial", extra_info="Engine initialized", include_screenshot=False)
            renpy.save_persistent()
            with open(os.path.join(config.savedir, "runtime-result.json"), "w", encoding="utf-8") as out:
                json.dump({"ok": True, "version": list(renpy.version_tuple), "current": repr(context.current),
                           "kind": kind, "baseProvided": False}, out)
            renpy.quit(relaunch=False, status=0, save=False)
        if kwargs.get("trans_pause") or str(getattr(node, "line", "")).strip().startswith("pause") or not started:
            return None
        _rps_init_fail("Initialization requires interactive input before a safe save point: " + kind)
    renpy.display.core.Interface.interact = _rps_init_interact
'''


def stop_runtime(process):
    """Stop only this runtime and its children, including Windows launchers."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=0x08000000, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        process.kill()
    process.wait()


def stage_game(core, game, destination, progress):
    target = destination / "game"
    target.mkdir(parents=True)
    copied = 0
    limit = 8 * 1024**3
    if game["platform"] == "android":
        with zipfile.ZipFile(game["sourcePath"]) as apk:
            names = apk.namelist()
            if len(names) != len(set(names)):
                raise core.SaveToolError("APK contains duplicate paths")
            prefix = "assets/x-game/" if any(n.startswith("assets/x-game/") for n in names) else "assets/game/"
            entries = [e for e in apk.infolist() if e.filename.startswith(prefix) and not e.is_dir()]
            total = sum(e.file_size for e in entries)
            if not entries or total > limit or len(entries) > 100000:
                raise core.SaveToolError("Unsupported or oversized game assets")
            if shutil.disk_usage(destination).free < total + 256 * 1024**2:
                raise core.SaveToolError("Not enough disk space for the runtime working copy")
            for entry in entries:
                parts = entry.filename[len(prefix):].split("/")
                if prefix.endswith("x-game/"):
                    parts = [p.removeprefix("x-") for p in parts]
                if any(p.casefold() in ("saves", "cache") for p in parts):
                    continue
                output = core.safe_child(target, "/".join(parts))
                if output.exists():
                    raise core.SaveToolError("APK game paths collide after normalization")
                output.parent.mkdir(parents=True, exist_ok=True)
                with apk.open(entry) as src, output.open("xb") as dst:
                    while block := src.read(4 * 1024**2):
                        dst.write(block)
                        copied += len(block)
                        progress("runtime-copy", 5 + copied / max(1, total) * 45)
    else:
        source = Path(game["gameDir"]).resolve()
        files = []
        for folder, directories, names in os.walk(source, followlinks=False):
            for name in list(directories):
                directory = Path(folder) / name
                if name.casefold() in ("saves", "cache"):
                    directories.remove(name)
                elif directory.is_symlink() or getattr(directory.lstat(), "st_file_attributes", 0) & 0x400:
                    raise core.SaveToolError("Runtime copy does not support linked directories")
            for name in names:
                file = Path(folder) / name
                if file.is_symlink() or getattr(file.lstat(), "st_file_attributes", 0) & 0x400:
                    raise core.SaveToolError("Runtime copy does not support linked files")
                files.append(file)
                if len(files) > 100000:
                    raise core.SaveToolError("Too many runtime resources")
        total = sum(p.stat().st_size for p in files)
        if total > limit or shutil.disk_usage(destination).free < total + 256 * 1024**2:
            raise core.SaveToolError("Not enough disk space or game exceeds runtime copy limit")
        for file in files:
            if file.is_symlink() or not file.resolve().is_relative_to(source):
                raise core.SaveToolError("Runtime copy does not support symbolic links")
            output = core.safe_child(target, file.relative_to(source).as_posix())
            output.parent.mkdir(parents=True, exist_ok=True)
            with file.open("rb") as src, output.open("xb") as dst:
                while block := src.read(4 * 1024**2):
                    dst.write(block)
                    copied += len(block)
                    progress("runtime-copy", 5 + copied / max(1, total) * 45)
    if any(target.glob("zz_rps_init.*")):
        raise core.SaveToolError("Game already contains a runtime initialization adapter")
    (target / "zz_rps_init.rpy").write_text(initializer_script(), "utf-8")


def create(core, game_id, slot="", description="", target="", sdk_path="", acknowledge_runtime=False, editor_key=True, progress=lambda *a: None, defer_publish=False):
    if not acknowledge_runtime:
        raise core.SaveToolError("请确认运行所导入游戏的脚本；独立工作目录不是安全沙箱。 / Confirm execution of this game's scripts. The working copy is not a security sandbox.")
    if not editor_key:
        raise core.SaveToolError("Initialized saves require the editor signing identity")
    game = core.get_game(game_id)
    available = capability(core, game_id, sdk_path)
    if not available["available"]:
        raise core.SaveToolError("匹配的运行时尚未就绪：" + (available["engineVersion"] or "未知版本") + " / The exact matching runtime is unavailable.", code="runtime-unavailable")
    # Validate final slot/target before running imported code or copying assets.
    if slot and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", slot):
        raise core.SaveToolError("Invalid save slot name")
    known_slots = {item["name"] for item in core.workbench.list_slots(game_id)}
    if slot and slot.casefold() in {name.casefold() for name in known_slots}:
        raise core.SaveToolError("此槽位已存在，请使用新的槽位名。 / This slot already exists.")
    if target and target not in game.get("analysis", {}).get("labels", []):
        raise core.SaveToolError("Initialization requires a known label")
    if target and (target.startswith("_") or target in ("start", "splashscreen", "main_menu")):
        raise core.SaveToolError("Keep the initialized checkpoint instead of relocating to an engine entry label")
    if target:
        node = next((node for node in core.workbench.story_graph(game_id)["nodes"] if node["id"] == target), None)
        if not node or node["kind"] != "label" or node["parameters"]:
            raise core.SaveToolError("Initialization requires a known label without parameters")
    session = core.game_work(game) / "runtime-sessions" / uuid.uuid4().hex
    session.mkdir(parents=True)
    stage_game(core, game, session, progress)
    saves = session / "saves"
    saves.mkdir()
    environment = {**os.environ, "RENPY_SKIP_MAIN_MENU": "1", "RENPY_SKIP_SPLASHSCREEN": "1",
                   "RENPY_MULTIPERSISTENT": str(session / "multipersistent"),
                   "APPDATA": str(session / "roaming"), "LOCALAPPDATA": str(session / "local"),
                   "SDL_AUDIODRIVER": "dummy", "SDL_VIDEODRIVER": "dummy", "RENPY_PERFORMANCE_TEST": "0"}
    # User-level Ren'Py environment overrides must not load another save or route output outside this session.
    for key in ("RENPY_AUTO_LOAD", "RENPY_SAVEDIR", "RENPY_PATH_TO_SAVES", "RENPY_TEST_MONKEYPATCH"):
        environment.pop(key, None)
    progress("runtime-start", 55)
    log = session / "process.log"
    with log.open("wb") as output, subprocess.Popen(
        [available["executable"], str(session), "run", "--savedir", str(saves)], cwd=session, env=environment,
        stdout=output, stderr=output, creationflags=0x08000000 if os.name == "nt" else 0,
    ) as process:
        deadline = time.monotonic() + 120
        try:
            while process.poll() is None:
                progress("runtime-initialize", 65)
                if time.monotonic() > deadline:
                    raise core.SaveToolError("游戏初始化超时；没有发布存档。 / Initialization timed out; no save was published.")
                time.sleep(.25)
        except BaseException:
            stop_runtime(process)
            raise
    runtime = core.read_json(saves / "runtime-result.json", {})
    if process.returncode != 0 or not runtime.get("ok"):
        raise core.SaveToolError("游戏无法自动初始化：" + runtime.get("error", "see " + str(session / "traceback.txt")))
    if ".".join(map(str, runtime["version"])) != available["engineVersion"]:
        raise core.SaveToolError("Runtime version differs from the selected game")
    base = list(saves.glob("rps-initial-*.save"))
    if len(base) != 1:
        raise core.SaveToolError("Engine did not produce exactly one initialized save")
    _, rollback, _ = core.workbench.read_slot(base[0])
    if not rollback.log or repr(rollback.log[-1].context.current) != runtime["current"]:
        raise core.SaveToolError("Engine checkpoint does not match the initialized dialogue")
    native_name = re.fullmatch(r"rps-initial(-[A-Za-z0-9_]+)\.save", base[0].name)
    if not native_name:
        raise core.SaveToolError("引擎槽位后缀无法识别。 / Engine slot suffix is unrecognized.", code="slot-naming-unknown")
    if defer_publish:
        return {"path": str(base[0]), "session": str(session), "runtime": runtime,
                "sdkVersion": available["engineVersion"], "initialized": True, "slotSuffix": native_name[1]}
    if not slot:
        suffix = "-" + base[0].stem.rsplit("-", 1)[-1]
        slot = next((f"{page}-{position}{suffix}.save" for page in range(9, 100) for position in range(1, 7)
                     if f"{page}-{position}{suffix}.save".casefold() not in {name.casefold() for name in known_slots}), "")
        if not slot:
            raise core.SaveToolError("No free managed save slot")
    progress("runtime-validate", 85)
    # The engine's temporary signing identity stays outside the managed roots.
    # Only a copy of its real save is exposed to the editor pipeline.
    managed = session / "published"
    managed.mkdir()
    source = managed / base[0].name
    shutil.copy2(base[0], source)
    original_roots = list(game.get("knownSaveRoots", []))
    game["knownSaveRoots"] = list(dict.fromkeys(original_roots + [str(managed)]))
    core.scan_saves(game)
    core.put_game(game)
    try:
        # Cancellation is checked before committing output; after commit the task
        # must report success even if a late cancellation request arrives.
        progress("runtime-publish", 90)
        result = core.workbench.build_slot(game_id, str(source), core.digest(source), edits=[], target=target,
                                           slot=slot, description=description, acknowledge=True, editor_key=True)
    except BaseException:
        latest = core.get_game(game_id)
        latest["knownSaveRoots"] = original_roots
        core.scan_saves(latest)
        core.put_game(latest)
        raise
    # Keep the base for diagnostics and backup restoration, not as another
    # apparently user-created slot in the managed library.
    preserved_source = session / source.name
    source.rename(preserved_source)
    result["source"] = str(preserved_source)
    latest = core.get_game(game_id)
    core.scan_saves(latest)
    core.put_game(latest)
    result.update(initialized=True, baseProvided=False, pipeline="runtime-then-editor", runtime=runtime,
                  sdkVersion=available["engineVersion"], session=str(session), securitySandbox=False)
    core.write_json(session / "receipt.json", result)
    # Preserve the corrected source location in the normal build history too.
    core.write_json(core.game_work(game) / "builds" / ("runtime-" + session.name + ".json"), result)
    return result
