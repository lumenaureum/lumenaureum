# Changes

New features, behavior changes, security fixes, and other fixes in each release.

## 2.0.1 (2026-12-28)

### Changed
- A balance due on delivery counts as late only once the client has been offered the finished photos.
- A payment reminder says when the photos are ready and waiting for the balance.
- Statements leave out Work done and its reversal when the invoice is on the same statement.
- Intake questions you never sent are settled as not needed after the shoot.
- A discount's exact half cent rounds up on new quotes, as sales tax does.
- A payment that was partly refunded can be voided only after its refund.
- A settings file that changes your payment or contact details names each one.
- Two-factor codes can be typed in Arabic, Persian, or Hindi digits.

### Fixed
- Mark done on Send the invoice, after the shoot, issues the balance invoice.
- An amount typed with a decimal comma, such as 12,50, is refused.
- The Gallery block says when a client has no way to send picks.
- A QR letter marked mailed can be printed again, and its step reopened.
- A gallery extended after a backup keeps its last day when that backup is restored.
- The download of all originals can't be started by a link on another site.

### Backups
- Every backup is checked before it is kept.
- Automatic photo deletion pauses after a restore. If you have restored a backup, stay on 2.0.1 or later, which keeps that pause.
- Files in your backup folder that this studio did not make are listed on Backups, and stay until you delete them. 2.0.0 could remove them.
- Setup offers Restore when the place you choose already holds a studio's backups.

## 2.0.0 (2026-12-26)

### New
- More documents to sign, in Paperwork and Documents, by second shooters and vendors too. Edit their wording, or write your own.
- An addendum records a change to an agreement, like a new date or price.
- A portfolio and social media consent and a liability waiver, one per person.
- Marking a quote acceptance signed books the session.
- Paperwork keeps a PDF or photo of a copy signed on paper.
- When a child is photographed, the app asks whether the signer is a parent or guardian.
- Export your client list as one sealed file, and import it later.
- Invoices and quotes can carry a link to your own payment page.
- Set the next invoice and receipt numbers yourself.
- Add each person on a new inquiry, with their own age.

### Changed
- The sample agreement has new wording: a canceled client gets back anything paid beyond the deposit within 14 days, for example. Wording you approved stays as it is.
- After the shoot, the balance gets its own invoice, showing the deposit as paid.
- Year-end Details (CSV) and Export everything about them each make one sealed file, with its own passphrase.
- Your studio page shows your mailing address only if you tick it. An address already online stays.
- Approving your prices also approves the terms on your price list. A quote says what is still to approve.
- A new inquiry has only the online gallery ticked. A drive, card, or disc adds Storage media to the quote once you set its price.

### Fixed
- Galleries on a web server at home work when that server runs as its own user.
- If the power goes out during a restore, the next start finishes or undoes it.
- Erasing a client no longer changes that year's sales tax on prints.
- Print orders are now in every total and in your accountant's files, for past years too.
- Sales tax rounds half a cent up. What you've sent or closed stays as it was.
- You're told when a disk or web host is full. Nothing is called saved or online unless it is.

### Security
- The encryption for photos, galleries, and sealed files is now its own open-source library, [Latens Arca](https://github.com/walkupweb/latens-arca). Anyone can read, check, or use it.
- No one can browse your online galleries' folder anymore. Sign in once after updating to turn this on.
- Plugins not made by Lumen Aureum run at your own risk. A plugin runs inside your studio and can reach everything in it. Turning one on takes your password and a two-factor code.
- Wrong passwords tried from your network no longer hold up your own work.
- A restore refuses a backup that holds anything besides its own files.
- A client's export no longer includes sealed memory card codes or encrypted keys.
- The docs show how to check that your image is ours.
- A session type can let its galleries open with the link alone. Anyone it reaches could then see the photos, so it's off by default.

### Before you update
- Plugins in your own plugin folder start off after updating. Turn on each one you trust in Settings, Plugins.
- If your studio page is online, press Upload on it after updating.
- If your compose file says `:1`, change it to `:2`. `:1` stays on 1.9.
- 1.9.0 can't open your data once 2.0 has updated it. The update makes a backup first.

## 1.9.0 (2026-12-11)

### New
- Settings, Updates shows your version, checks for a newer one, and links to how to update on a NAS, Windows, Mac, or a server.
- Today asks once whether to check for new versions weekly. It is off unless you say yes, and a check sends nothing about your studio.
- Today says when a newer version is out, warns if yours was withdrawn, and says when yours is about four months old, even with checking off.

### Changed
- The first page offers Set up my studio and Try the demo as two equal choices.
- Adding, updating, or removing a plugin asks first, since the studio restarts. Adding one can turn it on in the same restart, so you sign in once.
- S3 storage is for backups and the second copy. Galleries and the studio page go on a web host or a web server at home.

### Fixed
- On some web hosts with PHP turned off, a gallery could say picks were sent when they were not. It now offers email instead.

### Before you update
- Galleries already on S3 storage stay online until their last day. Nothing new goes there.
- To move them, connect a web host that runs PHP in Settings, Online galleries, then use Move galleries and Take the old copies down.

## 1.8.4 (2026-12-10)

### New
- Settings, Plugins has two tabs. Discover shows the free plugins Lumen Aureum publishes, each with its own page: what it adds, what it can reach, and pictures. Installed lists what your studio has.
- The studio asks for the plugin list only when you press Browse plugins.

### Changed
- Print orders, Equipment and packing lists, Crew and call sheets, and Send sessions to your calendar are plugins you add from Discover, or from a file without internet access. Their records are kept.
- Galleries offer prints once Print orders is added. Orders already sent are kept.

### Security
- A plugin version Lumen Aureum withdraws is refused when added and stops running at the next sign-in.

### Before you update
- Using Print orders, Equipment, Crew, or Send to your calendar? Add it again after updating. A notice on the alert bell reminds you until you do.

## 1.8.3 (2026-12-09)

### New
- Setup asks only for your account and your name. The rest of your studio settings appear on Today, and each can be skipped.
- A fresh install offers a demo studio with made-up clients. Setting up your own studio erases the demo.
- Any note on a client or session can be marked private. Private notes stay hidden until you type your studio password, and a session's private notes can be erased when it ends.
- Gallery, More... has Preview as the client opens it, which asks for the passphrase.

### Changed
- Until you choose a backup location, backups go to a folder beside your studio's data. Today reminds you to choose another disk.

### Security
- Security updates to the bundled encryption program and the base image.

## 1.8.2 (2026-12-05)

### Changed
- Settings, client and session pages show what is set now, with Edit or Change opening the form in a window.
- Each section has a small icon beside its heading.

## 1.8.1 (2026-12-04)

### Changed
- The bundled age encryption program moves from 1.3.2 to 1.4.0, checked against its transparency-log proofs. Keys and files made by earlier versions open as before. The scanner exceptions for its Go library stay: 1.4.0 uses the same Go release.

### Fixed
- Settings, Calendar link (and Send to your calendar) now says each session shows only as "Session", with its day, start time, and length, matching what the calendar feed actually carries.
- Settings, Security now has an "Upgrading your master key" link while the upgrade is needed or the old key is still wanted, so the app's messages that point there lead somewhere.
- A photo dropped where a sealed one of that name sits becomes a readable copy, so the gallery can be built again. The sealed copy stays in the vault, and the new one is sealed a week later.
- Give it a new passphrase on a gallery with sealed photos now says how to make them readable, not "No edited photos uploaded yet". The Photos header no longer says "none yet" beside sealed files.
- Give it a new passphrase saves the new passphrase only once the build has started, and puts the old one back if the build fails, so a failed try leaves the session as it was.
- A backup location over SFTP that refuses a connection (a changed host key or a wrong password) no longer leaves the network connection open each time the app tries.

## 1.8.0 (2026-12-03)

### New
- Sealed file delivery: the client gets their photos as one file that opens offline on their own Windows or Mac computer, with the passphrase from your letter. No online gallery or previews.
- Deliver it with a link the client can collect once, or on a USB drive. Large sets are split into parts.
- The letter carries the passphrase, each file's fingerprint and plain instructions. For a collect link, the passphrase goes in a second letter by default.
- You can keep a sealed file session out of off-site backups.
- Require post-quantum connections: refuses browsers without post-quantum encryption. Off by default, and can't be turned on from a browser it would refuse.
- Clients can close their own gallery when done; you can reopen it (not on S3 galleries).

### Changed
- Your master key, each photo's key and your backups use post-quantum encryption (ML-KEM, NIST FIPS 203, combined with X25519). The upgrade runs once, at your first sign-in after updating, after a fresh backup, and re-encrypts every photo and earlier backup.
- Plugins must be signed with ML-DSA (NIST FIPS 204); plugins signed only the older way are refused.
- Inquiries from your studio page and print orders from your galleries are sealed with P-384.
- Connections to your studio use TLS 1.3, prefer post-quantum key exchange, and use a P-384 certificate.
- Sealed file passphrases are ten words by default (12 or 14 in Settings, Branding). Each new sealed file gets a new passphrase and letter.
- Today lists online galleries whose photos still carry location or camera serial numbers, with Rebuild.
- The security documentation lists every kind of encryption used, with a post-quantum readiness statement.

### Fixed
- Since 1.1.1, backups to an SFTP location failed (on a second location, almost unnoticed). The first nightly run after updating copies everything missing.
- Smaller fixes: download gallery handover records, Email the link, Remind them on Owed to you, the Sessions filter, group event venues.

### Security
- A client export could include passphrases and keys stored with that client's recently deleted sessions. They are left out.
- The forgotten-password page checks your recovery code and master key first, and counts wrong tries as a wrong sign-in does.
- Your own JPEG files lose comments, XMP and the embedded preview wherever they sit in the file. Camera details, Artist and Copyright stay.

### Before you update
- Have your current master key at hand: the upgrade runs at your first sign-in after updating, makes a backup first, and asks for the key. Make sure your backup location has room.
- Save or print your new master key when the upgrade shows it; you type it back before it goes on. Keep your old master key until the upgrade page says nothing needs it.
- Once the upgrade is done, delete storage snapshots and old S3 versions from before it: they still hold copies under the old key.
- Your studio's certificate is replaced once: browsers ask you to accept it again, and a phone subscribed to your calendar link needs it installed again.
- Press Upload once in Settings, Studio page, so your inquiry form uses the new key.
- Plugins must be added again from their updated packages; if you seal your own, save your studio plugin key file again from Settings, Plugins.
- Leave Require post-quantum connections off if you use an older browser (such as Safari on macOS Monterey).
- A password under 16 characters, commonly used, or containing your email name must be changed at your first sign-in.

## 1.7.0 (2026-12-02)

### New
- Photos are kept in two buckets. Originals holds every file from the shoot, used or not, as a complete backup of the shoot. The Selection is what the client sees and receives.
- A photo in the Selection can have newer versions (retouched, re-cropped or replaced). The client always sees the newest one, and earlier ones are kept.
- You set how long Originals and the Selection are each kept after delivery, in Settings, Keeping photos. Both appear in the agreement. Originals are kept a year by default.
- Download all originals gives you every file from the shoot as one zip file.
- Archive: a session with anything official on it (an issued document, a signature, a payment) is archived instead of deleted, read-only until you unarchive it.
- Recently deleted: a deleted session can be restored for 7 days before its photos are permanently deleted.
- Reset client removes all of a client's sessions but keeps the client and their contact details. Purge this client removes everything about them.
- History shows on every client page, even when the client has no sessions.

### Changed
- Every gallery is created with a generated passphrase, and you can generate a new one until you like it. You choose how to tell the client, and you can remove it with a note saying why.
- Retouching is marked on the photos themselves: Retouch requested and Retouched.
- Record refund lets you refund part of a credit.
- Photos are not deleted while a print order is open.

### Fixed
- Deleting a session also removes its History, leaving one line that lists any issued document numbers.
- The QR letter step waits until the gallery is built.
- "Send retouched photos" no longer appears after a handover when nothing was picked to retouch.
- The gallery status no longer flashes "Not opened yet" while a check runs.

### Before you update
- Galleries online without a generated passphrase are listed on Today. Give each one a new passphrase there; they stay online until you do.

## 1.6.7 (2026-12-01)

### Changed
- When family members pick from different devices and disagree on a photo, the client page flags it and shows what each device said.
- A print order whose email belongs to another client waits on the review list until you confirm it is theirs.
- Restore asks for your two-factor code as well as your password, and sends a notice when it runs.

### Fixed
- Deleting a client or session also clears their website inquiries and personal notes. Amounts and totals stay.

### Security
- A gallery with a passphrase goes only to a web host that has passed the host check in Setup.

### Before you update
- If a passphrase gallery upload says to run the host check, open Setup and run it once.

## 1.6.6 (2026-11-30)

### Changed
- Reply on a new inquiry leads with a way that reaches them: email when there is an address, Call for an inquiry that came by phone, otherwise a text. Mark replied starts on the same way.
- Today's photo storage reminders say what happens and what to do, with an explanation beside each: "Finish editing: the readable copies get encrypted" and "RAWs and outtakes are deleted for good".
- A gallery's footer names the photographer only when the studio's name doesn't already include it.

### Fixed
- More... menus close when you click or tap anywhere else, and only one is open at a time.
- Photos uploaded on the session page no longer show a seal reminder on Today: they are encrypted as they arrive, so there is nothing to do.
- An inquiry added from the Inbox keeps the time it arrived, not the time it was added.
- The timeline's stage names show in full over the Shoot and Today marks.
- A gallery's footer keeps each email, phone number and website whole, one per line on a phone.

## 1.6.5 (2026-11-28)

### New
- Delivered photos, in Settings, Branding: deliver your original JPEGs exactly as shot. Off unless you turn it on; originals keep GPS location, camera, lens and serial number.
- Payments shows any amount paid over the price as a credit, with Record refund beside it.
- The agreement page says when the date, time, place or delivery changed since you sent it, and asks you to send it again.

### Changed
- A balance reminder names the payments received since the invoice was issued.
- An invoice's email says what is due today. The invoice itself stays as issued.
- Mark sent asks first when the agreement or quote still prints SAMPLE.
- A gallery's client line says Not checked yet until the studio has looked.
- The handover step stays in view and says what comes first: the payment, or an open step.
- Adding a person to a client under 18 asks for their parent or guardian.

### Fixed
- Add a passphrase to a gallery that is already online, from the gallery's More menu.
- A client's retouch picks after retouching was turned off get their retouch step.
- A quantity typed just before Add the line is kept.
- A minor's own messages show as from them after a parent is added.
- Replace link mentions the QR letter only when one was mailed.
- Steps, the retouching message, refund history and the gallery menu: several wording fixes.

## 1.6.4 (2026-11-27)

### New
- Share a gallery from any stage, even a closed session, in three taps, on top of a USB drive or card.
- Offer retouching, in Settings, Prices, and No retouching for this session in its Tasks menu. Quote, agreement and balance follow.
- Steps for this session: switch off steps that don't fit, skip any step in one tap, and reopen earlier ones.
- One More... menu per topic on the client page, with the reason beside anything not possible yet.
- Undo the handover of a drive, card or disc, at any stage.
- Mark shot before the shoot date, from the session's tasks.
- A new inquiry can be delivered more than one way: an online gallery, a drive, card or disc, or both.
- Agreements for clients under 18 are signed by a parent or guardian, and quotes and emails go to them.
- Mark the agreement not signed, from the client page.
- Restart now, in Settings, Plugins, when a restart is needed.

### Changed
- The gallery codeword is called a passphrase everywhere you and your clients read it.
- Owner pages show the current state, open, with no folds.
- A session reaches Delivered when the photos are delivered as planned.
- Changing how the files go updates the agreement and steps, and says when a sent quote no longer matches.
- Retouching paid for and then dropped shows as a credit, with Record refund.
- Settings, Calendar starts with the calendar link for your phone or computer.
- A quote changed after you sent it is sent again before booking, so the agreement shows the price the client saw.
- An unpaid deposit is its own line on the invoice, due now.
- Gallery upload progress counts photos.
- PNG photos go into galleries as JPEGs, and any file left out is named.

### Fixed
- Agreements and quotes for drive-only jobs mention a gallery only when one is planned.
- A session marked shot early shows the day it was marked.
- What you typed is kept when the studio restarts, and a damaged backup says so.
- A refused plugin keeps your two-factor code and is not a failed sign-in.
- Undoing a restore keeps galleries online.
- Installments, session lengths, accented names, CSV import, long names and error pages: several fixes.
- A new contact's age marks them as a minor when they are under 18.
- Client gallery, Gallery panel and Paperwork panel: several display fixes.

## 1.6.3 (2026-11-25)

### New
- Add a Lumen Aureum plugin from a link or a file, in Settings, Plugins. Only plugins Lumen Aureum signs are accepted, and each one stays off until you switch it on.

## 1.6.2 (2026-11-24)

### New
- Send sessions to your Google, Outlook, or iCloud calendar (optional, off by default).
- A light theme, in Settings, Appearance.

### Changed
- Fewer pop-up messages; when something can't be done, the page says so at the top.
- The idle sign-out warning dims the page until you answer it or close it.
- 1.6.1 can't open your data once 1.6.2 has updated it. The update makes a backup first.

### Fixed
- Restore on a new install no longer warns about a face photos file that was never made.

## 1.6.1 (2026-11-24)

### Changed
- On a desktop, sections that don't fit in the top bar move into More.
- Rebuild all shows which gallery it is on.
- A tax change updates quotes not yet accepted.

### Fixed
- Restore can't pick the wrong backup.
- Client import keeps notes and reads Google and Outlook files.
- Taxes are no longer charged twice, and tax-exempt clients pay none on prints.
- Group events never bill twice.
- Payment plans no longer mark earlier bookings overdue.
- Late installments show on Today.
- Print orders keep their files after a rebuild.
- Wedding statements bill the couple.
- Older galleries no longer mark evening uploads as new (UTC vs local time).
- The calendar no longer shows inquiries as shoots.
- A gallery being rebuilt stays online, and one taken down early shows as closed.
- Layout fixes on phone and desktop.

### Security
- Changing the time zone can't shorten the 48-hour master key wait.
- Removing the phone notice server keeps the master key notice on.

## 1.6.0 (2026-11-23)

### New
- Restore a backup in the app, face photos included, even on a new install.
- Import clients from a spreadsheet, with a preview first.
- Studio-wide History, with search and filters.
- Taxes by name: several taxes, on top or included, per fee and session; exempt clients by certificate.
- Payment plans: up to 4 monthly payments, dated on the agreement, quote and invoice; add or waive the reschedule fee; a canceled deposit kept or turned into credit; call the deposit your own word.
- Group events: bill the organizer once; record several families paid at once.
- Sell prints from a proofing gallery; the full-size files stay with you.
- Deliver sealed photos on an SD card or USB drive.
- Your inquiry form, or a Book a session button in your studio's colors, on a website made elsewhere (Squarespace, WordPress and the like).
- Pencil in a lead's date, and subscribe your phone's calendar to your sessions.
- Replace a lost master key in Settings, Security, after a 48-hour wait any device can cancel.
- Optional plugins: Equipment with packing lists, and Crew with call sheets.

### Changed
- Web hosts and backups: pick your provider by name; web host SFTP can use a password; an S3 host asks about gallery codewords.
- Years close after the next January 31; later corrections go in the open year.
- Overdue follows your payment terms.
- Weddings: both partners get drafts, are billed and sign by default.
- After a studio look change, rebuild earlier galleries in place, links kept.
- Some settings pages show Unsaved changes with Discard; switches save on tap, with Undo.
- Faster pages for large studios; one-step photo delete; quicker small uploads.
- Sessions with nothing to pay say "No charge" and leave money terms out of the agreement.
- Payment reminders by email or text; more optional phone notices.
- Changing who pays for a group event leaves who owns the photos as it was.
- Releases match what each session type licenses; proofs are not the delivered photos; a privacy line under the inquiry form.
- Demo data includes a wedding couple with an engagement on the same agreement.

### Fixed
- Galleries: several fixes after a move or reset; cleaning old copies off your web host runs in the background.
- Couples and families keep the right signer and Bill to; golden hour uses the shoot's place.
- Chinese, Japanese and Korean names print correctly on every PDF.
- Photos: several upload and sealing fixes.
- Agreements: minor status follows the shoot date.
- Money and group events: several display fixes.

### Security
- A lost master key's replacement signs out every device; sign-ins say so for 30 days.
- Restore says when it could not check that a backup came from your app.
- Sign-in, gallery pages, setup, settings files and error messages: several protections tightened (details in the security guide).
- A gallery link can save picks from a limited number of devices.
- The app's image carries fewer system libraries.

### Before you update
- Plugin authors: a plugin using the regional tax hook must move to tax rules.
- Phone notices: the new sign-in change notice starts on (Settings, Notifications).
- New phone notice titles: update any filters (list in the security guide).
- Behind a reverse proxy? It must replace forwarded headers (operations guide).
- Custom curl health check? Use `python /app/healthcheck.py` (operations guide).
- To go back to 1.5.4, restore the backup the app makes at your first 1.6.0 sign-in (Rolling back).

## 1.5.4 (2026-11-21)

### New
- A Galleries page with every gallery in one place.
- Optional phone notices for new inquiries, picks, print orders, and failed backups.
- Search by label in filter boxes, such as label:personal.

### Changed
- Reply by email or text, and note how you replied.
- Free sessions no longer mention deposits or fees.
- Gallery codewords: strong codewords are offered to choose from.

### Fixed
- Several small fixes to quotes, discounts, and wording.

## 1.5.3 (2026-11-20)

### New
- A bell in the top bar lists anything Lumen Aureum itself needs fixed, such as an untested backup or a session type not set up yet.
- Reuse another session type's answer with one tap.

### Changed
- Today shows client work only; setup reminders moved to the bell.
- A session type's walk-through now comes first and covers every setting.
- Turning off the gallery codeword for a type asks first, and a warning stays while it is off.

## 1.5.2 (2026-11-19)

### New
- Close a gallery now, or set the day it closes. Clients see the closing notice before it.
- Bring an adopted gallery's photos home as the session's own edited photos.
- Remind them: a reminder email for an unpaid deposit or balance, from the client page and Finances.
- Client labels can be renamed and merged.
- One search box for everything, always in the top bar, on phones too.
- Session types: reuse an answer you gave for another type with one tap.
- The session type walk-through shows every step on one screen and ends with approving the type's document.

### Changed
- Backup destinations, the web host and the notification server show as locked cards with Test now and Replace.
- Backups list each copy with a check for every destination.
- New quotes and price lists are numbered by date, such as 2026112001.
- On a draft invoice, the email, download and print buttons say they issue it, and ask first.
- Galleries and print orders show your brand name, with your business name on agreements and invoices.
- Gallery uploads show their progress, file by file.
- Finances marks overdue balances and says whether each is a deposit or a balance.
- Notifications can use a plain http:// server on your own network.
- Phone layouts: fewer short lines stacked where one line fits.
- A session type's steps turn off and on in place, and can be reset to the defaults.
- The walk-through shows what the client reads as you type, and has Next, Back and Accept all defaults.

### Fixed
- On two pages, field tooltips were always shown, covering their fields.
- Recording a deposit opened with the whole balance as the amount.
- Sessions moved on by the 1.5 update showed "since today".
- Today could say a group event's families were done while steps were still open.
- On a phone, the background job notice could cover a Save button.

### Before you update
- Steps that a session needs, such as the agreement or deposit, now ask before you turn them off; the gallery step stays on.
- Home base is no longer used: your home ZIP code sets sunset times and the free travel distance.

## 1.5.1 (2026-11-19)

### New
- Each session type has its own icon on its sessions, its settings page and in session lists.

### Changed
- Settings: the client gallery look has its own page.
- Mileage rate is now set on Payments and terms.

## 1.5.0 (2026-11-18)

### Changed
- User experience and workflow improvements: Today, the client page, quotes and booking, shoot day, photos and
  galleries, delivery, payments, clients, calendar, and settings.

### New
- Optional ntfy notices for basic studio status.

### Security
- Signs you out after a time with no activity.
- Account activity lists sign-ins and other security events.
- A ntfy notice tells you when the studio restarts and stays locked.

### Before you update
- The update applies new stage rules to existing sessions once and notes each change in its History.
- A session the update moves to Delivered or Closed gets no photo deletion date from that move. You can set one on
  its page.
- Prices already used on a sent quote count as approved.
- The unattended unlock option is removed. After a restart, the studio stays locked until you sign in.
- Earlier versions can't open your data once 1.5 has updated it. The update makes a backup first.

## 1.4.1 (2026-11-17)

### New
- Replace a gallery link that was lost or shared: the old link stops working and the client gets a new one.
- The app warns you if your web host changes the gallery page it published.
- Back up to S3 storage on your own network, including over plain http:// with a warning.

### Changed
- Gallery codewords are on by default for every session type.
- On TrueNAS, the certificate chosen in the app's settings is used for HTTPS.
- Sample documents say they may be binding once signed.

### Security
- Self-signed S3 certificates are pinned; a changed certificate stops backups until you confirm it.
- PDFs never load anything from the internet.

### Fixed
- Receipts mention a license only when a signed agreement is on file.
- Phone layout fixes: Billing, Finances, session cards, the timeline.

### Before you update
- Codewords turn on for session types set up earlier too; turn them off per type in Settings if you prefer.
- If you copied the sample compose.yaml for 1.4.0, it still named image 1.3.1; set the image to 1.4.1.

## 1.4.0 (2026-11-17)

### New
- Print orders, optional and off until you turn them on: clients order prints from their download gallery and choose the crop.
- You review each print order, invoice whoever ordered, then download lab-ready files and an order sheet for any lab.
- Settings, Print prices: your sizes and prices, optional lab costs and markup, shipping, and tax on prints.
- Orders from someone who isn't your client wait for you to bill them as a guest or add them as a client.
- Today and Finances show print orders and print money, kept apart from sessions.
- Settings, Plugins: every plugin, with an on/off switch for the optional ones.
- Setup checks your web host and shows what works there; Today tells you if that changes.
- A gallery online updates itself when a new version changes the gallery page.

### Changed
- Every gallery gets a new address; old links lead to the new one.
- Galleries and the studio page's inquiry form need a web host with PHP 7.4 or later.
- Setup, Settings, Today and the guides all say "web host".
- A print order invoice not paid in 30 days expires; reopen the order if they pay later.
- Every refund asks whether the gallery should stay held until paid again.
- Email drafts the app writes give the document's key facts in the email and no longer say a file is attached.
- A client page left open from before the update needs a reload before it can send picks.

### Security
- Picks, drafts and website inquiries are sealed in one new format, each with its own ID.
- The web host's certificate is checked every time the app reaches the host.
- Setup checks that a gallery's files can't be opened without its key.
- Published images carry a signed record of how they were built and what they contain.
- Changing your password or recovery codes, or signing out other devices, also stops sign-ins waiting for two-factor.
- The app never writes its memory to disk if it crashes.

### Fixed
- Setup: failed tests keep what you typed, and SFTP and S3 connection messages are clearer.
- Refunds now show correctly on invoices, receipts and canceled bookings.
- Changing the time zone no longer pauses automatic deletions.

### Before you update
- The first sign-in after updating makes a backup, then moves every gallery to its new address. Today shows progress.
- Galleries on an unreachable host, or one with an untrusted certificate, wait until you fix the host or confirm the certificate.
- Going back to 1.3.1 needs the backup made before the update.
- If you keep your own `compose.yaml`, add `ulimits:` with `core: 0` under the service.
- A codeword gallery on a host that serves files without the key is easier to guess; Setup and Today say so.

## 1.3.1 (2026-11-16)

### Behavior changes

- When a gallery's days end, the copy an earlier move left on your old gallery host comes down too.
- What a failed upload leaves on a gallery host is listed on Move galleries and cleaned up.
- Payments and expenses can't be dated before 2000, and expenses can't be dated in the future.
- Miles must be above 0, and an expense needs an amount or miles.
- A quantity that isn't a number is refused instead of becoming 1.
- When a money entry is refused, the form keeps what you typed.

### Security

- Wrong codeword tries on a gallery are refused at once and counted: 10 in an hour from one address, then that
  address waits an hour. Before, each wrong try held the web host busy for a second, so a flood of them could slow or
  stop the host. A gallery gets this when it is next uploaded.
- Settings > Security shows how strong your password's protection is on this machine, and how to strengthen it on a
  faster computer (`python -m vault.cli rewrap-password`).
- The docs explain why Forgot your password skips two-factor.

### Fixed

- After moving galleries away and back, an expired gallery's old photos could stay on the host under its dark page.
- An upload approved after its gallery was taken down could show as failed instead of removed.
- A gallery whose upload failed partway could drop out of Move galleries.
- An unreachable gallery host is now remembered by every part of the app, so it is tried only once a day.
- Studio page: switched off with a settings problem, it now still shows the problem, client photos to remove, and Remove it anyway.
- Studio page: the preview's "not found" page is styled at any folder depth.
- Your own font's light file is now used for light text on the studio page and in galleries, even when the regular file is a variable font.
- Studio page: after an inquiry is sent, the Send button no longer reads "Sending...".
- Canceling a booking with money paid wrote three statement lines instead of one.
- Deleting a session could leave a 0.00 row on Finances.
- Odd statement months, such as 2026-1, were accepted.
- A password set on a much faster computer, which this one can't check, now says so at sign-in instead of "Wrong
  email or password".

### Upgrading

- Updating from 1.2: payments marked "tip" by hand now count as 1.2 counted them, and show as Other.

## 1.3.0 (2026-11-15)

### Features

- Galleries warn clients in their last week, then show a "gone dark" page with your email.
- Put back online: reopen a closed gallery for a few days, or for one download.
- Move galleries: change gallery hosts with one button. Links and picks carry over.
- Studio page: a small public website in your galleries' look, with a private inquiry form.
- Your own font for galleries and the studio page.
- Finances: export a year for your accountant.
- Tips, recorded apart from the price.
- Today reminds you to check your master key.

### Behavior changes

- Past years and past statements never change, whatever you edit later.
- A canceled or lost booking keeps its deposit; the rest is refund due.
- Waived writes off the balance and releases delivery.
- Prices stay editable after booking.
- Gallery closing times follow your time zone.

### Fixed

- Deleting a session with its gallery online could lose photos.
- Settings could fail with "database is locked".
- A double click could record a payment twice.
- Statements showed false credits.
- Plus many smaller fixes.

### Security

- Many hardening fixes, including limits on wrong master keys.

### Upgrading

- 1.2 can't open your data once 1.3 has updated it. The update makes a backup first.

## 1.2.0 (2026-11-15)

### Features

- Runs on 64-bit ARM, such as a Raspberry Pi 4 or 5 or an ARM NAS, in addition to Intel and AMD.
- Download galleries for sessions delivered by Download link: full-size photos, Download, and Download all.
- Download all shows the time left and can be canceled. Large galleries download in parts.
- Retouched finals: after proofs, the download gallery is built from them.
- Deliver without picks, for a client who never sends picks.
- Add your website in Settings. Galleries link to it.
- Email the gallery link from the session.

### Behavior changes

- The delivery method can be chosen from the first inquiry on. Changes are noted in History.
- A client's first open of a download gallery counts as Files delivered.
- Agreements for Download link sessions say how long the link stays open.
- Galleries use the session's title when it has one.
- Delivered files name your studio as the creator, and carry your copyright notice when you keep the copyright.
- An open gallery page notices a rebuild and asks the client to reload.

### Upgrading

- 1.1.1 can't open your data once 1.2 has updated it. The update makes a backup first.
- Rebuild a gallery to get the new gallery page.

## 1.1.1 (2026-11-14)

### Features

- Today says once when the app was updated, and that a backup was made first.

### Behavior changes

- Issued invoices and receipts keep their exact wording, even after an update.
- With a proof mark on, a gallery can go online before the balance is paid.
- Setup's deposit answers apply to every type they cover, weddings included.
- Setup adds only the session types you pick.
- The deposit is due the day the agreement is signed, as the agreement says.
- The QR letter says "your family" only to family clients.
- Updating a gallery that's online shows its progress, and clients who have it open aren't cut off.

### Security

- An expired gallery is always removed, whatever the client's picks file says.
- Settings import checks logos the same way as a logo upload.
- The gallery host refuses picks after the gallery closes.
- A gallery shows Sent only when the host holds the picks.
- The security guide explains the gallery host's checks, and which need Apache.

### Fixed

- Each signer of an agreement can be marked signed separately.
- Picks sent from a gallery made before 1.1 showed as not sent after a rebuild.
- An invoice for a paid session showed as sent.
- Issuing an invoice or receipt showed code instead of a message.
- Photo drop boxes stopped working after an upload.
- The upgrade backup showed its time in UTC.
- Today showed a finished session's shoot as next.

### Upgrading

- Upgrading takes an encrypted backup first. To go back to 1.1.0, restore that backup; 1.1.0 won't open a 1.1.1 database.
- Invoices and receipts issued before 1.1.1 keep the wording they show on the first sign-in after the update.
- Galleries online before 1.1.1 get these fixes when you rebuild them.
- If you serve galleries from a folder on this machine, mount it in compose.yaml. The docs show how.

## 1.1.0 (2026-11-14)

### Features

- A menu across the top of every page: Today, Clients, Sessions, Calendar, and Finances.
- Choose the gallery font and background color in Settings.
- Add a logo for dark backgrounds.
- Add a proof mark to gallery photos.
- Copy a client's gallery link from the session page.
- Client galleries have quick filters for retouch, suggested, and don't show.
- Clients can remove a pick from the grid.
- Clients can pick on one device and finish on another.
- The session shows when a client is still picking.
- Galleries credit your studio.

### Behavior changes

- Rebuilding a gallery that is already online updates it. The client's link stays the same.
- Booked sessions show when the deposit or agreement is still open.
- Times read the same way everywhere, like 4:10 pm.
- Finances shows months like Oct 2026.
- Clients are asked before leaving a gallery with unsent picks.
- Right-click saving and dragging photos out of a gallery are off.
- On phones, the large photo fills the screen and can be zoomed.

### Fixed

- A session could say Quoted while its page still said Inquiry.
- Pressing Enter could choose the wrong button on some forms.
- Adding a billing line lost your place on the page.
- Every page now has its own title in the browser tab.
- Screen readers now hear button names, form labels, and gallery picks.
- Unsent picks stay on the right photos after a gallery is rebuilt.
- Retouch instructions show when a client declined portfolio use.

### Upgrading

- Upgrading takes an encrypted backup first. To go back to 1.0.1, restore that backup; 1.0.1 won't open a 1.1.0 database.
- Galleries built before 1.1.0 keep their look until you rebuild them.
- Saving picks across devices works for galleries on a web host that runs PHP.

## 1.0.1 (2026-11-13)

### Features

- None in this release.

### Behavior changes

- Invoices and receipts are numbered when issued, not when opened. Download, Print, and Email issue a draft first.
- Issued invoices and receipts no longer change. Later payments add a note above the document instead.
- A refund no longer lowers the quoted price; refunded money is shown as not owed again.
- "Send quote" is now "Prepare quote", and pressing it twice no longer makes a second quote.
- Quote numbers are never reused after a session is deleted.
- A session with payments can't be deleted until they are voided or refunded.
- Saving from an out-of-date tab is refused, with your typing put back in the form beside the latest saved values.
- A tab left open on something deleted can't save into something else.
- Voiding a payment, and recording more than the balance, now ask first.
- New installs take their time zone from your browser; existing installs without one are asked once.

### Security

- Client galleries check for the gallery key before the host serves any files. Existing galleries are unchanged.
- Suggested codewords are now five words instead of two.
- Deletions are signed; a tampered deletions file can no longer delete clients.
- If a restored backup can't confirm earlier deletions, the app asks before applying them.
- Gallery storage folders can no longer be used to redirect the app's file writes or deletes elsewhere.
- The one-time setup code file is readable only by the app.
- Very long or unusual names typed into forms can no longer slow the app down.
- `relink-photos` refuses photos that don't belong to your install, including photos rekeyed under 1.0.0. Use
  `recover-photos` for those.

### Fixed

- Documents could be dated tomorrow in the evening, because the app ignored the container's time zone.
- "Delete the demo clients" failed when a demo client had photos.
- Setup suggested a backup folder it then refused, and "Use the defaults" on the last step didn't finish.
- The client gallery reports a lost connection instead of a wrong codeword, and offers Try again.
- A codeword refused as too easy to guess stays in the field.

### Upgrading

- Upgrading takes an encrypted backup first. To go back to 1.0.0, restore that backup; 1.0.0 won't open a 1.0.1 database.

## 1.0.0 (2026-11-13)

First public release.
