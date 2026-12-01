"""Static slot layout discovery and common collision-safe allocation."""
from pathlib import Path
import re


def detect(texts):
    """Extract static layout once, alongside the normal game analysis."""
    texts = [(source, text) for source, text in texts if not source.replace("\\", "/").startswith("renpy/")]
    settings, origin = {}, ""
    joined = "\n".join(text for _, text in texts)
    for source, text in texts:
        for key in ("file_slot_cols", "file_slot_rows"):
            match = re.search(r"^\s*(?:define|default)\s+(?:-?\d+\s+)?gui\." + key + r"\s*=\s*(\d+)\s*(?:#.*)?$", text, re.M)
            if match and 1 <= int(match[1]) <= 12:
                settings[key] = int(match[1])
                origin = source
    standard = bool(re.search(r"\bFile(?:Save|Action|SlotName)\s*\(\s*(?:slot|i|index|\d+)\b", joined))
    return {"count": settings.get("file_slot_cols", 0) * settings.get("file_slot_rows", 0),
            "columns": settings.get("file_slot_cols", 3), "source": origin, "standard": standard}


def layout(core, game_id):
    game = core.get_game(game_id)
    detected = game.get("analysis", {}).get("slotLayout")
    if detected is None:
        # Older analyses may have the decompiled texts from the node preview.
        # Persist just this small derived result until the next game analysis.
        stamp = game.get("analysis", {}).get("analyzedAt")
        cache_file = core.game_work(game) / "slot-layout.json"
        cache = core.read_json(cache_file, {})
        if stamp and cache.get("analysisAt") == stamp and cache.get("format") == 1:
            detected = cache["layout"]
        else:
            preview = core.read_json(core.game_work(game) / "preview-sources.json", {})
            if stamp and preview.get("analysisAt") == stamp and isinstance(preview.get("texts"), dict):
                texts = list(preview["texts"].items())
            else:
                texts, _, _ = core.collect_sources(game)
            detected = detect(texts)
            if stamp:
                core.write_json(cache_file, {"format": 1, "analysisAt": stamp, "layout": detected})
    slots = core.workbench.list_slots(game_id)
    suffixes, occupied = set(), []
    for item in slots:
        match = re.fullmatch(r"(\d+)-(\d+)(-[A-Za-z0-9_]+)?\.save", item["name"])
        if match:
            suffixes.add(match[3] or "")
            occupied.append({"page": int(match[1]), "position": int(match[2]), "name": item["name"],
                             "title": item.get("metadata", {}).get("_save_name", "")})
    count = detected["count"]
    confirmed = game.get("slotLayout", {}).get("count", 0)
    # Standard Ren'Py screens use a numeric FileSave/slot action and gui grid.
    return {"count": count or confirmed, "columns": detected["columns"],
            "source": detected["source"] if count else "user" if confirmed else "unknown",
            "naming": "standard" if detected["standard"] or occupied else "unknown",
            "suffix": next(iter(suffixes)) if len(suffixes) == 1 else None,
            "occupied": occupied, "needsConfirmation": not bool(count or confirmed)}


def confirm(core, game_id, count):
    if type(count) is not int or not 1 <= count <= 24:
        raise core.SaveToolError("请选择每页 1–24 个槽位。 / Choose 1–24 slots per page.")
    game = core.get_game(game_id)
    game["slotLayout"] = {"count": count}
    core.put_game(game)
    return layout(core, game_id)


def allocate(core, game_id, source="", page=None, position=None, suffix=None):
    info = layout(core, game_id)
    if info["naming"] != "standard":
        raise core.SaveToolError("尚未确认此游戏的槽位命名。 / Slot naming is unconfirmed.", code="slot-naming-unknown")
    if suffix is None and source:
        match = re.fullmatch(r"(?:\d+|auto|quick)-\d+(-[A-Za-z0-9_]+)?\.save", Path(source).name)
        if match:
            suffix = match[1] or ""
    if suffix is None:
        suffix = info["suffix"]
    if not info["count"]:
        raise core.SaveToolError("请先确认每页槽位数量。 / Confirm the number of slots per page.", code="slot-layout-required")
    if suffix is None:
        raise core.SaveToolError("尚未确认此游戏的槽位命名。 / Slot naming is unconfirmed.", code="slot-naming-unknown")
    if page is not None or position is not None:
        if type(page) is not int or type(position) is not int or not 1 <= page <= 99 or not 1 <= position <= info["count"]:
            raise core.SaveToolError("槽位位置无效。 / Invalid slot position.")
        choices = [(page, position)]
    else:
        choices = [(p, i) for p in range(9, 100) for i in range(1, info["count"] + 1)]
    names = {s["name"].casefold() for s in core.workbench.list_slots(game_id)}
    for p, i in choices:
        name = f"{p}-{i}{suffix}.save"
        if name.casefold() not in names:
            return name
    raise core.SaveToolError("槽位已占用，请选择空位。 / Choose an empty slot.", code="slot-conflict")
