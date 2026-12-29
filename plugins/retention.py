import os
import shutil
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from flask import redirect, request, url_for

NETWORK = ["your photo storage"]
_DATA = Path(os.environ.get("CRM_DB", Path(__file__).resolve().parent.parent / "data" / "crm.db")).parent
PHOTOS = Path(os.environ.get("CRM_PHOTOS_ROOT", _DATA / "photos"))
GALLERIES = Path(os.environ.get("CRM_GALLERY_ROOT", _DATA / "galleries"))
KEEP_DAYS = 365
_BUCKET_COLS = (("sel_keep_days", "INTEGER"), ("sel_keep_until", "TEXT"), ("sel_purged_at", "TEXT"), ("orig_purged_at", "TEXT"))
FOLDERS = os.environ.get("CRM_PHOTO_FOLDERS", "") == "1"
WARN_DAYS = 7

BLOCK = """
{% if kept_note %}<div class="ui-factrow" id="kept-home"><p class="ui-factrow-text">{{ kept_note }}</p></div>{% endif %}
{% if offsite %}<div class="ui-factrow" id="offsite-backups"><p class="ui-factrow-text">{% if offsite.on %}Off-site backups: kept out. {{ offsite.trade }} {{ offsite.db_note }}{% else %}{{ offsite.trade }} Off unless you turn it on.{% endif %}</p>
  <div class="ui-btnrow"><form method="post" action="{{ url_for('session_offsite', sid=s.id) }}" class="ui-action"{% if not offsite.on %} data-confirm="Keep this session's photos out of off-site backups? A fire, a theft or a failed disk at home could then lose them for good."{% endif %}><input type="hidden" name="back" value="{{ back }}"><input type="hidden" name="keep_home" value="{{ '0' if offsite.on else '1' }}"><button class="ui-btn ui-btn-quiet">{{ 'Let its photos go to off-site backups' if offsite.on else 'Keep this session out of off-site backups' }}</button></form></div></div>{% endif %}
{% if folders %}<form method="post" action="{{ url_for('retention_raw', sid=s.id) }}" class="row" style="flex-wrap:wrap;gap:6px">
  <input type="hidden" name="back" value="{{ back }}">
  {% if dirs %}<span class="seg">{% for d_ in dirs %}<label><input type="radio" name="raw_dir" value="{{ d_ }}" data-autosubmit {{ 'checked' if r and r.raw_dir == d_ }}><span>{{ d_.rstrip('/').split('/')[-1] }}</span></label>{% endfor %}</span>
  {% elif not r or not r.raw_dir %}<span class="mute" style="font-size:13px">No RAW folder filed for {{ nice(s.shoot_date) if s.shoot_date else 'this shoot' }}</span>{% endif %}
</form>{% endif %}
{% if r and r.sealed_at and not r.purged_at %}<div class="row" style="font-size:13px"><span class="grow">Sealed {{ nice(r.sealed_at) }}</span>
  {% if r.unsealed_dir %}<span class="mute" data-tip="Removed after {{ reprint_days }} days">Reprint copy: {{ r.unsealed_dir }}</span>
  {% elif lost %}<span class="mute">{{ lost }}</span>
  {% else %}<details class="early" {{ 'open' if failed or slow }}><summary>Open for a reprint</summary>{% if slow %}<div style="color:var(--crit);font-size:12.5px">Too many wrong keys from here. Try again {{ slow }}.</div>{% elif failed %}<div style="color:var(--crit);font-size:12.5px">That key did not open it.</div>{% endif %}<form method="post" action="{{ url_for('retention_unseal', sid=s.id) }}" class="row" style="margin-top:6px;align-items:end">
    <input type="hidden" name="back" value="{{ back }}"><span class="grow" style="display:grid;gap:2px"><label class="l" for="unseal-key-{{ s.id }}">Master key</label><input type="password" id="unseal-key-{{ s.id }}" name="master" placeholder="AGE-SECRET-KEY-PQ-1..." autocomplete="off" required style="width:auto"></span><span style="display:grid;gap:2px"><label class="l" for="unseal-only-{{ s.id }}">Only these files</label><input id="unseal-only-{{ s.id }}" name="only" placeholder="Blank: all" style="width:200px"></span>
    <button class="quiet">Open the sealed files</button></form></details>{% endif %}</div>
{% elif plain and master and not (r and r.purged_at) %}<div class="ui-factrow" id="readable-copies"><p class="ui-factrow-text">Readable copies for editing: encrypted and removed {{ nice(sdate.isoformat()) if sdate else 'a week after delivery' }}</p>
  <div class="ui-btnrow"><form method="post" action="{{ url_for('retention_seal', sid=s.id) }}" class="ui-action" data-confirm="Encrypt the readable copies now? Only your master key opens them afterwards (for a reprint)."><input type="hidden" name="back" value="{{ back }}"><button class="ui-btn ui-btn-quiet">Encrypt them now</button></form></div></div>{% endif %}
{% if r and r.purged_at %}<div class="sub" style="font-size:13px">Originals and selection deleted {{ nice(r.purged_at) }}{% if r.early_note %} ({{ r.early_note }}){% endif %}</div>
{% elif due or sel_due %}{% for b_, label_, d_, gone_, soon_ in [('originals', 'Originals (every file from the shoot)', due, r and r.orig_purged_at, soon), ('selection', 'Selection (what the client sees)', sel_due, r and r.sel_purged_at, sel_soon)] %}
  {% if gone_ %}<div class="sub" style="font-size:13px" id="keep-{{ b_ }}">{{ label_ }} deleted {{ nice(gone_) }}</div>
  {% elif d_ %}<div class="row" style="font-size:13px" id="keep-{{ b_ }}"><span class="grow" {% if soon_ %}style="color:var(--warn)"{% endif %}>{{ label_ }} deletes {{ nice(d_.isoformat()) }}</span>
  <form method="post" action="{{ url_for('retention_keep', sid=s.id) }}" class="inline"><input type="hidden" name="back" value="{{ back }}"><input type="hidden" name="bucket" value="{{ b_ }}"><button class="quiet">Keep another year</button></form></div>{% endif %}{% endfor %}
{% elif held %}<div class="ui-factrow" id="raw-date"><p class="ui-factrow-text">Originals and selection: no deletion date set</p>
  <div class="ui-btnrow"><form method="post" action="{{ url_for('retention_set_date', sid=s.id) }}" class="ui-action"><input type="hidden" name="back" value="{{ back }}"><input type="date" name="until" required min="{{ tomorrow }}" aria-label="Delete on" class="ui-input-date"><button class="ui-btn ui-btn-quiet">Set the deletion date</button></form></div></div>{% endif %}
{% if not (r and r.purged_at) %}<details class="early"><summary>Delete early</summary>
  <form method="post" action="{{ url_for('retention_early', sid=s.id) }}" class="row" style="flex-wrap:wrap;gap:6px;margin-top:6px"
        data-confirm="Delete this client's originals, selection, and gallery now, at home and on the web? This cannot be undone.">
    <input type="hidden" name="back" value="{{ back }}">
    <input type="date" name="asked_on" required style="width:auto" title="Date of the written request">
    <span class="seg" role="radiogroup" aria-label="Request made by">{% for w in ['email', 'letter', 'text'] %}<label><input type="radio" name="asked_by" value="{{ w }}" required{{ ' checked' if loop.first }}><span>{{ w }}</span></label>{% endfor %}</span>
    <button class="danger">Delete now</button></form></details>{% endif %}
"""

def _safe(path, root, depth):

    try:
        p = Path(path).resolve()
        rr = root.resolve()
    except (OSError, RuntimeError):
        return False
    return p.is_dir() and rr in p.parents and len(p.relative_to(rr).parts) == depth

def register(ctx):
    app, q, x, C = ctx.app, ctx.q, ctx.x, ctx.C
    from flask import render_template_string
    ctx.migrate("""CREATE TABLE IF NOT EXISTS retention (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
        raw_dir TEXT DEFAULT '', keep_until TEXT, purged_at TEXT);""")
    @ctx.on_unlock
    def _migrate_cols():
        _con = ctx.connect()
        _cols = [r_[1] for r_ in _con.execute("PRAGMA table_info(retention)")]
        _upgrading = "keep_days" not in _cols and bool(_con.execute("SELECT 1 FROM sessions LIMIT 1").fetchone())
        for _c, _d in (("early_note", "TEXT DEFAULT ''"), ("sealed_at", "TEXT"), ("unsealed_dir", "TEXT DEFAULT ''"), ("unsealed_at", "TEXT"),
                       ("notice", "TEXT DEFAULT '{}'"), ("keep_days", "INTEGER")) + _BUCKET_COLS:
            if _c not in _cols:
                ctx.add_column(_con, "retention", _c, _d)
        if _upgrading:

            import config as _C
            import json as _json
            try:
                _types = _json.loads((_con.execute("SELECT value FROM settings WHERE key='rules'").fetchone() or ["{}"])[0] or "{}").get("TYPES") or []
            except ValueError:
                _types = []

            for _s in _con.execute("""SELECT id, type FROM sessions WHERE stage IN ('booked','shot','delivered','closed')
                                      OR id IN (SELECT session_id FROM documents WHERE kind='agreement' AND status='signed')""").fetchall():
                _own = next(((t.get("policy") or {}) for t in _types if t.get("key") == _s[1]), {})
                _days = _C.phrase_days(_own.get("keep_raw")) or 365
                _con.execute("""INSERT INTO retention (session_id, keep_days, sel_keep_days) VALUES (?,?,?)
                                ON CONFLICT(session_id) DO UPDATE SET keep_days=COALESCE(retention.keep_days, excluded.keep_days),
                                sel_keep_days=COALESCE(retention.sel_keep_days, excluded.sel_keep_days)""",
                             (_s[0], _days, _days))
        _con.commit()
        _con.close()

    def row(sid):
        return q("SELECT * FROM retention WHERE session_id=?", (sid,), one=True)

    def rules_mark():

        r_ = q("SELECT value FROM settings WHERE key='stage_rules_mark'", one=True)
        try:
            return int(r_["value"]) if r_ else None
        except (TypeError, ValueError):
            return None

    def _has_era():
        return "era" in [c_[1] for c_ in q("PRAGMA table_info(stage_log)")]

    def legacy_delivered():

        mark = rules_mark()
        era = "" if mark is None or not _has_era() else " AND era='1.4'"
        return "SELECT session_id, MIN(at) FROM stage_log WHERE stage='delivered'" + era + " GROUP BY session_id"

    def new_delivered():

        if rules_mark() is None or not _has_era():
            return "SELECT session_id, MIN(at) FROM stage_log WHERE 0 GROUP BY session_id"
        return "SELECT session_id, MIN(at) FROM stage_log WHERE stage='delivered' AND era IS NULL GROUP BY session_id"

    def upgrade_moved():

        if rules_mark() is None or not _has_era():
            return "SELECT session_id, MIN(at) FROM stage_log WHERE 0 GROUP BY session_id"
        return ("SELECT session_id, MIN(at) FROM stage_log WHERE stage IN ('delivered','closed') AND era='upgrade'"
                " GROUP BY session_id")

    def fresh_entered():

        if rules_mark() is None or not _has_era():
            return "SELECT session_id, MIN(at) FROM stage_log WHERE 0 GROUP BY session_id"
        return "SELECT session_id, MIN(at) FROM stage_log WHERE stage IN ('delivered','closed') AND era IS NULL GROUP BY session_id"

    def held_start(s, moved, fresh):

        days = [fresh[:10]] if fresh else []
        if s["sd_shipped"] and s["sd_shipped"][:10] > moved[:10]:
            days.append(s["sd_shipped"][:10])
        return min(days) if days else None

    def delivered_from(s, legacy, entered=None, moved=None, fresh=None):

        if moved and not legacy:
            return held_start(s, moved, fresh)
        if s["sd_shipped"]:
            return s["sd_shipped"][:10]
        if legacy:
            return legacy[:10]
        if entered and s["first_visit"] and not ships_files(s):
            return max(s["first_visit"][:10], entered[:10])
        return None

    def ships_files(s):

        flow = ctx.C.WORKFLOW[s["type"]] or {}
        return any(len(st_) > 1 and st_[1] == "sd_shipped" for steps in flow.values() for st_ in steps)

    def _one(sql, sid):
        r_ = q(sql.replace(" GROUP BY", " AND session_id=? GROUP BY"), (sid,))
        return r_[0][1] if r_ else None

    def delivered_on(s):
        return delivered_from(s, _one(legacy_delivered(), s["id"]), _one(new_delivered(), s["id"]),
                              _one(upgrade_moved(), s["id"]), _one(fresh_entered(), s["id"]))

    def upgrade_held(s):

        if s["stage"] not in ("delivered", "closed") or _one(legacy_delivered(), s["id"]):
            return False
        r_ = row(s["id"])
        if r_ and r_["keep_until"]:
            return False
        moved = _one(upgrade_moved(), s["id"])
        return bool(moved) and not held_start(s, moved, _one(fresh_entered(), s["id"]))

    def keep_days(s, r):

        if r and "keep_days" in r.keys() and r["keep_days"]:
            return int(r["keep_days"])
        return ctx.C.originals_keep_days(s["type"])

    def sel_keep_days(s, r):

        if r and "sel_keep_days" in r.keys() and r["sel_keep_days"]:
            return int(r["sel_keep_days"])
        return ctx.C.selection_keep_days(s["type"])

    def due_date(s, r):

        if r and r["keep_until"]:
            return date.fromisoformat(r["keep_until"])
        dv = delivered_on(s) if s["stage"] in ("delivered", "closed") else None
        return date.fromisoformat(dv) + timedelta(days=keep_days(s, r)) if dv else None

    def sel_due_date(s, r):

        if r and "sel_keep_until" in r.keys() and r["sel_keep_until"]:
            return date.fromisoformat(r["sel_keep_until"])
        dv = delivered_on(s) if s["stage"] in ("delivered", "closed") else None
        return date.fromisoformat(dv) + timedelta(days=sel_keep_days(s, r)) if dv else None

    def gone(r, bucket):

        if not r:
            return False
        col = "orig_purged_at" if bucket == "originals" else "sel_purged_at"
        return bool(r["purged_at"] or (col in r.keys() and r[col]))

    def uploads(sid):
        import photostore
        con = ctx.connect()
        try:
            return photostore.files(con, sid, done_only=True)
        finally:
            con.close()

    def unfinished(sid):
        con = ctx.connect()
        try:
            return [r[0] for r in con.execute("SELECT name FROM photo_files WHERE session_id=? AND state='partial' ORDER BY name", (sid,))]
        finally:
            con.close()

    def busy_uploading(sid):
        import photostore
        con = ctx.connect()
        try:
            return bool(con.execute("SELECT 1 FROM photo_files WHERE session_id=? AND state='partial'", (sid,)).fetchone())
        finally:
            con.close()

    def raw_dirs(s):
        if not s["shoot_date"] or not FOLDERS:
            return []
        base = PHOTOS / "raw" / s["shoot_date"][:4]
        try:
            return sorted(str(d_) + "/" for d_ in base.iterdir() if d_.is_dir() and d_.name.startswith(s["shoot_date"]))
        except OSError:
            return []

    def back_of(s):
        return url_for("client_stage", hid=s["household_id"]) + f"?s={s['id']}"

    @app.post("/session/<int:sid>/raw", endpoint="retention_raw")
    def retention_raw(sid):
        s = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        d_ = request.form.get("raw_dir", "")
        if s and d_ in raw_dirs(s):
            x("""INSERT INTO retention (session_id, raw_dir) VALUES (?,?)
                 ON CONFLICT(session_id) DO UPDATE SET raw_dir=excluded.raw_dir""", (sid, d_))
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    @app.post("/session/<int:sid>/raw/early", endpoint="retention_early")
    def retention_early(sid):

        s = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        asked_on, asked_by = request.form.get("asked_on", ""), request.form.get("asked_by", "")
        try:
            asked_on = date.fromisoformat(asked_on).isoformat() if asked_on else ""
        except ValueError:
            asked_on = ""
        if not s or not asked_on or asked_by not in ("email", "letter", "text"):
            return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))
        note = f"early, at the client's written request by {asked_by}, {ctx.nice(asked_on)}"

        def work(job):
            if app.config.get("gallery_take_down"):
                try:
                    app.config["gallery_take_down"](sid)
                except Exception:
                    app.logger.exception("early take-down %s", sid)
            purge(s, row(sid))
            x("UPDATE retention SET early_note=? WHERE session_id=?", (note, sid))
            ctx.audit("Deleted photos " + note, sid=sid, who="Owner")
            return "Photos deleted, at the client's request."
        import jobs
        jobs.start(app, f"purge:{sid}", "Deleting photos at the client's request", work)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    @app.post("/session/<int:sid>/seal", endpoint="retention_seal")
    def retention_seal(sid):
        s = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        if s and has_master():
            import jobs

            def work(job):
                if seal(s, row(sid)):
                    return "Sealed into the vault."
                left_ = unfinished(sid)
                if left_:
                    return (f"Not sealed: the upload of {', '.join(left_[:3])}{' and more' if len(left_) > 3 else ''} is "
                            "unfinished. Finish it, or remove it on the session's Photos, then seal again.")
                from vault import web as VW_
                if kept_home(sid):
                    return ("Not sealed: this session is kept out of off-site backups, and your vault is off-site, so "
                            "its photos stay on your studio's server.")
                if VW_.new_master_running():
                    return ("Not sealed yet: photo keys are still moving to the new master key. "
                            "Seal again once that finishes.")
                return "Nothing to seal."
            jobs.start(app, f"seal:{sid}", "Sealing photos into the vault", work)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    @app.post("/session/<int:sid>/unseal", endpoint="retention_unseal")
    def retention_unseal(sid):

        import secrets as _secrets
        VS, VW, VK = vault()
        secret = request.form.get("master", "")
        dest = UNSEALED / _secrets.token_hex(8)
        only = [w_.strip() for w_ in (request.form.get("only") or "").split(",") if w_.strip()]
        back = ctx.safe_back(request.form.get("back")) or url_for("home")
        th_ = app.config.get("key_throttle")
        ip_ = request.remote_addr or ""
        if th_ is not None and th_.ip_blocked(ip_):
            return redirect(back + ("&" if "?" in back else "?") + "unseal=slow")
        con = ctx.connect()
        try:
            if VS.keys.parse_secret(secret).public() != VS.keys.master_pub(con):
                raise ValueError("not this install's master key")
        except Exception:
            app.logger.warning("unseal %s refused", sid)
            if th_ is not None:
                th_.fail(ip_, "reprint unseal")
            slow = th_ is not None and th_.ip_blocked(ip_)
            return redirect(back + ("&" if "?" in back else "?") + ("unseal=slow" if slow else "unseal=failed"))
        finally:
            con.close()

        def work(job):
            con_ = ctx.connect()
            try:
                import photostore
                lost_ = []
                n_ = photostore.open_sealed(con_, sid, secret, VW.store_backends()[0], str(dest), only, lost=lost_)
                live_ = con_.execute("SELECT 1 FROM vault_objects WHERE session_id=? AND kind='session' AND deleted IS NULL",
                                     (sid,)).fetchone()
                if live_:
                    VS.open_session(con_, sid, secret, VW.store_backends()[0], str(dest))
                elif not n_ and (lost_ or con_.execute("""SELECT 1 FROM vault_objects WHERE session_id=? AND kind='session-lost'
                                                         AND deleted IS NULL""", (sid,)).fetchone()):
                    raise RuntimeError(VK.LOST_TEXT)
                job["message"] = f"{n_} photo{'s' if n_ != 1 else ''} opened." + (
                    f" {len(lost_)} {'was' if len(lost_) == 1 else 'were'} sealed with a master key that was replaced; "
                    f"{'it' if len(lost_) == 1 else 'they'} can't be opened." if lost_ else "")
            finally:
                con_.close()
            x("""INSERT INTO retention (session_id, unsealed_dir, unsealed_at) VALUES (?,?,?)
                 ON CONFLICT(session_id) DO UPDATE SET unsealed_dir=excluded.unsealed_dir, unsealed_at=excluded.unsealed_at""",
              (sid, str(dest), date.today().isoformat()))
            ctx.audit(f"Opened the sealed photos for a reprint (copy removed after {REPRINT_DAYS} days)", sid=sid, who="Owner")
            return job.get("message") or "Opened for a reprint."
        import jobs
        jobs.start(app, f"unseal:{sid}", "Opening sealed photos for a reprint", work)
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    @app.post("/session/<int:sid>/raw/keep", endpoint="retention_keep")
    def retention_keep(sid):

        s = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        if not s:
            return redirect(url_for("home"))
        want = request.form.get("bucket", "")
        for b_ in (("originals", "selection") if want not in ("originals", "selection") else (want,)):
            r_ = row(sid)
            base = (due_date if b_ == "originals" else sel_due_date)(s, r_) or date.today()
            until = (max(base, date.today()) + timedelta(days=KEEP_DAYS)).isoformat()
            col = "keep_until" if b_ == "originals" else "sel_keep_until"
            x(f"""INSERT INTO retention (session_id, {col}) VALUES (?,?)
                  ON CONFLICT(session_id) DO UPDATE SET {col}=excluded.{col}""", (sid, until))
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    @app.post("/session/<int:sid>/raw/date", endpoint="retention_set_date")
    def retention_set_date(sid):

        s = q("SELECT * FROM sessions WHERE id=?", (sid,), one=True)
        try:
            until = date.fromisoformat(request.form.get("until", ""))
        except ValueError:
            until = None
        if s and until and until > date.today():
            x("""INSERT INTO retention (session_id, keep_until, sel_keep_until) VALUES (?,?,?)
                 ON CONFLICT(session_id) DO UPDATE SET keep_until=excluded.keep_until, sel_keep_until=excluded.sel_keep_until""",
              (sid, until.isoformat(), until.isoformat()))
            ctx.audit(f"Set the originals and selection to delete {ctx.nice(until.isoformat())}", sid=sid, who="Owner")
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    UNSEALED = PHOTOS / "unsealed"
    REPRINT_DAYS = 7
    SEAL_AFTER_DAYS = 7

    def seal_date(s):
        if not s["sd_shipped"]:
            return None
        moved = _one(upgrade_moved(), s["id"])
        if moved and not _one(legacy_delivered(), s["id"]):
            start = held_start(s, moved, _one(fresh_entered(), s["id"]))
            return date.fromisoformat(start) + timedelta(days=SEAL_AFTER_DAYS) if start else None
        return date.fromisoformat(s["sd_shipped"][:10]) + timedelta(days=SEAL_AFTER_DAYS)

    def vault():
        from vault import seal as VS, web as VW, keys as VK
        return VS, VW, VK

    def has_master():
        con = ctx.connect()
        try:
            return bool(vault()[2].master_pub(con))
        except Exception:
            return False
        finally:
            con.close()

    def plain_folders(s, r):
        out = []
        if r and r["raw_dir"] and _safe(r["raw_dir"], PHOTOS / "raw", 2):
            out.append(r["raw_dir"])
        g = q("SELECT source_dir FROM galleries WHERE session_id=?", (s["id"],), one=True) \
            if q("SELECT 1 FROM sqlite_master WHERE name='galleries'", one=True) else None
        if g and g["source_dir"] and _safe(g["source_dir"], PHOTOS / "export", 1):
            out.append(g["source_dir"])
        return out

    def shared_with_others(s, folders):

        others = []
        for f_ in folders:
            hit = q("""SELECT session_id FROM retention WHERE raw_dir=? AND session_id != ? AND purged_at IS NULL
                       AND sealed_at IS NULL""", (f_, s["id"]))
            if q("SELECT 1 FROM sqlite_master WHERE name='galleries'", one=True):
                hit += q("SELECT session_id FROM galleries WHERE source_dir=? AND session_id != ?", (f_, s["id"]))
            others += [h["session_id"] for h in hit]
        return others

    def seal(s, r):

        import locks
        lk = locks.session(s["id"])
        if not lk.acquire(blocking=False):
            return False
        locks.SEALING.add(s["id"])
        try:
            return _seal(s, row(s["id"]))
        finally:
            locks.SEALING.discard(s["id"])
            lk.release()

    def reseal_wait(sid, r):

        if not (r and r["sealed_at"]):
            return None
        con = ctx.connect()
        try:
            m_ = con.execute("SELECT MAX(done_at) FROM photo_files WHERE session_id=? AND state='done'", (sid,)).fetchone()[0]
        finally:
            con.close()
        return date.fromisoformat(m_[:10]) + timedelta(days=SEAL_AFTER_DAYS) if m_ else None

    def _seal(s, r):
        if r and r["sealed_at"]:

            w_ = reseal_wait(s["id"], r)
            if not w_ or date.today() < w_:
                return False
        if busy_uploading(s["id"]):
            app.logger.info("seal %s waits: an upload into it is unfinished", s["id"])
            return False
        VS, VW, _ = vault()
        if VW.new_master_running():
            app.logger.info("seal %s waits: photo keys are moving to the new master key", s["id"])
            return False
        if kept_home(s["id"]):
            app.logger.info("seal %s waits: kept out of off-site backups, and the vault is off-site", s["id"])
            return False
        folders = plain_folders(s, r)
        sealed_rows = uploads(s["id"])
        if not folders and not sealed_rows:
            return False
        if shared_with_others(s, folders):
            raise ValueError("a folder of this session is also used by another session; seal refused")
        con = ctx.connect()
        try:
            if folders:
                VS.seal_session(con, s["id"], folders, VW.store_backends())
            if sealed_rows:
                import photostore
                from vault import keys as VK
                photostore.seal_to_vault(con, sealed_rows, VW.store_backends(), VK.master_pub(con),
                                         f"{s['household'] if 'household' in s.keys() else ''}".strip())
        finally:
            con.close()

        x("""INSERT INTO retention (session_id, sealed_at, raw_dir) VALUES (?,?, '')
             ON CONFLICT(session_id) DO UPDATE SET sealed_at=excluded.sealed_at, raw_dir=''""", (s["id"], date.today().isoformat()))
        if q("SELECT 1 FROM sqlite_master WHERE name='galleries'", one=True):
            x("UPDATE galleries SET source_dir='' WHERE session_id=?", (s["id"],))
        for f_ in folders:
            shutil.rmtree(f_, ignore_errors=True)
        left = [f_ for f_ in folders if os.path.exists(f_)]
        if left:
            app.logger.warning("sealed %s but could not remove %s; it stays until removed by hand", s["id"], left)
        ctx.audit("Sealed the originals and the selection (encrypted; plaintext removed)", sid=s["id"], who="Lumen Aureum")
        return True

    def purge(s, r, why=None, buckets=("originals", "selection"), aside=None):

        import locks
        lk = locks.session(s["id"])
        if not lk.acquire(timeout=600):
            raise RuntimeError("the session's photos are busy (a seal or gallery build); purge tried again later")
        locks.SEALING.add(s["id"])
        try:
            if aside is not None:
                return _purge(s, r, why, aside=aside)
            r = row(s["id"])
            left = [b_ for b_ in ("originals", "selection") if b_ not in buckets and not gone(r, b_)]
            if left:
                return _purge_bucket(s, r, [b_ for b_ in buckets if not gone(r, b_)])
            return _purge(s, r, why, [b_ for b_ in buckets if not gone(r, b_)])
        finally:
            locks.SEALING.discard(s["id"])
            lk.release()

    def forget_arca_word(sid):

        import arca_session
        if (q("SELECT COALESCE(arca_word_ref, '') AS w FROM sessions WHERE id=?", (sid,), one=True) or {"w": ""})["w"]:
            x("UPDATE sessions SET arca_word_ref='' WHERE id=?", (sid,))
            ctx.audit(arca_session.PASSPHRASE_GONE, sid=sid, who="Lumen Aureum")

    def _sealed_go(con, rows):

        import photostore
        names = []
        for r_ in rows:
            if r_["state"] == "sealed":
                n_ = photostore.vault_name(r_)
                names += [n_, n_[:-4] + ".key"]
        if not names:
            return
        VS, VW, _ = vault()
        by = {b.kind: b for b in VW.store_backends()}
        from datetime import datetime as _dt
        now = _dt.now().isoformat(timespec="seconds")
        for oid, name, kind in con.execute(f"""SELECT id, name, backend FROM vault_objects WHERE deleted IS NULL AND
                                                name IN ({','.join('?' * len(names))})""", names).fetchall():
            if kind not in by:
                raise IOError(f"copies on {kind} are not configured here; nothing more was deleted")
            con.execute("UPDATE vault_objects SET deleted=? WHERE id=?", (now, oid))
            con.commit()
            try:
                by[kind].delete_verified(name)
            except BaseException:
                con.execute("UPDATE vault_objects SET deleted=NULL WHERE id=?", (oid,))
                con.commit()
                raise

    def _purge_bucket(s, r, buckets):

        import photostore
        said = []
        for b_ in buckets:
            kinds = photostore.BUCKET_KINDS[b_]
            con = ctx.connect()
            try:
                rows = con.execute(f"SELECT * FROM photo_files WHERE session_id=? AND kind IN ({','.join('?' * len(kinds))})",
                                   (s["id"],) + kinds).fetchall()
                _sealed_go(con, rows)
                n_ = photostore.delete_bucket(con, s["id"], b_)
            finally:
                con.close()
            what = [f"{n_} file{'s' if n_ != 1 else ''}"] if n_ else []
            if b_ == "originals" and r and r["raw_dir"] and _safe(r["raw_dir"], PHOTOS / "raw", 2):
                if not shared_with_others(s, [r["raw_dir"]]):
                    shutil.rmtree(r["raw_dir"]); what.append("RAW folder")
            if b_ == "selection":
                g = q("SELECT source_dir FROM galleries WHERE session_id=?", (s["id"],), one=True) \
                    if q("SELECT 1 FROM sqlite_master WHERE name='galleries'", one=True) else None
                if g and g["source_dir"] and _safe(g["source_dir"], PHOTOS / "export", 1) and not shared_with_others(s, [g["source_dir"]]):
                    shutil.rmtree(g["source_dir"]); what.append("exports")
                if s["gallery_id"] and _safe(GALLERIES / s["gallery_id"], GALLERIES, 1):
                    shutil.rmtree(GALLERIES / s["gallery_id"]); what.append("local gallery")
            col = "orig_purged_at" if b_ == "originals" else "sel_purged_at"
            x(f"""INSERT INTO retention (session_id, {col}) VALUES (?,?)
                  ON CONFLICT(session_id) DO UPDATE SET {col}=excluded.{col}""", (s["id"], date.today().isoformat()))
            if b_ == "originals":
                forget_arca_word(s["id"])
            days_ = keep_days(s, r) if b_ == "originals" else sel_keep_days(s, r)
            said.append(f"{'Originals' if b_ == 'originals' else 'Selection'} deleted {ctx.C.days_words(days_)} after delivery: "
                        + (", ".join(what) or "nothing on disk"))
        for t_ in said:
            ctx.audit(t_, sid=s["id"], who="Lumen Aureum")

    def _purge(s, r, why=None, buckets=("originals", "selection"), aside=None):
        gone = []
        con = ctx.connect()
        try:
            if con.execute("SELECT 1 FROM vault_keys WHERE session_id=?", (s["id"],)).fetchone() or con.execute(
                    "SELECT 1 FROM vault_objects WHERE session_id=? AND deleted IS NULL", (s["id"],)).fetchone():
                VS, VW, _ = vault()
                VS.destroy_session(con, s["id"], VW.store_backends())
                gone.append("sealed archive and its key")
        finally:
            con.close()
        if r and r["unsealed_dir"] and _safe(r["unsealed_dir"], UNSEALED, 1):
            shutil.rmtree(r["unsealed_dir"]); gone.append("reprint copy")
        import photostore
        con = ctx.connect()
        try:
            if aside is not None:
                n_up = 0
            else:
                n_up = len(photostore.files(con, s["id"]))
                photostore.delete_session(con, s["id"])
        finally:
            con.close()
        if n_up:
            gone.append(f"{n_up} uploaded photo{'s' if n_up != 1 else ''}")
        kept = []
        if r and r["raw_dir"] and _safe(r["raw_dir"], PHOTOS / "raw", 2):
            if shared_with_others(s, [r["raw_dir"]]):
                kept.append("RAWs")
            else:
                shutil.rmtree(r["raw_dir"]); gone.append("RAWs")
        if aside is not None:
            g = {"source_dir": aside.get("source_dir") or ""}
        else:
            g = q("SELECT source_dir FROM galleries WHERE session_id=?", (s["id"],), one=True) \
                if q("SELECT 1 FROM sqlite_master WHERE name='galleries'", one=True) else None
        if g and g["source_dir"] and _safe(g["source_dir"], PHOTOS / "export", 1):
            if shared_with_others(s, [g["source_dir"]]):
                kept.append("exports")
            else:
                shutil.rmtree(g["source_dir"]); gone.append("exports")
        if s["gallery_id"] and _safe(GALLERIES / s["gallery_id"], GALLERIES, 1):
            shutil.rmtree(GALLERIES / s["gallery_id"]); gone.append("local gallery")
        if aside is not None:
            return gone
        today_ = date.today().isoformat()
        forget_arca_word(s["id"])
        x("""INSERT INTO retention (session_id, purged_at, orig_purged_at, sel_purged_at) VALUES (?,?,?,?)
             ON CONFLICT(session_id) DO UPDATE SET purged_at=excluded.purged_at,
             orig_purged_at=COALESCE(retention.orig_purged_at, excluded.orig_purged_at),
             sel_purged_at=COALESCE(retention.sel_purged_at, excluded.sel_purged_at)""", (s["id"], today_, today_, today_))
        also = f"; kept the {' and '.join(kept)}: another session uses the same folder" if kept else ""
        if why:
            ctx.audit(f"Photos deleted {why}: " + (", ".join(gone) if gone else "none were stored") + also, sid=s["id"], who="Lumen Aureum")
        else:
            days_ = {keep_days(s, r) if b_ == "originals" else sel_keep_days(s, r) for b_ in buckets} or {keep_days(s, r)}
            lead_ = (f"Deleted {ctx.C.days_words(days_.pop())} after delivery: " if len(days_) == 1 else
                     "Deleted at the end of their keeping time: ")
            if list(buckets) == ["selection"]:
                lead_ = "Selection " + lead_[0].lower() + lead_[1:]
            elif list(buckets) == ["originals"]:
                lead_ = "Originals " + lead_[0].lower() + lead_[1:]
            ctx.audit(lead_ + (", ".join(gone) or "nothing on disk") + also, sid=s["id"], who="Lumen Aureum")

    SEAL_NOTICE_DAYS = 3
    PURGE_NOTICE_DAYS = 7

    def noticed(sid, kind, target, days):

        import json
        r = row(sid)
        try:
            n = json.loads((r["notice"] if r and "notice" in r.keys() else "") or "{}")
        except ValueError:
            n = {}
        cur = n.get(kind)
        if not cur or cur[1] != target.isoformat():
            n[kind] = [date.today().isoformat(), target.isoformat()]
            x("""INSERT INTO retention (session_id, notice) VALUES (?,?)
                 ON CONFLICT(session_id) DO UPDATE SET notice=excluded.notice""", (sid, json.dumps(n)))
            return days <= 0
        return (date.today() - date.fromisoformat(cur[0])).days >= days

    def print_hold(sid, due, key_="purge"):

        import json
        hold = app.config.get("print_hold")
        r = row(sid)
        try:
            n = json.loads((r["notice"] if r and "notice" in r.keys() else "") or "{}")
        except ValueError:
            n = {}
        if hold and hold(sid):
            n["print_hold"] = date.today().isoformat()
            if date.today() > due - timedelta(days=PURGE_NOTICE_DAYS):
                n[key_] = [date.today().isoformat(), due.isoformat()]
            x("""INSERT INTO retention (session_id, notice) VALUES (?,?)
                 ON CONFLICT(session_id) DO UPDATE SET notice=excluded.notice""", (sid, json.dumps(n)))
            return True
        if "print_hold" in n:
            n.pop("print_hold")
            x("UPDATE retention SET notice=? WHERE session_id=?", (json.dumps(n), sid))
        return False

    def pass_once():
        if not app.config["clock_ok"]():
            app.logger.warning("retention pass skipped: the date jumped; waiting for the owner to confirm it on Today")
            return
        app.config["photo_deletions_ok"]()
        master = has_master()
        for r0 in q("SELECT * FROM retention WHERE unsealed_dir != '' AND unsealed_at IS NOT NULL"):
            if date.today() > date.fromisoformat(r0["unsealed_at"][:10]) + timedelta(days=REPRINT_DAYS):
                if _safe(r0["unsealed_dir"], UNSEALED, 1):
                    shutil.rmtree(r0["unsealed_dir"], ignore_errors=True)
                x("UPDATE retention SET unsealed_dir='', unsealed_at=NULL WHERE session_id=?", (r0["session_id"],))
        for s in q("SELECT * FROM sessions WHERE stage IN ('delivered','closed')"):
            r = row(s["id"])
            if r and r["purged_at"]:
                continue
            if r and r["unsealed_dir"] and r["unsealed_at"] and \
                    date.today() > date.fromisoformat(r["unsealed_at"][:10]) + timedelta(days=REPRINT_DAYS):
                if _safe(r["unsealed_dir"], UNSEALED, 1):
                    shutil.rmtree(r["unsealed_dir"])
                x("UPDATE retention SET unsealed_dir='', unsealed_at=NULL WHERE session_id=?", (s["id"],))
            sd_ = seal_date(s)
            ups_ = uploads(s["id"]) if master and sd_ else []
            wait_ = reseal_wait(s["id"], r) if ups_ else None
            if master and sd_ and date.today() >= sd_ - timedelta(days=SEAL_NOTICE_DAYS) \
                    and (not (r and r["sealed_at"]) or (wait_ and date.today() >= wait_)) \
                    and (plain_folders(s, r) or ups_):
                if noticed(s["id"], "seal", sd_, SEAL_NOTICE_DAYS) and date.today() >= sd_:
                    try:
                        seal(s, r)
                    except Exception:
                        app.logger.exception("retention seal %s", s["id"])
                r = row(s["id"])
            if not (r and r["keep_days"] and r["sel_keep_days"]) and delivered_on(s):
                x("""INSERT INTO retention (session_id, keep_days, sel_keep_days) VALUES (?,?,?)
                     ON CONFLICT(session_id) DO UPDATE SET keep_days=COALESCE(retention.keep_days, excluded.keep_days),
                     sel_keep_days=COALESCE(retention.sel_keep_days, excluded.sel_keep_days)""",
                  (s["id"], ctx.C.originals_keep_days(s["type"]), ctx.C.selection_keep_days(s["type"])))
                r = row(s["id"])
            going = []
            for b_, due, key_ in (("originals", due_date(s, r), "purge"), ("selection", sel_due_date(s, r), "purge_sel")):
                if gone(r, b_) or not due or date.today() < due - timedelta(days=PURGE_NOTICE_DAYS):
                    continue
                if print_hold(s["id"], due, key_):
                    continue
                if noticed(s["id"], key_, due, PURGE_NOTICE_DAYS) and date.today() > due:
                    going.append(b_)
            if going and app.config["photo_deletions_ok"]():
                try:
                    purge(s, r, buckets=tuple(going))
                except Exception:
                    app.logger.exception("retention purge %s", s["id"])

    def loop():
        import jobs
        time.sleep(60)
        while True:
            jobs.beat("photo keeping", 6 * 3600)
            if not ctx.unlocked():
                time.sleep(60)
                continue
            try:
                with app.app_context():
                    pass_once()
            except Exception:
                app.logger.exception("retention loop")
            time.sleep(6 * 3600)

    if not os.environ.get("CRM_TESTING"):
        threading.Thread(target=loop, name="retention", daemon=True).start()
    HELD_HIDDEN = "raw_held_hidden"

    def _held_hidden():
        import json
        r_ = q("SELECT value FROM settings WHERE key=?", (HELD_HIDDEN,), one=True)
        try:
            return {int(i_) for i_ in json.loads((r_["value"] if r_ else "") or "[]")}
        except (TypeError, ValueError):
            return set()

    def held_list():

        moved_all = {r_[0]: r_[1] for r_ in q(upgrade_moved())}
        if not moved_all:
            return []
        hidden = _held_hidden()
        out = []
        for s in q(f"""SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id
                       WHERE s.stage IN ('delivered','closed') AND s.id IN ({','.join('?' * len(moved_all))})
                       ORDER BY h.name, s.id""", tuple(moved_all)):
            r = row(s["id"])
            if s["id"] in hidden or (r and r["purged_at"]) or not upgrade_held(s):
                continue
            dv = delivered_from(s, None, moved_all[s["id"]])
            usual = date.fromisoformat(dv) + timedelta(days=keep_days(s, r)) if dv else None
            out.append(dict(sid=s["id"], name=s["household"], kind=ctx.C.SESSION_TYPES.get(s["type"], s["type"]),
                            link=back_of(s) + "#raw-date", usual=usual.isoformat() if usual else "",
                            usual_ok=bool(usual and usual > date.today())))
        return out

    @app.post("/today/raw-held/hide", endpoint="retention_held_hide")
    def retention_held_hide():

        import json
        ids_ = sorted(_held_hidden() | {h_["sid"] for h_ in held_list()})
        x("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
          (HELD_HIDDEN, json.dumps(ids_)))
        return redirect(ctx.safe_back(request.form.get("back")) or url_for("home"))

    def overdue():

        n = 0
        for s in q("""SELECT * FROM sessions s WHERE stage IN ('delivered','closed') AND (EXISTS (SELECT 1 FROM photo_files p WHERE p.session_id=s.id)
                      OR EXISTS (SELECT 1 FROM vault_objects v WHERE v.session_id=s.id AND v.deleted IS NULL)
                      OR EXISTS (SELECT 1 FROM retention r WHERE r.session_id=s.id AND r.raw_dir != ''))"""):
            r = row(s["id"])
            n += not (r and r["purged_at"]) and any(due and due < date.today() and not gone(r, b_) for b_, due in (
                ("originals", due_date(s, r)), ("selection", sel_due_date(s, r))))
        return n

    def later(day):

        return date.fromisoformat(app.config["photo_deletion_day"](day.isoformat())) if day else day

    app.config["retention_overdue"] = overdue
    app.config["raw_held_list"] = held_list
    app.config.setdefault("ep_words", {})["retention_held_hide"] = "Hid the list of sessions with no deletion date"
    app.config.setdefault("quiet_endpoints", set()).add("retention_set_date")
    app.config["retention_pass"] = pass_once
    app.config["retention_due"] = lambda sid: due_date(q("SELECT * FROM sessions WHERE id=?", (sid,), one=True), row(sid))

    app.config["retention_purge_gone"] = lambda s_, r_, source_dir: purge(s_, r_, aside=dict(source_dir=source_dir))
    app.config["retention_due_selection"] = lambda sid: sel_due_date(q("SELECT * FROM sessions WHERE id=?", (sid,), one=True), row(sid))
    app.config["retention_purge_now"] = lambda sid: purge(q("SELECT * FROM sessions WHERE id=?", (sid,), one=True), row(sid), why="with the session")

    def _slow_text():
        th_ = app.config.get("key_throttle")
        ip_ = request.remote_addr or ""
        if request.args.get("unseal") == "slow" and th_ is not None and th_.ip_blocked(ip_):
            return th_.wait_text(ip_)
        return ""

    def kept_home(sid):

        try:
            from vault import offsite, web as VW_
            c_ = ctx.connect()
            try:
                ex = offsite.is_excluded(c_, sid)
            finally:
                c_.close()
            return ex and offsite.is_offsite_cfg(VW_.config().get("primary"))
        except Exception:
            return False

    def offsite_choice(s):

        if "delivery" not in s.keys() or s["delivery"] != "arca":
            return None
        from vault import offsite
        c_ = ctx.connect()
        try:
            on = offsite.is_excluded(c_, s["id"])
        finally:
            c_.close()
        return dict(on=on, trade=offsite.TRADE, db_note=offsite.DB_NOTE)

    def kept_home_note(sid):

        try:
            from vault import offsite
            import photostore
            c_ = ctx.connect()
            try:
                if not offsite.is_excluded(c_, sid):
                    return ""
                missing = [r_["id"] for r_ in c_.execute("SELECT id FROM photo_files WHERE session_id=? AND state='done'",
                                                         (sid,)) if not photostore.path_of(r_["id"]).exists()]
            finally:
                c_.close()
        except Exception:
            return ""
        if not missing:
            return ""
        return (f"{len(missing)} photo{'s' if len(missing) != 1 else ''} of this session: {offsite.KEPT_HOME} This "
                "studio was restored from an off-site backup, and this session was kept out of off-site backups.")

    def lost_only(sid):

        try:
            kinds = {r_["kind"] for r_ in q("SELECT DISTINCT kind FROM vault_objects WHERE session_id=? AND deleted IS NULL", (sid,))}
        except Exception:
            return ""
        if kinds & {"session-lost", "photo-key-lost"} and not kinds & {"session", "photo-key"}:
            return vault()[2].LOST_TEXT
        return ""

    def block(s):
        if s["stage"] not in ("shot", "delivered", "closed"):
            return []
        r = row(s["id"])
        due, sel_due = later(due_date(s, r)), later(sel_due_date(s, r))
        soon = bool(due and (due - date.today()).days <= WARN_DAYS)
        sel_soon = bool(sel_due and (sel_due - date.today()).days <= WARN_DAYS)
        html = render_template_string(BLOCK, s=s, r=r, held=not due and not sel_due and upgrade_held(s), sel_due=sel_due, sel_soon=sel_soon,
                                      tomorrow=(date.today() + timedelta(days=1)).isoformat(), dirs=raw_dirs(s) if not (r and r["sealed_at"]) else [], due=due, soon=soon,
                                      nice=ctx.nice, back=back_of(s), plain=bool(plain_folders(s, r) or uploads(s["id"])), master=has_master(),
                                      reprint_days=REPRINT_DAYS, sdate=seal_date(s), folders=FOLDERS,
                                      failed=request.args.get("unseal") == "failed", slow=_slow_text(),
                                      lost=lost_only(s["id"]) if r and r["sealed_at"] else "",
                                      kept_note=kept_home_note(s["id"]), offsite=offsite_choice(s))
        return [("Photo storage", html)]

    ctx.hooks.stage_blocks.append(block)

    def today():

        out = []
        rets = {r_["session_id"]: r_ for r_ in q("SELECT * FROM retention")}
        hold_ = app.config.get("print_hold")
        held = lambda sid: bool(hold_ and hold_(sid))
        delivered = {r_[0]: r_[1] for r_ in q(legacy_delivered())}
        entered = {r_[0]: r_[1] for r_ in q(new_delivered())}
        moved_ = {r_[0]: r_[1] for r_ in q(upgrade_moved())}
        fresh_ = {r_[0]: r_[1] for r_ in q(fresh_entered())}
        master = None
        for s in q("""SELECT s.*, h.name AS household FROM sessions s JOIN households h ON h.id=s.household_id
                      WHERE s.stage IN ('delivered','closed')"""):
            r = rets.get(s["id"])
            if r and r["purged_at"]:
                continue
            dv = None if (r and r["keep_until"] and r["sel_keep_until"]) else delivered_from(
                s, delivered.get(s["id"]), entered.get(s["id"]), moved_.get(s["id"]), fresh_.get(s["id"]))

            due = date.fromisoformat(r["keep_until"]) if r and r["keep_until"] else (
                date.fromisoformat(dv) + timedelta(days=keep_days(s, r)) if dv else None)
            sdue = date.fromisoformat(r["sel_keep_until"]) if r and r["sel_keep_until"] else (
                date.fromisoformat(dv) + timedelta(days=sel_keep_days(s, r)) if dv else None)
            due, sdue = later(due), later(sdue)
            sd_ = seal_date(s)

            if sd_ and not (r and r["sealed_at"]) and (sd_ - date.today()).days <= 3 and plain_folders(s, r):
                if master is None:
                    master = has_master()
                if master:
                    out.append(dict(text="Finish editing: the readable copies get encrypted", when=sd_.isoformat(), link=back_of(s),
                                    help="On this day the RAW and edited photo folders of this shoot are encrypted and "
                                         "removed from the folders. Your master key still opens them for a reprint. If you "
                                         "are done editing, there is nothing to do.",
                                    who=dict(name=s["household"], sub=ctx.C.SESSION_TYPES.get(s["type"], s["type"]),
                                             link=back_of(s), type=s["type"], hid=s["household_id"])))
            who_ = dict(name=s["household"], sub=ctx.C.SESSION_TYPES.get(s["type"], s["type"]),
                        link=back_of(s), type=s["type"], hid=s["household_id"])
            if due and (due - date.today()).days <= WARN_DAYS and not gone(r, "originals"):
                out.append(dict(text="The originals are deleted for good", when=due.isoformat(), link=back_of(s) + "#keep-originals",
                                help="On this day the originals (every file from the shoot, used or not) are deleted "
                                     "and cannot be brought back, as your agreement says. To keep them, open the client "
                                     "page and choose Keep another year beside Originals.", who=who_))
            if sdue and (sdue - date.today()).days <= WARN_DAYS and not held(s["id"]) and not gone(r, "selection"):
                out.append(dict(text="The selection is deleted at home", when=sdue.isoformat(), link=back_of(s) + "#keep-selection",
                                help="On this day your copies of the photos the client received are deleted here and "
                                     "cannot be brought back (the client keeps their own). To keep them, open the client "
                                     "page and choose Keep another year beside Selection.", who=who_))
        return out

    ctx.hooks.today.append(today)

