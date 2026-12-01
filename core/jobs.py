"""Process-backed jobs: progress survives an individual IPC request."""
import os
import subprocess
import sys
import time
import uuid
import contextlib
import threading
from pathlib import Path


def _valid_id(identity):
    return isinstance(identity, str) and len(identity) == 32 and all(c in "0123456789abcdef" for c in identity)


def _process_identity(pid):
    """Return a creation token, False for a dead PID, or None if inaccessible."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        handle = kernel.OpenProcess(0x101000, False, pid)
        if not handle:
            return False if ctypes.get_last_error() == 87 else None
        try:
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return False
            times = [wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
                return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            kernel.CloseHandle(handle)
        return None
    try:
        parts = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return False if parts[0] == "Z" else int(parts[19])
    except OSError:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return None


def start(core, operation, args, identity=None):
    if operation not in ("migrate_data", "build_apk", "import_game", "analyze_game", "android_inventory", "android_import", "android_deploy", "android_scan_apps", "sync_upload", "sync_download", "write_local_saves", "android_transfer", "initialize_save", "prepare_runtime", "build_save_group"):
        raise core.SaveToolError("Unsupported background operation")
    if identity is None:
        identity = uuid.uuid4().hex
    if not _valid_id(identity):
        raise core.SaveToolError("Invalid job identifier", code="job-invalid")
    import storage
    folder = (storage.POINTER.parent if operation == "migrate_data" else core.DATA) / "jobs" / identity
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        if core.read_json(folder / "request.json") == {"operation": operation, "args": args}:
            return {"id": identity}
        raise core.SaveToolError("Job identifier already in use", code="job-conflict")
    core.write_json(folder / "request.json", {"operation": operation, "args": args})
    core.write_json(folder / "status.json", {"id": identity, "state": "queued", "stage": "queued", "progress": 0, "heartbeat": time.time()})
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(core.__file__).resolve())]
    # CREATE_NO_WINDOW is ignored when combined with DETACHED_PROCESS.
    # A frozen console bootloader can then open a blank Windows Terminal window.
    # Windows children survive the short-lived IPC parent without that flag.
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    try:
        process = subprocess.Popen(command + ["--job", str(folder)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "RENPY_SAVE_DATA_DIR": str(core.DATA), "PYINSTALLER_RESET_ENVIRONMENT": "1"}, **flags)
    except OSError as error:
        core.write_json(folder / "status.json", {"id": identity, "state": "failed", "stage": "queued", "progress": 0, "error": str(error), "code": "job-launch-failed"})
        return {"id": identity}
    if isinstance(process.pid, int):
        core.write_json(folder / "launcher.json", {"pid": process.pid, "creation": _process_identity(process.pid)})
    return {"id": identity}


def status(core, identity, cancel=False):
    if not _valid_id(identity):
        raise core.SaveToolError("Invalid job identifier")
    folder = core.DATA / "jobs" / identity
    if not folder.exists():
        import storage
        pointer_folder = storage.POINTER.parent / "jobs" / identity
        if pointer_folder.exists():
            folder = pointer_folder
        for alias in core.registry().get("pathAliases", []):
            old_folder = Path(alias["from"]) / "jobs" / identity
            if old_folder.exists():
                folder = old_folder
                break
    state = core.read_json(folder / "status.json", {"id": identity, "state": "missing", "stage": "missing", "progress": 0})
    if cancel and state["state"] in ("queued", "running"):
        core.atomic_write(folder / "cancel", b"1")
    if state["state"] in ("complete", "missing"):
        return state
    heartbeat = core.read_json(folder / "heartbeat.json", {})
    owner = heartbeat or core.read_json(folder / "launcher.json", {})
    seen = heartbeat.get("heartbeat", state.get("heartbeat", 0))
    state["heartbeat"] = seen
    if state["state"] in ("queued", "running") and time.time() - seen < 30:
        return state
    if (published := core.read_json(folder / "published.json")) is not None:
        return state | {"state": "complete", "progress": 100, "result": published}
    request = core.read_json(folder / "request.json", {})
    operation = request.get("operation")
    args = request.get("args", {})
    if operation == "build_save_group" and args.get("game_id") and state.get("code") != "job-launch-failed":
        import save_groups
        if (result := save_groups.published_result(core, args["game_id"], identity)):
            return state | {"state": "complete", "progress": 100, "result": result}
    if operation in {"write_local_saves", "android_transfer", "android_deploy"} and args.get("game_id"):
        work = core.game_work(core.get_game(args["game_id"]))
        receipt = core.read_json(work / "transfers" / f"{identity}.json")
        if receipt:
            return state | {"state": "complete", "progress": 100, "result": receipt}
    if operation == "sync_upload" and args.get("game_id"):
        receipt = core.game_work(core.get_game(args["game_id"])) / "sync-uploads" / f"{identity}.json"
        if (result := core.read_json(receipt)) and (result.get("batches") or result.get("syncId")):
            if result.get("state") == "running":
                result = result | {"state": "partial", "error": "任务中断。 / Task interrupted.", "code": "job-interrupted"}
            return state | {"state": "complete", "progress": 100, "result": result | {"receiptPath": str(receipt)}}
    if state["state"] in ("failed", "cancelled"):
        return state
    current = _process_identity(owner.get("pid"))
    if current is False or current is not None and owner.get("creation") is not None and current != owner["creation"]:
        code = "job-publication-unknown" if operation in {"sync_upload", "sync_download", "android_deploy", "android_transfer", "write_local_saves"} else "job-interrupted"
        return state | {"state": "failed", "code": code, "error":
                        "任务已中断，请先检查传输结果。 / Task interrupted. Check the transfer result before trying again."
                        if code == "job-publication-unknown" else "后台任务已中断，可以重试。 / Background task interrupted. You can retry."}
    return state | {"state": "unconfirmed"}


def worker(core, folder):
    folder = Path(folder)
    request = core.read_json(folder / "request.json")
    state = {"id": folder.name, "state": "running", "stage": "waiting-for-lock", "progress": 0}
    stopped = threading.Event()
    pid = os.getpid()
    creation = _process_identity(pid)

    def pulse():
        while not stopped.is_set():
            try:
                core.write_json(folder / "heartbeat.json", {"pid": pid, "creation": creation, "heartbeat": time.time()})
            except OSError:
                pass
            stopped.wait(2)

    heartbeat = threading.Thread(target=pulse, daemon=True)
    heartbeat.start()
    core.write_json(folder / "status.json", {**state, "heartbeat": time.time()})
    last_write = 0
    def progress(stage, value):
        nonlocal last_write
        if (folder / "cancel").exists():
            raise InterruptedError("Cancelled")
        changed = stage != state.get("stage")
        state.update(stage=stage, progress=value)
        if changed or time.monotonic() - last_write >= .1:
            core.write_json(folder / "status.json", {**state, "heartbeat": time.time()})
            last_write = time.monotonic()
    try:
        import storage
        writable = storage.describe(core)["writable"]
        if not writable and request["operation"] != "migrate_data":
            raise core.SaveToolError("数据目录不可写，请选择可写目录。 / Choose a writable data directory.")
        lock = core.transaction_lock() if writable else contextlib.nullcontext()
        with lock:
            progress("starting", 1)
            if request["operation"] == "migrate_data":
                import storage
                result = storage.migrate(core, progress=progress, **request["args"])
            elif request["operation"] == "build_apk":
                from android_builder import build_apk
                result = build_apk(core, progress=progress, **request["args"])
            elif request["operation"].startswith("android_") and request["operation"] != "android_transfer":
                import android_devices
                import android_discovery
                operation = {"android_inventory": android_devices.inventory, "android_import": android_devices.import_device, "android_deploy": android_devices.deploy, "android_scan_apps": android_discovery.scan}[request["operation"]]
                args = request["args"]
                if request["operation"] == "android_deploy":
                    args = {**args, "job_id": folder.name}
                result = operation(core, progress=progress, **args)
            else:
                core.JOB_PROGRESS = progress
                args = request["args"]
                if request["operation"] in {"build_save_group", "sync_upload", "write_local_saves", "android_transfer"}:
                    args = {**args, "job_id": folder.name}
                result = getattr(core, request["operation"])(**args)
            core.write_json(folder / "published.json", result)
        state.update(state="complete", progress=100, result=result)
    except InterruptedError:
        state.update(state="cancelled")
    except Exception as error:
        if "result" in locals():
            # A completed operation remains successful even if its secondary receipt could not be written.
            state.update(state="complete", progress=100, result=result)
        else:
            state.update(state="failed", error=str(error), code=getattr(error, "code", "operation-failed"), details=getattr(error, "details", None))
    finally:
        stopped.set()
        heartbeat.join()
    core.write_json(folder / "status.json", state)
    # A migration switches the locator. Keep the final status reachable there too.
    destination = core.DATA / "jobs" / folder.name
    if destination.resolve() != folder.resolve():
        core.write_json(destination / "status.json", state)
