"""Explicit Ren'Py Sync transfers. Never executes a downloaded save.

Protocol reference: Ren'Py common/00sync.rpy and renpy/encryption.pyx.
The transport encrypts files; it does not replace the engine's save signature.
"""
import hashlib
import io
from pathlib import Path
import re
import secrets
import uuid
import urllib.error
import urllib.request
import zipfile

import sync_crypto

SERVER = "https://sync.renpy.org"
LIMIT = 10 * 1024 * 1024
DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def normalize_id(value):
    value = str(value).strip().upper().replace("-", "")
    if not re.fullmatch(r"[0-9A-Z]{10}", value):
        raise ValueError("同步码应为 XXXXX-XXXXX。 / Expected XXXXX-XXXXX.")
    return value[:5] + "-" + value[5:]


def derive(sync_id, save_directory):
    hashed = (normalize_id(sync_id) + save_directory).encode("utf-8")
    for _ in range(10000):
        hashed = hashlib.sha256(hashed).digest()
    key = hashed
    for _ in range(10000):
        hashed = hashlib.sha256(hashed).digest()
    return key, hashed.hex()


def game_hash(save_directory):
    value = save_directory.encode("utf-8")
    for _ in range(10000):
        value = hashlib.sha256(value).digest()
    return value.hex()


def request(method, digest, content=None, game=""):
    # The destination is fixed. A game script never chooses a network endpoint.
    url = SERVER + "/api/sync/v1/" + digest
    if game:
        url += "?game=" + game
    req = urllib.request.Request(url, data=content, method=method,
                                 headers={"Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = response.read(LIMIT + 1024 * 1024 + 1)
            if len(data) > LIMIT + 1024 * 1024:
                raise ValueError("Sync response exceeds size limit")
            return data
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError("同步码不存在或已过期。 / Sync not found or expired.") from error
        raise ValueError(f"Ren'Py Sync HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise ValueError("无法连接 Ren'Py Sync。 / Could not connect to Ren'Py Sync.") from error


def _directory(core, game):
    support = game.get("analysis", {}).get("syncSupport", {})
    if support.get("reason") == "custom-or-dynamic-server":
        raise core.SaveToolError("游戏使用自定义或动态 Sync 服务器，当前仅支持官方服务器；请使用存档包或 ADB。 / Custom or dynamic Sync servers are not supported. Use a save package or ADB.")
    value = game.get("saveDirectory")
    if not isinstance(value, str) or not value:
        raise core.SaveToolError("缺少游戏 save_directory，不能确定同步密钥。 / Game save_directory is unknown.")
    return value


def upload(core, game_id, paths, acknowledge=False, progress=lambda *a: None,
           persistent_path="", acknowledge_persistent=False, batch=False, job_id=""):
    if job_id:
        from jobs import _valid_id
        if not _valid_id(job_id):
            raise core.SaveToolError("Invalid job identifier", code="job-invalid")
    if batch:
        return upload_batch(core, game_id, paths, acknowledge, progress, persistent_path, acknowledge_persistent, job_id)
    if not acknowledge:
        raise core.SaveToolError("请确认将所选存档上传到 Ren'Py 官方同步服务器。 / Confirm upload to the Ren'Py Sync server.")
    game = core.get_game(game_id)
    directory = _directory(core, game)
    if (not paths and not persistent_path) or len(paths) > 100:
        raise core.SaveToolError("请选择槽位或画廊记录，最多 100 个槽位。 / Select saves or gallery data, up to 100 slots.", code="sync-slot-limit")
    files, names, total = [], set(), len(directory.encode())
    if persistent_path:
        if not acknowledge_persistent:
            raise core.SaveToolError("请确认同步画廊及全局记录，游戏将按字段时间合并。 / Confirm gallery and global data sync; the game merges fields by timestamp.")
        from save_manager import resolve_file
        persistent = resolve_file(core, game, persistent_path)
        if persistent.name != "persistent":
            raise core.SaveToolError("请选择此游戏的 persistent。 / Select this game's persistent file.")
        raw = persistent.read_bytes()
        if len(raw) + total > LIMIT:
            raise core.SaveToolError("所选存档超过本次 Sync 的 10 MiB 容量，请减少选择或分批传输。 / Over the 10 MiB Sync budget; select fewer files or transfer in batches.", code="sync-size-limit")
        # Validate only the envelope. Transport never executes/unpickles it.
        core.bounded_decompress(raw)
        files.append(("persistent", raw))
        total += len(raw)
    for path in paths:
        file = core.workbench.slot_path(game, path)
        name = file.name
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", name) or name in names:
            raise core.SaveToolError("槽位名称无效或重复。 / Invalid or duplicate slot name.")
        raw = file.read_bytes()
        total += len(raw)
        if total > LIMIT:
            raise core.SaveToolError("所选存档超过本次 Sync 的 10 MiB 容量，请减少选择或分批传输。 / Over the 10 MiB Sync budget; select fewer files or transfer in batches.", code="sync-size-limit")
        core.workbench.read_slot(io.BytesIO(raw))
        files.append((name, raw))
        names.add(name)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("save_directory", directory)
        for name, raw in files:
            archive.writestr(name, raw)
    code = "".join(secrets.choice(DIGITS) for _ in range(10))
    code = normalize_id(code)
    key, hashed = derive(code, directory)
    progress("sync-encrypt", 5)
    encrypted = sync_crypto.encrypt(output.getvalue(), key, progress=lambda _, p: progress("sync-encrypt", 5 + p * .75))
    progress("sync-upload", 85)
    request("PUT", hashed, encrypted, game_hash(directory))
    # No cancellation checkpoint after PUT: once accepted, report its usable code.
    result = {"syncId": code, "slots": sorted(names), "persistentIncluded": bool(persistent_path), "server": SERVER,
              "expiresInSeconds": 3600, "signature": "preserved", "runtime": "unverified"}
    if job_id:
        receipt = core.game_work(game) / "sync-uploads" / f"{job_id}.json"
        result.update(receiptPath=str(receipt), createdAt=core.now())
        try:
            core.write_json(receipt, result)
        except OSError:
            # The worker can still record the accepted code in its generic result.
            pass
    return result


def upload_batch(core, game_id, paths, acknowledge=False, progress=lambda *a: None,
                 persistent_path="", acknowledge_persistent=False, job_id=""):
    """Validate the full selection before uploading; retain every accepted code."""
    from save_manager import resolve_file
    if not acknowledge:
        raise core.SaveToolError("请确认上传至 Ren'Py Sync。 / Confirm Sync upload.", code="confirmation-required")
    game = core.get_game(game_id)
    directory_size = len(_directory(core, game).encode("utf-8"))
    if not isinstance(paths, list) or len(paths) > 2000 or not paths and not persistent_path:
        raise core.SaveToolError("请选择 1–2000 个槽位或画廊记录。 / Select 1–2000 slots or gallery data.")
    if persistent_path and not acknowledge_persistent:
        raise core.SaveToolError("请确认发送画廊及全局记录。 / Confirm gallery sync.", code="confirmation-required")
    batches = [{"paths": [], "persistentPath": persistent_path, "bytes": directory_size}]
    sources, names = {}, set()
    inputs = ([persistent_path] if persistent_path else []) + paths
    for index, raw_path in enumerate(inputs):
        progress("sync-batch-validate", index / len(inputs) * 10)
        global_file = bool(persistent_path and index == 0)
        file = resolve_file(core, game, raw_path) if global_file else core.workbench.slot_path(game, raw_path)
        if (global_file and file.name != "persistent" or
                not global_file and (not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", file.name) or file.name in names)):
            raise core.SaveToolError("槽位名称无效或重复，请保留一个来源。 / Invalid or duplicate slot names.", code="sync-slot-name")
        size = file.stat().st_size
        if size + directory_size > LIMIT:
            raise core.SaveToolError(f"单个文件超出 10 MiB，无法拆分：{file.name}。请使用存档包或 ADB。 / File exceeds 10 MiB; use a save package or ADB: {file.name}",
                                    code="sync-file-too-large")
        raw = file.read_bytes()
        if len(raw) != size:
            raise core.SaveToolError("来源已变化，请刷新。 / Source changed.", code="save-changed")
        if global_file:
            core.bounded_decompress(raw)
        else:
            core.workbench.read_slot(io.BytesIO(raw))
            names.add(file.name)
        sources[str(file)] = hashlib.sha256(raw).hexdigest()
        current = batches[-1]
        if not global_file and (current["bytes"] + size > LIMIT or len(current["paths"]) >= 100):
            current = {"paths": [], "persistentPath": "", "bytes": directory_size}
            batches.append(current)
        if not global_file:
            current["paths"].append(str(file))
        else:
            current["persistentPath"] = str(file)
        current["bytes"] += size
    receipt = {"id": job_id or uuid.uuid4().hex, "createdAt": core.now(), "state": "running", "batches": [],
               "totalBatches": len(batches), "remainingPaths": list(paths), "error": "", "code": ""}
    receipt_path = core.game_work(game) / "sync-uploads" / (receipt["id"] + ".json")
    core.write_json(receipt_path, receipt)
    try:
        for index, planned in enumerate(batches):
            progress(f"sync-batch-{index + 1}/{len(batches)}", 10 + index / len(batches) * 90)
            for path in planned["paths"] + ([planned["persistentPath"]] if planned["persistentPath"] else []):
                if core.digest(Path(path)) != sources[path]:
                    raise core.SaveToolError("来源已变化，未上传剩余批次。 / Source changed; remaining batches were not uploaded.", code="save-changed")
            result = upload(core, game_id, planned["paths"], True,
                            progress=lambda stage, value: progress(f"{index + 1}/{len(batches)} · {stage}",
                                                                  10 + (index + value / 100) / len(batches) * 90),
                            persistent_path=planned["persistentPath"], acknowledge_persistent=acknowledge_persistent)
            receipt["batches"].append({**result, "index": index + 1, "createdAt": core.now(), "paths": planned["paths"]})
            receipt["remainingPaths"] = [p for group in batches[index + 1:] for p in group["paths"]]
            core.write_json(receipt_path, receipt)
        receipt["state"] = "complete"
    except InterruptedError:
        receipt["state"] = "cancelled"
        receipt["error"] = "已取消；已上传的同步码仍可使用。 / Cancelled; accepted codes remain usable."
    except Exception as error:
        receipt.update(state="partial" if receipt["batches"] else "failed", error=str(error),
                       code=getattr(error, "code", "sync-upload-failed"))
    # Persist the codes before returning, including on cancellation or later failure.
    core.write_json(receipt_path, receipt)
    return {**receipt, "receiptPath": str(receipt_path)}


def download(core, game_id, sync_id, acknowledge=False, overwrite=False, progress=lambda *a: None):
    if not acknowledge:
        raise core.SaveToolError("只导入你自己生成或信任来源的同步码。 / Confirm that you trust the source of this sync.")
    game = core.get_game(game_id)
    directory = _directory(core, game)
    key, hashed = derive(sync_id, directory)
    progress("sync-download", 5)
    content = request("GET", hashed)
    progress("sync-decrypt", 15)
    try:
        plain = sync_crypto.decrypt(content, key, progress=lambda _, p: progress("sync-decrypt", 15 + p * .6))
    except ValueError as error:
        raise core.SaveToolError("同步内容认证失败，可能属于其他游戏或同步码有误。 / Sync authentication failed.") from error
    payload = []
    with zipfile.ZipFile(io.BytesIO(plain)) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        if len(entries) > 150 or len(set(names)) != len(names) or sum(e.file_size for e in entries) > LIMIT:
            raise core.SaveToolError("同步归档大小或项目数量异常。 / Invalid sync archive size or entries.")
        if "save_directory" not in names or archive.read("save_directory").decode("utf-8") != directory:
            raise core.SaveToolError("同步属于其他游戏。 / Sync belongs to another game.")
        for entry in entries:
            name = entry.filename
            if name == "save_directory":
                continue
            if name != "persistent" and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", name):
                raise core.SaveToolError("同步包含不支持的文件名。 / Unsupported file in sync.")
            raw = archive.read(entry)
            if name.endswith(".save"):
                core.workbench.read_slot(io.BytesIO(raw))
            else:
                # Validate the envelope only. Do not unpickle downloaded persistent.
                core.bounded_decompress(raw)
            payload.append((name, raw))
    target = core.game_work(game) / "device-saves"
    skipped, pending = [], []
    for name, raw in payload:
        if (target / name).exists() and not overwrite:
            skipped.append({"name": name, "reason": "slot exists"})
        else:
            pending.append((name, raw))
    progress("sync-validate", 80)
    backup = core.backup_game(game_id, "Sync 导入前 · 自动快照")
    progress("sync-commit", 95)
    # Cancellation ends before commit; stage validation is complete for all files.
    originals = {name: (target / name).read_bytes() if (target / name).exists() else None for name, _ in pending}
    committed = []
    try:
        for name, raw in pending:
            core.atomic_write(target / name, raw)
            committed.append(name)
    except BaseException:
        for name in reversed(committed):
            if originals[name] is None:
                (target / name).unlink(missing_ok=True)
            else:
                core.atomic_write(target / name, originals[name])
        raise
    game['knownSaveRoots'] = list(dict.fromkeys(game.get('knownSaveRoots', []) + [str(target)]))
    core.scan_saves(game)
    core.put_game(game)
    return {"imported": [str(target / name) for name, _ in pending], "skipped": skipped,
            "backup": backup, "runtime": "unverified", "signature": "preserved"}
