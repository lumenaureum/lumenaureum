import hashlib
import hmac

WORDS = ("Paste or type your new master key from where you saved it. This makes sure the copy you kept is exactly "
         "right.")
FIELD = "confirm_key"

def _norm(key):
    return (key or "").strip().upper()

def fingerprint(secret):

    return hashlib.sha256(_norm(secret).encode()).hexdigest()

def matches(want, typed):

    return bool(want) and hmac.compare_digest(want, fingerprint(typed)) and bool(_norm(typed))

def form_value(form):
    return form.get(FIELD, "")

def qr_svg(secret):

    import segno
    return segno.make(secret, error="h", micro=False).svg_inline(scale=4, border=4, dark="#000", light="#fff",
                                                                omitsize=True)

