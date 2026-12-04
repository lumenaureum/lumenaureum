import base64
import html
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def page(public_raw, work=8):
    key = base64.urlsafe_b64encode(bytes(public_raw)).rstrip(b"=").decode()
    inquiry_js = (ROOT / "plugins" / "studio_assets" / "inquiry.js").read_text()
    core = (ROOT / "tests" / "sealed_vectors_core.js").read_text()
    for s in (inquiry_js, core):
        assert "</script" not in s.lower()
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>LAS2 check</title></head><body>
<form id="inq" hidden novalidate data-key="{html.escape(key)}" data-work="{int(work)}" data-post="inquiry.php"
 data-thanks="Thanks, it was sent." data-fail="It couldn't be sent.">
<input name="name"><input name="email"><input name="phone"><select name="type"><option value="">-</option>
<option value="other">Other</option></select><input name="date"><textarea name="message"></textarea>
<input name="website"><button type="submit">Send</button></form>
<p id="inq-msg" hidden></p><p id="inq-alt">Email us instead.</p>
<script>
window.__posted = [];
window.fetch = async function (u, o) {{ window.__posted.push({{ url: String(u), body: String(o.body) }});
  return {{ status: 204, headers: {{ get: function () {{ return null; }} }} }}; }};
</script>
<script>{inquiry_js}</script>
<script>window.__H = ({core})(LAS); window.__ready = true;</script>
</body></html>
"""

