GROUPS = [
    dict(id="studio", title="Studio", pages=[
        dict(id="profile", label="Profile", sub="names, contact, time zone",
             what="Your names and how clients reach you. They print on quotes, invoices, and agreements.",
             ep="settings_view", args={"tab": "profile"},
             match=[("settings_view", {"tab": "general"}), ("setup_step", {"step": "business"})],
             fields=[
                 dict(key="photographer_name", label="Your name", anchor="f-photographer_name",
                      words="photographer owner name signature sign check-in"),
                 dict(key="studio_name", label="Brand name", anchor="f-studio_name",
                      words="studio brand company trading name"),
                 dict(key="business_name", label="Business name on agreements", anchor="f-business_name",
                      words="business legal company party agreements llc"),
                 dict(key="business_email", label="Business email", anchor="f-business_email",
                      words="contact email address picks documents printed top quotes invoices"),
                 dict(key="business_phone", label="Business phone", anchor="f-business_phone",
                      words="contact phone number telephone cell"),
                 dict(key="business_website", label="Website", anchor="f-business_website",
                      words="website site web address url link homepage"),
                 dict(key="business_address", label="Mailing address", anchor="f-business_address",
                      words="address post po box checks mailed mail street"),
                 dict(key="business_tax_id", label="Tax ID", anchor="f-business_tax_id",
                      words="ein tax id taxpayer number invoice printed"),
                 dict(key="timezone", label="Time zone", anchor="f-timezone",
                      words="timezone time zone clock dates deadlines location"),
                 dict(key="home_zip", label="Home ZIP code", anchor="f-home_zip",
                      words="home base zip location sunset golden hour light where i work from travel distance start"),
                 dict(key="home_lat", label="Home latitude and longitude", anchor="f-home_zip", input="home_lat",
                      words="latitude longitude coordinates gps home location"),
                 dict(key="home_lon", label="Home longitude", anchor="f-home_zip", input="home_lon", search=False),

                 dict(key="home_base", label="Home base (old)", anchor="", input=None, search=False),
             ]),
        dict(id="branding", label="Branding", sub="logo, gallery font, proof mark",
             what="How your documents and client galleries look.",
             ep="settings_view", args={"tab": "branding"},
             match=[("settings_view", {"tab": "gallery"})],
             fields=[
                 dict(key="logo_png", label="Logo on documents", anchor="logo", input="logo",
                      words="logo brand image picture header documents quotes invoices"),
                 dict(key="logo_dark_png", label="Logo for dark backgrounds", anchor="gl-dark", input="logo",
                      words="logo dark white black charcoal gallery background"),
                 dict(key="gallery_font", label="Gallery font", anchor="gl-font-l",
                      words="gallery font typeface script elegant classic look"),
                 dict(key="brand_font_400", label="Your own font", anchor="own-font", input="regular",
                      words="font upload own woff ttf otf typeface brand"),
                 dict(key="brand_font_300", label="Your own font, light weight", anchor="own-font", input="light",
                      search=False),
                 dict(key="brand_font_name", label="Your own font's name", anchor="own-font", input="regular", search=False),
                 dict(key="gallery_bg", label="Gallery background", anchor="gl-bg-l",
                      words="gallery background color ivory white charcoal black look"),
                 dict(key="proof_mark", label="Proof mark", anchor="gl-mark-l",
                      words="proof mark watermark proofs corner tiled logo"),
                 dict(key="proof_mark_text", label="Proof mark word", anchor="gl-word", search=False),
                 dict(key="proof_mark_strength", label="Proof mark strength", anchor="gl-str", search=False),
                 dict(key="credit_off", label="Credit line", anchor="f-credit", input="credit",
                      words="credit lumen aureum footer made with"),
                 dict(key="deliver_originals", label="Deliver my own JPEG files, exactly as I exported them",
                      anchor="f-originals", input="originals",
                      words="original originals files as shot byte for byte color profile adobe rgb srgb metadata exif "
                            "gps location camera serial download full size quality recompressed delivered photos"),
                 dict(key="deliver_originals_gps", label="Keep photo location (GPS)", anchor="f-originals_gps",
                      input="originals_gps", words="gps location where taken keep photo location metadata exif own files"),
                 dict(key="arca_words", label="Sealed file passphrase length", anchor="f-arca_words", input="arca_words",
                      words="sealed file passphrase length words how many longer stronger letter usb drive collect"),
             ]),
        dict(id="clients", label="Clients", sub="check-ins, labels, age of majority",
             what="How clients are kept and grouped: check-in timing, labels, and who counts as a minor.",
             ep="settings_view", args={"tab": "clients"},
             fields=[
                 dict(key="check_in_snooze_months", label="Months until a checked-in client is due again",
                      anchor="f-check_in_snooze_months",
                      words="check in checked snooze months clients repeat remind reach out time to check in"),
                 dict(key="age_majority", label="Age of majority", anchor="f-age_majority",
                      words="minor adult 18 19 21 guardian parent release signs"),
                 dict(key=None, label="Client labels: rename or merge", anchor="labels", input=None,
                      words="label labels tag tags rename merge combine clients group"),
                 dict(key=None, label="Delete demo clients", anchor="demo", input=None, optional=True,
                      words="demo sample clients remove delete"),
             ]),
    ]),
    dict(id="sessions", title="Sessions", pages=[
        dict(id="shoot", label="What you shoot", sub="your session types",
             what="The kinds of sessions you offer. Each type has its own steps, intake, and terms.",
             ep="setup_step", args={"step": "shoot"},
             fields=[
                 dict(key="TYPES", label="What you shoot: add or remove session types", anchor="types", input="preset_",
                      words="session types presets add type weddings portraits families seniors newborn pets headshots "
                            "real estate products food events"),
             ]),
        dict(id="prices", label="Prices", sub="price list, price list terms, retouching",
             what="Your price list, and the terms printed on it.",
             ep="settings_view", args={"tab": "prices"},
             match=[("settings_view", {"tab": "fees"})],
             fields=[
                 dict(key=None, label="Prices", anchor="fees", input="new_label",
                      words="prices fees fee schedule price list rates packages add-ons extra hour"),
                 dict(key=None, label="Price list terms", anchor="terms", input=None,
                      words="price list terms review sample"),
                 dict(key="OFFER_RETOUCH", label="Offer retouching", anchor="f-offer_retouch", input="offer_retouch",
                      words="retouch retouching picks pick favorites proofing proofs editing includes light retouching"),
             ]),
        dict(id="prints", label="Print orders", sub="print prices, shipping, lab", plugin="prints",
             what="Prints clients order from their download galleries.",
             ep="prints_settings", args={},
             fields=[
                 dict(key=None, label="Print orders: turn on, where orders show up", anchor="", input=None,
                      words="print prints print orders order photos lab plugin turn on off where"),
                 dict(key=None, label="Print prices, shipping, and lab", anchor="", input=None,
                      words="print prints price prices price list lab cost shipping markup order orders sizes"),
             ]),
        dict(id="calendar", label="Calendar link", sub="your sessions on your phone's calendar",
             what="A private link the calendar on your phone or computer subscribes to. Each session shows only as \"Session\", with its day, start time, and length.",
             ep="settings_view", args={"tab": "calendar"},
             fields=[dict(key=None, label="Calendar link: turn on, make a new one, turn off", anchor="calendar-link",
                          input=None,
                          words="calendar feed ics ical icalendar subscribe phone iphone android google outlook "
                                "webcal sync schedule link private icsx5 tailscale")]),
        dict(id="calsend", label="Send to your calendar", sub="Google, Outlook, iCloud, and others",
             plugin="calendar_send",
             what="Adds each session to a calendar you use, and keeps it up to date. Each shows only as \"Session\", with its day, start time, and length.",
             ep="calendar_send_settings", args={},
             fields=[dict(key=None, label="Send sessions to your calendar: Google, Outlook, iCloud, CalDAV",
                          anchor="", input=None,
                          words="calendar send push google outlook microsoft 365 icloud apple fastmail yahoo caldav "
                                "nextcloud sync sessions events")]),
    ]),
    dict(id="money", title="Money", pages=[
        dict(id="payments", label="Payments and terms", sub="deposits, due dates, ways to pay, travel, invoice numbers",
             what="Deposits, when the balance is due, how clients pay, what travel costs, and where invoice numbers continue.",
             ep="setup_step", args={"step": "money"},
             fields=[
                 dict(key="DEPOSIT_AMOUNT", label="Deposit to hold a date", anchor="f-deposit", input="deposit",
                      words="deposit retainer hold date booking book"),
                 dict(key="EVENT_DEPOSIT_PCT", label="Deposit for events", anchor="f-event_pct", input="event_pct",
                      optional=True,
                      words="deposit percent events group percentage"),
                 dict(key="deposit_word", label="Call the deposit", anchor="f-deposit_word",
                      words="deposit retainer booking fee name word rename call"),
                 dict(key="NET_TERMS_TYPES", label="Balance due", anchor="bal-l", input="before_days",
                      words="balance before after delivery net invoice due released on payment"),
                 dict(key="quote_term_days", label="Quotes good for", anchor="f-quote_term_days",
                      words="quote expires expiry term days hold prices"),
                 dict(key="DELIVERY_DAYS", label="Photos ready within", anchor="f-delivery_days", input="delivery_days",
                      words="delivery days turnaround ready how long"),
                 dict(key="RESCHEDULE_FEE", label="Reschedule fee", anchor="f-reschedule_fee", input="reschedule_fee",
                      words="reschedule fee cancel move date"),
                 dict(key="PAYMENT_METHODS", label="Ways clients can pay", anchor="pay-methods", input="pay_other",
                      words="payment methods cash check checks card venmo zelle bank transfer"),
                 dict(key="pay_details", label="Where clients pay you", anchor="f-pay_details",
                      words="venmo zelle card payment link pay checks payable"),
                 dict(key="payment_link", label="Payment link", anchor="f-payment_link",
                      words="payment link pay online card square stripe paypal page invoice quote"),
                 dict(key="bank_details", label="Bank details for transfers", anchor="f-bank_details",
                      words="bank transfer account routing wire ach invoice"),
                 dict(key="TRAVEL_FREE_MILES", label="Travel is free within", anchor="f-travel_free", input="travel_free",
                      words="travel free miles distance mileage"),
                 dict(key="mileage_rate", label="Mileage rate", anchor="f-mileage_rate",
                      words="mileage miles irs rate travel drive driving trips cents per mile"),

                 dict(key=None, label="Next invoice number", anchor="f-next_invoice", input="next_invoice",
                      words="invoice number numbering next start continue carry on old previous service move switch "
                            "moving migrate import counter sequence"),
                 dict(key=None, label="Next receipt number", anchor="f-next_receipt", input="next_receipt",
                      words="receipt number numbering next start continue carry on old previous service move switch "
                            "moving migrate import counter sequence"),
             ]),
        dict(id="tax", label="Taxes", sub="sales tax, VAT, each by name",
             what="The taxes you charge: each one's name, rate, whether it is added on top or included in the price.",
             ep="setup_step", args={"step": "tax"},
             fields=[
                 dict(key="taxes", label="Taxes", anchor="taxes", input=None, words="sales tax taxes rate vat gst hst pst local city county percent included"),
                 dict(key="new_tax_rate", label="Add a tax", anchor="add-tax", words="add tax new rate sales vat gst"),

                 *[dict(key=k_, label="Taxes", anchor="taxes", input=None, search=False)
                   for k_ in ("tax_mode", "sales_tax_pct", "local_tax_pct")],
             ]),
    ]),
    dict(id="documents", title="Documents", pages=[
        dict(id="reviews", label="Review status", sub="what still prints SAMPLE",
             what="Which documents you have reviewed, and which still print SAMPLE.",
             ep="settings_view", args={"tab": "documents"},
             fields=[dict(key="doc_reviews", label="Which documents still print SAMPLE", anchor="reviews", input=None,
                          words="review reviewed sample draft documents approve")]),
        dict(id="law", label="Ownership and law", sub="who owns the photos, which law applies",
             what="Who owns the photos once paid, and which law your agreements name.",
             ep="setup_step", args={"step": "documents"},
             fields=[
                 dict(key="LICENSE_TYPES", label="Who owns the photos", anchor="rights-l", input="rights_",
                      words="copyright license ownership transfer rights"),
                 dict(key="governing_law", label="Which law applies", anchor="f-governing_law",
                      words="governing law state jurisdiction"),
             ]),
        dict(id="agreement", label="Agreement wording", sub="", what="", ep="wording_edit", args={"doc": "agreement"},
             fields=[dict(key="agreement_text", label="Agreement wording", anchor="w-text", input="text",
                          words="agreement contract terms wording")]),
        dict(id="release", label="Release wording", sub="", what="", ep="wording_edit", args={"doc": "release"},
             fields=[dict(key="release_text", label="Release wording", anchor="w-text", input="text",
                          words="release model release wording consent")]),
        dict(id="transfer", label="Copyright transfer wording", sub="", what="", ep="wording_edit",
             args={"doc": "transfer"}, show="transfer",
             fields=[dict(key="transfer_text", label="Copyright transfer wording", anchor="w-text", input="text",
                          words="copyright transfer wording")]),
        dict(id="license", label="Photo license wording", sub="", what="", ep="wording_edit", args={"doc": "license"},
             fields=[dict(key="license_text", label="Photo license wording", anchor="w-text", input="text",
                          words="license wording usage")]),
        dict(id="addendum", label="Addendum wording", sub="", what="", ep="wording_edit", args={"doc": "addendum"},
             fields=[dict(key="addendum_text", label="Addendum wording", anchor="w-text", input="text",
                          words="addendum change changes agreement wording")]),
        dict(id="associate", label="Second shooter agreement wording", sub="", what="", ep="wording_edit",
             args={"doc": "associate"},
             fields=[dict(key="associate_text", label="Second shooter or associate agreement wording", anchor="w-text",
                          input="text", words="second shooter associate assistant contractor agreement wording")]),
        dict(id="vendor", label="Vendor agreement wording", sub="", what="", ep="wording_edit", args={"doc": "vendor"},
             fields=[dict(key="vendor_text", label="Vendor image-sharing agreement wording", anchor="w-text",
                          input="text", words="vendor florist planner venue image sharing agreement wording")]),
        dict(id="consent", label="Portfolio consent wording", sub="", what="", ep="wording_edit", args={"doc": "consent"},
             fields=[dict(key="consent_text", label="Portfolio and social media consent wording", anchor="w-text",
                          input="text", words="portfolio social media consent permission wording")]),
        dict(id="waiver", label="Liability waiver wording", sub="", what="", ep="wording_edit", args={"doc": "waiver"},
             fields=[dict(key="waiver_text", label="Liability waiver wording", anchor="w-text", input="text",
                          words="liability waiver risk injury release of liability wording")]),
    ]),
    dict(id="web", title="Galleries and website", pages=[
        dict(id="galleries", label="Online galleries", sub="web host, how long galleries stay up",
             what="Where client galleries are published, and how long they stay up.",
             ep="setup_step", args={"step": "galleries"},
             fields=[
                 dict(key=None, label="Web host for galleries", anchor="f-gallery_type", input=None,
                      words="gallery galleries web host sftp s3 publish server password dreamhost siteground bluehost"),

                 dict(key="gallery_base_url", label="Where your galleries live online", anchor="f-gallery_type", input=None,
                      words="gallery address web address url https link"),
                 dict(key="GALLERY_DAYS", label="Gallery days open", anchor="f-gallery_days", input="gallery_days",
                      words="gallery galleries expire days open close how long"),
                 dict(key="GALLERY_UNOPENED_DAYS", label="A gallery nobody opens comes down after", anchor="f-unopened_days",
                      input="unopened_days", words="gallery unopened never opened days"),
                 dict(key=None, label="Move galleries to a new web host", anchor="move", input=None, optional=True,
                      words="move galleries new web host earlier host migrate"),
                 dict(key=None, label="The web host's certificate", anchor="webcert", input=None, optional=True,
                      words="certificate tls ssl https self-signed fingerprint trust"),
             ]),
        dict(id="studio_page", label="Studio page", sub="your public website", plugin="studio_page",
             what="A small public website for your studio.",
             ep="studio_page", args={},
             fields=[dict(key=None, label="Studio page: summary for AI assistants (llms.txt)", anchor="sp-llms",
                          input=None, optional=True, words="llms llms.txt search tools assistants chatbots summary website studio page "
                                            "public site"),
                    dict(key=None, label="Studio page: inquiry form on another website", anchor="widget",
                         input=None, optional=True, words="embed embedded widget iframe snippet code paste squarespace "
                                                          "wordpress showit wix other website inquiry form")]),
    ]),
    dict(id="data", title="Data and backups", pages=[
        dict(id="keeping", label="Keeping photos", sub="originals and selection: how long each is kept",
             what="How long the originals (every file from the shoot) and the photos the client sees (the selection) are "
                  "kept after delivery, for each session type.",
             ep="settings_keeping", args={},
             fields=[
                 dict(key=None, label="How long the originals are kept", anchor="keeping", input=None,
                      words="keep keeping retention raw raws originals unedited files outtakes every frame backup "
                            "used unused delete deletion days years contract agreement"),
                 dict(key=None, label="How long the selection is kept", anchor="keeping", input=None,
                      words="selection keep keeping retention edited photos delivered copies delete deletion days"),
             ]),
        dict(id="backups", label="Backups", sub="where they go, back up now, list",
             what="Where backups go, when they run, and the backups made so far.",
             ep="vault_view", args={}, match=[("setup_step", {"step": "storage"}), ("vault_restore", {})],
             fields=[
                 dict(key=None, label="Backups: back up now, list, restore check", anchor="", input=None,
                      words="backup backups back up now restore vault master key"),
                 dict(key=None, label="Restore from a backup", anchor="restore", input=None,
                      words="restore backup bring back go back earlier data recover move studio"),
                 dict(key=None, label="Where backups go", anchor="f-primary_type", input=None,
                      words="vault backup backups location sftp s3 nas folder disk destinations drive cloud backblaze wasabi r2 aws"),
                 dict(key=None, label="Second copy of backups", anchor="f-secondary_type", input=None,
                      words="backup backups second copy another place offsite"),
                 dict(key="backup_time", label="Daily backup time", anchor="f-backup_time",
                      words="backup backups time schedule nightly daily"),
             ]),
        dict(id="file", label="Settings file", sub="export, import",
             what="All your settings in one file, to set up another install or keep a copy.",
             ep="settings_view", args={"tab": "file"},
             fields=[dict(key=None, label="Export or import settings", anchor="settings-file", input="file",
                          words="export import settings file json move new machine")]),
    ]),
    dict(id="access", title="Security and access", pages=[
        dict(id="security", label="Security", sub="password, two-factor, master key",
             what="Your password, recovery codes, master key, and who has signed in.",
             ep="security", args={}, match=[("master_key_check", {})],
             fields=[
                 dict(key=None, label="Password, two-factor, recovery codes", anchor="password", input="password",
                      words="password two factor 2fa authenticator recovery codes sign in"),
                 dict(key=None, label="Master key", anchor="master-key", input=None,
                      words="master key change recover"),
                 dict(key=None, label="Check your master key", anchor="master-key", input=None,
                      words="master key check test verify paper lost"),
                 dict(key="idle_signout_hours", label="Sign out when idle", anchor="f-idle_signout_hours",
                      words="idle sign out signed log out logout timeout inactive security hours session"),
                 dict(key=None, label="Sign out every other device", anchor="devices", input=None,
                      words="sign out devices other phones sessions"),
                 dict(key=None, label="Account activity", anchor="activity", input=None, optional=True,
                      words="activity sign-ins log history audit"),
             ]),
        dict(id="notifications", label="Phone notices", sub="locked studio, inbox, backups, galleries",
             what="Messages to your phone when something needs you: the studio locked after a restart, something new "
                  "in the inbox, a backup problem, and more you can pick.",
             ep="settings_view", args={"tab": "notifications"},
             fields=[dict(key="ntfy_server", label="Phone notices", anchor="notice", input=None,
                          words="ntfy notice notification notifications phone push locked restart unlock topic channel service password token private server inbox new inquiry picks print order backup storage disk space gallery closing closes tomorrow update installed web host page changed")]),
        dict(id="network", label="Who can reach this", sub="the addresses that can connect",
             what="Which devices can open Lumen Aureum.",
             ep="setup_step", args={"step": "network"},
             fields=[dict(key=None, label="Who can reach this", anchor="net-detail", input=None,
                          words="network allow ip addresses lan reach connect")]),
    ]),
    dict(id="app", title="App", pages=[
        dict(id="appearance", label="Appearance", sub="dark or light",
             what="How Lumen Aureum looks on your screens. Client galleries, your studio page, and documents keep their own look.",
             ep="settings_view", args={"tab": "appearance"},
             fields=[dict(key="app_theme", label="Dark or light", anchor="f-app_theme",
                          words="theme dark light mode appearance colors colour scheme night day bright match device")]),
        dict(id="plugins", label="Plugins", sub="browse, add, turn on or off",
             what="Parts of Lumen Aureum you can add, and turn on or off.",
             ep="plugins_settings", args={},
             fields=[dict(key=None, label="Plugins: turn parts on or off", anchor="", input="name", optional=True,
                          words="plugin plugins parts features optional turn on off switch seller sellers"),
                     dict(key=None, label="Browse plugins", anchor="browse", input=None,
                          words="browse plugins list free print orders prints equipment crew packing call sheets "
                                "calendar send google caldav update"),
                     dict(key=None, label="Add a plugin from a link or a file", anchor="add", input=None,
                          words="add install new plugin link file zip signed remove uninstall")]),
        dict(id="system", label="System", sub="database, connections, reset",
             what="Where the database is, how browsers may connect, and starting over.",
             ep="settings_view", args={"tab": "system"},
             fields=[dict(key=None, label="Require post-quantum connections", anchor="f-tls_require_pq",
                          input="tls_require_pq", words="post-quantum quantum tls https connections browsers safari "
                                                         "require hybrid ml-kem security"),
                     dict(key=None, label="Reset database", anchor="reset", input="confirm",
                          words="reset wipe database plugins system start over")]),
        dict(id="updates", label="Updates", sub="new versions, how to update",
             what="Whether this version is the newest, and how to update.", ep="updates_settings", args={},
             fields=[dict(key=None, label="Check for new versions once a week", anchor="auto", input=None,
                          words="update updates upgrade new version newer check weekly github out of date old"),
                     dict(key=None, label="Check for updates", anchor="check", input=None,
                          words="check for updates now newest version latest release"),
                     dict(key=None, label="How to update", anchor="how", input=None,
                          words="how to update upgrade docker compose pull truenas desktop docs")]),
        dict(id="about", label="About", sub="version, license", what="", ep="about", args={},
             fields=[dict(key=None, label="About, license, version", anchor="", input=None,
                          words="about license version agpl source")]),
    ]),
]

ELSEWHERE = [
    dict(label="Adopt a gallery already online", where="A session's page, under More",
         words="adopt adoption existing gallery import online already link", ep="sessions", args={}, anchor=""),
    dict(label="Close a gallery now, or change its closing day", where="A session's page, Gallery",
         words="close closing day sunset early end take down expire gallery shorten", ep="sessions", args={}, anchor=""),
]

OLD_TABS = {"general": "profile", "gallery": "branding", "fees": "prices"}

def pages():

    for g_ in GROUPS:
        for p_ in g_["pages"]:
            yield dict(p_, group=g_["title"])

def page(pid):
    return next((p_ for p_ in pages() if p_["id"] == pid), None)

def fields():

    for p_ in pages():
        for f_ in p_.get("fields", []):
            yield dict(f_, page=p_)

def field_input(f_):

    return f_["key"] if f_.get("input", "") == "" else f_["input"]

def matches(p_, ep, view_args, args):

    def ok(want_ep, want):
        if ep != want_ep:
            return False
        return all(str((view_args or {}).get(k_, (args or {}).get(k_, ""))) == str(v_) for k_, v_ in want.items())
    if p_.get("plugin") and ep == "plugin_page" and (view_args or {}).get("name") == p_["plugin"]:
        return True
    if ok(p_["ep"], p_["args"]):
        return True
    return any(ok(e_, a_) for e_, a_ in p_.get("match", []))

def current(ep, view_args, args):

    return next((p_ for p_ in pages() if matches(p_, ep, view_args, args)), None)

def by_anchor():

    out = {}
    for f_ in fields():
        if f_.get("anchor"):
            out.setdefault(f_["anchor"], f_["page"]["id"])
    return out

def entries():

    out = []
    for p_ in pages():
        ep_, args_ = (("plugin_page", {"name": p_["plugin"]}) if p_.get("plugin") else (p_["ep"], dict(p_["args"])))
        where = p_["label"]
        labels = {f_["label"] for f_ in p_.get("fields", [])}
        if p_["label"] not in labels:
            out.append((p_["label"], where, f"{p_['group']} {p_.get('sub', '')} {p_.get('what', '')}", ep_, args_, ""))
        for f_ in p_.get("fields", []):
            if f_.get("search") is False:
                continue
            out.append((f_["label"], where, f_.get("words", ""), ep_, args_, f_.get("anchor", "")))
    for e_ in ELSEWHERE:
        out.append((e_["label"], e_["where"], e_["words"], e_["ep"], e_["args"], e_["anchor"]))
    return out

