from datetime import date

from flask import abort, current_app, url_for

STAGES = ("shot", "delivered", "closed")
STEP = "QR letter mailed"
FILES_STEP = "Files delivered"

BLOCK = """<div id="letters" class="letters">
  <div class="row" style="gap:18px;flex-wrap:wrap">
    {% if gal %}<a class="go" href="{{ url_for('letter_qr', sid=s.id) }}" target="_blank"{% if not link %} data-tip="No gallery link yet: prints marked DRAFT with a blank box where the QR goes, for checking the layout only"{% endif %}>{{ 'QR letter' if link else 'Print a draft letter' }} &rsaquo;</a>{% endif %}
    <a class="go" href="{{ url_for('letter_release', sid=s.id) }}" target="_blank">{{ 'Photo license' if lic else 'Copyright transfer' }} &rsaquo;</a>
    {% if C.delivery_method(s.type, s.delivery_method) == 'sd' %}<a class="go" href="{{ url_for('letter_labels', sid=s.id) }}" target="_blank">SD labels &rsaquo;</a>{% endif %}
  </div>
  {% if s.address %}<div class="mute" style="font-size:13px;margin-top:6px;white-space:pre-line"{% if printed %} data-tip="Letter printed {{ nice(printed) }}"{% endif %}>{{ s.address }}</div>{% endif %}
</div>"""

def word_lines(word):

    w_ = word.split()
    n_ = max(1, -(-len(w_) // 5))
    per = -(-len(w_) // n_)
    return [" ".join(w_[i:i + per]) for i in range(0, len(w_), per)]

def register(ctx):
    app, q, x = ctx.app, ctx.q, ctx.x
    from flask import render_template_string
    ctx.migrate("""CREATE TABLE IF NOT EXISTS letters_printed (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE, at TEXT NOT NULL);""")

    def setting(key, default=""):
        r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
        return (r["value"] or "").strip() if r and r["value"] else default

    def gallery_link(sid):
        fn = current_app.config.get("gallery_link")
        if not callable(fn):
            return None
        try:
            return fn(sid) or None
        except Exception:
            return None

    def load(sid):
        s = q("""SELECT s.*, h.name AS household, h.address AS address, h.company AS company FROM sessions s
                 JOIN households h ON h.id=s.household_id WHERE s.id=?""", (sid,), one=True)
        if not s:
            abort(404)
        subjects = q("""SELECT p.* FROM people p JOIN session_people sp ON sp.person_id=p.id
                        WHERE sp.session_id=? ORDER BY p.is_minor, p.name COLLATE NOCASE""", (sid,))
        adults = q("""SELECT * FROM people WHERE household_id=? AND is_minor=0 AND role IN ('parent','adult')
                      ORDER BY role='parent' DESC, id""", (s["household_id"],))
        return s, subjects, adults

    def oxford(names):
        names = [n for n in names if n]
        if len(names) <= 2:
            return " and ".join(names)
        return ", ".join(names[:-1]) + ", and " + names[-1]

    def first(name):
        return (name or "").split()[0] if (name or "").split() else ""

    def long_date(iso):
        if not iso:
            return ""
        dt = date.fromisoformat(iso[:10])
        return dt.strftime("%A, %B %-d") + ("" if dt.year == date.today().year else dt.strftime(", %Y"))

    def full_date(iso):
        return date.fromisoformat(iso[:10]).strftime("%B %-d, %Y") if iso else ""

    def greeting(s, adults):
        if adults:
            return "Dear " + oxford([first(a["name"]) for a in adults[:2]]) + ","
        name = s["household"]
        return "Dear " + (name[4:] if name.lower().startswith("the ") else name) + ","

    def who_shot(s, subjects, adults=()):
        if ctx.C.TYPE_KIND.get(s["type"]) == "property":
            if ctx.C.is_place(s["type"]) and (s["title"] or "").strip():
                return s["title"].strip()
            return ("your products" if s["type"] in ctx.C.PRODUCT_TYPES else
                    "your food" if s["type"] in ctx.C.INDOOR_TYPES else "the property")
        subjects = [p for p in subjects if (p["role"] if "role" in p.keys() else "") != "pet"] or subjects
        to = {a["id"] for a in adults[:2]}
        if family_wording(s) and (s["type"] == "family" or len(subjects) > 3):
            return "your family"
        if len(subjects) == 1 and subjects[0]["id"] in to:
            return "you"
        if family_wording(s):
            if not subjects and len(adults) == 1 and not q("SELECT 1 FROM people WHERE household_id=? AND is_minor=1",
                                                          (s["household_id"],), one=True):
                return "you"
            if not subjects:
                return "your family"
        elif len(subjects) > 3 or not subjects:
            return "you"
        return oxford([first(p["name"]) for p in subjects])

    def family_wording(s):

        if ctx.C.TYPE_KIND.get(s["type"]) != "portrait" or s["event_id"]:
            return False
        if ("company" in s.keys() and (s["company"] or "").strip()):
            return False
        t = next((t for t in ctx.C.TYPES if t.get("key") == s["type"]), None) or ctx.C.shipped_type(s["type"]) or {}
        return not t.get("license")

    def studio():
        return setting("studio_name", "") or ""

    def qr_svg(data):
        import segno
        return segno.make(data, error="m", micro=False).svg_inline(scale=4, border=4, dark="#000", light="#fff")

    def slug(s):
        return "".join(ch for ch in s["household"].replace("The ", "") if ch.isalnum()) or "client"

    def pdf(tpl, name, **kw):
        return ctx.html_pdf(render_template_string(tpl, **kw), name)

    @app.get("/letters/<int:sid>/qr-letter.pdf", endpoint="letter_qr")
    def letter_qr(sid):
        s, subjects, adults = load(sid)
        link = gallery_link(sid)
        draft = not link or not (s["address"] or "").strip()
        lines = [s["household"]] + [ln.strip() for ln in (s["address"] or "").splitlines() if ln.strip()]
        when = f" on {long_date(s['shoot_date'])}" if s["shoot_date"] else ""
        out = pdf(LETTER, f"letter-{slug(s)}.pdf", studio=studio(), photographer=setting("photographer_name"), draft=draft,
                  lines=lines, today=date.today().strftime("%B %-d, %Y"), greeting=greeting(s, adults),
                  who=who_shot(s, subjects, adults), when=when, qr=qr_svg(link) if link else None, days=ctx.C.gallery_days(s["type"]) * (2 if s["extension_used"] else 1),
                  sd=any(st == ("auto", "sd_shipped") for steps in ctx.C.WORKFLOW[s["type"]].values() for st in steps),
                  license=ctx.licensed(sid), delivery=ctx.C.delivery_text(s["type"], s["delivery_method"], gallery=True),
                  credit="" if setting("credit_off") == "1" else ctx.C.CREDIT, logo=__import__("app").logo_src(),
                  codeword=bool(link and "&c=1" in link), event_family=bool(s["event_id"]),
                  proofs=bool(app.config.get("gallery_proofs") and app.config["gallery_proofs"](sid)),
                  download=bool(app.config.get("gallery_download") and app.config["gallery_download"](sid)))
        if not draft:
            first = not q("SELECT 1 FROM letters_printed WHERE session_id=?", (sid,), one=True)
            x("""INSERT INTO letters_printed (session_id, at) VALUES (?, date('now','localtime'))
                 ON CONFLICT(session_id) DO UPDATE SET at=excluded.at""", (sid,))
            if first:
                ctx.audit("Printed the QR letter", sid=sid)
        return out

    @app.get("/letters/<int:sid>/card-letter.pdf", endpoint="letter_card")
    def letter_card(sid):

        s, subjects, adults = load(sid)
        code_ = current_app.config.get("gallery_card_code")
        code = (code_(sid) if callable(code_) else "") or ""
        lines = [s["household"]] + [ln.strip() for ln in (s["address"] or "").splitlines() if ln.strip()]
        when = f" on {long_date(s['shoot_date'])}" if s["shoot_date"] else ""
        return pdf(CARD_LETTER, f"card-letter-{slug(s)}.pdf", studio=studio(), photographer=setting("photographer_name"),
                   draft=not code or not (s["address"] or "").strip(), code=code, lines=lines,
                   today=date.today().strftime("%B %-d, %Y"), greeting=greeting(s, adults), who=who_shot(s, subjects, adults),
                   when=when, license=ctx.licensed(sid), event_family=bool(s["event_id"]),
                   credit="" if setting("credit_off") == "1" else ctx.C.CREDIT, logo=__import__("app").logo_src())

    @app.get("/letters/<int:sid>/sealed-file-letter.pdf", endpoint="letter_sealed")
    def letter_sealed(sid):

        import arca_session
        s, subjects, adults = load(sid)
        if s["delivery"] != arca_session.DELIVERY:
            abort(404)
        from flask import request as rq
        set_id = rq.args.get("set", "")
        all_ = arca_session.sets(__import__("app").db(), sid)
        st = next((d for d in all_ if d["set_id"] == set_id), None) if set_id else None

        if not st or st is not all_[0]:
            abort(404)
        link = None
        if st["route"] == arca_session.COLLECT:
            h_ = current_app.config.get("gallery_arca")
            if h_:
                import arcacollect
                link = arcacollect.link_of(h_["base_url"](), st["folder"])

        which = "one"
        if st["route"] == arca_session.COLLECT and arca_session.separate_letters(__import__("app").db(), set_id):
            which = "pass" if rq.args.get("letter") == "2" else "link"
        word = s["arca_word_ref"] or ""
        lines = [s["household"]] + [ln.strip() for ln in (s["address"] or "").splitlines() if ln.strip()]
        when = f" on {long_date(s['shoot_date'])}" if s["shoot_date"] else ""
        name_ = {"one": "sealed-file-letter", "link": "sealed-file-letter-1-link",
                 "pass": "sealed-file-letter-2-passphrase"}[which]
        return pdf(SEALED_LETTER, f"{name_}-{slug(s)}.pdf", studio=studio(), which=which, CLOUD=SEALED_CLOUD,
                   made=long_date(st["made_at"]) if st.get("made_at") else "",
                   photographer=setting("photographer_name"), draft=not word or not (s["address"] or "").strip(),
                   word=word, word_lines=word_lines(word or " ".join(["xxxx"] * arca_session.arca.ARCA_WORDS)), lines=lines, today=date.today().strftime("%B %-d, %Y"), greeting=greeting(s, adults),
                   who=who_shot(s, subjects, adults), when=when, drive=st["route"] != arca_session.COLLECT, link=link,
                   qr=qr_svg(link) if link else None, parts=[dict(p, file=arca_session.part_file_name(p["part"], p["parts"]),
                   groups=arca_session.arca.fp_groups(p["fingerprint"]), short=arca_session.arca.fp_short(p["fingerprint"]))
                                                            for p in st["parts"]],
                   contact=setting("business_email") or "", logo=__import__("app").logo_src(),
                   credit="" if setting("credit_off") == "1" else ctx.C.CREDIT)

    @app.get("/letters/<int:sid>/print-release.pdf", endpoint="letter_release")
    def letter_release(sid):
        s, subjects, adults = load(sid)
        name_studio, photographer = studio(), setting("photographer_name")
        owner = photographer or name_studio
        realestate = ctx.licensed(sid) or bool(s["event_id"])

        places = ctx.C.TYPE_KIND.get(s["type"]) == "property"
        kind = ctx.C.doc_label(s["type"])
        picks = ctx.C.MARKETING_PICKS
        if s["portfolio_no"]:
            favorites = "I will not show any photo from this session in my portfolio, on my website, on social media, or anywhere else."
            portfolio = favorites
        else:
            favorites = (ctx.C.portfolio_choice(picks) + " This permission continues after this transfer. I show no other photo"
                         " from your session anywhere.")
            portfolio = ctx.C.portfolio_choice(picks) + " I show no other photo from your session anywhere."
        portfolio = portfolio if not places else \
            "I may show these photos in my portfolio and on my website, never with private details."
        facts = [("Client" if realestate else "Family", s["household"])] + ([] if places else [
                 ("Photographed", oxford([p["name"] for p in subjects]) or "-")]) + [
                 ("Session", kind + (f", {full_date(s['shoot_date'])}" if s["shoot_date"] else "")),
                 ("Photographer", f"{photographer}, {name_studio}" if photographer and name_studio else owner)]
        import wording
        core = __import__("app")
        doc = "license" if realestate else "transfer"
        ag = core.agreement_ctx(sid) if realestate else {}
        values = {"PHOTOGRAPHER": owner,
                  "FAVORITES": favorites,
                  "WHAT THE LICENSE COVERS": ctx.C.fill(s["type"], "license_use"),
                  "LICENSE SCOPE": ag.get("lic_scope", ""), "PORTFOLIO": portfolio,
                  "OTHER USES": ((ctx.C.MLS_SENTENCE + " " if ctx.C.is_place(s["type"]) else "")
                                 + "Anyone else who wants to use the photos needs their own license from me." if places else
                                 "The people photographed share this license. Anything else, such as selling the photos or"
                                 + (" using them to advertise a business," if ctx.C.fill(s["type"], "license_use")
                                    == ctx.C.DEFAULT_POLICY["license_use"] else " licensing them to others,")
                                 + " needs my written permission."),
                  "PRINT RELEASE": ("" if places else f"This is a print release: any print lab may print these photos for"
                                                      f" {s['household']} and the people photographed.")}
        sections = wording.sections(core.own_wording(doc, s["type"]), values)
        if s["event_id"]:
            ev_ = core.q("SELECT * FROM events WHERE id=?", (s["event_id"],), one=True)
            rights_ = core.event_rights_text(s["event_id"]) or (
                ctx.C.EVENT_RIGHTS_PEOPLE["families"] if ev_ and core.event_nouns(ev_)[0] == "person" else
                "I keep the copyright in the event photos. Each family receives a permanent personal license to its own"
                " photos and to group photos that include its child.")
            sections = [("Your photos", rights_), ("Printing", values["PRINT RELEASE"] or
                         f"This is a print release: any print lab may print these photos for {s['household']}.")]
        return pdf(TRANSFER, f"{'photo-license' if realestate else 'copyright-transfer'}-{slug(s)}.pdf",
                   head=(name_studio or photographer).upper(), title="Photo License" if realestate else "Copyright Transfer",
                   facts=facts, sections=sections, photographer=photographer,
                   contacts=[n_ + (f", for {core.company_of(s['household_id'])}" if core.company_of(s["household_id"]) else "")
                             for n_ in (core.agreement_signers(core.plan_head(sid))[1] or [adults[0]["name"] if adults else ""])],
                   draft=not core.doc_reviewed(doc, s["type"]))

    @app.get("/letters/<int:sid>/sd-labels.pdf", endpoint="letter_labels")
    def letter_labels(sid):
        s, _, _ = load(sid)
        fam = s["household"]
        return pdf(LABELS, f"sd-labels-{slug(s)}.pdf", head=studio().upper()[:22], fam=fam[:24], small=len(fam) > 16,
                   when=full_date(s["shoot_date"]) if s["shoot_date"] else "", n=70)

    def printed_on(sid):
        r = q("SELECT at FROM letters_printed WHERE session_id=?", (sid,), one=True)
        return r["at"] if r else None

    def block(s):
        if s["stage"] not in STAGES:
            return []
        steps_ = {st[1] for steps in ctx.C.WORKFLOW[s["type"]].values() for st in steps}
        html = render_template_string(BLOCK, s=s, link=gallery_link(s["id"]), printed=printed_on(s["id"]),
                                      nice=ctx.nice, lic=ctx.licensed(s["id"]) or bool(s["event_id"]), gal=bool(steps_ & {"gallery_built", "letter_mailed", "first_visit"})
                                      or ctx.C.delivery_method(s["type"], s["delivery_method"]) == "link")
        return [("Letters", html)]

    def client_first(s):

        r_ = q("""SELECT name FROM people WHERE household_id=? AND role IN ('parent','adult') AND COALESCE(name,'') != ''
                  ORDER BY role='parent' DESC, id LIMIT 1""", (s["household_id"],), one=True)
        if r_ and first(r_["name"]):
            return first(r_["name"])
        h_ = q("SELECT name FROM households WHERE id=?", (s["household_id"],), one=True)
        name = (h_["name"] if h_ else "") or "the client"
        return name[4:] if name.lower().startswith("the ") else name

    def link_mail(s):

        mail_ = app.config.get("gallery_link_mail")
        try:
            draft = mail_(s) if callable(mail_) and gallery_link(s["id"]) else ""
        except Exception:
            draft = ""
        cw_ = bool((s["gallery_codeword"] if "gallery_codeword" in s.keys() else "") or "")
        return draft, cw_

    def files_row(s):

        draft, cw_ = link_mail(s)
        key_ = ctx.C.delivery_method(s["type"], s["delivery_method"])
        medium = ctx.C.DELIVERY_METHODS[key_][0]
        card_ = app.config.get("gallery_card")
        card_ = card_(s) if callable(card_) and key_ == "card" else None
        note_ = "On a sealed card" if key_ == "card" else ("On an " if medium.startswith("SD") else "On a ") + medium

        ask_ = bool(card_ and card_.get("saved"))
        handed = dict(post=url_for("delivery_another", sid=s["id"]), fields=dict(how="card", step="sd_shipped")) if ask_ else None

        thing_ = {"sd": "SD card", "usb": "USB drive", "disc": "CD or DVD", "card": "sealed card"}.get(key_, "photos")
        return dict(what="Card handed over?" if ask_ else f"Get the {thing_} to {client_first(s)}", verb="Mark delivered",
                    post=url_for("quick", sid=s["id"]), handed=handed,
                    fields=dict(act="mark", field="sd_shipped"), note=note_,
                    close=dict(sid=s["id"], step="sd_shipped"),
                    deliver=dict(sid=s["id"], step="sd_shipped", mail=draft, codeword=cw_, usual=key_,
                                 online=bool(gallery_link(s["id"])), card=card_))

    def step_action(label, s):

        if label == FILES_STEP and not s["sd_shipped"] and ctx.C.delivery_method(s["type"], s["delivery_method"]) != "link":
            return files_row(s)
        if label != STEP or s["letter_mailed"]:
            return None
        proofs_ = app.config.get("gallery_proofs")
        proof_ = bool(proofs_ and proofs_(s["id"]))
        owed = ctx.deposit_held(s["id"]) if proof_ else ctx.release_blocked(s["id"])
        if owed:
            if proof_:
                return dict(what=f"Collect the {ctx.money(owed)} deposit first", verb=f"Record payment ({ctx.money(owed)})",
                            form="deposit_paid", sid=s["id"], dep_amt=owed, deposit_first=True, collect=True)
            return dict(what=f"Collect the {ctx.money(owed)} balance first", verb=f"Record payment ({ctx.money(owed)})",
                        href=url_for("client_stage", hid=s["household_id"]) + f"?s={s['id']}", collect=True)
        draft, cw_ = link_mail(s)
        a = dict(what=f"Get the photos to {client_first(s)}", verb="Mark mailed", post=url_for("quick", sid=s["id"]),
                 fields=dict(act="mark", field="letter_mailed"),
                 deliver=dict(sid=s["id"], step="letter_mailed", mail=draft, codeword=cw_, usual="letter",
                              online=bool(gallery_link(s["id"]))))
        printed = printed_on(s["id"])
        a["deliver"]["letter"] = dict(doc=url_for("letter_qr", sid=s["id"]), printed=(printed or "")[:10])
        if printed:
            a["note"] = f"QR letter printed {ctx.nice(printed[:10])}"
        return a

    ctx.hooks.stage_blocks.append(block)
    ctx.hooks.step_actions.append(step_action)

LETTER = """<!doctype html><html><head><meta charset="utf-8"><style>
@page { size: Letter; margin: 0; }
body { margin: 0; font: 12.5pt/17.5pt "Times New Roman", Times, serif; color: #000; }
.abs { position: absolute; } .sans { font-family: Helvetica, Arial, sans-serif; }
.ret { left: 0.875in; top: 0.5in; } .ret b { font: bold 10pt Helvetica, Arial, sans-serif; display: block; }
.ret span { font: 9.5pt Helvetica, Arial, sans-serif; color: #4d4d4d; }
.draft { right: 1in; top: 0.5in; font: bold 10pt Helvetica, Arial, sans-serif; color: #737373; }
.draft.nolink { left: 1in; top: 0.35in; font-size: 16pt; color: #a8323e; border: 2pt solid #a8323e; padding: 6pt 10pt; text-align: center; }
.to { left: 0.875in; top: 2.0in; font: 11.5pt/15pt Helvetica, Arial, sans-serif; }
.to i { color: #737373; font-size: 10pt; }
.date { right: 1in; top: 2.0in; font-size: 12pt; }
.logo { left: 0; right: 0; top: 0.45in; text-align: center; } .logo img { max-height: 0.6in; max-width: 2.4in; }
.body { position: absolute; left: 0.875in; right: 1in; top: 3.75in; }
.body p { margin: 0 0 10pt; }
.qr { width: 2.1in; height: 2.1in; margin: 8pt auto 4pt; display: block; }
.qr svg { width: 100%; height: 100%; }
.noqr { border: 1px dashed #666; display: flex; align-items: center; justify-content: center; text-align: center; color: #666; font: 10pt Helvetica, Arial, sans-serif; }
.cap { text-align: center; font: 10pt Helvetica, Arial, sans-serif; margin-bottom: 14pt; }
.sig { margin-top: 26pt; border-top: 0.6pt solid #000; width: 2.6in; padding-top: 3pt; font-size: 12pt; }
.sig i { display: block; font-size: 11.5pt; }
</style></head><body>
{% if logo %}<div class="abs logo"><img src="{{ logo }}" alt=""></div>{% endif %}
<div class="abs ret"><b>{{ (studio or photographer)|upper }}</b>{% if photographer and studio %}<span>{{ photographer }}</span>{% endif %}</div>
{% if draft and not qr %}<div class="abs draft nolink">DRAFT: not for mailing. The gallery is not online, so this letter has no QR code. For checking the layout only.</div>
{% elif draft %}<div class="abs draft">DRAFT</div>{% endif %}
<div class="abs to">{% for ln in lines %}{{ ln }}<br>{% endfor %}{% if lines|length == 1 %}<i>No mailing address on file</i>{% endif %}</div>
<div class="abs date">{{ today }}</div>
<div class="body">
  <p>{{ greeting }}</p>
  <p>Thank you for letting me photograph {{ who }}{{ when }}. {% if download %}Your photos are finished and ready to download.{% elif proofs %}Your proofs are ready to pick from.{% else %}Your photos are finished, and I think you are going to love them.{% endif %}</p>
  <p>Scan the code below with your phone's camera to open your private gallery{% if download %}, where you can download each photo or all of them at once{% endif %}. The code on this letter is the key to it, so keep the letter somewhere safe.{% if codeword %} When the gallery asks, enter the passphrase {{ studio or photographer or 'your photographer' }} gave you.{% endif %}</p>
  {% if qr %}<div class="qr">{{ qr|safe }}</div>{% else %}<div class="qr noqr">QR code goes here<br>(gallery not linked yet)</div>{% endif %}
  <div class="cap">{{ 'Scan to download your photos' if download else 'Scan to open your proofs' if proofs else 'Scan to open your photos' }}</div>
  <p>The gallery is available for {{ days }} days after you first open it, so open it when you have some quiet time to enjoy them.</p>
  {% if proofs and not download %}<p>Once you have picked, I'll finish your photos and send them to you.</p>{% else %}
  {% if download %}<p>Please download them before the gallery closes.</p>{% elif delivery and delivery != 'as full-resolution digital files, with an online gallery' %}<p>You will also receive every edited photo {{ delivery }}.</p>{% elif sd %}<p>Every edited photo will also come to you on an SD card.</p>{% endif %}
  <p>{% if event_family %}Your photos are for your family's personal use: to print, share, and post, not to sell. The license letter with your photos has the details.{% elif license %}Your license to use the photos is set out in your agreement, and your license letter is a print release for any print lab.{% else %}The photos are yours to print and use however you like.{% endif %}</p>{% endif %}
  <p>With thanks,</p>
  <div class="sig">{% if photographer %}{{ photographer }}{% endif %}{% if studio %}<i>{{ studio }}</i>{% endif %}</div>
{% if credit %}<p class="sans" style="margin-top:18pt;text-align:center;font-size:8pt;color:#8a8478">{{ credit }}</p>{% endif %}
</div></body></html>"""

TRANSFER = """<!doctype html><html><head><meta charset="utf-8"><style>
@page { size: Letter; margin: 0.85in 1in 0.8in; }
body { margin: 0; font: 11.5pt/15.5pt "Times New Roman", Times, serif; color: #000; }
.head { font: bold 10pt Helvetica, Arial, sans-serif; }
h1 { font: bold 22pt "Times New Roman", Times, serif; margin: 10pt 0 6pt; padding-bottom: 6pt; border-bottom: 0.6pt solid #000; }
table { border-collapse: collapse; margin: 6pt 0 10pt; } td { padding: 2pt 0; vertical-align: top; }
td.k { width: 1.4in; font: 9.5pt Helvetica, Arial, sans-serif; color: #595959; text-transform: uppercase; padding-top: 3pt; }
h2 { font: bold 10.5pt/14pt Helvetica, Arial, sans-serif; margin: 10pt 0 3pt; } p { margin: 0; }
.sig { display: flex; gap: 0.6in; margin-top: 40pt; } .sig div { flex: 1; display: flex; gap: 0.15in; }
.sig span { white-space: nowrap; border-top: 0.6pt solid #000; padding-top: 3pt; font: 8.5pt Helvetica, Arial, sans-serif; color: #595959; text-transform: uppercase; }
.sig span.l { flex: 1; } .sig span.d { width: 0.85in; }
.draftline { font: bold 9pt Helvetica, Arial, sans-serif; color: #8a5a6b; border: 1pt dashed #b86f86; padding: 4pt 8pt; margin-bottom: 10pt; }
</style></head><body>
{% if draft %}<div class="draftline"><b>SAMPLE wording, not yet reviewed by you.</b> Once signed, this may be binding on you and your client. Read every line and make it fit your business and where you work before you use it.</div>{% endif %}
<div class="head">{{ head }}</div><h1>{{ title }}</h1>
<table>{% for k, v in facts %}<tr><td class="k">{{ k }}</td><td>{{ v }}</td></tr>{% endfor %}</table>
{% for h, t in sections %}<h2>{{ h }}</h2><p>{{ t }}</p>{% endfor %}
<div class="sig"><div><span class="l">Photographer{% if photographer %}&nbsp; {{ photographer }}{% endif %}</span><span class="d">Date</span></div>
{% for contact in contacts or [''] %}<div><span class="l">Client{% if contact %}&nbsp; {{ contact }}{% endif %}</span><span class="d">Date</span></div>{% endfor %}</div>
</body></html>"""

CARD_LETTER = """<!doctype html><html><head><meta charset="utf-8"><style>
@page { size: Letter; margin: 0; }
body { margin: 0; font: 12.5pt/17.5pt "Times New Roman", Times, serif; color: #000; }
.abs { position: absolute; } .sans { font-family: Helvetica, Arial, sans-serif; }
.ret { left: 0.875in; top: 0.5in; } .ret b { font: bold 10pt Helvetica, Arial, sans-serif; display: block; }
.ret span { font: 9.5pt Helvetica, Arial, sans-serif; color: #4d4d4d; }
.draft { right: 1in; top: 0.5in; font: bold 10pt Helvetica, Arial, sans-serif; color: #737373; }
.draft.nocode { left: 1in; top: 0.35in; font-size: 16pt; color: #a8323e; border: 2pt solid #a8323e; padding: 6pt 10pt; text-align: center; }
.to { left: 0.875in; top: 2.0in; font: 11.5pt/15pt Helvetica, Arial, sans-serif; }
.to i { color: #737373; font-size: 10pt; }
.date { right: 1in; top: 2.0in; font-size: 12pt; }
.logo { left: 0; right: 0; top: 0.45in; text-align: center; } .logo img { max-height: 0.6in; max-width: 2.4in; }
.body { position: absolute; left: 0.875in; right: 1in; top: 3.75in; }
.body p { margin: 0 0 10pt; } ol { margin: 0 0 10pt; padding-left: 18pt; } li { margin-bottom: 4pt; }
.code { font: bold 17pt/22pt "Courier New", Courier, monospace; letter-spacing: 1pt; text-align: center; border: 1pt solid #000;
  padding: 8pt 6pt; margin: 6pt 0 12pt; }
.sig { margin-top: 22pt; border-top: 0.6pt solid #000; width: 2.6in; padding-top: 3pt; font-size: 12pt; }
.sig i { display: block; font-size: 11.5pt; }
</style></head><body>
{% if logo %}<div class="abs logo"><img src="{{ logo }}" alt=""></div>{% endif %}
<div class="abs ret"><b>{{ (studio or photographer)|upper }}</b>{% if photographer and studio %}<span>{{ photographer }}</span>{% endif %}</div>
{% if not code %}<div class="abs draft nocode">DRAFT: not for mailing. The card has not been written yet, so this letter has no code. For checking the layout only.</div>
{% elif draft %}<div class="abs draft">DRAFT</div>{% endif %}
<div class="abs to">{% for ln in lines %}{{ ln }}<br>{% endfor %}{% if lines|length == 1 %}<i>No mailing address on file</i>{% endif %}</div>
<div class="abs date">{{ today }}</div>
<div class="body">
  <p>{{ greeting }}</p>
  <p>Thank you for letting me photograph {{ who }}{{ when }}. Your photos are finished and ready for you, sealed on an SD card or USB drive. Nobody can open them without the code in this letter.</p>
  <p>Open them on a computer. A phone or tablet can't open them from the card.</p>
  <ol>
    <li>Put the card or drive in the computer and open the file &ldquo;Open your photos.html&rdquo; on it.</li>
    <li>When the page asks, choose the folder named &ldquo;Sealed photos&rdquo;.</li>
    <li>Type this code:</li>
  </ol>
  <div class="code">{{ code or 'XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXX' }}</div>
  <p>Then download each photo, or all of them at once, and keep a copy somewhere safe. Keep this letter apart from the card: the code is the only key to your photos. If you lose it, ask me for another letter.</p>
  <p>{% if event_family %}Your photos are for your family's personal use: to print, share, and post, not to sell. The license letter with your photos has the details.{% elif license %}Your license to use the photos is set out in your agreement, and your license letter is a print release for any print lab.{% else %}The photos are yours to print and use however you like.{% endif %}</p>
  <p>With thanks,</p>
  <div class="sig">{% if photographer %}{{ photographer }}{% endif %}{% if studio %}<i>{{ studio }}</i>{% endif %}</div>
{% if credit %}<p class="sans" style="margin-top:14pt;text-align:center;font-size:8pt;color:#8a8478">{{ credit }}</p>{% endif %}
</div></body></html>"""

LABELS = """<!doctype html><html><head><meta charset="utf-8"><style>
@page { size: Letter; margin: 0.5in; }
body { margin: 0; } .grid { display: grid; grid-template-columns: repeat(7, 0.85in); grid-auto-rows: 0.8in; gap: 0.2in; justify-content: center; }
.l { border: 0.3pt dotted #999; display: flex; flex-direction: column; align-items: center; justify-content: space-between; padding: 5pt 6pt 6pt; text-align: center; }
.h { font: bold 5.5pt Helvetica, Arial, sans-serif; border-bottom: 0.4pt solid #000; width: 100%; padding-bottom: 2pt; }
.f { font: bold 8pt "Times New Roman", Times, serif; } .f.s { font-size: 6.5pt; } .w { font: 5.5pt Helvetica, Arial, sans-serif; }
</style></head><body><div class="grid">{% for i in range(n) %}<div class="l"><div class="h">{{ head }}</div><div class="f {{ 's' if small }}">{{ fam }}</div><div class="w">{{ when }}</div></div>{% endfor %}</div></body></html>"""

SEALED_CLOUD = ("Once you save your photos, your own phone or computer may upload them automatically to iCloud Photos, "
                "Google Photos or OneDrive, outside our control.")
SEALED_LETTER = """<!doctype html><html><head><meta charset="utf-8"><style>
@page { size: Letter; margin: 0.6in 0 0.4in; } @page :first { margin-top: 0; }
body { margin: 0; font: 11.5pt/15pt "Times New Roman", Times, serif; color: #000; }
.abs { position: absolute; } .sans { font-family: Helvetica, Arial, sans-serif; }
.ret { left: 0.875in; top: 0.5in; } .ret b { font: bold 10pt Helvetica, Arial, sans-serif; display: block; }
.ret span { font: 9.5pt Helvetica, Arial, sans-serif; color: #4d4d4d; }
.draft { right: 1in; top: 0.5in; font: bold 10pt Helvetica, Arial, sans-serif; color: #737373; }
.to { left: 0.875in; top: 2.0in; font: 11.5pt/15pt Helvetica, Arial, sans-serif; }
.to i { color: #737373; font-size: 10pt; }
.date { right: 1in; top: 2.0in; font-size: 12pt; }
.logo { left: 0; right: 0; top: 0.45in; text-align: center; } .logo img { max-height: 0.6in; max-width: 2.4in; }
.body { margin: 3.3in 1in 0 0.875in; }   /* in the flow: a long set of parts continues on a second page, never cut off */
.body p { margin: 0 0 8pt; } ol { margin: 0 0 6pt; padding-left: 18pt; } li { margin-bottom: 2pt; }
.qr { width: 1.25in; height: 1.25in; margin: 2pt auto; display: block; } .qr svg { width: 100%; height: 100%; }
.link { text-align: center; font: 10pt "Courier New", Courier, monospace; word-break: break-all; margin-bottom: 8pt; }
.word { font: bold 15pt/20pt "Courier New", Courier, monospace; text-align: center; border: 1pt solid #000;
  padding: 6pt; margin: 4pt 0 8pt; }
.check { break-inside: avoid; } .check p { margin: 0 0 5pt; } .check .h { font-weight: bold; margin-bottom: 3pt; }
.why { break-inside: avoid; margin: 0 0 6pt; } .why p { margin: 0 0 5pt; } .why .h { font-weight: bold; margin-bottom: 3pt; }
.cmd { font: 9pt/12pt "Courier New", Courier, monospace; margin: 1pt 0 5pt 12pt; white-space: nowrap; }   /* typed as is: never broken */
.fp { break-inside: avoid; font: 10pt/13pt Helvetica, Arial, sans-serif; margin: 0 0 6pt; }
.fp .hex { font: bold 10.5pt/14pt "Courier New", Courier, monospace; margin: 1pt 0 0 18pt; white-space: pre; }
.sig { margin-top: 12pt; border-top: 0.6pt solid #000; width: 3.4in; padding-top: 3pt; font-size: 12pt; }
.sig i { display: block; font-size: 11.5pt; }
.close { break-inside: avoid; }
.credit { left: 0; right: 0; top: 10.65in; text-align: center; font-size: 8pt; color: #8a8478; }   /* in the bottom margin of page 1 */
</style></head><body>
{% if logo %}<div class="abs logo"><img src="{{ logo }}" alt=""></div>{% endif %}
<div class="abs ret"><b>{{ (studio or photographer)|upper }}</b>{% if photographer and studio %}<span>{{ photographer }}</span>{% endif %}</div>
{% if draft %}<div class="abs draft">DRAFT{% if not word %}: no passphrase{% endif %}</div>{% elif which in ('link', 'pass') %}<div class="abs draft">LETTER {{ '1 OF 2' if which == 'link' else '2 OF 2' }}</div>{% endif %}
<div class="abs to">{% for ln in lines %}{{ ln }}<br>{% endfor %}{% if lines|length == 1 %}<i>No mailing address on file</i>{% endif %}</div>
<div class="abs date">{{ today }}</div>
{% if credit %}<div class="abs sans credit">{{ credit }}</div>{% endif %}
<div class="body">
  <p>{{ greeting }}</p>
  {% if which == 'pass' %}
  <p>This is the passphrase for the sealed file of your photos of {{ who }}{{ when }}{% if made %}, made on {{ made }}{% endif %}. The link to collect the file comes in a separate letter.</p>
  <div class="word">{% for ln in word_lines %}{{ ln }}{% if not loop.last %}<br>{% endif %}{% endfor %}</div>
  <p>Type it when the sealed file asks for its passphrase. Don't keep this letter with the one that has the link: kept apart, either one alone is useless to anyone else.</p>
  {% else %}
  <p>Thank you for letting me photograph {{ who }}{{ when }}. Your photos are ready, sealed in {{ 'a file' if parts|length == 1 else parts|length ~ ' files' }} that only {{ "your passphrase" if which == 'link' else "this letter's passphrase" }} opens. You need a Windows or Mac computer: a phone or tablet can't open {{ 'it' if parts|length == 1 else 'them' }}.</p>
  {% if which == 'link' %}<p>Your passphrase arrives separately, in its own letter.</p>{% endif %}
  {% if drive %}
  <ol>
    <li>Open the drive on a computer.</li>
    <li>Check the file's fingerprint, as shown under <b>Check your file</b> below.</li>
    <li>Double-click the file, then type this passphrase:</li>
  </ol>
  <div class="word">{% for ln in word_lines %}{{ ln }}{% if not loop.last %}<br>{% endif %}{% endfor %}</div>
  <p>The file opens in your web browser without internet. Save your photos to your computer once open: a USB drive is not a safe long-term home for them. If Safari asks whether to allow downloads, choose Allow.</p>
  <p>{{ CLOUD }}</p>
  {% else %}
  <ol>
    <li>Open this link on a computer (scan the QR code, or type the link):</li>
  </ol>
  {% if qr %}<div class="qr">{{ qr|safe }}</div>{% endif %}
  <div class="link">{{ link or '(link not available)' }}</div>
  <ol start="2" style="counter-reset: list-item 1">
    <li>Press Collect{% if parts|length > 1 %} for each part{% endif %}, and save the file it gives you. You can collect each file once.</li>
    <li>Check the file's fingerprint, as shown under <b>Check your file</b> below.</li>
    <li>Double-click the file. It opens in your web browser, without internet.</li>
    <li>{{ 'Type the passphrase from your other letter.' if which == 'link' else 'Type the passphrase below.' }}</li>
    <li>Save your photos to your computer once open. If Safari asks whether to allow downloads, choose Allow.</li>
  </ol>
  {% if which != 'link' %}<div class="word">{% for ln in word_lines %}{{ ln }}{% if not loop.last %}<br>{% endif %}{% endfor %}</div>{% endif %}
  <p>Keep this letter, and keep the file. If collecting fails, or the page says it was already collected and it wasn't you, contact me{% if contact %} at {{ contact }}{% endif %}: I can make you a new one.</p>
  <p>{{ CLOUD }}</p>
  {% endif %}
  <div class="why">
  <p class="h">Why your photos come this way</p>
  <p>Your photos never sit on a website. They travel as one sealed file that only {{ "your passphrase" if which == 'link' else "this letter's passphrase" }} can open, and it opens only on your own computer. Not even the company that hosts our website can see them.</p>
  <p>The letter and the file reach you separately, so either one alone is useless to anyone else. The fingerprint below lets you confirm the file came from us, unchanged. {% if drive %}The drive came to you directly, so there was nothing online to intercept.{% else %}And because the file can be collected only once, you would know if anyone else ever tried.{% endif %}</p>
  <p>It takes a few extra minutes. In return, you can be confident your memories are protected, and yours alone. We deliver them with Lumen Aureum, software built on the idea that keeping photos private should be the normal way of doing things, not an extra.</p>
  </div>
  <div class="check">
  <p class="h">Check your file</p>
  <p>This fingerprint proves the file is exactly the one we made. If it doesn't match, the file may have been replaced on the way to you. <b>STOP:</b> do not type your passphrase. Contact us for a replacement.</p>
  <p>On Windows, open the folder with the file, right-click an empty spot, choose Open in Terminal (on Windows 10: hold Shift, right-click, Open PowerShell window here), and type:</p>
  <div class="cmd">Get-FileHash -Algorithm SHA384 "{{ parts[0].file }}" | Format-List</div>
  <p>On a Mac, open Terminal (in Applications, then Utilities), type <span class="sans">cd</span> and a space, drag the folder with the file onto the window, press Return, and type:</p>
  <div class="cmd">shasum -a 384 "{{ parts[0].file }}"</div>
  <p>{% if parts|length > 1 %}Do this for each part, with its own name. {% endif %}If your computer saved the file under another name, use that name. Compare the fingerprint the command prints with the one in this letter: it must match exactly (capital or small letters don't matter).</p>
  </div>
  {% for p in parts %}<div class="fp">{{ p.file }}:<div class="hex">{{ p.groups[:6]|join(' ') }}
{{ p.groups[6:]|join(' ') }}</div></div>{% endfor %}
  {% endif %}
  <div class="close"><p>With thanks,</p>
  <div class="sig">{% if photographer %}{{ photographer }}{% endif %}{% if studio %}<i>{{ studio }}</i>{% endif %}</div></div>
</div>
</body></html>"""

