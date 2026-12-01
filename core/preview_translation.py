"""Exact Ren'Py translation lookup; no expressions or imported game code run."""
import ast
import hashlib
import re

SAY = re.compile(r'''^(?:(?P<who>[\w.]+)(?:\s+[\w@-]+)*\s+)?(?P<literal>(?:u|r)?(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))(?P<tail>.*)$''', re.I)


def parse_statement(text):
    match = SAY.match(text)
    if not match:
        return None
    try:
        value = ast.literal_eval(match["literal"])
    except (ValueError, SyntaxError):
        return None
    tail = match["tail"].strip()
    speaker = match["who"] or ""
    if not speaker and tail.startswith(("'", '"')):
        second = SAY.match(tail)
        if not second or second["who"]:
            return None
        try:
            speaker, value, tail = value, ast.literal_eval(second["literal"]), second["tail"].strip()
        except (ValueError, SyntaxError):
            return None
    if tail.startswith(":") or tail.startswith("if "):
        kind = "option"
    elif tail and not re.match(r"^(?:nointeract|id |with |\()", tail):
        return None
    else:
        kind = "dialogue" if speaker else "narration"
    return {"speaker": speaker, "text": value, "kind": kind}


def build_index(texts):
    languages = {}
    for _, source in texts.items():
        language = identifier = None
        old = None
        for line in source.splitlines():
            stripped = line.strip()
            header = re.match(r"^translate\s+(\w+)\s+([\w.]+)\s*:", stripped)
            if header:
                language, identifier = header.groups()
                if language == "None":
                    language = None
                    continue
                languages.setdefault(language, {"dialogue": {}, "strings": {}})
                old = None
                continue
            if not language or not stripped or stripped.startswith("#"):
                continue
            if not line[:1].isspace():
                language = None
                continue
            if identifier == "strings":
                match = re.match(r"^(old|new)\s+(.+)$", stripped)
                if match:
                    try:
                        value = ast.literal_eval(match[2])
                        if not isinstance(value, str):
                            continue
                        if match[1] == "old":
                            old = value
                        elif old is not None:
                            languages[language]["strings"][old] = value
                            old = None
                    except (ValueError, SyntaxError):
                        old = None
            else:
                statement = parse_statement(stripped)
                if statement:
                    languages[language]["dialogue"].setdefault(identifier, []).append(statement)
    return languages


def source_identifiers(lines):
    """Canonical say digests, exact only; unsupported/custom groups fall back."""
    label, scope, used, result = "", "", set(), {}
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        match = re.match(r"^label\s+([\w.]+)", stripped)
        if match:
            name = match[1]
            if name.startswith("."):
                label = scope + name
            else:
                label = scope = name
        statement = parse_statement(stripped)
        if not statement or statement["kind"] == "option" or not label:
            continue
        explicit = re.search(r"\s+id\s+([\w.]+)(?:\s|$)", stripped)
        base = label.replace(".", "_") + "_" + hashlib.md5((stripped + "\r\n").encode("utf-8")).hexdigest()[:8]
        identifier, suffix = base, 0
        while identifier in used:
            suffix += 1
            identifier = base + "_" + str(suffix)
        used.add(identifier)
        result[number] = explicit[1] if explicit else identifier
    return result


def choose_language(languages, requested):
    if requested in ("original", ""):
        return ""
    if requested in languages:
        return requested
    if requested in ("auto", "zh"):
        return next((name for name in languages if re.search(r"chinese|zh(?:_|$)|schinese|简体|中文", name, re.I)), "")
    return ""


def character_names(texts):
    names = {}
    for filename, text in texts.items():
        if "/tl/" in "/" + filename.replace("\\", "/"):
            continue
        for line in text.splitlines():
            match = re.match(r'''^\s*define\s+([\w.]+)\s*=\s*Character\(\s*(?:_\(\s*)?((?:u|r)?(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))''', line)
            if match:
                try:
                    names[match[1]] = ast.literal_eval(match[2])
                except (ValueError, SyntaxError):
                    pass
    return names
