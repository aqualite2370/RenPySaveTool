"""Recognize literal Gallery image-history conditions without evaluating scripts."""
import ast
import re


def detect(texts):
    buttons, images, evidence = set(), set(), []
    conditions = dynamic = 0
    for filename, text in texts:
        normalized = filename.replace("\\", "/")
        if normalized.startswith("renpy/") or "/tl/" in "/" + normalized:
            continue
        instances = set()
        for number, line in enumerate(text.splitlines(), 1):
            match = re.match(r"\s*(?:\$\s*)?(?:default\s+|define\s+)?(\w+)\s*=\s*(?:renpy\.)?Gallery\s*\(", line)
            if match:
                instances.add(match[1])
            call = re.match(r"\s*(?:\$\s*)?(\w+)\.(button|unlock|unlock_image|condition|allprior)\s*\(", line)
            if not call or call[1] not in instances:
                continue
            method = call[2]
            if method in ("condition", "allprior"):
                conditions += 1
                continue
            try:
                node = ast.parse(line.strip().removeprefix("$").strip(), mode="eval").body
                if not isinstance(node, ast.Call) or not node.args:
                    raise ValueError()
                args = [ast.literal_eval(arg) for arg in node.args]
                if not all(isinstance(arg, str) and arg.strip() for arg in args):
                    raise ValueError()
            except (SyntaxError, ValueError, TypeError):
                dynamic += 1
                continue
            if method == "button":
                buttons.add((filename, call[1], args[0]))
            elif method == "unlock":
                images.update(" ".join(arg.split()) for arg in args)
            # unlock_image accepts displayables, so only a plain image name is
            # a safe history key; file paths and displayable expressions are not.
            elif method == "unlock_image":
                for arg in args:
                    if re.fullmatch(r"[\w ]+", arg):
                        images.add(" ".join(arg.split()))
                    else:
                        dynamic += 1
            if len(evidence) < 8:
                evidence.append({"source": filename, "line": number, "method": method})
    return {"buttonCount": len(buttons), "imageNames": sorted(images),
            "conditionCount": conditions, "dynamicCount": dynamic, "evidence": evidence}


def support(core, game):
    analysis = game.get("analysis", {})
    result = analysis.get("gallerySupport")
    if result is None:
        # Older imports already have the decompiled preview cache. Read it
        # without re-extracting the APK or changing the user's library.
        try:
            cache = core.read_json(core.game_work(game) / "preview-sources.json", {})
            result = detect(cache.get("texts", {}).items())
        except (OSError, ValueError, TypeError, AttributeError):
            result = detect([])
    return result


def image_names(core, game):
    return sorted(set(game.get("analysis", {}).get("images", []))
                  | set(support(core, game)["imageNames"]))
