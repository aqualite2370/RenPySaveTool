"""Conservative, non-executing detection of in-game Sync entry points."""
import ast
import io
import re
import tokenize


def code_only(text):
    # Python's tokenizer also handles Ren'Py's non-Python keywords. Keep columns
    # and lines intact so comments, dialogue and docstrings cannot become calls.
    lines = text.splitlines(keepends=True)
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type not in (tokenize.STRING, tokenize.COMMENT):
                continue
            (row, col), (end_row, end_col) = token.start, token.end
            for index in range(row - 1, end_row):
                start = col if index == row - 1 else 0
                end = end_col if index == end_row - 1 else len(lines[index].rstrip('\r\n'))
                lines[index] = lines[index][:start] + ' ' * (end - start) + lines[index][end:]
    except (tokenize.TokenError, IndentationError):
        # A malformed/obfuscated script is not reliable detection evidence.
        return ''
    return ''.join(lines)


def detect(texts, save_directory):
    entries, settings = [], []
    protocol = False
    for filename, text in texts:
        normalized = filename.replace('\\', '/').lower()
        common = normalized.startswith(('renpy/common/', 'common/')) or '/renpy/common/' in normalized
        code = code_only(text)
        if common:
            protocol |= bool(re.search(r'class\s+(?:UploadSync|DownloadSync)\b', code))
            continue
        original_lines = text.splitlines()
        for number, line in enumerate(code.splitlines(), 1):
            for action in ('UploadSync', 'DownloadSync'):
                if re.search(r'(?<![\w.])(?:renpy\.store\.)?' + action + r'\s*\(', line) and not re.search(r'^\s*(?:class|def)\s+', line):
                    entries.append({'file': filename, 'line': number, 'action': action})
            match = re.search(r'config\.(has_sync|sync_server)\s*=\s*(?![=])', line)
            if match:
                expression = original_lines[number - 1][match.end():].strip()
                try:
                    value = ast.literal_eval(expression)
                except (SyntaxError, ValueError):
                    value = 'dynamic'
                settings.append({'file': filename, 'line': number, 'option': match[1], 'value': value})
    flags = [item['value'] for item in settings if item['option'] == 'has_sync']
    servers = [item['value'] for item in settings if item['option'] == 'sync_server']
    directions = {item['action'] for item in entries}
    if any(value is False or value is None for value in flags):
        state, reason = 'disabled', 'game-disables-sync'
    elif any(value != 'https://sync.renpy.org' for value in servers):
        state, reason = 'limited', 'custom-or-dynamic-server'
    elif any(value is not True for value in flags):
        state, reason = 'limited', 'dynamic-enable-condition'
    elif not save_directory:
        state, reason = 'limited', 'unknown-save-directory'
    elif len(directions) == 2:
        state, reason = 'detected', 'both-entrypoints'
    elif directions:
        state, reason = 'limited', 'one-direction-only'
    else:
        state, reason = 'unknown', 'protocol-only' if protocol else 'no-entrypoint'
    return {'state': state, 'reason': reason, 'upload': 'UploadSync' in directions,
            'download': 'DownloadSync' in directions, 'protocol': protocol,
            'evidence': entries, 'settings': settings, 'runtime': 'unverified',
            'adbFree': state == 'detected'}
