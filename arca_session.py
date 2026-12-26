from datetime import datetime

import arca

from latens_arca import absoluta

DELIVERY = "arca"
OPEN_SQL = "s.delivery IS NULL"

NAME = "Sealed file delivery"
TRADE = ("No online gallery and no back-and-forth: the client gets one sealed file to open on a Windows or Mac "
         "computer, and everything after delivery happens offline.")
HISTORY_SET = "Delivery set to Sealed file delivery: no online gallery, no back-and-forth; everything after delivery happens offline"
PASSPHRASE_GONE = "Sealed file passphrase removed with the original photos"

WHAT = {
    "gallery": "An online gallery",
    "link": "A gallery link or QR letter",
    "download": "A download gallery",
    "prints": "Print orders",
    "preview": "A gallery preview",
    "studio": "Showing its photos on the studio page",
    "deliver": "Delivering another way",
    "card": "A sealed card",
    "passphrase": "A gallery passphrase",
}

ROUTES = {

    "build_gallery": "gallery", "gallery_adopt": "gallery", "gallery_bring_up_to_date": "gallery",
    "gallery_photos_home": "gallery", "gallery_no_picks": "download", "picks_paste": "gallery",
    "gallery_preview": "preview", "gallery_preview_file": "preview",
    "upload_gallery_req": "gallery", "gallery_back_online": "gallery", "gallery_reopen": "gallery",
    "gallery_link_sent": "link",
    "gallery_refit_now": "gallery", "gallery_replace_link": "link",
    "gallery_new_word": "passphrase", "gallery_new_word_go": "passphrase", "gallery_remove_word": "passphrase",
    "gallery_add_word": "passphrase", "gallery_tell_word": "passphrase", "gallery_word_card": "passphrase",
    "gallery_word_sent": "passphrase", "gallery_devices": "gallery",
    "gallery_card": "card", "gallery_card_zip": "card",

    "letter_qr": "link", "letter_card": "card",

    "prints_gallery_switch": "prints", "prints_act": "prints", "prints_line": "prints", "prints_crop_save": "prints",
    "prints_prepare_zip": "prints",

    "studio_page_add_session": "studio",

    "delivery_another": "deliver",
}

def refusal(what):

    return f"{WHAT.get(what, 'That')} is not available for a session with Sealed file delivery: it delivers only by sealed file."

def _one(con, sql, args=()):
    try:
        return con.execute(sql, args).fetchone()
    except Exception:
        return None

def is_arca(con, sid):
    r = _one(con, "SELECT delivery FROM sessions WHERE id=?", (sid,))
    return bool(r and r[0] == DELIVERY)

def arca_blocks(con, sid, what):

    if sid is None:
        return ""
    return refusal(what) if is_arca(con, sid) else ""

def shown_elsewhere(con, sid):

    s = _one(con, "SELECT event_id, gallery_built, letter_mailed, first_visit, sd_shipped FROM sessions WHERE id=?", (sid,))
    if s is None:
        return ["the session is not here"]
    out = []
    if s[0]:
        out.append("it belongs to a group event, whose galleries show photos across the event's sessions")
    if _one(con, "SELECT 1 FROM galleries WHERE session_id=?", (sid,)) or s[1] or s[3] or _one(
            con, "SELECT 1 FROM audit WHERE session_id=? AND route LIKE '/session/%/gallery/%' LIMIT 1", (sid,)):
        out.append("it has had an online gallery")
    if s[2] or _one(con, "SELECT 1 FROM step_closes WHERE session_id=? AND step='letter_mailed' AND outcome='done'", (sid,)):
        out.append("a gallery link or QR letter was sent")
    if _one(con, "SELECT 1 FROM gallery_cards WHERE session_id=?", (sid,)):
        out.append("a sealed card was made for it")
    if s[4] or _one(con, "SELECT 1 FROM step_closes WHERE session_id=? AND step='sd_shipped' AND outcome='done'", (sid,)) \
            or _one(con, "SELECT 1 FROM audit WHERE session_id=? AND route LIKE '/session/%/deliver/another' LIMIT 1", (sid,)):
        out.append("its photos were already delivered another way")
    if _one(con, "SELECT 1 FROM print_orders WHERE session_id=?", (sid,)) or _one(
            con, "SELECT 1 FROM print_galleries WHERE session_id=? AND (ever=1 OR COALESCE(offer_sig, '') != '')", (sid,)):
        out.append("it has had print orders or a print offer")
    if _one(con, "SELECT 1 FROM studio_photos WHERE session_id=?", (sid,)) or _one(
            con, "SELECT 1 FROM studio_files WHERE session_id=?", (sid,)) or _one(
            con, "SELECT 1 FROM audit WHERE session_id=? AND route LIKE '/settings/studio-page/photos/from/%' LIMIT 1", (sid,)):
        out.append("its photos have been on your studio page")
    return out

def set_arca(con, sid):

    r = _one(con, "SELECT value FROM settings WHERE key='arca_words'")
    word = absoluta.new_passphrase(arca.words_setting(r[0] if r else None))
    con.execute("UPDATE sessions SET delivery=?, arca_since=?, arca_word_ref=? WHERE id=? AND delivery IS NULL",
                (DELIVERY, datetime.now().astimezone().isoformat(timespec="seconds"), word, sid))
    return word

def forget_passphrase(con, sid):

    r = _one(con, "SELECT COALESCE(arca_word_ref, '') FROM sessions WHERE id=?", (sid,))
    if not r or not r[0]:
        return False
    con.execute("UPDATE sessions SET arca_word_ref='' WHERE id=?", (sid,))
    return True

import io as _io
import os as _os
from pathlib import Path as _Path

def sealed_root():

    data = _Path(_os.environ.get("CRM_DB", _Path(__file__).resolve().parent / "data" / "crm.db")).parent
    return _Path(_os.environ.get("CRM_SEALED_ROOT", data / "sealed-files"))

COLLECT, DRIVE = "collect", "drive"
ROUTE_WORDS = {COLLECT: "Collect link", DRIVE: "Deliver on a USB drive"}
SIZE_WORDS = {False: "Delivery size", True: "Full size"}
GPS_KEPT_WORDS = "location kept"
LIVE = ("waiting", "claimed", "drive")
STATE_WORDS = {"waiting": "Waiting to be collected", "claimed": "Collect started", "collected": "Collected",
               "unfinished": "Collect started, not finished", "expired": "Not collected in time",
               "replaced": "Replaced by a newer sealed file", "drive": "Saved for delivery on a USB drive",
               "delivered": "Delivered", "lost": "Lost or canceled"}

HOW_TO_OPEN_NAME = "How to open.txt"

HOW_TO_OPEN = "\r\n".join((
    "How to open your sealed photos",
    "",
    "1. Open this drive on a Windows or Mac computer. Save the file to your computer first, then open it.",
    "   It may not open on a phone.",
    "2. Double-click the file whose name starts with \"Sealed photos\" (if there are several parts, open each one).",
    "   It opens in your web browser. No internet is needed, and nothing is installed.",
    "3. Check the file's fingerprint, as shown under Check your file below.",
    "4. Type the passphrase from the separate letter you received from your photographer.",
    "   The passphrase is never on this drive.",
    "5. Once it opens, save your photos to your computer. A USB drive is not a safe long-term home for them.",
    "   If Safari asks whether to allow downloads, choose Allow.",
    "",
    "Check your file",
    "The fingerprint in your letter proves the file is exactly the one we made. If it doesn't match, the file may",
    "have been replaced on the way to you. STOP: do not type your passphrase. Contact us for a replacement.",
    "To see the file's fingerprint, on Windows open Terminal (or PowerShell) in the folder with the file and type:",
    "  Get-FileHash -Algorithm SHA384 \"Sealed photos.html\" | Format-List",
    "On a Mac, open Terminal in the folder with the file and type:",
    "  shasum -a 384 \"Sealed photos.html\"",
    "(use the file's own name if it has another, such as a part number). Compare the fingerprint the command prints",
    "with the one in your letter: it must match exactly; capital or small letters don't matter.",
    "",
    "Keep the letter with the passphrase somewhere safe.",
    "")).encode("ascii")

DRIVE_CONFIRM = ("The passphrase will reach the client separately - in person, or mailed on its own - never with the "
                 "drive.")
DRIVE_GUIDANCE = ("Use a new or freshly wiped drive (deleting files is not wiping); exFAT opens on Windows and Mac. Once "
                  "the files are on the drive, delete the downloaded copies from this computer.")

LETTERS_KEY = "arca_letters:"
SEPARATE_LABEL = "Send the passphrase in a separate letter"
SEPARATE_TRADE = ("Two letters to mail on different days, so one letter taken from the mail can't open the file. Untick "
                  "for one letter with both: simpler for the client, but whoever holds that letter holds everything.")
HISTORY_SEPARATE = "Sealed file letters: the collect link and the passphrase in two separate letters"
HISTORY_ONE = "Sealed file letter: the collect link and the passphrase in one letter"

def set_letters(con, set_id, separate):

    con.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (LETTERS_KEY + set_id, "separate" if separate else "one"))

def separate_letters(con, set_id):

    r = con.execute("SELECT value FROM settings WHERE key=?", (LETTERS_KEY + str(set_id),)).fetchone()
    return bool(r and r[0] == "separate")

DRIVE_NO_TRIPWIRE = ("A drive has no automatic warning: if the package arrives opened or goes missing, treat the sealed "
                     "file as copied (the passphrase still protects it) and make a new one.")

def part_file_name(part, parts):

    return "Sealed photos.html" if parts == 1 else f"Sealed photos - Part {part} of {parts}.html"

def mb(n):
    return f"{(n or 0) / 1e6:.1f} MB"

def photo_choices(con, sid):

    import photostore
    return photostore.current_rows(con, sid)

def _sealed_photo(row, full, keep_gps=False):

    import photostore
    from plugins import gallery as G
    raw = photostore.plain_bytes(row)
    name = str(row["name"])
    if full and raw[:3] == b"\xff\xd8\xff":
        try:
            out = arca.full_size_photo(raw, keep_gps)
        except ValueError:
            out = G.clean_jpeg(_io.BytesIO(raw), full=True)[4]
    elif full:
        out = G.clean_jpeg(_io.BytesIO(raw), full=True)[4]
    else:
        out = arca.delivery_photo(raw)
    stem, dot, ext = name.rpartition(".")
    if out is not raw and (not dot or ext.lower() not in ("jpg", "jpeg")):
        name = (stem if dot else name) + ".jpg"
    return name, out

def job_key(sid):

    return f"sealed-file:{int(sid)}"

def next_passphrase(con, sid):

    if not _one(con, "SELECT 1 FROM arca_files WHERE session_id=? LIMIT 1", (sid,)):
        return None
    r = _one(con, "SELECT value FROM settings WHERE key='arca_words'")
    return absoluta.new_passphrase(arca.words_setting(r[0] if r else None))

def use_passphrase(con, sid, word):

    if not word:
        return False
    return con.execute("UPDATE sessions SET arca_word_ref=? WHERE id=? AND COALESCE(arca_word_ref, '') != ''",
                       (word, sid)).rowcount > 0

def make_parts(con, sid, file_ids, full, progress=lambda done, total: None, ceiling=None, keep_gps=False, word=None):

    from plugins import gallery as G
    r = con.execute("SELECT COALESCE(arca_word_ref, ''), delivery FROM sessions WHERE id=?", (sid,)).fetchone()
    if not r or r[1] != DELIVERY:
        raise ValueError("This session doesn't deliver by sealed file.")
    if not r[0]:
        raise ValueError("The sealed file passphrase was removed with the original photos, so no new sealed file can be made.")
    word = word or r[0]
    want = set(file_ids)
    rows = [f for f in photo_choices(con, sid) if f["id"] in want]
    if not rows:
        raise ValueError("Choose at least one photo for the sealed file.")
    total = len(rows) * 2
    progress(0, total)
    photos, loaders = [], []
    for i, f in enumerate(rows):
        if full and str(f["name"]).lower().endswith((".jpg", ".jpeg")):
            photos.append(int(f["size"] or 0))
            loaders.append(f)
        else:
            photos.append(_sealed_photo(f, full, keep_gps))
            loaders.append(None)
        progress(i + 1, total)
    sizes = [p if isinstance(p, int) else len(p[1]) for p in photos]
    groups = arca.split_parts(sizes, ceiling)

    names = G.zip_names([absoluta.item_name(str(loaders[i]["name"]) if loaders[i] is not None else photos[i][0], i)
                         for i in range(len(photos))])
    import secrets as _s
    set_id = _s.token_urlsafe(16)
    folder = sealed_root() / str(int(sid)) / set_id
    folder.mkdir(parents=True, exist_ok=True)
    out, done = [], len(rows)
    try:
        for k, g in enumerate(groups):
            batch = []
            for i in g:
                b = _sealed_photo(loaders[i], full, keep_gps)[1] if loaders[i] is not None else photos[i][1]
                batch.append((names[i], b))
                done += 1
                progress(done, total)
            a = arca.build_arca(batch, word, part=k + 1, parts=len(groups), set_id=set_id)
            path = folder / f"part-{k + 1}.html"
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(a.data)
            tmp.replace(path)
            out.append((a._replace(data=len(a.data)), path))
            batch = a = None
    except BaseException:
        drop_local(folder)
        raise
    return folder, out

def drop_local(folder):

    folder = _Path(folder)
    if not folder.is_dir():
        return
    for p in folder.iterdir():
        try:
            p.unlink()
        except OSError:
            pass
    try:
        folder.rmdir()
    except OSError:
        pass

def local_folder(sid, set_id):
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_-]{22}", set_id or ""):
        return None
    return sealed_root() / str(int(sid)) / set_id

def record_set(con, sid, parts, route, made_at, host_paths=None, host_fp=None, host_name=None):

    lines = []
    for i, (a, _path) in enumerate(parts):
        state = DRIVE if route == DRIVE else "waiting"
        hp = (host_paths[i] if host_paths else None) if route == COLLECT else None
        on = (host_fp or None, host_name or None) if hp else (None, None)
        con.execute("""INSERT INTO arca_files (session_id, part, parts, set_id, made_at, photo_count, bytes, fingerprint,
                       host_path, collect_state, host_fp, host_name) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (sid, a.part, a.parts, a.set_id, made_at, a.count, a.data, a.fingerprint, hp, state) + on)
        of = f" (part {a.part} of {a.parts})"
        what = "Sealed file saved for delivery on a drive" if route == DRIVE else "Sealed file placed on the web host for collection"
        lines.append(f"{what}{of}: fingerprint {a.short}, {a.count} photo{'' if a.count == 1 else 's'}, {mb(a.data)}")
    return lines

def live_sets(con, sid):

    out = {}
    for set_id, hp in con.execute("SELECT set_id, host_path FROM arca_files WHERE session_id=? AND collect_state IN "
                                  "('waiting', 'claimed', 'drive') ORDER BY id", (sid,)):
        out.setdefault(set_id, str(hp or "").split("/", 1)[0] or None)
    return list(out.items())

def host_folders(con, sid):

    return sorted({str(hp).split("/", 1)[0] for (hp,) in con.execute(
        "SELECT host_path FROM arca_files WHERE session_id=? AND COALESCE(host_path, '') != '' AND host_gone IS NULL",
        (sid,))})

def sets(con, sid):

    by = {}
    for r in con.execute("""SELECT id, part, parts, set_id, made_at, photo_count, bytes, fingerprint, host_path,
                            collect_state, collected_at FROM arca_files WHERE session_id=? ORDER BY id""", (sid,)):
        d = by.setdefault(r[3], dict(set_id=r[3], made_at=r[4], parts=[], route=COLLECT if r[8] else DRIVE,
                                     folder=str(r[8] or "").split("/", 1)[0]))
        if r[9] in ("drive", "delivered", "lost"):
            d["route"] = DRIVE
        d["parts"].append(dict(id=r[0], part=r[1], parts=r[2], photos=r[5], bytes=r[6], fingerprint=r[7],
                               short=absoluta.fp_short(r[7]) if r[7] else "",
                               state=r[9], state_words=STATE_WORDS.get(r[9], r[9]), at=r[10]))
    out = sorted(by.values(), key=lambda d: (d["made_at"] or "", d["parts"][0]["id"]), reverse=True)
    for d in out:
        st = {p["state"] for p in d["parts"]}
        d["live"] = bool(st & set(LIVE))
        d["photos"] = sum(p["photos"] for p in d["parts"])
        d["bytes"] = sum(p["bytes"] for p in d["parts"])
        d["state"] = (d["parts"][0]["state"] if len(st) == 1 else "mixed")
        d["separate"] = d["route"] == COLLECT and separate_letters(con, d["set_id"])
    return out

