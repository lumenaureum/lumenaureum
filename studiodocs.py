from collections import namedtuple
from datetime import date

Field = namedtuple("Field", "key label input default help options lo hi signed labels")

def field(key, label, input="text", default="", help="", options=(), lo=None, hi=None, signed=False, labels=()):
    return Field(key, label, input, default, help, tuple(options), lo, hi, signed, tuple(labels))

Kind = namedtuple("Kind", "key name short template wording signs studio_signs session builtin fields")

SIGNS = ("client", "subject", "agreement signers", "named", "studio", "chosen")
ROLES = ("second shooter", "associate photographer", "assistant")
PAY_PER = ("per session", "per day", "per hour", "for all the work covered")
VENDOR_PHOTOS = ("all the photos from the session", "a chosen set")
CUSTOM_SIGNS = ("client", "named")

KINDS = {
    "agreement": Kind("agreement", "Session agreement", "agreement", "agreement.html", "agreement", "client", False,
                      "required", True, ()),
    "release": Kind("release", "Photo release", "release", "release.html", "release", "subject", False, "required", True,
                    ()),
    "addendum": Kind(
        "addendum", "Addendum to the agreement", "addendum", "studio_doc.html", "addendum", "agreement signers", False,
        "required", False, (
            field("hours", "Added time, in hours", "number", help="Leave it empty if the length stays the same.",
                  lo=0, hi=24),
            field("new_date", "New date", "date", help="Change the session's own date yourself once this is signed."),
            field("new_time", "New start time", "time"),
            field("new_place", "New place"),
            field("price_change", "Price change", "money", signed=True,
                  help="A minus sign for a lower price. Leave it empty if the price stays the same. Change the quote "
                       "yourself once this is signed."),
            field("other", "Other changes", "textarea", help="Anything else that changes, in plain words."),
        )),
    "associate": Kind(
        "associate", "Second shooter or associate agreement", "associate agreement", "studio_doc.html", "associate",
        "named", True, "optional", False, (
            field("role", "Works as", "select", ROLES[0], options=ROLES),
            field("work", "Dates or sessions covered", "textarea",
                  help="On a session, that session is listed for you; add any others here."),
            field("pay", "Pay", "money", lo=0),
            field("pay_per", "Paid", "select", PAY_PER[0], options=PAY_PER),
            field("paid_when", "When it is paid", default="within 14 days after each session"),
            field("files_days", "Files handed over within, in days", "number", 3, lo=1, hi=60),
            field("credit", "Credit line", help="How they credit the studio when they show a photo. Leave it empty "
                                                "for the standard line."),
        )),

    "license": Kind("license", "Photo license", "photo license", "copyright_letter.html", "license", "client", True,
                    "required", False, ()),
    "transfer": Kind("transfer", "Copyright transfer", "copyright transfer", "copyright_letter.html", "transfer", "studio",
                     True, "required", False, ()),
    "vendor": Kind(
        "vendor", "Vendor image-sharing agreement", "vendor agreement", "studio_doc.html", "vendor", "named", True,
        "optional", False, (
            field("business", "Their business", help="The florist, planner, venue, or other business the photos go to. "
                                                     "The person below signs for it."),
            field("photos", "Which photos", "select", VENDOR_PHOTOS[0], options=VENDOR_PHOTOS,
                  labels=("All the photos from the session", "A chosen set, described below")),
            field("chosen", "The photos, in words", "textarea",
                  help="Such as: the ceremony flowers and the reception tables. Needed for a chosen set, and on an "
                       "agreement not tied to a session."),
            field("web", "On their website and social media", "check", True),
            field("print", "In their print marketing", "check", False, help="Brochures, cards, ads, and displays."),
            field("contests", "In contests", "check", False,
                  help="Entering the photos in contests or awards, with the studio named as the photographer."),
            field("credit", "Credit line", help="How they credit the studio with each photo. Leave it empty for the "
                                                "standard line."),
            field("agreed", "The client, and everyone who can be recognized in these photos, agreed in writing that this "
                            "business may use them this way", "check", False,
                  help="Your agreement tells the client you show their photos nowhere else, so ask them first. A custom "
                       "document can record their yes."),
            field("takedown_days", "Take a photo down within, in days", "number", 7, lo=1, hi=60),
        )),
    "consent": Kind(
        "consent", "Portfolio and social media consent", "portfolio and social media consent", "studio_doc.html",
        "consent", "subject", False, "required", False, (
            field("website", "On my website and portfolio", "check", False),
            field("social", "On social media", "check", False),
            field("print", "In print and on display", "check", False,
                  help="Printed samples, albums shown to other clients, the studio's walls, and shows."),
            field("contests", "In contests and publications", "check", False,
                  help="Photo contests, magazines, and blogs."),
        )),

    "waiver": Kind(
        "waiver", "Liability waiver", "liability waiver", "studio_doc.html", "waiver", "subject", False, "required",
        False, (
            field("activity", "What the session involves",
                  help="In your words, such as: a family session on the beach at sunset, with some wading."),
            field("terrain", "Uneven or slippery ground", "check", False, help="Trails, rocks, sand, fields, or stairs."),
            field("water", "Water", "check", False, help="Wading, standing near water, a boat, or a pool."),
            field("heights", "Heights", "check", False, help="Cliffs, ledges, rooftops, overlooks, or ladders."),
            field("animals", "Animals", "check", False, help="Horses, pets, farm animals, or wildlife nearby."),
            field("props", "Props", "check", False,
                  help="Smoke, sparklers, swings, furniture, or anything to climb on, sit on, or hold."),
            field("weather", "Weather and the outdoors", "check", False,
                  help="Heat, cold, sun, insects, and plants such as poison ivy."),
            field("other_risks", "Other risks, in your words", "textarea"),
            field("emergency", "Emergency contact (optional)",
                  help="A name and phone number, for someone who is not at the session."),
        )),

    "quote": Kind("quote", "Quote acceptance", "quote acceptance", "quote_doc.html", None, "client", False, "required",
                  False, ()),

    "custom": Kind(
        "custom", "Custom document", "custom document", "studio_doc.html", None, "chosen", False, "optional", False, (
            field("title", "Title", help="What it is called, at the top of the page."),
            field("signs", "Who signs", "select", CUSTOM_SIGNS[0], options=CUSTOM_SIGNS,
                  labels=("The session's client", "Someone you name")),
            field("studio_signs", "The studio signs it too, first", "check", False),
        )),
}

KEEP = ("text", "reviewed", "agreement", "quote", "no", "total")

NEW_KINDS = tuple(k_ for k_, v_ in KINDS.items() if not v_.builtin)
NOT_CLIENT = tuple(k_ for k_, v_ in KINDS.items() if v_.signs in ("named", "studio"))
CHANGE_FIELDS = ("hours", "new_date", "new_time", "new_place", "price_change", "other")

WAIVER_RISKS = (("terrain", "walking and standing on uneven, rocky, sandy, slippery, or steep ground"),
                ("water", "being in or near water"),
                ("heights", "being near drops, ledges, and other high places"),
                ("animals", "being near animals, which can act without warning"),
                ("props", "using props, such as smoke, sparklers, swings, and things to climb on or hold"),
                ("weather", "heat, cold, sun, insects, and plants outdoors"))

def kind(key):

    return KINDS.get(key)

def is_studio(key):

    k_ = KINDS.get(key)
    return bool(k_ and not k_.builtin)

def defaults(key):
    return {f_.key: f_.default for f_ in KINDS[key].fields if f_.default not in ("", None)}

def studio_signs(key, values=None):

    if key == "custom":
        return bool((values or {}).get("studio_signs"))
    return KINDS[key].studio_signs

def title(key, values=None):

    if key == "custom":
        return " ".join(str((values or {}).get("title") or "").split())[:120] or KINDS[key].name
    if key == "quote" and (values or {}).get("no"):
        return f"Acceptance of quote {values['no']}"
    if key == "associate":
        role = (values or {}).get("role") or ROLES[0]
        return {"second shooter": "Second shooter agreement", "associate photographer": "Associate photographer agreement",
                "assistant": "Assistant agreement"}.get(role, "Second shooter agreement")
    return KINDS[key].name

def _number(raw, f_):
    s_ = str(raw or "").replace(",", "").replace("$", "").strip()
    if not s_:
        return None, ""
    try:
        n_ = float(s_)
    except ValueError:
        return None, f"{f_.label}: a number, please."
    if n_ != n_ or n_ in (float("inf"), float("-inf")):
        return None, f"{f_.label}: a number, please."
    lo = f_.lo if f_.lo is not None else (-1e7 if f_.signed else 0)
    hi = f_.hi if f_.hi is not None else 1e7
    if not lo <= n_ <= hi:
        return None, f"{f_.label}: between {lo:g} and {hi:g}."
    if f_.input == "money":
        return round(n_, 2), ""
    return (int(n_) if n_ == int(n_) else round(n_, 2)), ""

def clean(key, form):

    out = {}
    for f_ in KINDS[key].fields:
        raw = form.get(f_.key, "")
        raw = raw if isinstance(raw, str) else str(raw)
        if f_.input in ("money", "number"):
            v_, err = _number(raw, f_)
            if err:
                return None, err
        elif f_.input == "date":
            v_ = raw.strip()[:10]
            if v_:
                try:
                    date.fromisoformat(v_)
                except ValueError:
                    return None, f"{f_.label}: a date, please."
        elif f_.input == "time":
            v_ = raw.strip()[:5]
            if v_ and not (len(v_) == 5 and v_[2] == ":" and v_[:2].isdigit() and v_[3:].isdigit()
                           and int(v_[:2]) < 24 and int(v_[3:]) < 60):
                return None, f"{f_.label}: a time, please."
        elif f_.input == "select":
            v_ = raw.strip()
            if v_ not in f_.options:
                v_ = f_.default or (f_.options[0] if f_.options else "")
        elif f_.input == "check":
            v_ = raw.strip().lower() in ("1", "on", "yes", "true")
        else:
            limit = 2000 if f_.input == "textarea" else 200
            v_ = "".join(ch for ch in raw.replace("\r\n", "\n") if ch in "\n\t" or ord(ch) >= 32).strip()[:limit]
            if f_.input != "textarea":
                v_ = " ".join(v_.split())
        if v_ not in ("", None):
            out[f_.key] = v_
    return out, ""

def has_change(values):

    return any(values.get(k_) not in (None, "", 0, 0.0) for k_ in CHANGE_FIELDS)

