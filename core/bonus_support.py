"""Static reporting of separate MultiPersistent gallery gates; never evaluates them."""
import re


def detect(texts):
    aliases, screens, gates = {}, set(), {}
    for filename, text in texts:
        screens.update(re.findall(r"^\s*screen\s+([A-Za-z_]\w*)\s*(?:\([^\n]*\))?\s*:", text, re.M))
        for match in re.finditer(r"^\s*(?:\$\s*)?([A-Za-z_]\w*)\s*=\s*(?:renpy\.)?MultiPersistent\(\s*(['\"])([^'\"\r\n]+)\2\s*\)", text, re.M):
            aliases.setdefault(match[1], set()).add(match[3])
    for filename, text in texts:
        if not re.search(r"gallery|bonus|画廊", filename, re.I):
            continue
        lines = text.splitlines()
        for number, line in enumerate(lines):
            match = re.match(r"^(\s*)(?:if|elif)\s+([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*:\s*(?:#.*)?$", line)
            if not match or match[2] not in aliases:
                continue
            indent, alias, field = len(match[1]), match[2], match[3]
            block = []
            for following in lines[number + 1:]:
                if following.strip() and not following.lstrip().startswith("#") and len(following) - len(following.lstrip()) <= indent:
                    break
                block.append(following)
            targets = sorted(set(re.findall(r"\bShowMenu\(\s*(['\"])([A-Za-z_]\w*)\1\s*\)", "\n".join(block))))
            for _, screen in targets:
                stores = aliases[alias]
                identity = (alias, field, screen)
                if identity in gates:
                    continue
                missing = screen not in screens
                gates[identity] = {
                    "variable": alias, "field": field, "stores": sorted(stores), "screen": screen,
                    "source": filename, "line": number + 1,
                    "state": "missing-content" if missing else "separate-state",
                    "reason": "target-screen-not-found" if missing else "multipersistent-not-in-standard-sync",
                    "screenDefined": not missing, "writeSupported": False,
                    "staticOnly": True, "syncIncluded": False,
                }
    return {"gates": list(gates.values()), "evaluatedExpressions": False}
