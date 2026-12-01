"""Ordinary Ren'Py slots and a static, non-executing story workbench."""
from __future__ import annotations

import io
import ast
import json
import math
from pathlib import Path
import pickle
import re
import time
import uuid
import zipfile


class DeferredReduction:
    """Preserve a game-defined reducer (including bound methods) without calling it."""
    def __init__(self, function, args):
        self.function, self.args, self.state = function, args, None

    def __setstate__(self, state):
        self.state = state

    def __reduce__(self):
        return self.function, self.args, self.state


def _state_preserving_factory(factory):
    """Keep BUILD's dictionary/slots envelope intact when re-emitting engine objects."""
    from decompiler import magic
    classes = {}

    def make(name, module):
        key = module, name
        if key in classes:
            return classes[key]
        base = factory(name, module)

        def setstate(self, state):
            setter = getattr(base, "__setstate__", None)
            if setter:
                setter(self, state)
            else:
                ordinary, slots = state if isinstance(state, tuple) else (state, None)
                if ordinary:
                    vars(self).update(ordinary)
                if slots:
                    vars(self).update(slots)
            vars(self)["_rps_original_state"] = state

        def getstate(self):
            values = {k: v for k, v in vars(self).items() if k != "_rps_original_state"}
            state = vars(self).get("_rps_original_state")
            if isinstance(state, dict):
                return values
            if (isinstance(state, tuple) and len(state) == 2
                    and all(part is None or isinstance(part, dict) for part in state)):
                ordinary, slots = state
                slotkeys = set(slots or ())
                regular = {k: v for k, v in values.items() if k not in slotkeys}
                slotvalues = {k: values[k] for k in slotkeys if k in values}
                if ordinary is None:
                    slotvalues.update(regular)
                    regular = None
                return regular, slotvalues if slots is not None else None
            # Custom engine states (e.g. PyCode and RevertableSet) are opaque.
            if state is not None:
                return state
            return values or None

        classes[key] = magic.FakeClassType(
            name, (base,), {"__setstate__": setstate, "__getstate__": getstate}, module=module)
        return classes[key]
    return make


def safe_loads(raw):
    from decompiler import magic
    from decompiler.renpycompat import CLASS_FACTORY, SPECIAL_CLASSES
    # Ren'Py stores pixel coordinates as a float subclass with NEWOBJ(value).
    # Keep its class identity and numeric value without importing engine code.
    def absolute_new(cls, value=0.0):
        if type(value) not in (int, float):
            raise ValueError("Invalid Ren'Py absolute coordinate")
        return float.__new__(cls, value)
    absolutes = {module: magic.FakeClassType("absolute", (float,), {"__new__": absolute_new}, module=module)
                 for module in ("renpy.display.core", "renpy.display.position")}
    def color_new(cls, components):
        if type(components) not in (tuple, list) or len(components) not in (3, 4) or any(type(v) not in (int, float) for v in components):
            raise ValueError("Invalid Ren'Py color")
        return tuple.__new__(cls, components)
    color = magic.FakeClassType("Color", (tuple,), {"__new__": color_new}, module="renpy.color")

    factory = _state_preserving_factory(CLASS_FACTORY)

    class SlotUnpickler(magic.SafeUnpickler):
        dispatch = magic.SafeUnpickler.dispatch.copy()

        def find_class(self, module, name):
            if module in absolutes and name == "absolute":
                return absolutes[module]
            if (module, name) == ("renpy.color", "Color"):
                return color
            return super().find_class(module, name)

        def load_reduce(self):
            args = self.stack.pop()
            fn = self.stack[-1]
            # Only audited inert data classes are constructed. No imported game code,
            # getattr, eval, copyreg extension, or arbitrary reducer is ever invoked.
            if isinstance(fn, type) and issubclass(fn, set) and fn.__module__ in ("renpy.revertable", "renpy.python"):
                value = fn()
                if args:
                    value.update(args[0])
                self.stack[-1] = value
            elif fn in absolutes.values() or fn is color or fn in SPECIAL_CLASSES or (isinstance(fn, magic.FakeClassType) and not args):
                self.stack[-1] = fn(*args)
            else:
                self.stack[-1] = DeferredReduction(fn, args)

        dispatch[pickle.REDUCE[0]] = load_reduce

    return SlotUnpickler(io.BytesIO(raw), factory, encoding="utf-8").load()


class Workbench:
    def __init__(self, core):
        self.c = core

    def slot_path(self, game, path):
        candidate = Path(path).resolve()
        allowed = [p.resolve() for loc in game["saveLocations"] for p in self.c.save_files(loc["path"])]
        if candidate not in allowed or candidate.suffix.lower() != ".save":
            raise self.c.SaveToolError("请选择这个游戏已导入的 .save 文件。")
        return candidate

    def read_slot(self, file):
        try:
            with zipfile.ZipFile(file) as archive:
                entries = archive.infolist()
                if len(entries) > 100 or len({x.filename for x in entries}) != len(entries) or sum(x.file_size for x in entries) > self.c.MAX_INFLATED:
                    raise self.c.SaveToolError("存档归档过大或包含重复项目。")
                parts = {x.filename: archive.read(x) for x in entries}
            roots, log = safe_loads(parts["log"])
            if not isinstance(roots, dict) or not isinstance(getattr(log, "log", None), list) or not log.log:
                raise ValueError("missing roots or rollback context")
            return roots, log, parts
        except self.c.SaveToolError:
            raise
        except Exception as error:
            raise self.c.SaveToolError("无法解析此剧情存档：" + str(error)[:160])

    def list_slots(self, game_id):
        game = self.c.get_game(game_id)
        self.c.scan_saves(game)
        slots = []
        for loc in game["saveLocations"]:
            for file in self.c.save_files(loc["path"]):
                if file.suffix.lower() != ".save":
                    continue
                entry = {"path": str(file), "name": file.name, "size": file.stat().st_size, "modified": file.stat().st_mtime, "metadata": {}, "error": ""}
                try:
                    with zipfile.ZipFile(file) as archive:
                        if archive.getinfo("json").file_size < 1024 * 1024:
                            entry["metadata"] = json.loads(archive.read("json"))
                except Exception:
                    entry["error"] = "不支持的存档格式"
                slots.append(entry)
        return sorted(slots, key=lambda x: x["modified"], reverse=True)

    def variables(self, roots):
        result, visited = [], set()

        def walk(value, path, name, depth, writable=True):
            if len(result) >= 12000:
                return
            if value is None or type(value) in (bool, int, float, str):
                if isinstance(value, str) and len(value) > 8192:
                    return
                if isinstance(value, float) and not math.isfinite(value):
                    return
                kind = "null" if value is None else {bool: "bool", int: "int", float: "float", str: "string"}[type(value)]
                category = "inventory" if re.search(r"item|invent|bag|potion|coin|gold|money|quantity|count|道具|金币", name, re.I) else "character" if re.search(r"hp|mp|health|level|exp|str|agi|int|aff|love|favor|stat|player|hero|atk|def|角色", name, re.I) else "other"
                result.append({"id": json.dumps(path, ensure_ascii=False, separators=(",", ":")), "path": path, "name": name, "type": kind, "value": value, "category": category, "editable": value is not None and writable and not (type(value) is int and abs(value) > 2**53 - 1)})
                return
            if depth >= 6 or id(value) in visited or isinstance(value, DeferredReduction):
                return
            visited.add(id(value))
            if isinstance(value, dict):
                children = [(k, v, "key") for k, v in value.items() if type(k) in (str, int) and not isinstance(k, bool)]
            elif isinstance(value, (list, tuple)):
                children = [(i, v, "index") for i, v in enumerate(value[:2000])]
            elif hasattr(value, "__dict__") and type(value).__module__.startswith("store"):
                children = [(k, v, "attr") for k, v in vars(value).items() if not k.startswith("_")]
            else:
                return
            for key, child, kind in children:
                if isinstance(key, str) and key.startswith("_"):
                    continue
                walk(child, path + [{"kind": kind, "value": key}], name + (f"[{key}]" if kind == "index" or type(key) is int else "." + key), depth + 1, writable and not isinstance(value, tuple))
            visited.remove(id(value))

        for key, value in sorted(roots.items()):
            if not isinstance(key, str) or not key.startswith("store.") or any(x.startswith("_") for x in key[6:].split(".")):
                continue
            walk(value, [{"kind": "root", "value": key}], key[6:], 0)
        return result

    def inspect_slot(self, game_id, path):
        file = self.slot_path(self.c.get_game(game_id), path)
        roots, log, parts = self.read_slot(file)
        current = getattr(log.log[-1].context, "current", None)
        return {"path": str(file), "sha256": self.c.digest(file), "metadata": json.loads(parts.get("json", b"{}")), "variables": self.variables(roots), "rollbackCount": len(log.log), "current": current if isinstance(current, str) else repr(current), "resumeKind": "label" if isinstance(current, str) else "statement", "signed": bool(parts.get("signatures", b"").strip()), "rootCount": len(roots)}

    def slot_history(self, game_id, path):
        game = self.c.get_game(game_id)
        _, log, _ = self.read_slot(self.slot_path(game, path))
        graph = self.story_graph(game_id)
        records = []
        for record in log.log:
            context = getattr(record, "context", None)
            current = getattr(context, "current", None)
            if isinstance(current, (str, tuple)):
                records.append(current)
        # Resolve only files referenced by the finite rollback log, never global persistent.
        seen = set()
        current_label = ""
        for position in records:
            if isinstance(position, str):
                label = next((n["id"] for n in graph["nodes"] if n["id"] == position), "")
            else:
                candidates = [n for n in graph["nodes"] if n["kind"] == "label" and n["source"].replace("\\", "/").removesuffix("c").endswith(str(position[0]).removeprefix("game/"))]
                label = ""
                for node in candidates:
                    if any(tuple(p["engineName"]) == position for p in self.story_positions(game_id, node["id"])):
                        label = node["id"]
                        break
            if label:
                seen.add(label)
                if position == records[-1]:
                    current_label = label
        return {"visited": sorted(seen), "currentLabel": current_label, "evidence": "slot-rollback", "complete": False}

    def node_preview(self, game_id, node_id, offset=0, limit=50, language="original"):
        from preview_translation import build_index, choose_language, parse_statement, source_identifiers, character_names
        game = self.c.get_game(game_id)
        graph = self.story_graph(game_id)
        node = next((n for n in graph["nodes"] if n["id"] == node_id), None)
        if not node:
            raise self.c.SaveToolError("Unknown story node")
        offset, limit = max(0, int(offset)), min(100, max(1, int(limit)))
        cache = self.c.game_work(game) / "preview-sources.json"
        data = self.c.read_json(cache, {})
        if data.get("analysisAt") != game.get("analysis", {}).get("analyzedAt"):
            texts, _, _ = self.c.collect_sources(game)
            data = {"analysisAt": game["analysis"]["analyzedAt"], "texts": dict(texts)}
            self.c.write_json(cache, data)
        lines = data["texts"].get(node["source"], "").splitlines()
        translation_file = self.c.game_work(game) / "preview-translations.json"
        translations = self.c.read_json(translation_file, {})
        if translations.get("analysisAt") != data["analysisAt"] or translations.get("format") != 2:
            translations = {"format": 2, "analysisAt": data["analysisAt"], "languages": build_index(data["texts"]), "characters": character_names(data["texts"])}
            self.c.write_json(translation_file, translations)
        languages = translations["languages"]
        chosen = choose_language(languages, language)
        dictionary = languages.get(chosen, {"dialogue": {}, "strings": {}})
        identifiers = source_identifiers(lines) if chosen else {}
        following = [n["line"] for n in graph["nodes"] if n["source"] == node["source"] and n["kind"] == "label" and n["line"] > node["line"]]
        end = min(following) - 1 if following else len(lines)
        label = node_id.split("::menu:")[0]
        positions = self.story_positions(game_id, label)
        by_line = {p["line"]: p["id"] for p in positions}
        entries = []
        for i in range(node["line"], end):
            text = lines[i].strip()
            if not text or text.startswith("#"):
                continue
            kind, speaker, content = "event", "", text
            say = parse_statement(text)
            if say:
                speaker, content, kind = say["speaker"], say["text"], say["kind"]
            elif text.startswith(("if ", "elif ", "else:", "menu", "jump ", "call ", "$ ", "return", "python")):
                kind = text.split()[0].rstrip(":")
            original, translated = str(content), False
            if say and chosen:
                block = dictionary["dialogue"].get(identifiers.get(i + 1, ""), [])
                # Multi-statement blocks cannot safely map to one original anchor.
                if len(block) == 1 and block[0]["text"]:
                    speaker, content, translated = block[0]["speaker"], block[0]["text"], True
                elif original in dictionary["strings"]:
                    content, translated = dictionary["strings"][original], True
            speaker = translations.get("characters", {}).get(speaker, speaker)
            speaker = dictionary["strings"].get(speaker, speaker)
            entries.append({"line": i + 1, "kind": kind, "speaker": speaker, "text": str(content)[:4000], "original": original[:4000], "translated": translated, "anchor": by_line.get(i + 1, "")})
        return {"node": node_id, "language": chosen or "original", "languages": list(languages), "entries": entries[offset:offset + limit], "total": len(entries), "next": offset + limit if offset + limit < len(entries) else None}

    def apply_edits(self, roots, edits):
        allowed = {v["id"]: v for v in self.variables(roots) if v["editable"]}
        if not isinstance(edits, list) or len(edits) > 1000:
            raise self.c.SaveToolError("单次最多修改 1000 个字段。")
        for edit in edits:
            entry = allowed.get(edit.get("id"))
            if not entry:
                raise self.c.SaveToolError("变量路径不存在或不能编辑，请重新读取存档。")
            value = edit.get("value")
            expected = {"bool": bool, "int": int, "float": (int, float), "string": str}[entry["type"]]
            if not isinstance(value, expected) or (type(value) is bool and entry["type"] != "bool") or (isinstance(value, float) and not math.isfinite(value)) or (isinstance(value, str) and len(value) > 8192) or (isinstance(value, (int, float)) and abs(value) > 2**53 - 1):
                raise self.c.SaveToolError("数值类型或范围不匹配，请保留原字段类型。")
            if entry["type"] == "float":
                value = float(value)
            parent = roots
            for segment in entry["path"][:-1]:
                parent = vars(parent)[segment["value"]] if segment["kind"] == "attr" else parent[segment["value"]]
            last = entry["path"][-1]
            if isinstance(parent, tuple):
                raise self.c.SaveToolError("元组中的值不可直接编辑。")
            if last["kind"] == "attr":
                vars(parent)[last["value"]] = value
            else:
                parent[last["value"]] = value

    def story_path(self, game):
        return self.c.game_work(game) / "story.json"

    def story_graph(self, game_id, force=False):
        game = self.c.get_game(game_id)
        file = self.story_path(game)
        cached = self.c.read_json(file)
        if cached and cached.get("format") == 3 and cached.get("analysisAt") == game.get("analysis", {}).get("analyzedAt") and not force:
            return cached
        texts, warnings, _ = self.c.collect_sources(game)
        nodes, edges, known = [], [], set()
        for filename, text in texts:
            lines = text.splitlines()
            labels, scope = [], ""
            for i, line in enumerate(lines):
                match = re.match(r"^(\s*)label\s+([\w.]+)(?:\([^\n]*\))?\s*:", line)
                if match:
                    if not match[2].startswith("."):
                        scope = match[2]
                    labels.append((i, match, scope + match[2] if match[2].startswith(".") else match[2], scope))
            for n, (start, match, name, scope) in enumerate(labels):
                if name in known:
                    continue
                known.add(name)
                end = labels[n + 1][0] if n + 1 < len(labels) else len(lines)
                for i in range(start + 1, end):
                    # A nested label continues into its enclosing script after its
                    # own block. Dedenting alone must not erase that continuation.
                    if re.match(r"^(?:init\b|screen\b|transform\b|image\b|define\b|default\b|style\b|translate\b|python early\b)", lines[i]):
                        end = i
                        break
                node = {"id": name, "kind": "label", "label": name, "source": filename, "line": start + 1, "target": name, "parameters": bool(re.search(r"label\s+[\w.]+\(", lines[start])), "assignments": [], "dynamic": False}
                nodes.append(node)
                guards, menu, menu_indent = [], None, 0
                for index in range(start + 1, end):
                    raw = lines[index]
                    stripped, indent = raw.strip(), len(raw) - len(raw.lstrip())
                    if not stripped or stripped.startswith("#"):
                        continue
                    guards = [(d, g) for d, g in guards if d < indent]
                    cond = re.match(r"(?:if|elif)\s+(.+):$", stripped)
                    option = re.match(r'([\'\"])(.*?)\1(?:\s+if\s+(.+))?:$', stripped)
                    if cond:
                        guards.append((indent, cond[1][:240]))
                    elif option:
                        guards.append((indent, option[2][:100] + ((" if " + option[3]) if option[3] else "")))
                    elif stripped.startswith("else:"):
                        guards.append((indent, "else"))
                    if re.match(r"menu(?:\s+\w+)?\s*:", stripped):
                        menu = f"{name}::menu:{index + 1}"
                        menu_indent = indent
                        nodes.append({"id": menu, "kind": "menu", "label": "menu", "source": filename, "line": index + 1, "target": "", "parameters": False, "assignments": [], "dynamic": False})
                        edges.append({"source": name, "target": menu, "kind": "menu", "condition": " / ".join(g for _, g in guards)})
                    elif menu and indent <= menu_indent:
                        menu = None
                    jump = re.match(r"(jump|call)\s+(?:expression\s+)?([^\s:(]+)", stripped)
                    if jump:
                        if "expression" in stripped.split()[:2] or not re.fullmatch(r"[\w.]+", jump[2]):
                            node["dynamic"] = True
                        else:
                            destination = scope + jump[2] if jump[2].startswith(".") else jump[2]
                            edges.append({"source": menu or name, "target": destination, "kind": jump[1], "condition": " / ".join(g for _, g in guards)[:300]})
                    assign = re.match(r"(?:\$\s*|default\s+)([\w.\[\]'\"]+)\s*([+\-*/]?=)\s*(.+)", stripped)
                    if assign and len(node["assignments"]) < 40:
                        node["assignments"].append({"variable": assign[1], "operation": assign[2], "expression": assign[3][:160], "line": index + 1})
                body = [l for l in lines[start + 1:end] if l.strip() and not l.lstrip().startswith("#")]
                if n + 1 < len(labels) and body:
                    tail = body[-1]
                    if not re.match(r"\s*(return|jump)\b", tail) and len(tail) - len(tail.lstrip()) == len(match[1]) + 4:
                        edges.append({"source": name, "target": labels[n + 1][2], "kind": "next", "condition": ""})
        ids = {node["id"] for node in nodes}
        unresolved = sum(1 for edge in edges if edge["target"] not in ids)
        edges = [dict(edge, id=f"e{i}") for i, edge in enumerate(edges) if edge["target"] in ids]
        result = {"format": 3, "nodes": nodes, "edges": edges, "warnings": warnings, "unresolved": unresolved, "analysisAt": game.get("analysis", {}).get("analyzedAt"), "parsedAt": self.c.now()}
        self.c.write_json(file, result)
        return result

    def get_workspace(self, game_id):
        return self.c.read_json(self.c.game_work(self.c.get_game(game_id)) / "workspace.json", {"positions": {}, "points": [], "links": []})

    def story_positions(self, game_id, label):
        """Resolve engine-generated statement identifiers from the real compiled AST."""
        game = self.c.get_game(game_id)
        node = next((n for n in self.story_graph(game_id)["nodes"] if n["id"] == label and n["kind"] == "label"), None)
        if not node:
            raise self.c.SaveToolError("未找到此剧情标签。")
        cache = self.c.game_work(game) / "positions" / (self.c.hashlib.sha256(label.encode()).hexdigest()[:24] + ".json")
        old = self.c.read_json(cache)
        stamp = game.get("analysis", {}).get("analyzedAt")
        if old and old.get("format") == 2 and old.get("analysisAt") == stamp:
            return old["positions"]
        root = self.c.game_work(game) / "extracted" if game["platform"] == "android" else Path(game["gameDir"])
        source = node["source"]
        compiled = source if source.endswith((".rpyc", ".rpymc")) else source + "c"
        candidate = self.c.safe_child(root, compiled)
        raw = candidate.read_bytes() if candidate.is_file() else None
        if raw is None:
            for archive in root.rglob("*.rpa"):
                for name, data in self.c.rpa_scripts(archive):
                    if name == compiled:
                        raw = data
                        break
                if raw:
                    break
        positions = []
        if raw:
            import unrpyc
            ast_cache = getattr(self, "_ast_cache", {})
            cache_key = (game_id, stamp, compiled)
            if cache_key not in ast_cache:
                ast_cache[cache_key] = unrpyc.read_ast_from_file(io.BytesIO(raw), unrpyc.Context())
                self._ast_cache = ast_cache
            statements = ast_cache[cache_key]
            seen = set()
            def walk(value, descend_labels=True):
                if id(value) in seen:
                    return
                seen.add(id(value))
                if isinstance(value, (tuple, list)):
                    for child in value:
                        yield from walk(child, descend_labels)
                elif type(value).__module__ == "renpy.ast":
                    if type(value).__name__ == "Label" and not descend_labels:
                        return
                    yield value
                    for key, child in vars(value).items():
                        if key in ("block", "entries", "items"):
                            yield from walk(child, descend_labels)
            found = next((s for s in walk(statements) if type(s).__name__ == "Label" and vars(s).get("_name", vars(s).get("name")) == label), None)
            if found:
                seen.clear()
                for statement in walk(found.block, False):
                    if type(statement).__name__ in ("Label", "Init", "Translate", "EndTranslate"):
                        continue
                    state = vars(statement)
                    engine_name = state.get("_name", state.get("name"))
                    if not isinstance(engine_name, tuple) and "name_version" in state and "name_serial" in state:
                        engine_name = (state["filename"], state["name_version"], state["name_serial"])
                    if not isinstance(engine_name, tuple) or len(engine_name) != 3 or not isinstance(engine_name[0], str) or not all(type(x) is int for x in engine_name[1:]):
                        continue
                    token = "@stmt:" + self.c.hashlib.sha256(json.dumps(engine_name).encode()).hexdigest()[:24]
                    positions.append({"id": token, "kind": type(statement).__name__, "line": state.get("linenumber", 0), "source": state.get("filename", source), "engineName": list(engine_name), "label": label})
                    if len(positions) >= 2000:
                        break
        self.c.write_json(cache, {"format": 2, "analysisAt": stamp, "positions": positions})
        return positions

    def save_workspace(self, game_id, workspace):
        if not isinstance(workspace, dict) or len(json.dumps(workspace)) > 2 * 1024 * 1024:
            raise self.c.SaveToolError("节点工作区数据过大。")
        # Stored as data only; targets and edits are revalidated when generating a slot.
        clean = {k: workspace.get(k, {} if k in ("positions", "allPositions") else []) for k in ("positions", "allPositions", "points", "links")}
        self.c.write_json(self.c.game_work(self.c.get_game(game_id)) / "workspace.json", clean)
        return clean

    def story_position(self, game_id, target):
        game = self.c.get_game(game_id)
        for cache in (self.c.game_work(game) / "positions").glob("*.json"):
            saved = self.c.read_json(cache, {})
            if saved.get("format") == 2 and saved.get("analysisAt") == game.get("analysis", {}).get("analyzedAt"):
                position = next((p for p in saved.get("positions", []) if p["id"] == target), None)
                if position:
                    return position
        return None

    def build_slot(self, game_id, path, sha256, edits=None, target="", slot="", description="", acknowledge=False, editor_key=False):
        return self._build_slot(game_id, path, sha256, edits, target, slot, description, acknowledge, editor_key)

    def _build_slot(self, game_id, path, sha256, edits=None, target="", slot="", description="", acknowledge=False, editor_key=False, *, stage=None):
        game = self.c.get_game(game_id)
        file = Path(path).resolve() if stage else self.slot_path(game, path)
        if self.c.digest(file) != sha256:
            raise self.c.SaveToolError("原存档已发生变化，请重新读取后生成。")
        if not acknowledge:
            raise self.c.SaveToolError("请确认新存档将重置回退记录，且已退出游戏。")
        roots, log, parts = self.read_slot(file)
        self.apply_edits(roots, edits or [])
        engine_target = target
        if target:
            graph = self.story_graph(game_id)
            label = target
            if target.startswith("@stmt:"):
                position = self.story_position(game_id, target)
                if not position:
                    raise self.c.SaveToolError("语句位置已失效，请重新选择。")
                label, engine_target = position["label"], tuple(position["engineName"])
            node = next((n for n in graph["nodes"] if n["id"] == label and n["kind"] == "label"), None)
            if not node or label.startswith("_") or label in ("start", "splashscreen", "main_menu") or node["parameters"]:
                raise self.c.SaveToolError("此节点不能作为跳转位置：请选择无参数的普通剧情标签。")
        # A load itself performs rollback. Keep exactly one valid context entry but
        # remove its value deltas so the edited roots survive that load rollback.
        record = log.log[-1]
        if not hasattr(record, "context") or not getattr(record.context, "current", None):
            raise self.c.SaveToolError("存档缺少可恢复的执行位置。")
        record.objects, record.stores, record.delta_ebc = [], {}, {}
        record.random, record.forward = [], None
        record.checkpoint, record.hard_checkpoint = True, True
        record.retain_after_load, record.purged = False, False
        if target:
            record.context.current = engine_target
            for name in ("return_stack", "call_location_stack", "abnormal_stack"):
                if hasattr(record.context, name):
                    setattr(record.context, name, [])
            if hasattr(record.context, "dynamic_stack"):
                stack = record.context.dynamic_stack
                while len(stack) > 2:
                    previous = stack.pop()
                    previous.update(stack[-1])
                    stack[-1] = previous
                while len(stack) < 2:
                    stack.append({})
            if hasattr(record.context, "abnormal"):
                record.context.abnormal = True
        log.log, log.current, log.forward = [record], record, []
        if hasattr(log, "identifier_cache"):
            log.identifier_cache = None
        raw = self.c.persistent_dumps((roots, log))
        # Reuse the Ren'Py signature implementation, removing its zlib envelope.
        signed = self.c.sign_persistent(raw, parts.get("signatures", b""), file.parent / "security_keys.txt", editor_key=editor_key)
        _, signature = self.c.bounded_decompress(signed)
        parts["log"], parts["signatures"] = raw, signature
        meta = json.loads(parts.get("json", b"{}"))
        meta["_save_name"] = (description or "Ren'Py 存档工具")[:120]
        meta["_ctime"] = time.time()
        meta["save_builder"] = {"source": file.name, "target": target, "fields": len(edits or []), "rollbackReset": True}
        parts["json"] = json.dumps(meta, ensure_ascii=False).encode("utf-8")
        parts["extra_info"] = meta["_save_name"].encode("utf-8")
        # Preserve the engine suffix so the new slot is visible in the game's UI.
        suffix = "-" + file.stem.rsplit("-", 1)[-1] if "-" in file.stem else ""
        if not slot:
            for page in range(9, 100):
                for pos in range(1, 7):
                    candidate = f"{page}-{pos}{suffix}.save"
                    if not (file.parent / candidate).exists():
                        slot = candidate
                        break
                if slot:
                    break
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.save", slot):
            raise self.c.SaveToolError("新槽位名仅支持字母、数字、连字符、下划线和 .save。")
        output = (stage or file.parent) / slot
        if output.exists():
            raise self.c.SaveToolError("此槽位已存在，请使用新的槽位名。")
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, value in parts.items():
                archive.writestr(name, value)
        # Validate our own output before any write; don't execute it to validate.
        checked_roots, checked_log = safe_loads(raw)
        if len(checked_roots) != len(roots) or len(checked_log.log) != 1:
            raise self.c.SaveToolError("生成后的存档校验失败。")
        backup = None if stage else self.c.backup_game(game_id, "构建前 · 自动快照")
        if self.c.digest(file) != sha256:
            raise self.c.SaveToolError("备份期间原存档发生变化，请退出游戏后重试。")
        self.c.atomic_write(output, stream.getvalue())
        if game["platform"] == "android":
            map_file = self.c.game_work(game) / "device-map.json"
            mapping = self.c.read_json(map_file)
            if mapping and file.is_relative_to((self.c.game_work(game) / "device-saves").resolve()):
                relative = file.relative_to((self.c.game_work(game) / "device-saves").resolve()).as_posix()
                source = next((e for e in mapping["files"] if e["local"] == relative), None)
                if source:
                    mapping["files"].append({"remote": str(Path(source["remote"]).parent).replace("\\", "/") + "/" + slot, "private": source["private"], "name": slot, "local": output.relative_to((self.c.game_work(game) / "device-saves").resolve()).as_posix(), "generated": True})
                    self.c.write_json(map_file, mapping)
        receipt = {"path": str(output), "source": str(file), "sourceHash": sha256, "target": target, "fields": len(edits or []), "backup": backup, "createdAt": self.c.now(),
                   "signing": "editor" if editor_key else "local",
                   "trustConfirmation": "in-game" if editor_key else "unverified",
                   "warnings": ["label-entry-reexecutes-statements"] if isinstance(record.context.current, str) else []}
        if not stage:
            game = self.c.get_game(game_id)
            self.c.scan_saves(game)
            self.c.put_game(game)
            self.c.write_json(self.c.game_work(game) / "builds" / (uuid.uuid4().hex + ".json"), receipt)
        return receipt

    def _blank_roots(self, game):
        """Create only literal store defaults. Expressions are left to the game."""
        roots = {}
        texts, _, _ = self.c.collect_sources(game)
        for _, text in texts:
            for match in re.finditer(r"^\s*default\s+([A-Za-z_]\w*)\s*=\s*(.+?)\s*$", text, re.M):
                name, expression = match.group(1), match.group(2).strip()
                if name.startswith("_") or name.startswith("persistent."):
                    continue
                try:
                    value = ast.literal_eval(expression)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(value, (bool, int, float, str, dict, list, tuple)) or value is None:
                    roots["store." + name] = value
        return roots

    def create_blank_slot(self, game_id, label="", slot="", description=""):
        """Create a new slot through the reviewed editor pipeline.

        A real Ren'Py save carries version-specific rollback fields. Hand-building
        that record produced a slot that loaded to an AttributeError, so this path
        now requires a source save and delegates to build_slot unchanged.
        """
        game = self.c.get_game(game_id)
        source = None
        for location in game.get("saveLocations", []):
            for existing in self.c.save_files(location["path"]):
                if existing.suffix.lower() != ".save":
                    continue
                try:
                    self.read_slot(existing)
                    source = existing
                    break
                except Exception:
                    continue
            if source:
                break
        if not source:
            raise self.c.SaveToolError(
                "没有基础存档；请使用引擎初始化并确认运行游戏脚本。 / "
                "No base save; use real-engine initialization with explicit script execution consent."
            )
        receipt = self.build_slot(game_id, str(source), self.c.digest(source), edits=[], target="", slot=slot, description=description, acknowledge=True)
        receipt.update({"blank": False, "pipeline": "editor", "source": str(source)})
        return receipt
