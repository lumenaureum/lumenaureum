import hashlib
import json
import re

from markupsafe import Markup, escape

MAX_LEN = 20000

DISCLAIMER = ("The agreement, release, and other documents that come with Lumen Aureum are examples only. They are not legal advice, and the makers of Lumen Aureum make no promise that they suit your business or hold up where you work. Read them, change them for your business and the laws where you work, and have a lawyer review them before you use them. You are responsible for the documents you give your clients.")
NUMBERED = re.compile(r"\d{1,3}\.\s+")
FIELD = re.compile(r"\[([A-Z][A-Z ]{0,30}[A-Z])\]")

FIELDS = {
    "agreement": [
        ("CLIENT", "who signs: the company, or the person"),
        ("PHOTOGRAPHER", "you, and your business if you have one"),
        ("SESSION", "the kind of session"),
        ("DATE", "the shoot date"),
        ("PRICE", "the total"),
        ("DEPOSIT", "the deposit"),
        ("BALANCE DUE", "when the balance is due"),
        ("PAYMENT", "how clients may pay"),
        ("CANCELLATION", "your cancel and reschedule terms, with the weather plan"),
        ("IF I CANNOT", "what you offer if you can't do the session: a new date, or for a date that can't move, a replacement photographer"),
        ("WHAT I PROVIDE", "the opening of section 6, by kind of session"),
        ("HOW YOU DELIVER", "how the photos reach the client"),
        ("DELIVERY DAYS", "days until the photos are ready"),
        ("THE LINK", "for delivery by download link: how long the link stays open (empty otherwise)"),
        ("HOW LONG", "how long you keep the original files from the session (Originals): every file, used or not"),
        ("HOW LONG EDITED", "how long you keep your copies of the edited photos the client sees (the selection)"),
        ("THE PHOTOS", "who owns the photos, or what the license covers"),
        ("HOW I MAY USE THEM", "your portfolio permission"),
        ("MINORS", "the parent-or-guardian sentence, when a minor is photographed"),
        ("PRODUCTS", "care of products lent for the shoot, for product sessions"),
        ("LAW", "whose law applies"),
        ("RECORDS YEARS", "how many years you keep business records after the last session"),
    ],
    "release": [
        ("PERSON", "who is photographed"),
        ("PHOTOGRAPHER", "you"),
        ("OCCASION", "the session or event"),
        ("EVENT RIGHTS", "the event's ownership terms, for group events"),
        ("HOW THE PHOTOS ARE USED", "delivery, ownership, and portfolio use"),
        ("GUARDIAN", "the parent-or-guardian sentence, when a minor is photographed"),
    ],
}

TRANSFER_FIELDS = [
    ("PHOTOGRAPHER", "you, or your studio"),
    ("FAVORITES", "the portfolio paragraph: up to how many photos you may show (you choose; the client suggests and may say no to any), or that you show none when the client declined"),
]
LICENSE_FIELDS = [
    ("PHOTOGRAPHER", "you, or your studio"),
    ("WHAT THE LICENSE COVERS", "the license use set for the session type"),
    ("LICENSE SCOPE", "term, territory, and exclusivity, when the session sets them"),
    ("PORTFOLIO", "your portfolio permission, by kind of session"),
    ("OTHER USES", "who else may use the photos and what needs your permission"),
    ("PRINT RELEASE", "a print release for personal sessions (empty for business licenses)"),
]

STANDARD = {
    "agreement": """# 1. Who this is between
This agreement is between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me").

# 2. Booking and payment
A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT] Location permits, parking and venue fees are charged at what they cost me and are never discounted.

# 3. Canceling and rescheduling
[CANCELLATION]

If something outside both our control (such as a venue closure, a government order, a natural disaster, a public health emergency, or weather severe enough to make the session unsafe) prevents the session, we move it to a new date within 12 months at no charge. If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your session, such as permits or a second photographer, which I will list for you. Rain or ordinary bad weather is covered above.

# 4. If I cannot do the session
If I cannot photograph your session because of illness, injury, emergency or equipment failure, [IF I CANNOT]

# 5. Limits of my responsibility
If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy against me. I am not responsible for indirect or consequential losses, such as the cost of re-staging an event, or for emotional distress. This section does not limit my responsibility for harm I cause through gross negligence or on purpose.

# 6. What I provide, and what you receive
[WHAT I PROVIDE] Before delivery I may show you proofs in a private gallery so you can choose favorites. Proofs are for choosing only and are not the delivered photos. You receive the edited photos [HOW YOU DELIVER], within [DELIVERY DAYS] days of the session. If I show you proofs to choose from, the days count from when I have your choices, if that is later. [THE LINK] I keep the original files from your session for [HOW LONG] after delivery and my copies of the edited photos for [HOW LONG EDITED], then delete them, except the photos I show in my portfolio. Copies in my backups are removed as those backups are replaced. If you ask me in writing, I will delete your photos sooner. Please keep your own copies of the photos you receive.

# 7. The photos
[THE PHOTOS]

# 8. How I may use the photos
[HOW I MAY USE THEM]

# 9. Minors
[MINORS]

# 10. Products in my care
[PRODUCTS]

# 11. Safety and locations
You are responsible for your own safety and belongings at each location. Some locations may refuse photography on the day, and we will move to another spot.

# 12. Your information
I keep your contact details, session notes and photos to run your session and my business records. I take care to keep them secure, and the copies in my own systems are encrypted where my software allows. I share them only with the services I use to run my business (such as my web host, email, payment and print lab), and only as much as each needs. At a group event, group photos go to the families in them. I never sell your information. I keep business records for up to [RECORDS YEARS] years after our last session and then delete them, except what I must keep longer for taxes or legal reasons. If you ask, I will tell you what I hold about you, or delete it, except records I need to keep for taxes, legal reasons, or to show what we agreed. Keep your gallery link, and its passphrase if it has one, private. Do not post them.

# 13. The whole agreement
This agreement, the quote with its editing list, and any photo release, photo consent, addendum, or license or copyright letter that goes with it are our whole agreement. If they differ, this agreement comes first, except where an addendum or a photo consent changes it. Changes are made in writing. The law of [LAW] applies.
""",
    "transfer": """# The photos are yours
[PHOTOGRAPHER] transfers to you all copyright in the final edited photos delivered from this session, effective when the session is paid in full. Proofs, unedited files and photos that are not delivered are not included. You may print, share, publish, sell or change them however you like, with no permission needed.

# Portfolio
[FAVORITES]

# Printing
If a print lab asks whether you may print these photos, show them this page: they belong to you.
""",
    "license": """# Your license
[PHOTOGRAPHER] keeps the copyright. Your license to the final edited photos delivered from this session covers [WHAT THE LICENSE COVERS].[LICENSE SCOPE] Proofs, unedited files and photos that are not delivered are not included.

# Other uses
[OTHER USES]

# Printing
[PRINT RELEASE]

# Portfolio
[PORTFOLIO]
""",
    "release": """# Permission to photograph
I give [PHOTOGRAPHER] permission to photograph [PERSON] at [OCCASION].

# How the photos are used
[EVENT RIGHTS]

[HOW THE PHOTOS ARE USED]

# Parent or guardian
[GUARDIAN]

# My information
The photographer keeps my details only to run the session and its records, and never sells them. I may ask for them to be deleted; the photographer keeps this release and the records the law requires.
""",
}

FREE_SWAPS = [
    ("A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT]",
     "There is nothing to pay for this session: no deposit and no balance."),
    (" If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your"
     " session, such as permits or a second photographer, which I will list for you.", ""),
    ("If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at"
     " your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that"
     " is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy"
     " against me.",
     "If photos are lost, damaged or not taken, I will reshoot at no charge if that is possible. This is your only remedy"
     " against me."),
]

def free_text(text):

    for old, new in FREE_SWAPS:
        text = text.replace(old, new)
    return text

NO_LINK_SWAPS = [(" Keep your gallery link, and its passphrase if it has one, private. Do not post them.", ""),
                 (" Your gallery link works for anyone who has it: keep it private and do not post it.", ""),
                 (" Your gallery link works for anyone who has it: keep the letter safe and do not post the link.", "")]

WEATHER_ABOVE = " Rain or ordinary bad weather is covered above."
GROUP_PHOTOS = " At a group event, group photos go to the families in them."
UP_TO_DATE = (WEATHER_ABOVE, " keep it private and do not post it.", " private. Do not post them.")

def session_text(text, weather, group):

    if not any(s_ in text for s_ in UP_TO_DATE):
        return text
    at = text.find(WEATHER_ABOVE)
    if at >= 0 and not (weather and 0 <= text.find("[CANCELLATION]") < at):
        text = text.replace(WEATHER_ABOVE, "")
    return text if group else text.replace(GROUP_PHOTOS, "")

NO_PROOFS_SWAPS = [("Before delivery I may show you proofs in a private gallery so you can choose favorites. Proofs are for"
                    " choosing only and are not the delivered photos. ", ""),
                   (" If I show you proofs to choose from, the days count from when I have your choices, if that is later.", "")]

def no_proofs_text(text):

    for old, new in NO_PROOFS_SWAPS:
        text = text.replace(old, new)
    return text

def no_portfolio_text(text):

    return text.replace(", then delete them, except the photos I show in my portfolio.", ", then delete them.")

def no_link_text(text):

    for old, new in NO_LINK_SWAPS:
        text = text.replace(old, new)
    return text

KEEP_SWAPS = [
    ("I keep the unedited files and my copies of the edited photos for [HOW LONG] after delivery, then delete them.",
     "I keep the unedited files for [HOW LONG] and my copies of the edited photos for [HOW LONG EDITED] after delivery,"
     " then delete them."),
    ("I keep the unedited files for [HOW LONG] after delivery, then delete them.",
     "I keep the unedited files for [HOW LONG] and my copies of the edited photos for [HOW LONG EDITED] after delivery,"
     " then delete them."),
]

def two_keeps_text(text):

    for old, new in KEEP_SWAPS:
        if "[HOW LONG EDITED]" in text:
            break
        text = text.replace(old, new)
    return text

def render(text, values):

    sections, cur = [], None
    for block in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        if lines[0].startswith("# "):
            cur = [lines[0][2:].strip(), []]
            sections.append(cur)
            lines = lines[1:]
        body = "\n".join(lines).strip()
        if body:
            if cur is None:
                cur = [None, []]
                sections.append(cur)
            cur[1].append(body)
    out, n = [], 0
    for head, paras in sections:
        filled = [_fill(p, values) for p in paras]
        filled = [p for p in filled if p.strip()]
        if not filled:
            continue
        if head:
            m = NUMBERED.match(head)
            if m:
                n += 1
                head = f"{n}. {head[m.end():]}"
            out.append(Markup("<h2>%s</h2>") % Markup(_fill(head, values)))
        out += [Markup("<p>%s</p>") % Markup(p.replace("\n", "<br>")) for p in filled]
    return Markup("\n").join(out)

def sections(text, values):

    out, head = [], None
    for block in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        if lines[0].startswith("# "):
            head = lines[0][2:].strip()
            lines = lines[1:]
        body = FIELD.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), "\n".join(lines)).strip()
        if body:
            out.append((head or "", body))
            head = None
    return out

def _plain(text):

    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"')):
        text = text.replace(a, b)
    return " ".join(text.split())

def _split(text):

    out = [["", []]]
    for block in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").strip()):
        head, _, rest = block.partition("\n") if block.startswith("# ") else ("", "", block)
        if head:
            out.append([head[2:].strip(), []])
        if rest.strip():
            out[-1][1].append(rest.strip())
    return [(h, "\n\n".join(b)) for h, b in out if h or b]

def _head(head):
    return _plain(NUMBERED.sub("", head, count=1)).lower()

def words_mark(text):

    return hashlib.sha256(json.dumps([(_head(h), _plain(b)) for h, b in _split(text)]).encode()).hexdigest()[:16]

def differences(own, sample):

    left = _split(own)
    out = []

    def side(sec, other):
        parts = re.split(r"(?<=[.?!])(\s+)", sec[1])
        had = {_plain(p) for p in re.split(r"(?<=[.?!])\s+", other[1])} if other else set()
        new = [bool(p.strip()) and _plain(p) not in had for p in parts]
        some = any(p.strip() and not n for p, n in zip(parts, new))
        return dict(head=sec[0], parts=[(p, n and some) for p, n in zip(parts, new)])
    for sec in _split(sample):
        mine = next((o for o in left if _head(o[0]) == _head(sec[0])), None)
        if mine:
            left.remove(mine)
            if _plain(mine[1]) == _plain(sec[1]):
                continue
        out.append(dict(own=side(mine, sec) if mine else None, sample=side(sec, mine)))
    return out + [dict(own=side(o, None), sample=None) for o in left]

def _fill(s, values):
    safe = str(escape(s))
    return FIELD.sub(lambda m: str(escape(values[m.group(1)])) if m.group(1) in values else m.group(0), safe)

def clean(text):

    text = (text or "").replace("\r\n", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    return text[:MAX_LEN].strip()

FIELDS["transfer"] = TRANSFER_FIELDS
FIELDS["license"] = LICENSE_FIELDS

FIELDS["addendum"] = [
    ("AGREEMENT", "the agreement this changes: its session, and its date (the day it was signed, or sent, or booked, as of"
                  " when this addendum was made or last changed)"),
    ("CLIENT", "who signs: the people who sign the agreement, or the company"),
    ("PHOTOGRAPHER", "you, and your business if you have one"),
    ("PAYMENT", "what the price change means for payment (empty when the price stays the same)"),
]
FIELDS["associate"] = [
    ("STUDIO", "you, and your business if you have one"),
    ("ASSOCIATE", "the person you work with"),
    ("ROLE", "what they work as: a second shooter, an associate photographer, or an assistant"),
    ("WORK", "the dates or sessions covered"),
    ("PAY", "the pay, and when it is paid"),
    ("FILES DAYS", "how many days they have to hand over their files"),
    ("CREDIT", "the credit they give the studio when they show a photo"),
    ("LAW", "whose law applies"),
]
STANDARD["addendum"] = """# What this changes
This addendum changes [AGREEMENT] between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me"). The changes are listed above. Nothing else in the agreement changes.

# Payment
[PAYMENT]

# Where they differ
Where this addendum and the agreement say different things, this addendum applies. Every other term of the agreement stays as it was.
"""
STANDARD["associate"] = """# 1. Who this is between
This agreement is between [STUDIO] ("the studio") and [ASSOCIATE] ("you"). You work with the studio as [ROLE].

# 2. The work
You photograph [WORK] for the studio. The studio tells you where and when to be, and what the client has asked for. You bring your own camera gear unless we agree otherwise in writing.

# 3. Pay
The studio pays you [PAY]. Send the studio an invoice for the work. The studio does not hold back taxes from what it pays you.

# 4. Independent contractor
You are an independent contractor, not an employee of the studio. You decide how to do the work, within what the client has asked for. You pay your own taxes, insurance, and expenses unless we agree otherwise in writing. This agreement does not make us partners, or employer and employee.

# 5. Who owns the photos
You transfer to the studio the copyright in every photo you take under this agreement, edited or not, from the moment you take it. If the studio asks, you sign any other paper needed to show this. You hand all of your files from each session over to the studio within [FILES DAYS] after the session. Then you delete your own copies, except the photos the next section lets you show.

# 6. Your portfolio
The client decides which photos may be shown. Once the studio has delivered the photos and told you in writing which of yours you may show, you may show those in your own portfolio, on your website, and on your social media, with the credit "[CREDIT]". You may not sell or license them, enter them in contests, give them to anyone else, or send them to the client yourself. If the client later asks the studio not to show a photo, the studio tells you, and you take it down within 14 days.

# 7. The studio's clients
While you work with the studio, and for 12 months after, you do not offer your own photography to a client you met through the studio. At the studio's sessions you do not hand out your own business cards or promote your own business. If a client asks you about booking, you send them to the studio.

# 8. Privacy
You keep the clients' personal details, and what you learn about the studio's business, private.

# 9. If you cannot work a session
If you cannot work a session you agreed to, you tell the studio as soon as you can.

# 10. The whole agreement
This agreement is our whole agreement about this work. Changes are made in writing and signed by both of us. The law of [LAW] applies.
"""
FIELDS["vendor"] = [
    ("STUDIO", "you, and your business if you have one"),
    ("VENDOR", "their business, and the person who signs for it"),
    ("PHOTOS", "which photos they receive"),
    ("USES", "where they may use them: their website and social media, their print marketing"),
    ("CONTESTS", "whether they may enter the photos in contests"),
    ("CREDIT", "the credit line they give the studio with each photo"),
    ("TAKEDOWN DAYS", "how many days they have to take a photo down when asked"),
    ("LAW", "whose law applies"),
]
FIELDS["consent"] = [
    ("PERSON", "who is photographed"),
    ("PHOTOGRAPHER", "you, and your business if you have one"),
    ("OCCASION", "the session"),
    ("CHOICES", "each place the photos may be shown, with their yes or no"),
    ("GUARDIAN", "the parent-or-guardian sentence, when a minor is photographed"),
]
STANDARD["vendor"] = """# 1. Who this is between
This agreement is between [STUDIO] ("the studio") and [VENDOR] ("you").

# 2. The photos
The studio shares [PHOTOS] with you. This agreement lets you use them. It does not give you the copyright in them.

# 3. How you may use them
You may use the photos [USES], to show your own work. [CONTESTS] Each time you show a photo, you credit the studio with "[CREDIT]", next to the photo or in its caption.

# 4. What you may not do
You may not sell the photos or license them, and you may not give them to anyone else to use. You may not edit them beyond cropping: no filters, retouching, or changes to their color. You may not use them in a way that suggests the people in them recommend your business.

# 5. The client's privacy
The photos are of the studio's client and their guests. The studio shares only photos that the client agreed in writing you may use this way. If the client later asks the studio to keep a photo private, you stop using it. You do not name or tag the client or their guests unless they agree.

# 6. Taking photos down
If the studio asks you to take a photo down, you remove it from everywhere you control within [TAKEDOWN DAYS] of being asked.

# 7. The whole agreement
This agreement is our whole agreement about these photos. Changes are made in writing and signed by both of us. The law of [LAW] applies.
"""
STANDARD["consent"] = """# What this is about
This form is about the photos of [PERSON] taken at [OCCASION] by [PHOTOGRAPHER] ("the photographer"). It records where the photographer may show those photos to the public. Where the session agreement or a photo release says something different, this form decides for the photos of [PERSON].

# Your choices
[CHOICES]

Where a choice says no, the photographer does not show the photos that way.

# Changing your mind
You may change your mind at any time, for future use, by telling the photographer in writing. From then on the photographer stops any use you have turned off and takes down what they have posted within 14 days. Something already printed, published, or entered in a contest before you asked cannot be called back.

# Names and privacy
The photographer never shows [PERSON]'s full name, address, school, or other private details with the photos without asking first.

# Parent or guardian
[GUARDIAN]
"""
FIELDS["waiver"] = [
    ("PARTICIPANT", "who takes part"),
    ("PHOTOGRAPHER", "you, and your business if you have one"),
    ("OCCASION", "the session, and where it is"),
    ("ACTIVITY", "what the session involves, in your words"),
    ("RISKS", "the risks you ticked, and the ones you wrote"),
    ("EMERGENCY", "the emergency contact, when one is given"),
    ("GUARDIAN", "the parent-or-guardian sentence, when a minor takes part"),
    ("LAW", "whose law applies"),
]
STANDARD["waiver"] = """# What this is about
This form is about [PARTICIPANT] taking part in [OCCASION] with [PHOTOGRAPHER] ("the photographer").

[ACTIVITY]

# The risks
Taking part can involve risks, including:
[RISKS]

These can lead to slips, falls, cuts, bites, getting wet or cold, and other injuries. The photographer plans the session with care, but cannot take away every risk.

# Health and fitness
[PARTICIPANT] is healthy and fit enough to take part, and has told the photographer about any health condition, injury, allergy, or pregnancy that could affect their safety. [PARTICIPANT] may stop, sit out a pose or a place, or end the session at any time, and will say so if they feel unsafe.

# Safety directions
[PARTICIPANT] follows the photographer's safety directions, and stays out of places the photographer says to avoid.

# Taking on the risks
[PARTICIPANT] takes part knowing these risks. The person who signs below takes responsibility for them, and releases the photographer from claims for injury or loss that come from them. This does not cover harm the photographer causes through gross negligence or on purpose.

# Personal belongings
The photographer is not responsible for the loss of, or damage to, phones, jewelry, clothes, bags, or anything else brought to the session.

# In an emergency
[EMERGENCY]

If [PARTICIPANT] is hurt, the photographer may call for emergency help.

# If part of this does not hold
If a court decides that part of this form does not hold, the rest still does. The law of [LAW] applies.

# Parent or guardian
[GUARDIAN]
"""
LABELS = {"agreement": "Agreement", "release": "Release", "transfer": "Copyright transfer", "license": "Photo license",
          "addendum": "Addendum", "associate": "Second shooter or associate agreement",
          "vendor": "Vendor image-sharing agreement", "consent": "Portfolio and social media consent",
          "waiver": "Liability waiver"}

OWN_DOCS = ("addendum", "associate", "vendor", "consent", "waiver")

WAIVER_NOTE = ("Some states limit what a liability waiver can cover, or say how it must be worded, and a waiver signed"
               " for a minor may not hold at all. Check your own state's rules before you rely on it.")
PER_TYPE = ("agreement", "release", "transfer", "license")

AGREEMENT_2_0_SECOND = """# 1. Who this is between
This agreement is between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me").

# 2. Booking and payment
A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT] Location permits, parking and venue fees are charged at what they cost me and are never discounted.

# 3. Canceling and rescheduling
[CANCELLATION]

If something outside both our control (such as a venue closure, a government order, a natural disaster, a public health emergency, or weather severe enough to make the session unsafe) prevents the session, we move it to a new date within 12 months at no charge. If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your session, such as permits or a second photographer, which I will list for you. Rain or ordinary bad weather is covered above.

# 4. If I cannot do the session
If I cannot photograph your session because of illness, injury, emergency or equipment failure, [IF I CANNOT]

# 5. Limits of my responsibility
If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy against me. I am not responsible for indirect or consequential losses, such as the cost of re-staging an event, or for emotional distress. This section does not limit my responsibility for harm I cause through gross negligence or on purpose.

# 6. What I provide, and what you receive
[WHAT I PROVIDE] Before delivery I may show you proofs in a private gallery so you can choose favorites. Proofs are for choosing only and are not the delivered photos. You receive the edited photos [HOW YOU DELIVER], within [DELIVERY DAYS] days of the session. If I show you proofs to choose from, the days count from when I have your choices, if that is later. [THE LINK] I keep the original files from your session for [HOW LONG] after delivery and my copies of the edited photos for [HOW LONG EDITED], then delete them, except the photos I show in my portfolio. Copies in my backups are removed as those backups are replaced. If you ask me in writing, I will delete your photos sooner. Please keep your own copies of the photos you receive.

# 7. The photos
[THE PHOTOS]

# 8. How I may use the photos
[HOW I MAY USE THEM]

# 9. Minors
[MINORS]

# 10. Products in my care
[PRODUCTS]

# 11. Safety and locations
You are responsible for your own safety and belongings at each location. Some locations may refuse photography on the day, and we will move to another spot.

# 12. Your information
I keep your contact details, session notes and photos to run your session and my business records. I take care to keep them secure, and the copies in my own systems are encrypted where my software allows. I share them only with the services I use to run my business (such as my web host, email, payment and print lab), and only as much as each needs. At a group event, group photos go to the families in them. I never sell your information. I keep business records for up to [RECORDS YEARS] years after our last session and then delete them, except what I must keep longer for taxes or legal reasons. If you ask, I will tell you what I hold about you, or delete it, except records I need to keep for taxes, legal reasons, or to show what we agreed. Your gallery link works for anyone who has it: keep it private and do not post it.

# 13. The whole agreement
This agreement, the quote with its editing list, and any photo release, photo consent, addendum, or license or copyright letter that goes with it are our whole agreement. If they differ, this agreement comes first, except where an addendum or a photo consent changes it. Changes are made in writing. The law of [LAW] applies.
"""

AGREEMENT_2_0_FIRST = """# 1. Who this is between
This agreement is between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me").

# 2. Booking and payment
A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT] Location permits, parking and venue fees are charged at what they cost me and are never discounted.

# 3. Canceling and rescheduling
[CANCELLATION]

If something outside both our control (such as a venue closure, a government order, a natural disaster, a public health emergency, or weather severe enough to make the session unsafe) prevents the session, we move it to a new date within 12 months at no charge. If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your session, such as permits or a second photographer, which I will list for you. Rain or ordinary bad weather is handled under the weather plan above.

# 4. If I cannot do the session
If I cannot photograph your session because of illness, injury, emergency or equipment failure, [IF I CANNOT]

# 5. Limits of my responsibility
If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy against me. I am not responsible for indirect or consequential losses, such as the cost of re-staging an event, or for emotional distress. This section does not limit my responsibility for harm I cause through gross negligence or on purpose.

# 6. What I provide, and what you receive
[WHAT I PROVIDE] Before delivery I may show you proofs in a private gallery so you can choose favorites. Proofs are for choosing only and are not the delivered photos. You receive the edited photos [HOW YOU DELIVER], within [DELIVERY DAYS] days of the session. If I show you proofs to choose from, the days count from when I have your choices, if that is later. [THE LINK] I keep the original files from your session for [HOW LONG] after delivery and my copies of the edited photos for [HOW LONG EDITED], then delete them, except the photos I show in my portfolio. Copies in my backups are removed as those backups are replaced. If you ask me in writing, I will delete your photos sooner. Please keep your own copies of the photos you receive.

# 7. The photos
[THE PHOTOS]

# 8. How I may use the photos
[HOW I MAY USE THEM]

# 9. Minors
[MINORS]

# 10. Products in my care
[PRODUCTS]

# 11. Safety and locations
You are responsible for your own safety and belongings at each location. Some locations may refuse photography on the day, and we will move to another spot.

# 12. Your information
I keep your contact details, session notes and photos to run your session and my business records. I take care to keep them secure, and the copies in my own systems are encrypted where my software allows. I share them only with the services I use to run my business (such as my web host, email, payment and print lab), and only as much as each needs. At a group event, group photos go to the families in them. I never sell your information. I keep business records for up to [RECORDS YEARS] years after our last session and then delete them, except what I must keep longer for taxes or legal reasons. If you ask, I will tell you what I hold about you, or delete it, except records I need to keep for taxes, legal reasons, or to show what we agreed. Your gallery link works for anyone who has it: keep the letter safe and do not post the link.

# 13. The whole agreement
This agreement, the quote with its editing list, and any photo release, photo consent, addendum, or license or copyright letter that goes with it are our whole agreement. If they differ, this agreement comes first, except where an addendum or a photo consent changes it. Changes are made in writing. The law of [LAW] applies.
"""

AGREEMENT_1_3 = """# 1. Who this is between
This agreement is between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me").

# 2. Booking and payment
A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT] Location permits, parking and venue fees are charged at what they cost me and are never discounted.

# 3. Canceling and rescheduling
[CANCELLATION]

If something outside both our control (such as a venue closure, a government order, a natural disaster, a public health emergency, or weather severe enough to make the session unsafe) prevents the session, we move it to a new date within 12 months at no charge. If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your session, such as permits or a second photographer, which I will list for you. Rain or ordinary bad weather is handled under the weather plan above.

# 4. If I cannot do the session
If I cannot photograph your session because of illness, injury, emergency or equipment failure, [IF I CANNOT]

# 5. Limits of my responsibility
If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy against me. I am not responsible for indirect or consequential losses, such as the cost of re-staging an event, or for emotional distress. This section does not limit my responsibility for harm I cause through gross negligence or on purpose.

# 6. What I provide, and what you receive
[WHAT I PROVIDE] You receive the edited photos [HOW YOU DELIVER], within [DELIVERY DAYS] days of the session. [THE LINK] I keep the unedited files and my copies of the edited photos for [HOW LONG] after delivery, then delete them. Copies in my backups are removed as those backups are replaced. If you ask me in writing, I will delete your photos sooner. Please keep your own copies of the photos you receive.

# 7. The photos
[THE PHOTOS]

# 8. How I may use the photos
[HOW I MAY USE THEM]

# 9. Minors
[MINORS]

# 10. Products in my care
[PRODUCTS]

# 11. Safety and locations
You are responsible for your own safety and belongings at each location. Some locations may refuse photography on the day, and we will move to another spot.

# 12. Your information
I keep your contact details, session notes and photos to run your session and my business records. I keep them secure, and the copies in my own systems are encrypted where my software allows. I share them only with the services I use to run my business (such as my gallery host, email, payment and print lab), and only as much as each needs. At a group event, group photos go to the families in them. I never sell your information. I keep business records for up to [RECORDS YEARS] years after our last session, then delete them. If you ask, I will tell you what I hold about you, or delete it, except records I must keep for taxes. Your gallery link works for anyone who has it: keep the letter safe and do not post the link.

# 13. The whole agreement
This agreement and the quote are our whole agreement. Changes are made in writing. The law of [LAW] applies.
"""
assert AGREEMENT_1_3 != STANDARD["agreement"]

AGREEMENT_1_9 = """# 1. Who this is between
This agreement is between [CLIENT] ("you") and [PHOTOGRAPHER] ("I" or "me").

# 2. Booking and payment
A deposit, if required, holds your date and is applied to the price. The balance is [BALANCE DUE]. [PAYMENT] Location permits, parking and venue fees are charged at what they cost me and are never discounted.

# 3. Canceling and rescheduling
[CANCELLATION]

If something outside both our control (such as a venue closure, a government order, a natural disaster, a public health emergency, or weather severe enough to make the session unsafe) prevents the session, we move it to a new date within 12 months at no charge. If we cannot agree on a date in that time, I refund what you have paid, less costs I have already paid out for your session, such as permits or a second photographer, which I will list for you. Rain or ordinary bad weather is handled under the weather plan above.

# 4. If I cannot do the session
If I cannot photograph your session because of illness, injury, emergency or equipment failure, [IF I CANNOT]

# 5. Limits of my responsibility
If photos are lost, damaged or not taken, for any reason, or I do not do something this agreement says, I will, at your choice, refund the part of the price that covers what was lost or not done, or reshoot it at no charge if that is possible. In no case will I owe you more than you have paid me under this agreement. This is your only remedy against me. I am not responsible for indirect or consequential losses, such as the cost of re-staging an event, or for emotional distress. This section does not limit my responsibility for harm I cause through gross negligence or on purpose.

# 6. What I provide, and what you receive
[WHAT I PROVIDE] Before delivery I may show you proofs in a private gallery so you can choose favorites. Proofs are for choosing only and are not the delivered photos. You receive the edited photos [HOW YOU DELIVER], within [DELIVERY DAYS] days of the session. [THE LINK] I keep the original files from your session for [HOW LONG] after delivery and my copies of the edited photos for [HOW LONG EDITED], then delete them. Copies in my backups are removed as those backups are replaced. If you ask me in writing, I will delete your photos sooner. Please keep your own copies of the photos you receive.

# 7. The photos
[THE PHOTOS]

# 8. How I may use the photos
[HOW I MAY USE THEM]

# 9. Minors
[MINORS]

# 10. Products in my care
[PRODUCTS]

# 11. Safety and locations
You are responsible for your own safety and belongings at each location. Some locations may refuse photography on the day, and we will move to another spot.

# 12. Your information
I keep your contact details, session notes and photos to run your session and my business records. I take care to keep them secure, and the copies in my own systems are encrypted where my software allows. I share them only with the services I use to run my business (such as my web host, email, payment and print lab), and only as much as each needs. At a group event, group photos go to the families in them. I never sell your information. I keep business records for up to [RECORDS YEARS] years after our last session and then delete them, except what I must keep longer for taxes or legal reasons. If you ask, I will tell you what I hold about you, or delete it, except records I need to keep for taxes, legal reasons, or to show what we agreed. Your gallery link works for anyone who has it: keep the letter safe and do not post the link.

# 13. The whole agreement
This agreement and the quote are our whole agreement. Changes are made in writing. The law of [LAW] applies.
"""
assert AGREEMENT_1_9 != STANDARD["agreement"]

SAMPLES_1_9 = {
    "agreement": AGREEMENT_1_9,
    "release": """# Permission to photograph
I give [PHOTOGRAPHER] permission to photograph [PERSON] at [OCCASION].

# How the photos are used
[EVENT RIGHTS]

[HOW THE PHOTOS ARE USED]

# Parent or guardian
[GUARDIAN]

# My information
The photographer keeps my details only to run the session and its records, and never sells them. I may ask for them to be deleted; the photographer keeps this release and the records the law requires.
""",
    "transfer": """# The photos are yours
[PHOTOGRAPHER] transfers to you all copyright in the final edited photos delivered from this session, effective when the session is paid in full. Proofs, unedited files and photos that are not delivered are not included. You may print, share, publish, sell or change them however you like, with no permission needed.

# Portfolio
[FAVORITES]

# Printing
If a print lab asks whether you may print these photos, show them this page: they belong to you.
""",
    "license": """# Your license
[PHOTOGRAPHER] keeps the copyright. Your license to the final edited photos delivered from this session covers [WHAT THE LICENSE COVERS].[LICENSE SCOPE] Proofs, unedited files and photos that are not delivered are not included.

# Other uses
[OTHER USES]

# Printing
[PRINT RELEASE]

# Portfolio
[PORTFOLIO]
""",
}

SAMPLES_EARLY_2_0 = {
    "associate": """# 1. Who this is between
This agreement is between [STUDIO] ("the studio") and [ASSOCIATE] ("you"). You work with the studio as [ROLE].

# 2. The work
You photograph [WORK] for the studio. The studio tells you where and when to be, and what the client has asked for. You bring your own camera gear unless we agree otherwise in writing.

# 3. Pay
The studio pays you [PAY]. Send the studio an invoice for the work. The studio does not hold back taxes from what it pays you.

# 4. Independent contractor
You are an independent contractor, not an employee of the studio. You decide how to do the work, within what the client has asked for. You pay your own taxes, insurance, and expenses unless we agree otherwise in writing. This agreement does not make us partners, or employer and employee.

# 5. Who owns the photos
The studio owns the copyright in every photo you take under this agreement, edited or not. You hand all of your files from each session over to the studio within [FILES DAYS] after the session. Then you delete your own copies, except the photos the next section lets you show.

# 6. Your portfolio
Once the studio has delivered the photos to the client, you may show photos you took under this agreement in your own portfolio, on your website, and on your social media, with the credit "[CREDIT]". You may not sell or license them, enter them in contests, give them to anyone else, or send them to the client yourself. If a client asks the studio not to show their photos, the studio tells you, and you take them down within 14 days.

# 7. The studio's clients
While you work with the studio, and for 12 months after, you do not offer your own photography to a client you met through the studio. At the studio's sessions you do not hand out your own business cards or promote your own business. If a client asks you about booking, you send them to the studio.

# 8. Privacy
You keep the clients' personal details, and what you learn about the studio's business, private.

# 9. If you cannot work a session
If you cannot work a session you agreed to, you tell the studio as soon as you can.

# 10. The whole agreement
This agreement is our whole agreement about this work. Changes are made in writing and signed by both of us. The law of [LAW] applies.
""",
    "vendor": """# 1. Who this is between
This agreement is between [STUDIO] ("the studio") and [VENDOR] ("you").

# 2. The photos
The studio shares [PHOTOS] with you. The studio keeps the copyright in every photo. This agreement lets you use them; it does not give them to you.

# 3. How you may use them
You may use the photos [USES], to show your own work. [CONTESTS] Each time you show a photo, you credit the studio with "[CREDIT]", next to the photo or in its caption.

# 4. What you may not do
You may not sell the photos or license them, and you may not give them to anyone else to use. You may not edit them beyond cropping: no filters, retouching, or changes to their color. You may not use them in a way that suggests the people in them recommend your business.

# 5. The client's privacy
The photos are of the studio's client and their guests. The studio does not share photos the client asked to keep private, and if the client later asks the studio to keep a photo private, you stop using it. You do not name or tag the client or their guests unless they agree.

# 6. Taking photos down
If the studio asks you to take a photo down, you remove it from everywhere you control within [TAKEDOWN DAYS] of being asked.

# 7. The whole agreement
This agreement is our whole agreement about these photos. Changes are made in writing and signed by both of us. The law of [LAW] applies.
""",
    "consent": """# What this is about
This form is about the photos of [PERSON] taken at [OCCASION] by [PHOTOGRAPHER] ("the photographer"). It records where the photographer may show those photos to the public, and changes nothing else about the session or the photos.

# Your choices
[CHOICES]

Where a choice says no, the photographer does not show the photos that way.

# Changing your mind
You may change your mind at any time, for future use, by telling the photographer in writing. From then on the photographer stops any use you have turned off and takes down what they have posted within 14 days. Something already printed, published, or entered in a contest before you asked cannot be called back.

# Names and privacy
The photographer never shows [PERSON]'s full name, address, school, or other private details with the photos without asking first.

# Parent or guardian
[GUARDIAN]
""",
    "waiver": """# What this is about
This form is about [PARTICIPANT] taking part in [OCCASION] with [PHOTOGRAPHER] ("the photographer").

[ACTIVITY]

# The risks
Taking part can involve risks, including:
[RISKS]

These can lead to slips, falls, cuts, bites, getting wet or cold, and other injuries. The photographer plans the session with care, but cannot take away every risk.

# Health and fitness
[PARTICIPANT] is healthy and fit enough to take part, and has told the photographer about any health condition, injury, allergy, or pregnancy that could affect their safety. [PARTICIPANT] may stop, sit out a pose or a place, or end the session at any time, and will say so if they feel unsafe.

# Safety directions
[PARTICIPANT] follows the photographer's safety directions, and stays out of places the photographer says to avoid.

# Taking on the risks
[PARTICIPANT] takes part knowing these risks. As far as the law allows, the person who signs below takes responsibility for them, and releases the photographer from claims for injury or loss that come from them. This does not cover harm the photographer causes through gross negligence or on purpose.

# Personal belongings
The photographer is not responsible for the loss of, or damage to, phones, jewelry, clothes, bags, or anything else brought to the session.

# In an emergency
[EMERGENCY]

If [PARTICIPANT] is hurt, the photographer may call for emergency help.

# Where the law limits this
Some states and countries limit what a waiver like this can cover. Where part of it does not apply, the rest still does. The law of [LAW] applies.

# Parent or guardian
[GUARDIAN]
""",
}

CUSTOM_ALWAYS = ("PHOTOGRAPHER", "PAYMENT", "LAW", "RECORDS YEARS")
CUSTOM_FIELDS = [
    ("Always", [(k_, w_) for k_, w_ in FIELDS["agreement"] if k_ in CUSTOM_ALWAYS]),
    ("When it is tied to a session", [(k_, w_) for k_, w_ in FIELDS["agreement"] if k_ not in CUSTOM_ALWAYS]),
    ("Whoever signs it", [("SIGNER", "the name of whoever signs it: the session's client, or the person you name")]),
]
CUSTOM_HOWTO = ("Start from a sample, or from one you wrote before. Keep it about one thing. Say who signs it. Use the"
                " fields instead of typing facts the app already knows, so they are always right.")

CUSTOM_SCOPE = ("Custom documents are for your photography business, never for wills and trusts, divorce and other family"
                " law papers, or court papers, which an electronic or similar signature does not cover.")
CUSTOM_STARTER = "Say here what is agreed, in plain words."
CUSTOM_BLANK = f"""# What this is about
This is between [SIGNER] ("you") and [PHOTOGRAPHER] ("the photographer").

# The details
{CUSTOM_STARTER}
"""

CUSTOM_SAMPLES = {
    "publication": ("Publication consent", "client", """# What this is about
This is between [SIGNER] ("you") and [PHOTOGRAPHER] ("the photographer"). You agree that the photographer may send photos from the [SESSION] on [DATE] to magazines, blogs, and websites that publish photography.

# What may be sent
The photographer chooses a selection of the photos and may send them with a short description of the day. Before sending, the photographer shows you the selection, and you may say no to any photo.

# Names and details
A publication may print your first names and the names of the businesses that worked on the day. Your contact details are never sent.

# Changing your mind
You may change your mind at any time by telling the photographer in writing. Nothing more is sent after that, but a piece already published cannot be called back.
"""),
    "approval": ("Proof approval", "client", """# What you approve
This is between [SIGNER] ("you") and [PHOTOGRAPHER] ("the photographer"). You have looked at the edited photos and designs from the [SESSION] on [DATE] that the photographer showed you, and you approve them as they are.

# What happens next
The photographer orders the prints and products from what you approved. A change asked for after this approval is new work: it is quoted before it is done.

# Before you sign
If anything looks wrong, say so before you sign. Once signed, the approval stands.
"""),
}

