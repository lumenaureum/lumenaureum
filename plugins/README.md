# Writing your own plugins

A plugin runs inside Lumen Aureum with full access: once you sign in, it can read and change every record, see your
keys, and reach the internet. Only load plugins you trust. A plugin can break the protections Lumen Aureum is built on,
which can lead to harm including, but not limited to, exposure or loss of data, including client data.
A plugin Lumen Aureum did not make is off until the studio turns it on, and its connections are watched (see
"Plugins not made by Lumen Aureum"); the watch can't stop one written to get around it.

A plugin is one Python file with a `register(ctx)` function. It can add pages, steps to a session's workflow,
sections to the client screen, items on the Today page, search results, and more, without changing Lumen Aureum's own
code.
The plugins in this folder (galleries, letters, retention, the studio page) are built the same way and are good
examples. So are the optional plugins Lumen Aureum publishes (Print orders, Equipment, Crew, and Send to your calendar):
they are not part of the image, and live in their own repository, `lumenaureum/plugins`.

## Where your plugins live
Plugins that Lumen Aureum publishes need no folder: the owner adds them in **Settings, Plugins**, from Browse plugins,
a link, or a file (see "Adding a plugin" in `docs/getting-started.md`). Only plugins signed by Lumen Aureum are accepted
there. A signed package can also travel sealed to one studio's plugin key (shown in Settings, Plugins): the zip sealed in
the LAS2 format (P-384; a package sealed in LAS1 to an older P-256 key still opens), purpose `plugin`
(`docs/sealed-format.md`; `plugin_install.seal_package` makes one), so it can be kept
on any host unread. The studio opens it itself, then checks it as any other package. The folder below is the developer's way in, for plugins you write yourself, and it works as it always has.

A signed package's manifest may carry a `title`, the plugin's display name ("Print orders"), signed with it on its own
line (`plugin_install.py` says exactly how). The studio shows it wherever the plugin is named, from the moment it is
added, before any of its code runs; without one it shows the label the plugin gives its switch once it runs, else its
name (its ID). A title is 1 to 60 printable characters, single spaces, none at either end. Lumen Aureum before 2.0
does not read the title line and finds a titled package badly signed, so a titled package names `min_app` 2.0.0 or later.

Keep your own plugins **outside** this code, in a folder of your own, so updates never touch them:

1. Make a folder, for example `my-plugins/`, next to your `compose.yaml`.
2. Mount it into the container and tell Lumen Aureum about it:
   ```yaml
   services:
     lumenaureum:
       volumes:
         - ./my-plugins:/plugins:ro
       environment:
         CRM_PLUGIN_DIRS: /plugins
   ```
   Several folders can be listed, separated by `:`.
3. Restart the container (`docker compose up -d`). Every `*.py` file in the folder is listed in Settings, Plugins, in
   name order, as a plugin not made by Lumen Aureum: it stays off, its file never run, until the owner turns it on
   there (see "Plugins not made by Lumen Aureum"). Files starting with `_` are skipped, so `_draft.py` is not listed.
4. While you write a plugin, name its folder in `CRM_PLUGIN_DEV_DIRS` too (same form as `CRM_PLUGIN_DIRS`). The plugins
   in that folder load at every start, whatever their files say now, without being turned on in Settings, so a change
   takes effect at the next restart. They are still labeled "Not from Lumen Aureum" and their connections are still
   watched. Leave it unset on a studio's own install: it is for a developer's machine.
5. To test a plugin as one Lumen Aureum signs (with a signed plugin's rights, such as any file in its own link
   folders), leave its folder out of `CRM_PLUGIN_DIRS` and, once the test studio is unlocked, call
   `add_signed_plugin(A, monkeypatch, path)` from the app's `tests/helpers.py`. It packages the plugin file and its
   `<name>_assets` folder, signs the package with a key made for that test, puts the key's public half in place of
   Lumen Aureum's for that test only, and adds and runs the plugin as Settings, Plugins and the unlock do (`on=False`:
   its switch is off once it runs, as just after the owner turns it off). Nothing an installed studio reads trusts
   that key.

To switch a plugin off without deleting it, list its file name (without `.py`) in `CRM_PLUGINS_OFF`, separated by
commas. That works for the built-in ones too, except the core ones, which always run: `retention` (sealing the
unedited files and deleting them on the day the agreement names is a promise to clients) and `print_core` (whatever a
client sent to a gallery is collected before any gallery folder is deleted, and print money stays in Finances,
statements and the accountant export). Online galleries (`gallery`) can be switched off.

**Settings, Plugins** lists every plugin and its state, each with a line the plugin can't change saying where it came
from: "Built in", "From Lumen Aureum (signed)" (added in Settings, Plugins), or "Not from Lumen Aureum" (from a
`CRM_PLUGIN_DIRS` folder, whoever wrote it). A plugin's own label and about show below that line, never in its place.
A plugin that calls `ctx.switchable(default=..., label=...,
about=..., before_off=fn)` gets an on/off switch there, stored as the setting `plugin_on_<name>` and read at each use
(no restart). The plugin stays loaded and checks `ctx.active()` wherever it acts; `before_off()` returns words to show
(with "Turn off anyway") when turning it off needs a second thought, or "". Optional `when_on=fn` returns words shown
under the switch while the plugin is on (where its work shows up, what to set up next), with `links=[(words,
endpoint)]` beside them. Optional `on_off=fn` runs in the same request once it is turned off (to forget a sign-in it
kept, say). `ctx.plugin_on(name)` tells any plugin
whether another is on. `CRM_PLUGINS_OFF` always wins: a plugin it names is not loaded, and its switch can't turn it on.

**Added plugins** (Settings, Plugins) are kept only in the encrypted database, packaged as here: `<name>.py`, its
`<name>_assets/` folder, and any data files beside it, so `Path(__file__).with_name("<name>_assets")` finds its files
wherever the plugin is loaded from. Their files are checked against Lumen Aureum's signature at every start. An added plugin always gets a switch in Settings, Plugins,
and starts off whatever default it asks for. While it is off, the app doesn't run it at all: its file isn't executed
and `register(ctx)` is never called, so it adds no pages and no hooks. Turning it on or off restarts the studio (or
asks for a restart) for the change to take effect. Its name can't be the name of a plugin built into Lumen Aureum or
of one in a `CRM_PLUGIN_DIRS` folder, on or off.

If a plugin needs a Python package the image doesn't have, build your own image on top of this one:
```dockerfile
FROM ghcr.io/lumenaureum/lumenaureum:2.0.0     # the version you run
USER root
RUN pip install some-package
USER lumenaureum
```

## Plugins not made by Lumen Aureum
Lumen Aureum's own plugins (built in, or added in Settings, Plugins, which takes only plugins signed
with Lumen Aureum's key) are trusted as the app's own code. A plugin from a `CRM_PLUGIN_DIRS` folder is unsigned, so the studio
treats it as made by someone else, whoever wrote it:

- **Off until the studio turns it on, and never run while off.** It is listed by file name, with the label it gives
  itself in `ctx.switchable(label="...")` and its `NETWORK`, both read from its file with Python's parser: nothing in
  the file runs. **Turn on** asks for the owner's password and a two-factor code (as adding a signed plugin does), and
  says first: "Lumen Aureum did not make this plugin. Once it is on, it can read every
  client, session, photo, and document in your studio. Turn it on only if you trust whoever made it." followed by what
  it says it connects to. Turning it on records the SHA-256 of the file the page showed, the SHA-256 of every other
  code file in its folder (a plugin can import any of them), and its `NETWORK`, writes a History line, and restarts the
  studio (or says to restart). From then on it runs at each unlock, from the very bytes that were hashed.
- **A changed file goes back to off.** At the next start, a plugin whose file, or any code file in its folder, is not
  what was turned on is not run: the plugin is off again, the reason is in History, and a line on the Today page and in
  Settings, Plugins says to look at it before turning it on again. Code already running keeps running until that
  restart.
- **Only `.py` files.** A folder holding compiled or native code (`.pyc`, `.pyo`, `.so`, `.pyd`, `.dylib`, `.dll`), an
  archive Python can import from (`.zip`, `.egg`, `.whl`, `.pyz`), a link to another folder, or a `__pycache__` folder
  can't be turned on, and goes back to off if one appears: that code could run instead of the code
  the studio looked at. Keep the plugin's folder read-only to the app (mounted read-only in Docker, as Where your
  plugins live shows), so nothing is written there while it runs.
- **Never a signed plugin's name.** A plugin's own files, links and signed copies are kept by its name, so a file
  named like a plugin Lumen Aureum signs (one added to the studio, one on the plugin list, or one whose files the app
  kept before it became a plugin, such as `equipment`) can't be turned on, and goes back to off at the next start; the
  signed plugin keeps the name. Rename the file. While it is off it does not stop the signed plugin from being added.
  A developer's folder (`CRM_PLUGIN_DEV_DIRS`) is the exception: its plugins load as they are.
- **Turning it off** closes its pages and its switch at once and restarts the studio (or says to); at the next start
  its file is not run.

**Declare what your plugin connects to.** At the top of the file, written out as a list (the app reads it without
running your code, so a value made by code counts as no declaration):
```python
NETWORK = []                                       # connects to nothing
NETWORK = ["studio web host", "api.example.com"]   # the studio's web host, and one service of its own
NETWORK = ["*.icloud.com", "server set in this plugin's settings"]   # interface 1.2
```
Each entry is a named place, a plain host name (or IP address), or a one-label wildcard: no scheme, no port, no path.
A wildcard (interface 1.2) is `"*."` and a name of two labels or more: `"*.icloud.com"` covers any host one label under
it, such as `p12-caldav.icloud.com` (not `icloud.com` itself, nor `a.b.icloud.com`), and Settings, Plugins says "any host
under icloud.com". A wildcard under a top-level name (`"*.com"`) or a name many unrelated owners share (`"*.co.uk"`,
`"*.github.io"`; the app keeps a small list) can't be used. The named places:
- `"studio web host"`: the web host online galleries use (its public address, and the server the app puts files on).
- `"previous web hosts"` (1.2): the web hosts the studio used before (moving galleries, taking the old copies down).
- `"your photo storage"` (1.2): the studio's photo storage locations (where photos are sealed and kept).
- `"server set in this plugin's settings"` (1.2): one server the owner types into your plugin's own settings, such as
  a CalDAV server's address. Your plugin's settings form posts it, and your route calls `ctx.network.set_server(address)`
  with the very address the form carried (see "What `ctx` gives you"). Settings, Plugins shows it on your row ("a server
  you set in this plugin's settings (now dav.example.com)"), History records it, and the watch lets your plugin reach it
  as if you had declared it.

A plugin that declares nothing, or a list the app can't use, may connect to nothing. A declared host name (or one a
declared wildcard covers, or the server set in its settings) reaches only public addresses: a name that leads to this
machine, the studio's own network, or any other address that is not on the internet (`localhost`, `10.x`, `192.168.x`,
link-local, and the like) is refused when the plugin connects to it. An IP address of that kind is reached only when it
is itself the declared entry (or the server set, written as an address). The first three named places are the studio's
own settings, so their addresses count whatever they are. Settings, Plugins shows the declaration in the warning and on
the plugin's row. `tools/check_plugin_api.py` reports a `NETWORK` the app can't use. Built-in plugins and plugins added
from Lumen Aureum declare it too (Settings, Plugins shows it on their rows); for them it is not enforced.

**How it is enforced.** At its first plugin not made by Lumen Aureum, the app adds a Python audit hook
(`sys.addaudithook`, which can't be removed for the life of the process). On a connection (`socket.connect`, `sendto`,
`sendmsg`, and name lookups such as `socket.getaddrinfo`), on running a program (`subprocess`, `os.system`,
`os.exec*`, `os.spawn*`, `os.posix_spawn`), on starting a process (`os.fork`, `os.forkpty`), on `ctypes`, on listening
for connections (`socket.bind`), and on starting a thread with `_thread.start_new_thread`, it looks at the Python
stack. It also watches imports: `ctypes`, `_ctypes`, `cffi`, `_cffi_backend`, `_posixsubprocess` and
`multiprocessing` (code outside Python, or ways to start programs) can't be imported while your plugin is acting,
`cffi`'s `dlopen` and `cdef` refuse your plugin even on an `FFI` the app already made, Python's own `sqlite3` refuses
to load a library (`enable_load_extension`, `load_extension`), and an extension module (`.so`, `.pyd`) loads only when
it was installed with Python (its standard library or site-packages) and has not been written or changed since the
studio started:
- Code from your plugin's file (or another code file in its folder, such as a helper module) on the stack means your
  plugin is acting. So does a thread your code started (with `threading`, or a pool such as
  `concurrent.futures.ThreadPoolExecutor` whose threads your code started), and the threads those start.
- A frame of a documented `ctx` call (or of a function the app handed you to call, such as a guard's `proceed()` and
  `give_up()` when the app asked; a callable your plugin passes to `ctx.hooks.guard` itself stays your plugin's), running as the app's own code with the app's own globals, between your code and the connection means
  the app is acting for you (the same code rebuilt by your plugin with other globals is your plugin), under ctx's own limits:
  `ctx.links.fetch` reaches only the studio's web host, `ctx.links.host()` only session link folders, `ctx.files` only
  your plugin's own sealed files (sealing them runs a program of the app's, which is the app's). Those go ahead
  whatever you declared. So does the app's own work (publishing galleries, its host checks, backups). Code your plugin
  hangs on `ctx` itself (`type(ctx).x = ...`, as Print orders gives `ctx.prints`) is a documented call only when the
  plugin is one of Lumen Aureum's own; from a plugin not made by Lumen Aureum it is that plugin acting, and so is a
  library function it hangs there (`type(ctx).x = socket.create_connection`): the documented calls are what `ctx` held
  before any plugin ran, plus what Lumen Aureum's own plugins add.
- A lab registered by one of Lumen Aureum's own plugins (built in, or signed) is called as the app: inside a call to it,
  even from a thread another plugin started (Print orders calls each lab in a thread of its own), the lab plugin is the
  one acting, not the plugin that called it. A lab from a plugin not made by Lumen Aureum is that plugin acting.
- Your plugin acting: a connection goes ahead only to a place you declared and the studio accepted when it turned your
  plugin on (a host name, or a public address that name has); a program, a new process, code outside Python
  (`ctypes`, `cffi`, a library loaded into `sqlite3`, an extension module from anywhere else), `socket.bind`, or `_thread.start_new_thread` never does. A refusal raises `PermissionError` (an `OSError`; urllib wraps it in
  `URLError`) in your code, is written to History (one line an hour per plugin, kind and place), and is counted on the
  plugin's row in Settings, Plugins.

**What it does not do.** This stops a plugin that connects to more than it said it would. It does not stop a determined attacker writing
code inside the app: a plugin is Python running in the app's own process. It can reach a module the app already loaded
through `sys.modules` or `importlib` (for example `_posixsubprocess.fork_exec`, which starts a program with no audit
event), use a `cffi` object the app made beyond `dlopen` and `cdef` (such as casting addresses), call the app's own
functions that connect for it (or the functions of a lab that Lumen Aureum's own plugin registered, which are called as
the app), hand the app a library function to run later (no code of the plugin's is on the stack
then), give its code another file's name, reach the app's globals and so call or rebuild what the app runs as its own,
or change the app's memory. It does not watch what a plugin writes to disk. (The database can't load a native library
at all: the image's SQLCipher is built without library loading, so `ctx.connect()` and every other connection have no
`enable_load_extension` and SQL has no `load_extension()`. A copy run from source with the ready-made `sqlcipher3`
wheel, as a developer's is, does not have that protection.) A host name is checked when it is looked up, so a name that answers with a public address
then and another address a moment later can still reach it, and a helper file is checked when the studio starts, not
each time it is read. The only real wall would be running each plugin in a separate process with no file or network
access of its own, talking to the app only through `ctx`. That is not built.

## The plugin list (Browse plugins, Discover)
**Browse plugins** in Settings, Plugins fetches Lumen Aureum's signed plugin list (`plugin_catalog.py`) when the owner
presses it, and once a week if the owner said yes to checking for new versions, from two fixed addresses tried in order: Lumen Aureum's GitHub release
(`https://github.com/lumenaureum/plugins/releases/latest/download/catalog-2.json`), then
`https://lumenaureum.org/plugins/catalog-2.json`. Lumen Aureum 1.9.0 reads `catalog.json` at the same two places: that
list keeps the shape 1.9.0 reads (free plugins only, no paid entries, sellers or image digests) and is published beside
the 2.0 list, signed with the same key. The 2.0 list says which one it is (`"list": 2`), and the studio takes no other. For reference, the format:

```json
{"format": "lumenaureum-catalog/1", "list": 2, "serial": 7, "issued": "2026-12-09T00:00:00Z", "expires": "2027-12-09T00:00:00Z",
 "plugins": [{"name": "equipment", "title": "Equipment", "about": "What your studio owns, and packing lists.",
              "version": "1.0.0", "min_app": "1.8.4",
              "links": ["https://github.com/.../equipment.json", "https://lumenaureum.org/plugins/equipment.json"],
              "sha256": "<SHA-256 of the package zip>", "price": "free", "size": 98304,
              "tagline": "Know what you own, and pack it every time.", "category": "Shoot day",
              "released": "2026-12-15", "license": "AGPL-3.0", "source": "https://github.com/...",
              "adds": ["A list of your equipment", "..."], "reach": [{"what": "Nothing else", "why": "..."}],
              "whatsnew": "...", "icon": {"path": "equipment.png", "sha256": "<SHA-256>"},
              "screenshots": [{"path": "equipment-1.png", "sha256": "<SHA-256>"}]}],
 "signature_mldsa87": "<base64>"}
```

Discover (the store) and each plugin's own page show the optional fields: `tagline`, `category` (one of Clients, Shoot
day, Money, Connections: the filter chips), `released`, `size` (bytes), `license`, `source` (an https address), up to 8
`adds` lines, up to 6 `reach` rows (each page adds "Your studio's records" itself), `whatsnew`, an `icon` (PNG, up to
256 KB) and up to 4 `screenshots` (PNG or JPEG, up to 2 MB each). A picture's `path` is a plain file name, published
beside the list on both hosts. The studio fetches a picture only when Discover or that plugin's page is open,
from the same two hosts in order, keeps it only if its SHA-256 is the one listed and it is the kind its name says, and
serves it from its own address: a page never shows a picture from another site.

A paid entry (`"price": "paid"`) has no `links` or `sha256`: its plugin is made for one studio at a time. Instead it
names a seller of the list's `sellers` (`"seller"`) and the page that sells it (`"buy"`, an https address on that
seller's host, no query). `price_cents`, a whole number of US cents, is the price Discover shows on the card and on the
**Buy** button. Buy opens the seller's page in the browser with the studio's plugin key filled in (`?key=`). The studio
never handles money.

The signature covers the JSON, in one fixed form, of everything but `signature_mldsa87` (keys sorted, no spaces, ASCII), made
with Lumen Aureum's plugin key under its own context string, `lumenaureum-catalog` (a plugin's is
`lumenaureum-plugin`), so neither can pass for the other. The studio refuses a list whose `serial` is lower than one
it has seen, marks a list past `expires` as out of date, and adds a plugin from it only when the manifest names that
plugin and version and the package's SHA-256 is the one listed. `plugin_withdrawn.json`, shipped with the app, names
versions Lumen Aureum withdrew: they are never added and stop loading.

## A complete example
`my-plugins/thank_you.py`: a "Send a thank-you card" step two days after every session, and a reminder on the Today page.

```python
from datetime import date, timedelta

PLUGIN_API = "1.1"        # the plugin interface this plugin needs (see "The plugin interface")
NETWORK = []              # it connects to nothing (see "Plugins not made by Lumen Aureum")


def register(ctx):
    ctx.migrate("""CREATE TABLE IF NOT EXISTS thank_you (session_id INTEGER PRIMARY KEY, sent TEXT)""")

    def steps(s):
        """Workflow steps that tick themselves: (stage, label, done, section)."""
        if s["stage"] not in ("shot", "delivered", "closed"):
            return []
        sent = ctx.q("SELECT sent FROM thank_you WHERE session_id=?", (s["id"],), one=True)
        return [("delivered", "Thank-you card sent", bool(sent), "thank-you")]

    def section(s):
        """A section on the session record: (title, count or None, html)."""
        sent = ctx.q("SELECT sent FROM thank_you WHERE session_id=?", (s["id"],), one=True)
        if sent:
            return ("Thank-you", None, f"<p>Card sent {ctx.nice(sent['sent'])}.</p>")
        url = ctx.app.url_for("thank_you_sent", sid=s["id"])
        return ("Thank-you", None, f'<form method="post" action="{url}"><input type="hidden" name="back" value="/session/{s["id"]}#thank-you">'
                f'<button>Mark card sent</button></form>')

    @ctx.app.post("/thank-you/<int:sid>", endpoint="thank_you_sent")
    def thank_you_sent(sid):
        from flask import redirect, request
        ctx.x("INSERT OR REPLACE INTO thank_you (session_id, sent) VALUES (?, ?)", (sid, date.today().isoformat()))
        return redirect(ctx.safe_back(request.form.get("back")) or "/")

    def today():
        cutoff = (date.today() - timedelta(days=2)).isoformat()
        rows = ctx.q("""SELECT s.id, s.household_id, h.name FROM sessions s JOIN households h ON h.id = s.household_id
                        WHERE s.shoot_date <= ? AND s.stage IN ('shot', 'delivered')
                        AND s.id NOT IN (SELECT session_id FROM thank_you)""", (cutoff,))
        return [dict(text=f"Send {r['name']} a thank-you card", link=f"/session/{r['id']}#thank-you",
                     who=dict(name=r["name"], link=f"/session/{r['id']}", hid=r["household_id"]), when=cutoff)
                for r in rows]

    ctx.hooks.steps.append(steps)
    ctx.hooks.session_tabs.append(section)
    ctx.hooks.today.append(today)
    ctx.hooks.step_icons.append((("thank-you",), "favorite"))
    ctx.app.config.setdefault("ep_words", {})["thank_you_sent"] = "Marked the thank-you card sent"
```

## What `ctx` gives you
- `ctx.app` - the Flask app. Add routes with `@ctx.app.get(...)` / `@ctx.app.post(...)` (or `ctx.app.route`), always
  with `endpoint=`, and `ctx.app.url_for` (or flask's `url_for`) for addresses. Every page is already behind sign-in
  and the network allow-list. `ctx.app.logger` for your log
  lines, `ctx.app.app_context()` for work outside a request, `ctx.app.config` for the keys below and your own (start
  their names with your plugin's file name and `_`), and `ctx.app.jinja_env.globals["SETTINGS_ENDPOINTS"]` (see
  `settings_tabs`).
- `ctx.name` - your plugin's name (its file name); `ctx.api_version` - the plugin interface this app gives ("1.4", see
  "The plugin interface" below).
- `ctx.q(sql, args, one=False)` / `ctx.x(sql, args)` - read / write the database (it is encrypted on disk; you never
  handle that). Use them on your own tables: the app's own tables are not part of the interface, and their columns
  change between versions. What a plugin needs of the app's records comes through the calls here.
- `ctx.connect()` - a direct connection, for work outside a page request (close it yourself).
- A table of yours with a row about a document needs a column named `doc_id` or `document_id`, or a declared reference to
  `documents(id)`. A client's export leaves out another person's documents and every row that names one that way.
- `ctx.migrate(sql)` - create your own tables (`CREATE TABLE IF NOT EXISTS ...`). It runs once the database is unlocked,
  after sign-in. Never alter the built-in tables. `ctx.add_column(con, table, column, declaration)` adds a column to one
  of your own tables later, every part checked (inside `ctx.on_unlock`, on a `ctx.connect()` connection).
- `ctx.on_unlock(fn)` - run `fn()` once the database is open (also usable as `@ctx.on_unlock`).
- `ctx.unlocked()` - False after a restart until the owner signs in. Background threads should wait while it is False.
- `ctx.audit(text, sid=, hid=, who=)` - add a line to a client's history (`hid`: their client record, for a line not
  about one session).
- `ctx.calendar_entries()` - the sessions as the calendar link shows them; `calfeed.public(entry)` is everything
  about one that may leave the studio.
- `ctx.render`, `ctx.C` (the business rules), `ctx.nice(date)` (a short date), `ctx.long_date(date)` ("December 11,
  2026"), `ctx.money(amount)` (an amount in the studio's currency, "$1,250.00"), `ctx.advance(session_id)`.
- `ctx.saving()` - True inside a request that saves all its changes at its end, or none (1.4). What your plugin just
  recorded there is lost if that save fails, so don't delete the only other copy of it, such as a file on the web host,
  until a later check finds it recorded.
- `ctx.now_local()` - the time now on the studio's clock, as History writes it; `ctx.now_utc()` - the same in UTC;
  `ctx.tz` - the studio's time zone by name ("America/New_York", Settings).
- `ctx.studio()` - the studio as Settings names it: `dict(name=, photographer=, email=, phone=)`, each `""` when not set.
- `ctx.app_version` - this copy of Lumen Aureum's version ("2.0.0"). `ctx.last_backup()` - when the last backup of the
  database was made (ISO time), or `None`.
- `ctx.html_pdf(html, filename)` - turn HTML into a PDF download. `ctx.pdf(html, css=, attachments=, uncompressed=)` - the
  same PDF as bytes, as the app makes its own (its fonts; nothing fetched from anywhere): `css` replaces the page
  rule (`@page { size: Letter; margin: 0.5in; }`), `attachments` is `[(file name, bytes, description)]` carried inside
  the PDF, `uncompressed=True` lets pages be added after it without changing a byte.
- `ctx.safe_back(address)` - a "back" address from a form, kept only when it is a path in the app (else `None`).
- Scripts: inline handlers (`onclick=...`) are refused by the page's security policy. Put script in a
  `<script nonce="{{ csp_nonce() }}">` block and pass values through `data-` attributes, never into the script text.
  The core's `static/ui.js` already handles `data-confirm`, `data-print`, `data-copy`, `data-autosubmit`.
- `ctx.csp(extra)` - the security policy with extra script sources, for a whole page a plugin serves itself.
- `ctx.documents` - every document the studio has signed, whatever its kind (see "Signable documents" below).
- `ctx.links` - pages of your own on the studio's web host, opened from a link the studio sends (see "Link pages").
- `ctx.files` - your plugin's own private files, kept sealed as the app keeps photos and receipts (see "A plugin's own
  files"; interface 1.2).
- `ctx.signed_copies` - the app's own copy of each document your plugin had signed, downloadable while your plugin is
  off or removed (see "Signed copies"; interface 1.3).
- `ctx.network` - the server the owner set in your plugin's own settings (interface 1.2), for a plugin that declares
  `"server set in this plugin's settings"` in `NETWORK`: `ctx.network.set_server(address)` sets it, and returns its
  host name. It is accepted only inside a signed-in owner's POST whose form carries that very address (in any field, as
  typed: an address like `https://dav.example.com/remote.php/dav`, or a host name), and only when your plugin declares the
  place; otherwise it raises `ValueError` and nothing changes (a background call, another address, a plugin that doesn't
  declare it). Setting it writes a History line and shows it on your plugin's row in Settings, Plugins. It is in
  effect at once, and saved with the request that set it. Only the app's own record of it counts: a setting your plugin
  writes itself is no server.
  `ctx.network.server()` is the server set now (its host name or address, or `""`); `ctx.network.clear_server()` forgets
  it (anywhere: it only takes a place away), with a History line. A plugin not made by Lumen Aureum reaches it as if it
  had declared it (see "Plugins not made by Lumen Aureum").
- `ctx.license` - your plugin's license in this studio, for a version that needs one (see "Licenses"; interface 1.4).
- `ctx.switchable(...)`, `ctx.active()`, `ctx.plugin_on(name)` - your switch in Settings, Plugins (above).
- `ctx.on_host_check(fn)` - your own check of the studio's web host (interface 1.4; also usable as
  `@ctx.on_host_check`). The app runs `fn()` each time it checks the web host (Check again in Settings, Online galleries, saving the web host,
  and the daily check), and once after your plugin is turned on (within a few minutes, also after the restart an added
  plugin needs). `fn()` returns `dict(ok=True, text="one plain line")` when what your plugin needs works there, or
  `dict(ok=False, text="the reason, in plain words", tell="what to tell the web host", why="the likely cause")` when it
  doesn't, or `None` when there is nothing to say (no web host set up). `tell` starts "Contact your web host to ..." and
  keeps only what the host needs (a file name, the status it answered); `why` (optional) is the likely cause or the
  background, shown behind a (?) by `tell`. While your plugin is on, Settings, Online galleries shows the last answer
  under what the web host can do: the line, or the reason with what to tell the host under it. A check that raises is
  logged, keeps no answer, and runs again at the next check of the web host. Use `ctx.links` to make and remove
  whatever it tries there, and take it all down again, whatever happens.
- `ctx.prints` - for a lab plugin (see "The lab hook").

## Hooks
Append functions to these (`ctx.hooks.<name>.append(fn)`):
- `nav` - `(label, endpoint)`: a link in the top bar.
- `today` - `fn() -> [dict(text=, link=, sub=)]`: items on the Today page, in its "Also" list. Give an item
  `who=dict(name=, link="/session/<id>", hid=<household id>)` and `when=` (ISO date) to put it on that client's tile
  instead, with its due date.
- `steps` - `fn(session_row) -> [(stage, label, done, section)]`: extra workflow steps that tick themselves.
- `step_actions` - `fn(step_label, session_row) -> dict(verb=, href=)` or None: the button for a step. A share step can
  open its form in place instead: `dict(verb=, post=, fields=, confirm=, form=<a name>, sid=<the session id>,
  share=dict(routes={key: words}, help=))` shows "Ask for a passphrase", ticked, and how it will be given, then posts
  `word` and `route` with `fields`; `say` in `share` (optional) is a line above it, such as what happens to a link
  already sent. An item of `more_items` (the row's More menu: `dict(verb=, post=, fields=, confirm=)`) with its own
  `share` and `form` opens the same form instead of posting at once (Share again). Once shared, `dict(verb=, form=<the same name>, links=[dict(who=, link=, message=,
  word=, given=)])` shows each person's link and passphrase in place, each with its own copy button, and says to send
  them separately (`message`: what Copy the link copies, else `link`; `word`: the passphrase, or empty; `given`: how it
  will be given, in words). Never put a passphrase in `verb`, a notice, an address or a History line.
- `step_notes` - `fn(step_label, session_row) -> str` or None: a short line shown under a step on the Today page and the
  session page.
- `session_actions` - `fn(session_row) -> [dict(what=, verb=, post= or href=, fields=, theirs=, since=)]`: things to do
  (or to wait for, with `theirs=True`) that belong to the session as a whole, whatever its stage. Each shows once, on
  the Today page and the session page.
- `client_checks` - `fn(session_ids) -> dict(got=[phrase, ...], failed=bool, read=bool, more=[sentence, ...])` (`more`: what else to say, 1.4): Check now, on the client page's From the
  client line at the top of its needs-you block (rows on the Today page waiting on the client post to `client_check_now`
  too). Read, for just those sessions, what the
  client can send through the web host, record it as the regular check does (with its own History lines), and say each
  thing that came in as a short phrase ("1 new print order"); `failed=True` when some of it could not be read now, and
  `read=True` when some of it was read, whether or not anything was new (left out: not said). When something failed
  and nothing at all was read, the page says it can't be checked right now, never "nothing new". The
  app joins every plugin's phrases into the one note shown in place. Anything new a client can send (a session link,
  say) plugs in here, so the page keeps one Check now.
- `client_online` - `fn(session_ids) -> dict(n=, at=)`: how many things of the client's are online to check, and when
  the app last read them (epoch seconds or None). The From the client line shows whenever any plugin says n > 0.
  A row a plugin marks `client_check=True` keeps its Check now on the Today page; on the client page it gives way to the
  line.
- `document_checks` - `fn(document_ids) -> dict(got=[phrase, ...], failed=bool, read=bool)`: Check now, on the page of a
  document not tied to a session (a vendor agreement, a second shooter agreement), as `client_checks` is for a
  client's sessions: read what was received for just those documents, record it (mark it signed with
  `ctx.documents.mark_signed`), and say each thing that came in as a short phrase.
- `document_online` - `fn(document_ids) -> dict(n=, at=)`: how many of those documents wait online for their signer.
- `signed_by_hand` - `fn(document_ids) -> sentence or None`: those documents were just marked signed by hand (a paper
  copy was received). If one waits online, take its link down; the sentence is shown to the owner. Before the owner marks
  it, the app says the link will stop working when `document_online` counts the document.
  The document's page shows Check now whenever any plugin says n > 0.
- `document_removing` - `fn(document_ids) -> sentence or None`: the owner is removing those documents. If one waits online,
  read what was signed there first (mark it signed with `ctx.documents.mark_signed`: it then stays), else take its link
  down.
- `sessions_deleting` - `fn(session_ids) -> sentence or None`: the owner is deleting those sessions, and nothing is gone
  yet. Read what waits online for them; a sentence keeps them all and is shown to the owner. Purging a client and a
  database reset don't ask it: everything goes there, as the owner typed to confirm.
- `sessions_deleted` - `fn(session_ids) -> sentence or None`: those sessions' records just went. Take down at once what you
  put online for them; a sentence is shown with "Deleted 1 session". It also runs once a client is purged (their sessions
  under Recently deleted included, and with an empty list for a client with none): those can't be brought back, so keep
  nothing online for them.
- `client_purging` - `fn(session_ids, household_id) -> sentence or None`: shown where the owner purges a client, before
  anything goes. Say what you have online for them and what becomes of it.
- `links_taken_down` - `fn(link_ids)`: the owner took these links down in Settings, under Signing links still online (a
  list for signing links only). Their folders are down already: note it in your tables.
- `host_changing` - `fn() -> sentence or None`: shown where the owner replaces the web host. Say what of yours is on the
  one in use, and what to do about it.
- `reset_pages` - `dict(count=fn() -> int, take_down=fn(job) -> (came down, still there))`: pages your plugin put on
  the web host that a database reset would leave behind with nothing tracking them (the reset empties your tables
  too). `count` says how many are online now: the reset names them beside the galleries ("Take the 1 gallery and 3
  other pages down from the web host") and takes them down with the galleries when the owner leaves that ticked.
  `take_down` runs before the records are wiped; `job` is None or a dict whose `done` and `total` you may count. Return
  how many came down, and how many could not (the reset says they stay on the web host). With `keep=("your_table",)`,
  a reset that takes pages down leaves that table of yours alone: list there what is still to come down, with nothing
  about a client, and take it down at your `regular_check` (the reset then says they are tried again).
- `step_labels` (a dict) - `{step label: short label}` for tiles.
- `step_icons` - `(words, Material Symbol name)`: an icon for steps whose title contains one of the words.
- `session_tabs` - `fn(session_row) -> (title, count or None, html)` or None: a section on the session record.
- `session_panels` - `fn(session_row) -> html or None`: shown in the shoot section.
- `stage_blocks` - `fn(session_row) -> [(title, html)]`: sections in the right column of the client screen.
- `detail_locations` - `fn(session) -> [dict(time=, name=, note=)]` or None: the places on the session sheet sent to
  the client, each with a time and a note (one or more lines) under its name (the first plugin that answers wins;
  otherwise the session's own Where list).
- `search` - `fn(term) -> [dict(title=, rows=[dict(text=, sub=, link=)])]`: extra sections in search results.
- `guards` (a dict) - `ctx.hooks.guards.setdefault("gallery_upload", []).append(fn)` where
  `fn(proceed, **details) -> bool or str`: return True to hold the action and call `proceed()` when it may go ahead.
  Return a short sentence instead of True to hold it with your own words for the wait (shown on the gallery and on the
  Today page; otherwise "Upload on hold"). A held gallery upload also gets `give_up(words)`: call it when the upload
  will
  not go ahead, and the gallery is ready to upload again with your words beside its Upload button. `details` for a gallery upload: `sid`, `gallery_id`, `n_files`, and `update=True` when a rebuilt
  gallery goes over the one already online (the copy online stays up meanwhile). Moving every gallery to a new host
  asks once: `move=True`, `n_galleries`, `n_files`, with `sid` and `gallery_id` None. The studio page's upload asks the
  same guard: `site=True`, `n_files`, `site_url`, with `sid` and `gallery_id` None (taking the site down adds
  `remove=True`). Taking the old copies down from an
  earlier web host asks it too: `remove=True`, `earlier_host=True`, `n_hosts`, with `sid` and `gallery_id` None;
  removing gallery folders this studio doesn't know asks it with `remove=True`, `earlier_host=False`, `n_folders`.
  Every ask also carries three fields that say what a yes releases, so a guard that asks someone can show exactly
  that and bind the answer to this one request: `kind` (one of `upload`, `update`, `move`, `remove-from-host`,
  `publish-page`, `put-back-page`, `take-down-page`, `remove-page-file`), `summary` (a short neutral sentence with
  counts, never a client name or a gallery link ID, for example "Move 3 galleries (412 encrypted photos) to the new
  web host"), and `action_id` (random, new for every ask, even two asks that read the same). `n_files` is always
  present (0 for a removal counted in hosts or folders). A guard written before these fields existed keeps working.
- `type_panels` - `fn(type_dict) -> html or None`: a section of a session type's page (Settings, Session types), below
  the type's own form. Give it its own form posting to your own route (the Equipment plugin's packing list does).
- `settings_parts` (a dict, set a key) - `{name: dict(export=fn(con), check=fn(raw), apply=fn(cleaned))}`: your part of
  the settings file (Settings, Export and Import, and the copy in each backup), under `"plugins": {name: ...}`.
  `export` returns a JSON value, or None to leave it out; `check` cleans what a file brings (raise ValueError with the
  words to show: nothing in the file is applied); `apply` writes it, after the file's rules (session types included),
  and returns notice lines. Settings only: never client records or secrets. The Equipment plugin's packing lists use it.
- `settings_tabs` - `(label, endpoint, sub)`: a page of your plugin's own settings, listed under Plugins in Settings.
  Add the endpoint to `ctx.app.jinja_env.globals["SETTINGS_ENDPOINTS"]` so it opens beside the Settings list.
- `tax_rules` - `fn(sale, taxes) -> {tax key: dict(on=, rate=, note=)}`: when a tax applies, and at what rate, for a
  sale (each part optional; `True` or `False` alone means on or off). `sale` is `dict(session_id=, address=, type=)`
  (`session_id` None for a print order, whose address is where it ships); `taxes` is the list in Settings, Taxes
  (`key, name, rate, included, default`). Rules run in order, a later one over an earlier one; `note` shows beside the
  tax's switch on the session. They apply to open quotes only: once the client says yes, each tax is kept as it was,
  and a switch set on the session by hand always wins. `plugins/examples/city_tax.py` is a complete one: a city that
  adds its own tax for clients inside it. Files in `plugins/examples/` are never loaded from there; copy one into your
  plugins folder to use it.
- `on["session_created"]` - `fn(session_id)`; `on["stage_changed"]` - `fn(session_id, old_stage, new_stage)`;
  `on["gallery_window_changed"]` - `fn(session_id)`; `on["records_deleted"]` - `fn(session_ids, household_id)`, run
  inside the step that deletes those sessions (`household_id` is set when the whole client is erased, `None` for one
  session, and the same call is made when a restore deletes them again). Clear every personal detail your own tables
  keep about them there (names, emails, phones, free-text notes); an amount or a date may stay, without a name.
- `held_records` - `fn(session_id) -> [dict(what=, verb=, href=)]`: records your plugin keeps for a session that must
  not go with an ordinary delete. Such a session is official, as one with a signed document or a payment is: Delete and
  Reset client archive it, whole, instead of deleting it (the archive note names `what`, a few plain words such as "a
  record kept by your plugin"). Purging the client still removes it, and the purge form offers each `href` first, as a
  button with your `verb` ("Download the ..."). Answer for a session whatever your switch says: the records are kept
  while the plugin is off.
- `regular_check` - `fn()`: run at the end of the app's regular check of the web host (galleries and link pages), every
  few minutes while the studio is unlocked and online galleries are on. One that raises is logged; the others still run.
- `document_actions` - `fn(document_row) -> [dict(verb=, href=)]`: links shown on that document's row on the session's
  Paperwork, and on the page of a document such as an addendum or a second shooter agreement, as quiet buttons (a
  download of something your plugin keeps for it). `href` must be a path in the app.

Through `ctx.app.config`:
- `ep_words` (dict) - `{endpoint: "plain sentence"}` for the history line of your POST routes.
- `quiet_endpoints` (set) - POST routes that should not appear in history at all.

The app's pages and actions a plugin may point to with `url_for` (the rest of the app's addresses are not part of the
interface): `home` (the Today page), `session_edit` (`sid`: a session's page; its sections have anchors such as
`#paperwork`),
`client_view` and `client_stage` (`hid`: a client's record and their client page; `?s=<session id>` picks the
session), `agreement` (`sid`) and `release_doc` (`did`), `sdoc_doc` and `sdoc_page` (`did`: a studio document and its
own page), `quick` (`sid`, POST: the app's own Mark signed, with `act=sign` and `kind=agreement` or `kind=release`, as
its buttons post it), `vault_backup_now` (POST: Make a backup now), and `static`. A document's `href` (below) is its page.
After a POST, set `flask.session["notice"]` to one plain sentence to show it on the next page.

## Signable documents
Every document the studio has signed is listed the same way, whatever its kind: the session agreement, the releases,
an addendum to an agreement, a second shooter or associate agreement, the photo license and the copyright transfer, a
vendor image-sharing agreement, a portfolio and social media consent, a liability waiver, the client's acceptance of a
numbered quote, a custom document the studio wrote in the app, and any kind added later. A plugin can list a session's
signable documents or the ones not tied to a session, get one document's printable page and who signs it, and mark one
signed with a note saying how. Core keeps each document's words, its signers, the studio's own signature and its signed
copy; on paper, every document is printed and marked signed by hand, whatever a plugin does. Call these inside a
request (a route of your plugin, or a hook), or with only the app's context (background work, inside
`with ctx.app.app_context():`): they read and write the open database and render the app's templates, and give the
same pages, fingerprints and links either way. Links are paths in the app (`/documents/7/document`), never a host
name. Outside a request each change is saved at once.

| Call | Returns |
|---|---|
| `ctx.documents.kinds()` | `[dict(key, name, short, signs, studio_signs, session, builtin)]`: every kind. `short` is its noun for a sentence, in lower case ("addendum", "liability waiver"). `signs` is `client`, `subject`, `agreement signers`, `named`, `studio` (the studio alone signs it) or `chosen` (the document says: its client, or someone named); `session` is `required` or `optional`. `studio_signs` is the kind's rule; a document's own `studio.signs` is what counts for it. |
| `ctx.documents.signable(session_id=None)` | A session's signable documents (for a session in a plan, the plan's one agreement), or with no `session_id` the ones not tied to a session: a list of documents as below. |
| `ctx.documents.document(document_id)` | One document as below, by the id of any of its rows; `None` when there is none. |
| `ctx.documents.of_client(household_id)` | The ids of every document of one client: those of their sessions, and those someone on their record signs or is about, on no session or on another client's (interface 1.4). |
| `ctx.documents.printable(document_id, approved=False, again=False)` | The document as below, plus `html` (the page exactly as its PDF is made, with no buttons), `fingerprint` (a value to keep and compare as it is: it changes whenever a word, amount, name, picture or their order on the page would, never with the page's styles or an update of the app), `sample` (true while the page prints as the SAMPLE wording) and `price` (an agreement's price as its page states it, `dict(total, deposit, balance_rule, plan, deposit_paid)`: amounts as `ctx.money` takes them, `balance_rule` when the balance is due in words, `plan` true for a plan's agreement, `deposit_paid` true once its deposit has been paid; `None` for every other kind). `None` when there is none. While the wording is the SAMPLE, the page keeps its SAMPLE notice but leaves out the notice's Edit and review link (the PDF hides it when printed), so none of the page's text is hidden. With `approved=True`, the page as it will print once its wording is approved (no SAMPLE notice), to show what approving gives before asking: nothing is approved, and a document with no wording to approve prints as it is. An agreement that went out keeps what it said then of its deposit (already paid, or due on signing) and of the minors photographed; with `again=True` it reads as the newer copy that would take that one's place, with both as they stand now. While the page can't be final (a fill-in in its words that can't be filled), `html` and `fingerprint` are `None` and `waiting` says which. A signed document, or an agreement one of its signers has signed, prints as it was signed, as its PDF does. |
| `ctx.documents.mark_signed(document_id, source, day=None, fingerprint=None, document_sha256=None)` | Marks one document row signed and records it in History with `source` (your words: how it was signed). `day` is an ISO date, today when left out, never in the future. With `fingerprint`, it is refused if the page changed since you read it. `document_sha256` is the SHA-256 your signed copy prints as the document's fingerprint, if it prints one: an addendum to a signed agreement names the agreement by that number, and by none when you give none. It is refused when nobody is named to sign it yet, when its session is archived, and when its page reads differently now than when the studio signed it or it was marked sent (the studio's signature, or the sent mark, comes off, and it's recorded in History). Raises `ValueError` with the reason when it can't be marked (nothing changes); otherwise returns the document. |
| `ctx.documents.mark_sent(document_id, source, again=False)` | Marks one document sent, as the owner's Mark sent does, when your plugin sent it to whoever signs it: its step now waits on the signer, and "Marked the ... sent" is recorded in History with `source` (your words: how it went, in brackets). An agreement is marked for every signer at once. Nothing changes when it is already marked sent, unless `again=True`: the agreement you read with `printable(..., again=True)` went out in place of the earlier copy, so it was sent today and keeps the text of this copy (never once one of its signers has signed). Raises `ValueError` with the reason when it can't be (it is signed, its session is archived, or a studio document still waits for something, such as the studio's signature; nothing changes); otherwise returns the document. |
| `ctx.documents.mark_unsigned(document_id, source)` | Marks one signed document row not signed, open to be signed again, as the app's own Mark not signed does: it stays marked sent, a signed copy is kept with the older copies, and it's recorded in History with `source` (your words: why). An agreement is marked for the one person whose row it is. A quote acceptance's session stays booked (see History for how to undo that). Raises `ValueError` with the reason when it can't be (it is not marked signed, or its session is archived; nothing changes); otherwise returns the document. |
| `ctx.documents.approve_wording(document_id)` | Approves the wording the document falls under (its `wording`), exactly as the owner's Approve this wording on its page does (a custom document: Reviewed on its wording page), with the same History line: it stops printing as the SAMPLE, and so does every other document on that wording. Nothing changes when it is already reviewed. Raises `ValueError` with the reason when it can't be approved (a signed document keeps the text it was signed with, and an archived session's documents never change); otherwise returns the document. Ask the owner first: approving makes the wording theirs. |

A document is `dict(id, kind, name, title, short, session_id, status, sent, signed, signers, studio, waiting,
waiting_code, ready, href, signed_source, reviewed, wording, about, signs, signs_for, session, household_id,
company)`, and
for an agreement `ask` (what the owner must answer before it goes out, or `None`: `dict(text, person, name, minors,
post, answers)`, `answers` a list of (a button's words, the fields it posts to `post`, with your `back`): show it where
you would offer to share it, and share nothing until it is `None`) and `minors` (how many of the people its session photographs are under age that day, as the agreement
counts them when it says a parent or guardian agrees to it for them; 0 when nobody who signs it can agree for a minor:
a grandparent, a business contact, a couple). Each of an agreement's `signers` has its own `minors` too:
- `short` is its noun for a sentence: the kind's `short` ("addendum", "property release" for a property release; a second shooter's is its title,
  "second shooter agreement" or "assistant agreement"),
  and for a custom document its own title as the studio typed it ("Album approval"; `kinds()` keeps "custom document"
  for the kind).
- `company` is the company whoever signs it signs for (a business client's, a vendor's), or "" when each signs for
  themselves.
- `status` is `needed`, `sent` or `signed`; `sent` and `signed` are ISO dates or `None`.
- `signers`: `[dict(name, email, person_id, document_id, signed)]`, in order, named as the page names them, each with
  their email (the person's own, or for a name typed on the document, that of someone of that name on the client's
  record; `""` when there is none). An agreement has one row per person who signs it: mark each signer's own
  `document_id`; a lone row from before Who signs is the first adult who could sign, as the agreement says. A release
  is signed by the name on its Signed by line, else by the person it is about, or for a minor on the session's day by
  the first parent or guardian on record (no signer when none is; a minor guest or a property has one only once a name
  is typed). Every other kind is one row, marked once its signers have all signed. A kind the studio alone signs has
  no signers: once the studio has signed it in the app, marking it signed completes it.
- `signs`: who signs this document, as `kinds()` says, with `chosen` settled by the document itself (`client` or
  `named`). `signs_for`: the minor the signers sign for, as the page reads it (an agreement for a client under age, a
  release, a consent or a waiver about a minor, signed by a parent or guardian on their behalf), else `""`.
- `session`: the session it belongs to, as the document names it, `dict(id, client, what, date)`: `client` the
  client's name, `what` the session as documents call it ("Family session", or its event's name), `date` its day (ISO,
  or `None`; a release at an event, the event's). `None` for a document not tied to a session. `household_id`: the
  client record it belongs to (its session's client, or for one not tied to a session the record of the person it
  names, if they are on one), for `ctx.audit(..., hid=)`; `None` when there is none.
- `studio`: `dict(signs, name, signed_at)`. Where `signs` is true the studio signs first: the owner signs in the app
  (typed name and time) before the document can go out or be marked signed. `signed_at` is that moment in UTC with its
  offset (`2026-12-11T20:31:05+00:00`), or `None`; the app shows it on the studio's clock.
- `waiting`: why it can't go out or be marked signed yet (`""` when it can); `ready`: it can be signed now.
  `waiting_code` says the same as a code to act on (`None` when it can): `studio_first` (the studio signs it first),
  `no_signer` (nobody to sign it yet), `incomplete` (a part of its form to fill in), `unfilled_field` (a fill-in in a
  custom document's words that can't be filled), `no_words` (a custom document with no words yet), `no_agreement` (an
  addendum whose session has no agreement), `stale` (an addendum whose agreement reads differently now, in its date
  or place, than when the addendum was made: save it again), `replaced` (a newer quote replaced the one it accepts), `quote_changed`
  (the session's quote changed since), `quote_gone` (the quote it accepts is gone), `event_letter` (a family at a group
  event receives the event's letter) or `wrong_letter` (the session's client receives the other letter). The text
  may change between versions; the codes don't.
- `reviewed`: its page no longer prints as the SAMPLE wording (once signed, as its signed copy reads). `wording`: the
  wording it falls under, `dict(doc, type)`: `doc` is the wording's name (`agreement`, `release`, `addendum`,
  `waiver`, ...; `terms` for a quote acceptance, whose words are its quote's terms; `custom` for a custom document's
  own words) and `type` the session type when the wording is that type's own (the terms always are), else `None`.
  `wording` is `None` when there is nothing to approve: once signed (an agreement once any signer has), or a quote
  acceptance whose quote is gone.
- `about`: who a release, a consent or a liability waiver is about, `dict(person_id, name, minor)`, where `minor` is
  whether they are a minor on the session's day (today when it has none), as the page reads it. `person_id` is `None`
  for a guest named only on a release, and for a property release, which is about the property as it names it
  (`minor` false). `None` for every other kind, or a document whose person was taken off the record.
- `href`: its page in the app. `signed_source`: the note it was marked signed with (`""` for one marked on Paperwork).
- An addendum names its agreement by the agreement's date and fingerprint as they were when the addendum was made or
  last changed, so the agreement being sent or signed later never changes the addendum's page or its fingerprint.
- Marking a quote acceptance signed records the client's yes to that quote, as the app's own Book it does (the session
  moves on to Booked). Marking a session's agreement or release signed settles its steps as the app's own Mark signed
  does.

Use `document_actions` (above) to add your own buttons to a document's row.

## Link pages
A plugin can put a page of its own on the studio's web host (the one online galleries use), for someone the studio
sends a link to: a form to fill in, a questionnaire, anything they read and answer. The app's own building blocks do
the hard parts, exactly as galleries and the studio page use them. Each link is a session link: a folder on the web
host named by its link ID (`s-` and 23 characters). Whatever you put there should be encrypted under a key that
travels only in the link (after `#`), so the web host holds nothing readable. What the person sends back is sealed in
their browser to the studio key with the link's key mixed in (the sealed format, purpose `reply`,
`docs/sealed-format.md`), kept on the web host by a host script, unread, and opened only in the app.

| Call | Returns |
|---|---|
| `ctx.links.ready()` | True when a web host that runs scripts (PHP) is set up; static storage can't take an answer. |
| `ctx.links.base_url()` | The web host's public address, as Settings has it (`""` when none is set). A link is `<base>/<link ID>/#...`. |
| `ctx.links.new_id()` | A new session link ID: the name of its folder. The app records that your plugin made it. |
| `ctx.links.of_former_signers(household_id)` | The links your plugin made for someone since taken off this client's record, or replaced as a document's signer: `ctx.documents.of_client` no longer leads to all of them. Ask it in `records_deleted` when a whole client goes. |
| `ctx.links.can_come_back(link_id)` | True while a session under Recently deleted holds this link: bringing the session back brings back your rows of it. False once the session or its client is gone for good. |
| `ctx.links.place()` | Which web host is set up now: `dict(id=, name=)`. Keep `id` with a link you put up: when it differs later, the link is on an earlier web host, which `host()` no longer reaches. `name` is its address, for the studio to read. `host(id)` gives an earlier web host's files while the app still has its settings, else raises `LookupError`. (1.4) |
| `ctx.links.host()` | The web host's files, for session link folders only: `put(name, bytes, content_type)`, `get(name) -> bytes`, `list("<link ID>/") -> [names]`, `delete(name)`, `remove_folder("<link ID>/")`. A name is `"<link ID>/<file>"`; any other name (a gallery's, a lab plugin's folder) raises `ValueError`. `put`, `delete` and `remove_folder` take only a link your plugin made with `new_id()`: another plugin's link, or one no plugin made, raises `ValueError`. A plugin not made by Lumen Aureum puts only static files (a plain name ending `.html`, `.js`, `.css`, `.json`, `.txt`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.pdf`, `.zip` or `.las`) and the app's own host script (`scripts()["sealed_php"]`, byte for byte, under a plain `.php` name); anything else, such as a script of its own or `.htaccess`, raises `ValueError`. Raises when no web host is set up. |
| `ctx.links.fetch(url, timeout=10, form=None, phone=False)` | GETs one address on the studio's own web host as the app's host checks do (its certificate rules): `(status, body bytes)`. Any other address raises `ValueError`; no answer raises `OSError`. To check that the host serves what you put there. With `phone=True` (interface 1.4) it GETs it as a phone's browser does when your page fetches it (a phone browser's User-Agent and Accept headers), so the host can't tell your check from a person's visit by how it asks. With `form` (a dict of names and values; interface 1.4) it POSTs the form there instead, as a phone's browser posts a form from a page in that folder (a phone browser's User-Agent, the host's Origin, the form encoded as a browser encodes it), to check that the host takes what a person sends from your page. |
| `ctx.links.scripts()` | `dict(sealed_js=, passphrase_js=, sealed_php=, script_set=)`: the app's sealed format in the browser, the block the gallery page compares a passphrase with, the host script that keeps a sealed answer (bytes), and the version of the app's host scripts. Put them on your page as they are, so your page reads and seals exactly as the app does. |
| `ctx.links.studio_key()` | The studio key's public half (raw bytes): what the page seals an answer to. |
| `ctx.links.open_reply(envelope, link_id, link_key)` | An answer sealed on a link page (purpose `reply`, `link_key` the link's 32-byte key), opened: its bytes. Raises `ValueError` when it can't be opened as an answer for that link. |
| `ctx.links.seal_reply(data, link_id, link_key)` | `data` (bytes) sealed exactly as your page seals an answer in the person's browser (purpose `reply`, to the studio key, `link_key` the link's 32-byte key, bound to `link_id`): the envelope's bytes, which `open_reply` opens. For your own check that a link page works end to end, with `fetch(..., form=)` (interface 1.4). |
| `ctx.links.open_receipt(envelope)` | What a host script noted on taking an answer in (purpose `receipt`, sealed by the host to the studio key), opened: its bytes. Raises `ValueError`. |
| `ctx.links.passphrase()` | A new five-word passphrase, as the app makes for galleries. |
| `ctx.links.passphrase_key(link_key, link_id, words)` | The key of a link that also needs a passphrase (base64url, as `link_key` is given): the gallery's own derivation, so the passphrase block opens it. |

Collect answers at the app's regular check (the `regular_check` hook) and from Check now (`client_checks`). Take a
link's folder down when it is done with: nothing else will.

## A plugin's own files
A plugin can keep files of its own (a receipt, a scan, a document someone sent) exactly the way the app keeps photos
and receipts: each sealed on disk under a key of its own, the key kept in the encrypted database and also sealed to the
studio's master key beside the file (so the master key alone recovers it), copied to the backup location, and rekeyed
with the photos when the master key changes. They belong to no session and never show in a session's photos. Each file
belongs to the plugin that kept it: another plugin can't read, describe or delete it. The work is the app's, so the
network watch counts it as the app acting (see "Plugins not made by Lumen Aureum"). Interface 1.2.

| Call | Returns |
|---|---|
| `ctx.files.keep(name, data)` | Seals and keeps `data` (bytes, up to 256 MB, held in memory) under the file name `name`: its reference, a string. Keep the reference in your own table. Raises `ValueError` for an empty file, one over the limit, or a name the app can't keep. |
| `ctx.files.read(ref)` | The file's bytes, unsealed in memory (nothing is written to disk). Raises `ValueError` when `ref` is not one of your plugin's files; `OSError` or `ValueError` when its sealed copy can't be read here now (after a restore, the app copies it back from the backup location on its next pass). |
| `ctx.files.info(ref)` | `dict(name, size, kept)` (`kept` in UTC, `"2026-12-12 14:05:00"`), or `None` when it is not one of your plugin's files. |
| `ctx.files.delete(ref)` | Deletes the file: its record, then its sealed bytes and key, and its backup copy on the next pass. `True`, or `False` when your plugin has no such file. |

The Equipment plugin's receipts, kept before interface 1.2, are its own files here too.

## Signed copies
A plugin that has documents signed (an agreement, a model release) hands the app the finished signed copy and its
record, one file per document, as soon as it is signed. The app keeps it in its own encrypted database, beside the
document, and goes with the document when the document goes. While your plugin is on, your own Download link shows
(`hooks.document_actions`); while it is off, or after it is removed, the app shows its own "Download the signed
<label> and its record" on the document's row instead, so what was signed never needs your code to get out.
Interface 1.3.

| Call | Returns |
|---|---|
| `ctx.signed_copies.keep(document_id, data, name, label="document")` | Keeps (or replaces) the signed copy of the document with id `document_id` (a row of `ctx.documents`): `data` its bytes (up to 32 MB), `name` its file name (`"signed-agreement.zip"`: letters, digits, dots, dashes, underscores), `label` the words for it (`"agreement"`, `"model release"`). Raises `ValueError` for a document that isn't there, an empty or oversized file, a name or label the app can't use, or a document whose signed copy another plugin keeps (a plugin replaces only its own). Call it inside the request or step that records the signing, so both are saved together. |
| `ctx.signed_copies.has(document_id)` | `True` when the app keeps a signed copy of that document from your plugin. |
| `ctx.signed_copies.forget(document_id)` | Drops your plugin's signed copy of that document: `True`, or `False` when there is none. |

A plugin that signed documents before interface 1.3 can hand over each one it holds when it starts (look first with
`has`), so they are kept too.

## Licenses
A plugin version can say, in its signed manifest, that it runs only with a license for the studio (`"license":
"required"`). The studio then keeps that version only with a license for its own key, checked again at every start;
nothing is checked online, nothing reads the clock, nothing expires, and nothing can take a license back. A later
version can leave the line out, and then needs none. A license comes with the plugin file made for the studio, or from
the studio's page at the seller who sold it (`plugin_license.py` describes the record).

A trial license allows a number of finished uses. Your plugin says what one use is and reports each finished one; new
work may start while some are left, and work already started always finishes. A plugin that needs no license sees
`"not needed"` and may always start, so the same code runs licensed or not.

| Call | Returns |
|---|---|
| `ctx.license.noun(one, many)` | At register: the words the studio counts a trial in (`"use"`, `"uses"`), shown on your row in Settings, Plugins. |
| `ctx.license.state()` | `dict(kind, limit, used, left, order)`: `kind` is `"not needed"`, `"paid"`, `"trial"` or `"none"`; `limit`, `used` and `left` count a trial's uses (`None` when there is no limit); `order` is the seller's order number. |
| `ctx.license.may_start()` | `True` when new work may start: no license needed, a paid license, or a trial with uses left. Ask before starting new work, never before finishing work already started. |
| `ctx.license.count(key)` | Records one finished use under `key` (any text up to 120 characters; the same key again counts once), and returns how many are left (`None`: no limit). Call it when the work comes back finished. |
| `ctx.license.buy_link()` | The studio's own Buy address for your plugin (open it in a new tab, from a link or a form: it goes on to the seller's page with the studio's plugin key filled in), or `""` when the plugin list doesn't sell it. |

A manifest can also name the plugin's own license text (`"terms": "<a file beside your .py>"`): the owner reads and
accepts it before the plugin is added, and again when an update brings a changed text. The studio keeps what was
accepted, and when (Settings, Plugins, Read its license).

## The plugin interface
Everything this guide documents is the plugin interface: the `ctx` calls, the hooks, the `ctx.app.config` keys, the
app's pages and templates listed above, and the shape of what each call returns. Anything else in the app (its tables,
its modules, its functions, other pages) can change in any release; a plugin that reaches for it breaks without
warning. Its version is `ctx.api_version`, now `"1.4"`.

Interface 1.1 (Lumen Aureum 2.0) adds one field, `NETWORK`: what a plugin connects to (see "Plugins not
made by Lumen Aureum"). Nothing of 1.0 changed, so a plugin written for 1.0 runs as before; one that names 1.0 and has no `NETWORK`
is treated as declaring that it connects to nothing.

Interface 1.3 (Lumen Aureum 2.0) adds `ctx.signed_copies` (see "Signed copies"). Nothing of 1.2 changed.

Interface 1.4 (Lumen Aureum 2.0) adds `ctx.on_host_check` (a plugin's own check of the web host, shown in Settings,
Online galleries, with an optional `why` behind a (?)), `form=` and `phone=` on `ctx.links.fetch` (a form posted,
or a file fetched, as a phone's browser does it), `ctx.links.seal_reply` (an answer sealed as a link page seals it) and `ctx.license` (see
"Licenses"), `ctx.documents.mark_sent` (a document your plugin sent, marked sent) and the hooks `document_checks`,
`document_online` (Check now on a document not tied to a session), `signed_by_hand` (a document marked signed on
paper), `document_removing` (a document about to be removed), `phone` in `ctx.studio()`, `document_sha256=` on `ctx.documents.mark_signed`, and `reset_pages` (pages of yours a reset takes down).
Nothing of 1.3 changed.

**Every `ctx` call, and the interface it arrived in.** A plugin that names an interface may use every call listed at
that version or below.

| Interface | Calls |
|---|---|
| 1.0 | `ctx.name`, `ctx.api_version`, `ctx.app` (`get`, `post`, `route`, `url_for`, `logger`, `config`, `jinja_env`, `app_context`), `ctx.hooks` (every hook under "Hooks"), `ctx.q`, `ctx.x`, `ctx.connect`, `ctx.migrate`, `ctx.add_column`, `ctx.on_unlock`, `ctx.unlocked`, `ctx.audit`, `ctx.calendar_entries`, `ctx.render`, `ctx.C`, `ctx.nice`, `ctx.long_date`, `ctx.money`, `ctx.advance`, `ctx.now_local`, `ctx.now_utc`, `ctx.tz`, `ctx.studio`, `ctx.app_version`, `ctx.last_backup`, `ctx.html_pdf`, `ctx.pdf`, `ctx.csp`, `ctx.safe_back`, `ctx.switchable`, `ctx.active`, `ctx.plugin_on`, `ctx.documents` (every call under "Signable documents"), `ctx.links` (`ready`, `base_url`, `new_id`, `host`, `fetch`, `scripts`, `studio_key`, `open_reply`, `open_receipt`, `passphrase`, `passphrase_key`), `ctx.prints` |
| 1.1 | `NETWORK` (a field of the plugin, not a call) |
| 1.2 | `ctx.files` (`keep`, `read`, `info`, `delete`), `ctx.network` (`set_server`, `server`, `clear_server`) |
| 1.3 | `ctx.signed_copies` (`keep`, `has`, `forget`) |
| 1.4 | `ctx.on_host_check`, `ctx.saving`, `ctx.links.fetch(..., form=, phone=)`, `ctx.links.seal_reply`, `ctx.links.place`, `ctx.links.host(place)`, `ctx.links.can_come_back`, `ctx.links.of_former_signers`, `ctx.license` (`noun`, `state`, `may_start`, `count`, `buy_link`), `ctx.documents.mark_sent`, `ctx.documents.of_client`, `ctx.documents.printable(..., again=)`, `ctx.documents.mark_signed(..., document_sha256=)`, and the hooks `document_checks`, `document_online`, `signed_by_hand`, `document_removing`, `sessions_deleting`, `sessions_deleted`, `client_purging`, `links_taken_down`, `host_changing` and `reset_pages`; `more` in what `client_checks` and `document_checks` return |

`ctx` also carries a few calls the app's own built-in plugins use. They are not in this table, so they are not part of
the interface: they can change or go in any release, and the check below names them.

Interface 1.2 (Lumen Aureum 2.0) adds `ctx.files` (a plugin's own sealed files), `ctx.network` (the server set in a
plugin's own settings), wildcards such as `"*.icloud.com"` in `NETWORK`, and the named places `"previous web hosts"`,
`"your photo storage"` and `"server set in this plugin's settings"`. Nothing of 1.1 changed. A plugin that uses them and
must also run on an older copy can look for them first (`getattr(ctx, "files", None)`) and keep its older way there;
a `NETWORK` entry an older copy can't read makes that copy treat the plugin as connecting to nothing.

**Say which version your plugin needs.** At the top of the plugin file, beside its own constants:
```python
PLUGIN_API = "1.1"        # the plugin interface this plugin needs (plugins/README.md)
```
The app reads it before it calls `register(ctx)`. **The compatibility rule:** a plugin names the interface it needs; one
that needs a newer interface than the app has is never run, and Settings, Plugins says why ("it needs plugin interface 1.1, and this copy of Lumen Aureum has
1.0: update Lumen Aureum to use it"). A value that is not a version (write it like `"1.0"`) is refused the same way.
A plugin that names none is run as before. A published plugin's package also names the oldest app it runs on
(`min_app`, above), checked when it is added and at every start. The app's version is compared by its number alone: a
pre-release or build tag after it counts as that number (`2.0.0-rc1` runs what `2.0.0` runs). A copy with no `VERSION`
file (a developer's own checkout, version `dev`) runs any `min_app`; any other version that does not start with a number
runs none.

**What a version number promises.** The minor number goes up when calls, hooks or fields are added (1.0 to 1.1); a
plugin written for 1.0 keeps working on 1.1. The major number goes up only when something documented is taken away.
**A documented call, hook or field that is replaced keeps working for at least one major version after the release
that replaces it**: replaced in 1.x, it still works throughout 2.x and is removed no earlier than 3.0. Until it goes,
this guide keeps it, marked "Deprecated since <version>: use <its replacement>", and says when it may go.

Deprecated calls: none yet.

**Check a plugin.** `tools/check_plugin_api.py <plugin.py>` reads a plugin's code without running it and prints every
place it reaches past the interface: importing the app's own modules (`app`, `db`, `sealed`, ...; also through
`importlib.import_module` or `__import__`, under another name too), flask's
`current_app` or `g`, a function's `__globals__` (or a frame's `f_globals`) or the app's `view_functions`, a `ctx`
call, hook or `ctx.app` part this guide does not document (also asked for by name, `getattr(ctx, "...")`, or through
`vars(ctx)` or `vars(type(ctx))`), `ctx.app.config` keys that are neither documented nor the plugin's own, SQL on a table
the plugin did not create, `url_for` of an app page not listed above, an app template not listed above, and a
`NETWORK` the app can't use. It reads only what is written plainly: it follows `ctx` and the import functions through
plain names (`c = ctx`), not through a dict or list that holds them, or a name worked out as it runs. It exits 1 when it finds any. Run it in your plugin's own tests, so a reach past `ctx` fails there:
```python
import subprocess, sys
def test_uses_only_the_plugin_interface():
    r = subprocess.run([sys.executable, "<app>/tools/check_plugin_api.py", "my-plugins/thank_you.py"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
```
The check is about the interface, not safety: a plugin is Python running inside the app, and can do anything the app
can (see the top of this guide). The example at the top of this guide reads the app's sessions and clients for its line
on the Today page, which interface 1.0 has no call for yet: the check lists exactly those reads.

## The lab hook (print orders)
A plugin can talk to one print lab for the photographer. Core never contacts a lab: with no lab plugin every order is
prepared for the lab by hand (Prepare for the lab), and that stays available whatever a plugin does. A lab plugin is
off until the photographer connects it in its own settings, and "Where prints are made" (Settings, Print prices) lists
it beside "By hand, at any lab" while its `ready()` is true. Core keeps each order's state, money, and review rules; a
plugin only reports what happened at its lab, and core decides whether that move is allowed.

Register a dict with `ctx.hooks.labs.append(lab)`. Only `id`, `name`, `ready` and `send` are required.

| Key | Signature | Core uses it for |
|---|---|---|
| `id`, `name` | strings | `id` (letters, digits, `-`) keys item references and orders; `name` is shown. |
| `ready` | `fn() -> (ok, words)` | Whether the lab can be chosen and used now. |
| `item_fields` | `fn(item) -> html or None` | Fields under a price list size, to tie it to the lab's product. |
| `item_save` | `fn(item, form) -> (ref, error)` | Stores the lab's reference in the size's `lab[id]` (any JSON value; core never reads inside it). |
| `starter_items` | `fn() -> [dict(label, w, h, finish, each, cost, lab)]` | "Use <lab>'s starter list" in place of the SAMPLE list. |
| `costs` | `fn(items) -> {item_id: dict(cents=, as_of=, words=)}` | "Fill costs from <lab>": only on the photographer's press. |
| `shipping_quote` | `fn(order) -> dict(cents=, lab_tax_cents=, total_cost_cents=, words=) or None` | "Shipping from <lab>" at review. |
| `file_rules` | dict: `max_bytes`, `quality`, `color` | Applied when core cuts the print files for this lab (a size cap re-encodes at 90, then 85). |
| `host_folder` | string ending `.d` (default `<id>.d`) | The plugin's own folder on the web host, beside the gallery folders (a link ID never holds a ".", so the two never collide). |
| `can_send` | `fn(order) -> (ok, [reasons])` | Before "Send to <lab>". |
| `send` | `fn(order) -> dict(accepted=bool, words=)` | The hand-off; return at once. Accepted: the order is "with the lab", showing `words`. |
| `status` | `fn(order) -> dict(words=) or None` | "Check now" on an order. Report changes through `report`, not here. |
| `cancel` | `fn(order, confirm=False) -> dict(outcome=, words=)` | Without `confirm`, what would happen; with it, act. `outcome`: `canceled`, `requested`, `kept`, `not_possible`, `not_placed`. |

`order` is a read-only snapshot: `id`, `oid`, `invoice`, `state`, `paid_in_full`, `lines` (`n`, `item`, `lab` (your
reference for that size), `qty`, `label`, `w`, `h`) and `ship` (`how`, `name`, address lines, `city`, `state`, `zip`,
`country`, `phone`). Never the orderer's email, never the gallery key.

What core gives a lab plugin, through `ctx.prints`:
- `order(order_id)`: the snapshot above.
- `print_files(order_id, lab_id)`: an iterator of `(file_id, file_name, line_numbers, jpeg_bytes)`, exactly the files
  Prepare for the lab makes, cut in memory one at a time with your `file_rules`. It runs the same checks (the photo
  opens, every cropped line was marked Looks right, no line below its size's floor) and raises with the reason.
- `hand_off(order_id, lab_id, automatic=False)`: core refuses unless the order is paid in full (by hand only, an order
  the photographer marked Order before payment; never with `automatic=True`), every cropped line looks right, no line
  is below its floor, and its review flags are checked. Then it calls `can_send` and `send`.
- `report(order_id, lab_id, what, numbers=, carrier=, tracking=, url=, outcome=, cost=dict(products=, shipping=,
  lab_tax=, other=, pending=), words=)`: the only way a plugin moves an order. `what` is `placed`, `shipped`,
  `delivered`, `given_back` or `canceled` (only while it still holds the order); any other move raises.
- `paid_in_full(order_id)`.
- `host(lab_id)`: your folder on the web host: `put(name, bytes)`, `delete(name)`, `list()`, `public_url(name)`,
  `fetch_public(name)` and `probe()` (the host's last PHP check). Names can't leave the folder.
- `secret_get(name)`, `secret_set(name, value)`: encrypted storage in the database for your keys; prefix the names
  with your `id`. Never exported in the settings file.

Events through `ctx.hooks.on`: `print_order_paid(order_id)`, `print_order_changed(order_id, old, new)`,
`host_refit(host_fp)`, `gallery_host_changed(old_fp, new_fp)`, `host_gone(host_fp)`.

Rules core keeps: any call to a lab plugin that raises or takes more than 30 seconds changes nothing; it is logged and
you'll see "<lab> had a problem with <name>'s order" on the Today page. Prepare for the lab on an order a plugin holds
asks first, then
calls its `cancel`. Only one plugin holds an order at a time. Use the `today` and `settings_tabs` hooks for your own
settings page and lines on the Today page.

## Pages that look like the app
Use `render_template_string` with `{% extends "base.html" %}` and put your page in `{% block body %}`. In a part of a
page (a section, a block), `{% from "_macros.html" import help with context %}` gives `help(words)`, the app's hover
help mark. Those two are the app's templates a plugin may use.
The app's look: dark theme via CSS variables (`--bg --surface --surface-2 --ink --mute --line --gold --warn --crit`);
color means status only (yellow warning, red problem); buttons do things, links ending in `›` go somewhere; hover
text (`data-tip="..."`) carries detail. Every POST is recorded in the client's history automatically.

## Safety, data, and compatibility
- A plugin runs with the app's full access to your data. Only install plugins you wrote or trust.
- Declare `NETWORK`, and use `ctx.links.fetch` and `ctx.links.host()` for the studio's web host: a plugin not made by
  Lumen Aureum reaches nothing else. Keep your own files with `ctx.files`, never by running a program yourself.
- Plugins load before anyone signs in, so do database work in `ctx.migrate`, `ctx.on_unlock`, routes or hooks,
  never at the top level of `register`.
- After changing a plugin, restart the container.
