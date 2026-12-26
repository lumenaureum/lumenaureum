import ast
import re
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent

CTX = {"name", "api_version", "app", "hooks", "q", "x", "connect", "migrate", "add_column", "on_unlock", "unlocked",
       "audit", "calendar_entries", "render", "C", "nice", "money", "long_date", "advance", "html_pdf", "pdf", "csp",
       "documents", "links", "prints", "switchable", "active", "plugin_on", "safe_back", "now_local", "now_utc", "tz", "saving",
       "studio", "app_version", "last_backup", "files", "network", "signed_copies", "on_host_check", "license"}
HOOKS = {"nav", "today", "steps", "step_actions", "step_notes", "session_actions", "client_checks", "client_online",
         "step_labels", "step_icons", "session_tabs", "session_panels", "stage_blocks", "detail_locations", "search",
         "guards", "type_panels", "settings_parts", "settings_tabs", "tax_rules", "on", "held_records",
         "document_actions", "labs", "regular_check", "document_checks", "document_online", "signed_by_hand",
         "document_removing", "sessions_deleting", "sessions_deleted", "client_purging", "links_taken_down",
         "host_changing", "reset_pages"}
APP_ATTRS = {"get", "post", "route", "url_for", "logger", "config", "jinja_env", "app_context"}
CONFIG_KEYS = {"ep_words", "quiet_endpoints"}
ENDPOINTS = {"home", "session_edit", "client_view", "client_stage", "quick", "vault_backup_now", "sdoc_page",
             "sdoc_doc", "agreement", "release_doc", "static"}
TEMPLATES = {"base.html", "_macros.html"}
FLASK_NOT = {"current_app": "flask's current_app (use ctx.app)", "g": "flask's g (the app's own request state)"}

SQL_WORDS = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE TABLE|ALTER TABLE|REPLACE INTO)\b")
SQL_TABLE = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE|ALTER TABLE|TABLE(?: IF NOT EXISTS)?)\s+([A-Za-z_][A-Za-z0-9_]*)"
                       r"\b(?!\()")
SQL_OWN = re.compile(r"CREATE TABLE(?: IF NOT EXISTS)?\s+([A-Za-z_][A-Za-z0-9_]*)")
SQL_KEYWORDS = {"SELECT", "VALUES", "SET", "WHERE", "NOT", "EXISTS", "IF", "sqlite_master", "sqlite_schema"}
URL_FOR_IN_TEXT = re.compile(r"""url_for\(\s*['"]([A-Za-z_][A-Za-z0-9_.]*)['"]""")
TEMPLATE_IN_TEXT = re.compile(r"""\{%-?\s*(?:extends|from|include|import)\s+['"]([^'"]+)['"]""")

def app_modules(root=APP_ROOT):

    names = {p_.stem for p_ in root.glob("*.py")}
    names |= {p_.name for p_ in root.iterdir() if p_.is_dir() and (p_ / "__init__.py").exists()}
    return names | {"plugins", "vault", "app"}

def _text(node):

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v_.value if isinstance(v_, ast.Constant) and isinstance(v_.value, str) else " ? "
                       for v_ in node.values)
    return None

def _chain(node):

    out = []
    while isinstance(node, ast.Attribute):
        out.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return [node.id] + out[::-1]
    return None

def check(path, root=APP_ROOT):

    path = Path(path)
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(path))
    own_prefix = path.stem + "_"
    mods = app_modules(root)
    found = []

    def say(node, words):
        found.append((getattr(node, "lineno", 0), words))

    texts = [(n_, _text(n_)) for n_ in ast.walk(tree) if isinstance(n_, (ast.Constant, ast.JoinedStr))]
    texts = [(n_, t_) for n_, t_ in texts if t_]
    own_tables = {m_.group(1) for _n, t_ in texts for m_ in SQL_OWN.finditer(t_)}
    own_endpoints = set()
    for n_ in ast.walk(tree):
        if isinstance(n_, ast.Call):
            for kw in n_.keywords:
                if kw.arg == "endpoint" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    own_endpoints.add(kw.value.value)

    ctx_names, alias = set(), {}
    for n_ in ast.walk(tree):
        if isinstance(n_, ast.FunctionDef) and n_.name == "register" and n_.args.args:
            ctx_names.add(n_.args.args[0].arg)
    changed = True
    while changed:
        changed = False
        for n_ in ast.walk(tree):
            if not isinstance(n_, ast.Assign):
                continue
            pairs = []
            for t_ in n_.targets:
                if isinstance(t_, ast.Name):
                    pairs.append((t_, n_.value))
                elif isinstance(t_, ast.Tuple) and isinstance(n_.value, ast.Tuple) and len(t_.elts) == len(n_.value.elts):
                    pairs += list(zip(t_.elts, n_.value.elts))
            for t_, v_ in pairs:
                ch = _chain(v_)
                if isinstance(t_, ast.Name) and ch and (ch[0] in ctx_names or ch[0] in alias):
                    full = (alias.get(ch[0], [ch[0]]) if ch[0] in alias else ["ctx"]) + ch[1:]
                    if alias.get(t_.id) != full:
                        alias[t_.id] = full
                        changed = True

    importers = {"__import__"}
    for _round in range(3):
        for n_ in ast.walk(tree):
            if isinstance(n_, ast.ImportFrom) and n_.level == 0 and n_.module in ("importlib", "builtins"):
                for a_ in n_.names:
                    if a_.name in ("import_module", "__import__"):
                        importers.add(a_.asname or a_.name)
            elif isinstance(n_, ast.Assign):
                v_ = n_.value
                is_imp = (isinstance(v_, ast.Attribute) and v_.attr in ("import_module", "__import__")) or \
                    (isinstance(v_, ast.Name) and v_.id in importers)
                if is_imp:
                    importers |= {t_.id for t_ in n_.targets if isinstance(t_, ast.Name)}

    def is_type_of_ctx(node):

        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type" and \
                len(node.args) == 1:
            ch = resolve(node.args[0])
            return bool(ch) and len(ch) == 1
        if isinstance(node, ast.Attribute) and node.attr == "__class__":
            ch = resolve(node.value)
            return bool(ch) and len(ch) == 1
        return False

    def resolve(node):

        ch = _chain(node)
        if not ch:
            return None
        if ch[0] in ctx_names:
            return ["ctx"] + ch[1:]
        if ch[0] in alias:
            return alias[ch[0]] + ch[1:]
        if ch[0] == "current_app":
            return ["ctx", "app"] + ch[1:]
        return None

    seen_attr = set()
    for n_ in ast.walk(tree):
        if isinstance(n_, ast.Import):
            for a_ in n_.names:
                if a_.name.split(".")[0] in mods:
                    say(n_, f"imports the app's own code: {a_.name}")
        elif isinstance(n_, ast.ImportFrom):
            top = (n_.module or "").split(".")[0]
            if n_.level == 0 and top in mods:
                say(n_, f"imports the app's own code: {n_.module}")
            if top == "flask":
                for a_ in n_.names:
                    if a_.name in FLASK_NOT:
                        say(n_, FLASK_NOT[a_.name])
        elif isinstance(n_, ast.Attribute):
            if n_.attr in ("__globals__", "view_functions", "f_globals"):
                say(n_, f"reaches into the app's functions ({n_.attr})")
                continue
            if n_.attr == "__dict__" and is_type_of_ctx(n_.value):
                say(n_, "reaches into ctx's class (type(ctx).__dict__): only the guide's calls")
                continue
            ch = _chain(n_)
            if ch and ch[0] == "flask" and len(ch) > 1 and ch[1] in FLASK_NOT:
                say(n_, FLASK_NOT[ch[1]])
            full = resolve(n_)
            if not full or id(n_) in seen_attr:
                continue

            inner = n_.value
            while isinstance(inner, ast.Attribute):
                seen_attr.add(id(inner))
                inner = inner.value
            if len(full) >= 2 and full[1] not in CTX:
                say(n_, f"ctx.{full[1]} is not part of the plugin interface")
            elif len(full) >= 3 and full[1] == "hooks" and full[2] not in HOOKS | {"guard", "fire"}:
                say(n_, f"ctx.hooks.{full[2]} is not part of the plugin interface")
            elif len(full) >= 3 and full[1] == "app" and full[2] not in APP_ATTRS:
                say(n_, f"ctx.app.{full[2]} is not part of the plugin interface")
        elif isinstance(n_, ast.Name) and n_.id == "current_app" and isinstance(n_.ctx, ast.Load):
            say(n_, FLASK_NOT["current_app"])
        elif isinstance(n_, ast.Subscript):
            ch = resolve(n_.value)
            key = n_.slice.value if isinstance(n_.slice, ast.Constant) else None
            if ch and ch[1:] == ["app", "config"] and isinstance(key, str) and key not in CONFIG_KEYS \
                    and not key.startswith(own_prefix):
                say(n_, f"ctx.app.config[{key!r}] is not part of the plugin interface")
            mch = _chain(n_.value)
            if mch and mch[0] == "sys" and mch[1:] == ["modules"] and isinstance(key, str) and key.split(".")[0] in mods:
                say(n_, f"imports the app's own code: sys.modules[{key!r}]")
        elif isinstance(n_, ast.Call):
            fch = resolve(n_.func)
            if fch and fch[1:3] == ["app", "config"] and len(fch) == 4 and fch[3] in ("get", "setdefault", "pop") \
                    and n_.args and isinstance(n_.args[0], ast.Constant) and isinstance(n_.args[0].value, str):
                key = n_.args[0].value
                if key not in CONFIG_KEYS and not key.startswith(own_prefix):
                    say(n_, f"ctx.app.config[{key!r}] is not part of the plugin interface")
            name = n_.func.attr if isinstance(n_.func, ast.Attribute) else n_.func.id if isinstance(n_.func, ast.Name) else ""
            first = n_.args[0] if n_.args else None
            importing = (isinstance(n_.func, ast.Attribute) and name in ("import_module", "__import__")) or \
                (isinstance(n_.func, ast.Name) and name in importers)
            what_ = first if first is not None else next((k_.value for k_ in n_.keywords if k_.arg == "name"), None)
            if importing and isinstance(what_, ast.Constant) and isinstance(what_.value, str) \
                    and what_.value.split(".")[0] in mods:
                say(n_, f"imports the app's own code: {what_.value}")
            fch_ = _chain(n_.func)
            if fch_ and fch_[0] == "sys" and fch_[1:] == ["modules", "get"] and isinstance(first, ast.Constant) \
                    and isinstance(first.value, str) and first.value.split(".")[0] in mods:
                say(n_, f"imports the app's own code: sys.modules.get({first.value!r})")

            if name in ("getattr", "setattr") and isinstance(n_.func, ast.Name) and len(n_.args) >= 2:
                on_ = resolve(n_.args[0])
                key_ = n_.args[1].value if isinstance(n_.args[1], ast.Constant) else None
                if on_ and isinstance(key_, str):
                    full = on_ + [key_]
                    if len(full) == 2 and key_ not in CTX:
                        say(n_, f"ctx.{key_} is not part of the plugin interface")
                    elif len(full) == 3 and full[1] == "hooks" and key_ not in HOOKS | {"guard", "fire"}:
                        say(n_, f"ctx.hooks.{key_} is not part of the plugin interface")
                    elif len(full) == 3 and full[1] == "app" and key_ not in APP_ATTRS:
                        say(n_, f"ctx.app.{key_} is not part of the plugin interface")
                elif on_ and len(on_) == 1:
                    say(n_, f"ctx asked for a part by a name worked out as it runs ({name}): only the guide's calls")
            if name == "vars" and isinstance(n_.func, ast.Name) and first is not None and resolve(first):
                say(n_, "reaches into ctx itself (vars): only the guide's calls")
            elif name == "vars" and isinstance(n_.func, ast.Name) and first is not None and is_type_of_ctx(first):
                say(n_, "reaches into ctx's class (vars(type(ctx))): only the guide's calls")
            if name == "url_for" and isinstance(first, ast.Constant) and isinstance(first.value, str):
                ep = first.value
                if ep not in own_endpoints and ep not in ENDPOINTS and not ep.startswith("."):
                    say(n_, f"url_for({ep!r}): not one of the app's pages the guide lists")
    for n_, t_ in texts:
        if SQL_WORDS.search(t_):
            for m_ in SQL_TABLE.finditer(t_):
                tb = m_.group(1)
                if tb not in own_tables and tb not in SQL_KEYWORDS:
                    say(n_, f"SQL on the app's own table {tb!r} (use a ctx call, or a table of your own)")
        for m_ in URL_FOR_IN_TEXT.finditer(t_):
            ep = m_.group(1)
            if ep not in own_endpoints and ep not in ENDPOINTS:
                say(n_, f"url_for({ep!r}) in a template: not one of the app's pages the guide lists")
        for m_ in TEMPLATE_IN_TEXT.finditer(t_):
            if m_.group(1) not in TEMPLATES:
                say(n_, f"uses the app's template {m_.group(1)!r}, which the guide does not list")

    decl = _guard(root).declaration(src.encode("utf-8"))
    if decl["problem"]:
        line_ = next((n_.lineno for n_ in tree.body if isinstance(n_, (ast.Assign, ast.AnnAssign)) and any(
            isinstance(t_, ast.Name) and t_.id == "NETWORK" for t_ in getattr(n_, "targets", [getattr(n_, "target", None)]))), 0)
        found.append((line_, f"NETWORK can't be used: {decl['problem']}; the app treats the plugin as connecting to "
                             "nothing"))
    return sorted(set(found))

def _guard(root):

    import importlib.util
    spec = importlib.util.spec_from_file_location("_la_plugin_guard_reader", Path(root) / "plugin_guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def main(argv):
    files = [a_ for a_ in argv if not a_.startswith("-")]
    if not files:
        print(__doc__)
        return 2
    bad = 0
    for f_ in files:
        try:
            found = check(f_)
        except (SyntaxError, ValueError, RecursionError, MemoryError, UnicodeDecodeError) as e:
            found = [(getattr(e, "lineno", 0) or 0, f"can't be read as Python ({type(e).__name__}), so nothing in it "
                                                    "was checked")]
        except OSError as e:
            found = [(0, f"can't be read ({e.strerror or type(e).__name__})")]
        for line, words in found:
            print(f"{f_}:{line}: {words}")
            bad += 1
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

