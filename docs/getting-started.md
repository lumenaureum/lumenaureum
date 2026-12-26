# Getting started

The first time Lumen Aureum starts, it opens a short setup: the owner account and master key, then your business
name and your own name. Nothing else works until those are done, so a fresh install can't be claimed by someone else.
Everything else waits on your Today page as **Finish your studio** lines, each opening its page in Settings. Every
answer can be
changed later in Settings, but a few are hard to change once real clients exist. The app tags those **hard to change later**; here
they are marked **Decide carefully**.

## What you need

- **A computer you own that is always on, to run a business on it:** a NAS like TrueNAS (install it from the app
  catalog), a home server, or a Raspberry Pi, on a 64-bit Intel, AMD, or ARM processor. Your NAS works if it can run
  Docker containers with Docker Compose. You use Lumen Aureum from a web browser on any computer in your home or
  studio. See [where-it-runs.md](where-it-runs.md) for installing it.
- **Or a Mac or Windows PC with Docker Desktop.** A Mac or PC is for trying it. Before you run the business on it, [move
  to an always-on machine](where-it-runs.md#moving-your-studio-to-another-machine): see [On a Mac or Windows](where-it-runs.md#on-a-mac-or-windows-docker-desktop).
- **A phone with an authenticator app**, for two-factor sign-in.
- **Somewhere for backups**: a second disk, a share on another machine, or an SFTP or S3 account. Backups start on
  their own in a folder beside your data; you'll be asked to move them somewhere safer.
- **For online galleries (optional)**: a web hosting plan. Lumen Aureum uploads only encrypted gallery files to it,
  over SFTP, or to a folder a web server on your network serves. It must run PHP for most gallery features (S3 storage
  hosts backups, not galleries). Galleries stay online
  when your computer is off. Give galleries a folder of their own on your web host, such as `/g/` (Setup fills that in from
  the host you type, and warns if galleries are set at the top of a website). For a folder on this machine, see
  [A gallery folder on your own network](where-it-runs.md#a-gallery-folder-on-your-own-network).
- **A printer** for the master key, which you keep on paper.

The software is free.

## Trying the demo first
The first page also offers **Try the demo**: a studio of made-up clients, sessions, and a gallery, open in a few
seconds, on that browser only. Nothing you do in it leaves your computer, and nothing in it is kept: **Set up my
studio for real**, on every page, erases the demo and starts the setup below. See
[The demo studio](security.md#the-demo-studio).

## The setup steps
Setup asks only for the owner account and master key (step 1) and the two names on Your business (step 2), then opens
your Today page. The other pages below are not asked in order: each is a **Finish your studio** line there until you
save it
or press **Skip** (the defaults stay), and each stays in Settings.

### 1. Owner account and master key
Setup asks first for the setup code. It is in the app's log and in the file `SETUP-CODE.txt` in your `data` folder: see
[The setup code](where-it-runs.md#the-setup-code). Then your name,
email, password, and two-factor (an authenticator app), then your **master key**, shown once with a QR code: save it in
a password manager and print it, then paste or type the whole key back from your saved copy (it must match exactly).
You also get recovery codes to print.

The password must be at least 16 characters, not a commonly used one, and not contain your email name or your
studio's name. **Suggest a strong passphrase** offers six random words (add a word of your own for more); it is shown
once and never kept. A long password matters because it is what unlocks your data.
The first person to finish this step owns the install; the setup page closes to everyone else.

Your client records, settings, backups, and uploaded photos are encrypted, and your password is what unlocks them; see
[Security](security.md).
The master key, with a code the app writes to your data folder, lets you set a new password if the password is ever
lost, and it is the only way to open a backup.

**Decide carefully: the master key is unrecoverable.** It is never stored by the app. Lose it and the password, and
no one (you included) can open your data or any backup. Keep two copies in different places.

A week after setup, and every 90 days after that, you'll get a reminder to check you still have it: paste it into the page
it links to (also under Settings, Security) and the app tells you whether it is the master key this install uses.
The key is checked in memory and forgotten; only the date of the check is kept. "Not now" asks again in a week.

### 2. Your business
- Setup asks two things: the business name that appears on contracts and invoices, and your own name (filled in from
  the owner account). The time zone is taken from the device you set up on.
- The rest is in Settings, Profile (on your Today page, **Profile** under **Finish your studio**): a brand
  name if it is different, business email, phone, and mailing address, printed on your documents. Your website, if you add one in Settings,
  is linked from your client galleries. On a web host that runs PHP, the app
  collects the client's picks automatically. On any other host, the client's picks arrive by email at this address: paste
  the email on the client page with "Paste their picks email" (on the Gallery block) and the app records them.
- **Time zone**, and your home ZIP code (or latitude and longitude), used for sunset and golden hour times. A session whose
  place names a US state and ZIP (Moab, UT 84532) gets that place's times, in its local time; any other shoot says
  the times are for home.

**Decide carefully: time zone.** Every due date, shoot time, and deadline is stored in it. Check it in Settings,
Profile, if your business keeps a different one from the device you set up on.

### 3. Backups
Backups are on from the first minute, without a question: in `/vault` when the container mounts one, else in a
`vault` folder beside your data, encrypted as always. A folder on the same disk as your data protects you from
mistakes and a bad update, not from that disk failing, so you'll see **Your backups are on the same disk as your studio.
Move them somewhere safer.** on your Today page until you choose another place in Settings, Backups. While they share
that disk,
photos are not copied into them (that would keep every photo twice on one disk); they are copied once the backups
are somewhere safer. The choices on that page:
- **Backups**: a folder on this machine or a mounted share (the usual choice), a drive you plug in, your NAS, cloud
  storage (Backblaze B2, Cloudflare R2, Wasabi, Amazon S3, or another S3-compatible service), or another server you
  sign in to over SFTP. This is the vault: sealed backups and photo archives go here, encrypted. Use a different disk
  from the app's data.
- **Second copy, in another place** (optional): it receives a copy once a day. Plug in a drive, choose your NAS, or
  pick cloud storage.
- Choosing a provider by name fills in what is certain about it and says, in two lines, where its control panel shows
  the rest. Port, sign-in key file, region, folder prefix, and bucket addressing wait under **Advanced**; the app tries
  both ways of addressing a bucket itself and keeps the one your storage answers.
- **Daily backup time.**
- **Test and save** tests each location (write, read, delete) before it is accepted; nothing is saved unless it
  works. It is the one test: there is no separate test button.
- An SFTP server the app hasn't connected to before isn't tested yet: the step shows the server's key fingerprint
  and a **Trust this server** box. Check the fingerprint matches the one your host gives, tick the box, and press Test
  and continue again. From then on only that key is accepted. If the server's key ever changes, the step says so and
  shows the new fingerprint the same way; trust it only if your host confirms the change.
- If a test fails, everything you typed stays in the form. A secret key you typed is kept by the app for the next try
  (the field says "kept from your last try"); it is never shown back.
- A folder on this machine works only if it is mounted into the container. The vault folder is already there
  (`/vault`), and the step fills it in for you when it is mounted. For a second disk, add a line: see
  [Folders outside the container](where-it-runs.md#folders-outside-the-container).

Photos are not set up here: you upload them on each client's page (below), and the app stores them encrypted in its
photos folder.

**Decide carefully: the backup location.** Moving it later means copying every sealed file to the new place yourself;
pick storage you expect to keep.

### 4. What you shoot (optional)
Choose the session types you offer. Each starts with a workflow, a length, and starter prices; set your own prices.
You get only the types you check. With none checked, you keep the types you already have (from an imported settings
file, say), or start with portraits, families, and group events.
The starter prices print **SAMPLE** until you approve them, the same as the starter wording (step 7). Each approved
price list is named by the day it takes effect ("Prices as of Nov 18, 2026"), and editing prices never changes a quote
already made. **Storage media** goes on a quote by itself when the photos go out on a USB drive, SD card, CD or DVD, or
sealed card, and comes off when you change that before booking. At $0.00 it adds no line.

### 5. Payments and terms (optional)
Deposit to hold a date, deposit for events (a percent of the price), when the balance is due for each type (before
the session, on delivery, or after an invoice), payment methods, reschedule fee, how long a quote is good for, and
travel and mileage. The payment terms name the business checks are made out to (your business name from step 2).
These answers apply to every session type they cover, weddings included. A type's own deposit
(Settings, What you shoot) is used only once you change it on that type's page. Once setup is done, this page
also lets you call the deposit something else, such as retainer or booking fee: quotes, agreements, invoices, and
your pages then use your word.
A type's page can also split the balance after the deposit into installments: equal payments, one a month on the
booking's day of the month, the last on the day the balance is due (spread evenly when there are fewer months than payments).
The dates are kept once the session is booked: moving the shoot date later does not move them unless you set them again
on the plan. A reschedule fee, if you add one, goes on the last payment. A session billed on another session's quote
(an engagement on the wedding's) has its fee added to that quote.
A plan has at most 4 payments; a plan set before that limit keeps its schedule. The agreement, the quote, and the invoice
list the dated amounts under the balance. One session can have its own plan: **Pay in installments** on its Billing.
A plan changed on a type's page or in its walkthrough reaches only sessions whose quote is not sent yet; the others keep the plan they had.
Changes apply to new quotes; a quote already sent keeps the terms it was sent with.
**Payment link** is optional: the address of your own payment page at Square, Stripe, PayPal, or another service. It
prints as a link on invoices and quotes. Clients pay there, and you record the payment when it comes in.
The app counts an amount as overdue only once its own due date under these terms has passed: the deposit's,
each installment's, or the balance's. After the shoot and before the balance is due, the balance reads "due".
An issued invoice keeps the due date printed on it, even after the terms change.
A late installment shows on your Today page, with Remind them, before the shoot too.

**Invoice and receipt numbers.** Invoices are numbered INV-2026-0001, INV-2026-0002, and so on (the year, then the
count), and receipts R-2026-0001 the same way. Moving from another service? Once setup is done, open Settings, Payments
and terms, **Invoice and receipt numbers**, choose **Edit**, and type the number your next invoice should take: if your
old service's last invoice was 1047, type 1048, and your next invoice is INV-2026-1048. Receipts have their own box.
Leave a box blank to keep that number as it is. Before saving, the app asks once, naming the number ("Set the next
invoice number to INV-2026-1048? It can't be lowered again this year."); **Cancel, change nothing** leaves it as it was.
The number can only go up, never down, so no number is ever used twice; a number lower than or equal to the next one is
refused, and the card shows what the next number is now. Only the count
changes: the INV and R and the year stay as they are, and invoices already issued keep their numbers. The count starts
again at 0001 each new year. The change is recorded in History.

### 6. Taxes (optional)
No taxes, or a list of them. Each tax has a name as your invoices show it (Sales tax, VAT, GST), a rate, and how it is
charged: **Added on top of the price** (its own line on the quote and invoice) or **Included in the price** (no line;
the quote and invoice say "Includes" with its name and amount). **Applies to every session** is ticked to start with;
untick it for a tax that applies only to the sessions you switch it on for. Tax is counted when payments are received.
With the Print orders plugin added and on (Settings, Plugins) and at least one tax: whether to charge tax on prints and on shipping (your
decision with your accountant). After setup this page is Settings, Taxes.

- **Per fee.** The price list (Settings, Prices) has a tick for each fee, one column per tax when you have several:
  untick a tax a fee does not carry.
- **Per session.** On an open quote, **Discount, portfolio, tax** on Billing lists each tax with a switch, and
  **Tax exempt, certificate on file** for that session only.
- **Per client.** **Tax exempt** in the client's Details, with an optional exemption certificate number: their quotes
  carry no tax on every session not yet booked.
- Once the client says yes, the session keeps each tax as it was: its name, rate, and whether it applied. Changing a
  rate, or a client's exemption, later changes open quotes only. Saving Settings, Taxes updates every open quote at
  once, and History notes each quote whose total changed: send it again if the client already has it.

### 7. Ownership and law (optional)
Who owns the photos once paid, for each session type: **Client** (the copyright transfers once the balance is paid)
or **Me (license)** (you keep the copyright and the client gets a license). This applies to new sessions; documents
already signed keep theirs. Then **which law applies**, which fills the "The law of ___ applies" line in the
agreement (for example, Oregon).

The agreement, photo release, delivery document, invoice, receipt, and price list are filled in from your answers.
Every client document prints **SAMPLE** (supplied example wording) until you review it, and you can do that where
you are about to use it. A SAMPLE document opened from a client's page has **Approve this wording** and **Edit the
wording**: the editor opens in the same window, and after Save you continue sending from there. A quote on starter
prices has **Approve these prices**, which covers the terms on your price list too; the quote says what is still to
approve. On a document, approving it or saving an edit there counts as your review: a warning says so first,
and the document is then final and stops printing SAMPLE. To review everything at once, open Settings, Documents,
Review status, read each document, change what you need, then press **Reviewed - remove SAMPLE**. In Settings,
saving is not a review. Once reviewed, a document stays reviewed, but the terms on your price list print SAMPLE again when
they change, and so do a session type's terms you change after an update reworded their sample ("Revert to default" puts the shipped
wording back, marked SAMPLE); a session type given its own wording is reviewed on its own. A settings file never
brings reviews with it.

The agreement, release, and other documents that come with Lumen Aureum are examples only. They are not legal advice, and the makers of Lumen Aureum make no promise that they suit your business or hold up where you work. Read them, change them for your business and the laws where you work, and have a lawyer review them before you use them. You are responsible for the documents you give your clients.

Signed documents keep the wording they were signed with. When you go back from approved wording to the sample, or from
a session type's own wording to the general one, documents already sent, or signed by you, keep the wording they had. So
do the documents of sessions added before version 2.0.

An update never changes wording you approved. When a new version's sample agreement reads differently, you're told once
on your Today page. **See what's new** shows the sections that differ, your wording beside the sample's. **Keep my
wording**
changes nothing. **Use the new sample** replaces your wording, and the agreement prints **SAMPLE** until you approve it.
Agreements already sent or signed, and those of sessions added before version 2.0, keep the wording they had. A session
type with its own approved wording is compared on its own. After you answer or dismiss the line, it comes back only when
a later version changes the sample's wording again.

### 8. Online galleries (optional)
**Where are your galleries hosted?** DreamHost, SiteGround, or Bluehost (what is certain about each is filled in,
and two lines say where its control panel shows the rest), a web server at home (a folder a web server on this
machine serves), or something else: another web host's login (SFTP). Cloud storage (S3) is not offered here: it keeps
backups, not galleries (see [Galleries on S3 storage](where-it-runs.md#galleries-on-s3-storage) if yours are there).
Then **Where your galleries live online**: the folder's public web address. The port and a mounted key file wait
under **Advanced**. **Test and save** uploads a small test file to confirm it works;
for an SFTP host the app hasn't connected to before, it first shows the server's key fingerprint and a **Trust this
server** box, as on the Backups step. An SFTP host signs in with the app's own key, or with a password if the host
has no way to add a key (Online galleries then offers **Switch to the app's own key**). Then how long a gallery stays up after
the client first opens it, and when a gallery nobody opens comes down. One extension can be given from the gallery's
closing line on the client page. In its last week (or the last quarter of a shorter window), a gallery on a host that runs PHP opens with a notice, on every
visit, that it is about to sunset: the date it closes and your email (and Download all, for a download gallery). Once a gallery comes down, its link says the gallery has gone dark
and gives your email, since you may still have the photos. That page stays a year, then goes too. To put a gallery back
online, use **Put back online** on its closing line: for a number of days, or (a download gallery on a host that runs PHP) for one download, after
which it goes dark again. Only Download all counts as that download. Saving single photos does not. The client's sent
picks come back online with it. A fixed last day ends at midnight in your time zone (Settings, Profile), on the
host as in the app. The email is the
one in Settings, so set it before galleries go online. For a folder on this machine, see
[A gallery folder on your own network](where-it-runs.md#a-gallery-folder-on-your-own-network).

After saving, the step shows **What this host can do**: whether galleries there close on their last day by
themselves, whether clients' picks are collected automatically, whether the studio page's inquiry form can work there, and
whether clients can order prints from download galleries (see [Print orders](print-orders.md)). They all need a host that runs PHP 7.4 or later; a host with PHP turned off gives none of them
(see [Choosing a web host](where-it-runs.md#choosing-a-web-host)). It also says whether the host limits guesses at a
gallery's passphrase (not on a host that hands out gallery files without asking for the key), and whether a proxy or CDN sits
in front of it. **Check again** asks the host once more; the app also asks once a day, and you're told if anything
changed for the worse.

A web server on your home network may need its certificate confirmed once: see
[The web host's certificate](where-it-runs.md#the-web-hosts-certificate).

**Decide carefully: the gallery address.** Each QR letter you mail contains it. If the address changes, links in
letters already sent stop working. Use a domain you control and intend to keep.

Moving to another host later is covered in [If your web host goes away](#if-your-web-host-goes-away), and prints
in [Print orders](print-orders.md).

### 9. Who can reach this (optional)
Every device on your local network can reach the sign-in page. To allow fewer addresses, see
[Which addresses may connect](where-it-runs.md#which-addresses-may-connect). Keep it on your local network; do not
expose it to the internet.

## After a restart
Lumen Aureum always starts **locked**: your data stays encrypted until you sign in. Backups, gallery checks, and
scheduled deletions wait until then. On a web host that runs PHP and keeps gallery files behind the gallery's gate,
galleries still expire on time; on other hosts they come down once you sign in. If the machine restarts on its own,
for example after a system update, sign in once to unlock. To hear about it when you are away, turn on the
locked-studio notice (see [Notices while locked](security.md#notices-while-locked)).

## After setup
On your Today page you'll see **Finish your studio**: one line for each page setup didn't ask (Profile, What
you shoot, Payments and terms, Taxes, Ownership and law, Online galleries), each with a button that opens it and **Skip**,
and the backups line until they are somewhere safer. A line disappears once you save or skip its page. The rest of what
is left (review your prices, check you still have your master key, walk through your session types) is in the alert
bell. Settings holds every answer from this setup, grouped in tabs down the left, with a
search box at the top that finds a setting by its name or a common word ("tax", "mileage", "checks") and opens it.

## Today
On your Today page you see what needs you, in this order: **Shooting today**; the **Inbox**; the filter chips;
**Tasks**; and
**Finish your studio** last (only until your studio is finished).

The **Inbox** holds website inquiries not yet filed under a client, one line each like an email list: who, how it came,
the kind of session, when, and the first words of the message, bold while new. Tap a line to open it in place: the
full message, their contact details, the preferred date, then **Reply**, **Add as a client** (or **Add to** a client
whose email or phone it matches), **Add to an existing client...** (a quick search, for a client writing from a new
address) and **Spam**. Filed under an existing client, the message stays theirs: it shows who really sent it, how and
when, and you'll see "Inquiry from Riley Carter, filed under Grant Family" in History. When the sender isn't a person on that
client yet, **Add Riley Carter to this client as a contact** (ticked) keeps their email and phone. Filed under the
wrong client? On that client's page, under Session details, More, **Move to another client** or **Make it a new client**
(the sender becomes a client of their own) takes the session, the message, and the contact added at filing with it,
with an entry in History on both clients. It can move while it is an Inquiry or Quoted with nothing issued and no
payment recorded; otherwise the page says why not. The count beside **Today** in the menu bar is the number of unread
Inbox items.

**Tasks** is one line per session with its next action on it: money past due first, then the rest of the work, then,
folded, what waits on the client and the next two weeks. A new inquiry already filed under a client, and picks that
just arrived ("Retouch 3 photos"), show here tagged **New** until you open that client's page.

A task's due date sits right after its title ("Cull · Due Mon Nov 16"), red once it has passed ("Was due"), the same on
your Today page and the client page. A fold says how much it holds in its title, such as "Next two weeks (8)".

The filter chips sit above Tasks and narrow only Tasks: **All**, **Mine**, **Waiting** (on the client), **Due today**
and **Due in 7 days** (today included), each with its count, the kinds of work with theirs, and your client labels,
plus a search box. They work in place and never change the counts in the header or the menu bar. The Sessions list
has the same filters.

## From first message to closed
Each client has one page. The top says who they are and where things stand. The first block is what needs you now,
with each action on the thing it acts on (Reply on their message, Record payment on the balance), and a row's other
actions in its **More** menu. A row names the step ("Agreement") and its button the action ("Send the agreement"). The other
parts of the page (Session details, Payments, Paperwork, and Gallery, for example) each have a **More** menu with their
less used actions. History is under Notes, at **All notes and history**. A (?) beside a word opens a short explanation of it. A session moves through Inquiry, Quoted, Booked, Shot, Delivered, and Closed as the work happens:

- **Inquiry.** Their message reads like an email: who, how it came, the date and time, the preferred date, then their
  message. The actions are **Reply**, **Build a quote** and **Do not book**; **Book without a quote** is under Session details, More.
  **Send the intake questions** opens a draft in your mail app with the session type's questions; when they answer,
  **Fill in their answers**.
- **Quoted.** Sending the quote moves the session to Quoted. Five days later with no reply logged, you'll see **Follow
  up** on your Today page. When they say yes, press **Book it**. **Do not book** closes the inquiry and asks why: They
  went elsewhere, Not a fit for me, No answer, or Other (with a few words). The reason is kept in History, and it can
  be undone. On a booked session, **Cancel the booking** asks for a reason the same way, and, when a deposit was paid,
  whether to keep it (the Terms) or hold it as a credit toward a future session. The credit shows on that client's
  next session, with **Use $100.00 of the credit**: a payment there and money moved out of the canceled session, both
  dated the day it is used. Until it is used it counts as the kept deposit.
- **Booked.** The booked quote is read-only, its discount included. **Replace the quote** (under Payments, More) cancels it,
  keeps it in History and starts a new one: a deposit already paid counts toward the new quote, a signed agreement
  stays on file and the new quote needs a fresh signature, and the session stays Booked with "New quote waiting for
  their OK" at the top until you press Book it again. A step the client does waits on them only after you send it;
  until then the row is yours: **Send the agreement**, **Send the deposit invoice**. **Send the session sheet** gives
  the client the when, where, and what to bring. A missing date, start time, or place is its own row, with **Set date, time,
  and place**; later, tap the date at the top to change it. The session's length comes from the quote.
- **Rescheduled.** A booked date that moves counts as a reschedule. The type's free reschedule asks nothing. After
  that, Billing asks once per reschedule: **Add the $50.00 fee** (a line on the balance, taxed like any other, never discounted) or **Waive it**.
- **Business clients** (a company name, or a business session type) get a PO number for the invoice and license terms
  with the quote. **Business client** on Edit client details changes it either way.
- **Shoot day.** Once the start time has passed, **Shoot done** moves the session to Shot. If something from before the
  shoot is still open, such as an unsigned agreement, the app lists what is open and asks before moving. **Skip to**
  the next stage (under Tasks, More) asks the same way.
- **Shot.** Anything left from before the shoot comes first, then Upload original photos, Cull, Upload edited photos, Build gallery, the
  invoice, the balance, and the delivery. An unpaid deposit becomes part of the balance, but a proofing gallery still waits
  for it, and only for it (below).
- **Delivered** when the client's picks arrive. **Closed** by itself once every step is done and nothing is owed
  either way: the balance paid or waived, retouched photos sent, files delivered. **Reopen** brings it back.

Doing a later step also ticks off the earlier ones it covers, and a step closes by itself if what it asks for is already recorded.

## Shoot day: your photos
"I have 100 RAWs on a memory card. What now?"

A session's photos are in Originals and the Selection, each with its own line on the client's page saying what it is for:
- **Originals** keeps every file from the shoot, used or not: a second shooter's frames, and images the client gave
  you (mark those **Client-supplied** on the file's page). It is a complete backup of the shoot, kept until your
  agreement says to delete it. It is only ever added to: a different file with a name already there is refused, never
  put in its place. **Download all originals** in the Photos section's More... downloads every file in it as one zip,
  and **Copy into the selection** on a JPEG's page puts it in front of the client.
- The **Selection** is your presented work, culled and corrected: the set the client sees. Their gallery is built from
  it. Each photo can carry newer versions (retouched, re-cropped, or replaced, such as DSC_0817a for DSC_0817): the
  newest is what the client sees, and the older ones stay beneath it. With no picking round (straight to
  delivery), the page says so: these are what the client receives.

1. On the client's page, drop the files from the card onto the **Upload original photos** row, or press **Browse files for
   Originals**. The row says how many files were added, and each file reads **Sealed** when done. Leave the page open until they finish; if the connection drops, drop the same files again
   and they pick up where they stopped.
2. With a second backup location set up, Upload original photos closes by itself once every file in Originals is on both locations. With
   only one, the row reads **Back up the originals: only one copy so far**, with **Add a backup location**. **I backed it up another way**,
   under More, closes it after a warning that Lumen Aureum doesn't encrypt or back up a copy you
   keep elsewhere.
3. Cull and edit on your computer. The **Photos** section on the client's page is one line of what is in (such as
   "Originals 812 files, 18.4 GB, sealed"), then the latest upload as up to 12 thumbnails, newest first (RAWs by their own
   preview, JPEG, PNG, and GIF files as themselves, anything else as a file icon with its name); tap one to see it large,
   fitted to the window, with previous and next. **+ N more from this upload** opens the rest one at a time.
   **Find a file** shows only the files whose name matches what you type. The x on a thumbnail deletes that file in
   place, after asking. Tick the box on any thumbnails for **Delete the N selected**; **Delete this upload** deletes the
   whole latest upload, and **Delete the N files that match** every file Find a file matched. Each asks first, and
   History gets one entry for the lot. Thumbnails stay inside the app; to browse the whole set the client's way, preview the gallery.
4. Drop the edited photos (JPEGs) onto the **Upload edited photos** row: they go into the selection (this also closes Cull and
   Upload edited photos). Then **Build gallery** in the Gallery block. Nothing is left readable on the NAS.
5. Retouching the client asks for (their retouch picks, or **Retouch requested** on a photo's page) shows as a mark on
   each photo. Drop the retouched versions on the **Retouch** row: each takes the place of the photo with its name and
   marks it **Retouched**. A replacement with another name goes in through **Add a newer version** on the photo's page
   (tap its name under the thumbnail).
6. After delivery, the photos are sealed into the vault, and Originals and the Selection are each deleted when their own time is up: the
   originals after the number your agreement gives for it, the selection after its own number (Settings, Keeping photos, or each
   session type's page; Photo storage on the client's page shows both dates, each with **Keep another year**). Print
   and web sizes are made from the selection when they are needed, never kept separately.

The copy on your own computer and on your memory cards is yours to look after: delete it, or keep that computer's
disk encrypted.

## Paperwork: how clients sign
Agreements and releases are signed outside the app. **Send the agreement** opens it: print it, or download the PDF and
send it by email or text, then press **Mark sent**. When you receive the signed copy, press **Mark signed**. A wedding
where both people sign has one agreement per signer, each with its own **Mark signed**. On your Today page, **Mark
signed** signs the one document still waiting; when several people still have to sign, it opens the session's paperwork
instead. A signed document keeps the wording it was signed with. When a session photographs a minor and the app doesn't
know whether the person signing is their parent or legal guardian, it asks you once, where **Mark sent** would be.

To keep the copy signed on paper, use **Add the signed copy** beside the signed document on the session's paperwork.
Choose a PDF or a photo of it. It is encrypted and backed up with your photos. If you mark the document not signed
later, that copy moves to the client's History, and the next signing starts without one.

More documents are written in the app, from a session's paperwork or the Documents page: an addendum to the agreement,
a second shooter or associate agreement, the photo license or copyright transfer the client receives, a vendor
image-sharing agreement, a portfolio and social media consent for each person photographed (a parent or guardian signs
for a child), a liability waiver for each person taking part, the client's acceptance of a quote, and a custom document
you write yourself. Make liability waivers and photo consents from the session they're for, under Paperwork. Where the studio signs, press **Sign for the studio** first, then send it, press **Mark sent**, and
press **Mark signed** when it comes back. The studio alone signs a copyright transfer. Each prints as a SAMPLE until
you review its wording.

An addendum names the agreement it changes by the agreement's date and fingerprint as they were when you made or last
changed the addendum, so sending or signing the agreement later doesn't change the addendum. If the agreement's wording
or price change before it is signed, the addendum's page says so: save the addendum to name the agreement as it reads
now. A signed addendum is a record: it doesn't change the session. Change the date, time, or place on the session, and
the price with **Replace the quote**, so the calendar, invoices, and reminders match what was signed.

A liability waiver lists the risks of the session in your words: tick the common ones (uneven ground, water, heights,
animals, props, the weather) and write any others, with an emergency contact if you like. Each person signs their
own, and a parent or guardian signs for a child. Some states limit what a waiver can cover, or say how it must be
worded, and a waiver signed for a child may not hold at all: check your own state's rules before you rely on one.

A quote's acceptance is the numbered quote exactly as it was sent, with a line for the client to sign under it. Add it
from the quote (**Add an acceptance to sign**) or the session's paperwork. When it comes back signed, **Mark signed**
records the client's yes as **Book it** does: the session moves to Booked and the quote counts as sent. It waits if a
newer quote replaced it, or if the quote changed since: send the new quote, and have that one signed.

A custom document uses the agreement's wording format and the same fill-ins: your studio's always fill, a session's
only when the document is tied to one, and [SIGNER] names whoever signs it. A word in brackets the app can't fill keeps
it from being marked sent or printed final until you fix it. You can start a new custom document from one you already wrote.
Custom documents are for your photography business, never for wills and trusts, divorce and other family law papers,
or court papers.

**Email it** on a document opens a draft in your mail app, addressed to the client, with the document's key facts: an
invoice's number, total, what it is for, what is paid so far, and how to pay; a receipt's number and total; a quote's
total and the day it is good through. A mail link can't attach a file, and the draft never says anything is attached:
press **Download PDF**, beside **Email it**, and attach it. **Text it** sends the same first line.

Names written in Chinese, Japanese, or Korean print on every PDF. The font that draws them (Droid Sans Fallback) has
one weight, so where a document prints a name in bold, those characters print at regular weight.

## Galleries: proofing or delivery
Client galleries are for session types with a Gallery step: portraits, seniors, families, weddings, sports,
newborns, engagements, headshots, pets, and group events. They are also for any session delivered by **Download
link** (the default; choose another way per session under **Files delivered by**). Without
either, deliver the photos yourself (**Find a file** under Photos finds any one of them).

A gallery is one of three kinds:
- **Proofing gallery.** The client picks the photos to retouch. The photos carry your proof mark when one is on in
  Settings, Branding, Client galleries. The gallery goes online once the deposit is in, without waiting for the balance.
  Until then the Gallery block says "Collect the $100.00 deposit first", with **Put the proofs online now**. With no
  deposit set, nothing holds it.
- **Delivery gallery.** The photos to keep, with no picking: a session type without a picking round, or a gallery built
  again after the picks are in. Released on payment. To put it online before payment anyway, press **Upload before
  payment**. While one waits for payment, the client keeps seeing the gallery they picked from.
- **Download gallery (delivery by Download link).** The edited photos at full size, for the client to keep. Each photo
  has a Download button, and **Download all** saves every photo in one zip (several zips of about 500 MB each for a
  large gallery). No picking and no proof mark. Released on payment, like a delivery gallery. The client's first open
  ticks **Files delivered**, and the gallery's days count from then. Each full-size file names your studio as its
  creator, and carries your copyright notice when you keep the copyright. Nothing else from your files goes along:
  no location, no camera details. To deliver your own JPEG files exactly as you exported them instead (the picture untouched,
  your color profile, camera, lens, exposure and date; never serial numbers or maker notes, and the location only if
  you also tick **Keep photo location (GPS)**), turn on Delivered photos in Settings, Branding. Galleries already online
  whose photos still carry location and camera serial numbers (your own files, delivered before this version) are listed
  on your Today page with **Rebuild**; each goes from the list once its rebuilt copy is online, or it comes down.

The Gallery block lists what is true about the gallery, each line with its actions: the photos ("The Sample Family can
download 24 photos · made Mon Nov 16", **Preview the gallery**, and **Add to the gallery** when you uploaded more since); the
link (**Copy link**, **Email link**, **Replace this link**); the client's activity and when the app last looked
(**Look for client activity now**); and the closing date in its phase ("Online until Wed Dec 16 · 28 days left",
"Closing Wed Dec 16 · in 3 days · the client sees a warning", "Closed Wed Dec 16, off the web"), with **Extend** or
**Put back online**. **Offer prints from this gallery** is there too, when print orders are on.

**The client closes their gallery.** On a web host that runs PHP, the gallery page has **I'm done, close my gallery**
at the bottom. It asks first: download everything you want to keep, and closing ends the link for everyone who has it
(and, when they apply, that their picks or print order are not sent yet). The request goes back sealed with the
gallery's key, like picks, so nobody without the link can send it. The link stops opening at once ("This gallery has
been closed"). At its next check Lumen Aureum takes the gallery off the web host and writes it in History; the photos
here are kept, and print orders already sent are collected first and are not affected. On the client page and your Today
page you'll see "<client> closed their gallery" with **Reopen** (only when they ask you: it goes back online for the
days it had left,
at least a week) or **Leave it closed**; the Gallery block keeps Reopen. A close sent before you reopened it never
closes it again. Clients cannot close a gallery themselves on a host with PHP turned off: the page shows no button there.

A session delivered by Download link builds its download gallery straight away when the type has no picking round
(real estate, products, food). A type with picks builds a proofing gallery first. When the picks come in, **Retouch 3
photos** heads Tasks, with each pick and the client's note on the row, due when your agreement promises the photos:
your delivery time (**Photos ready within**, in Settings, Payments and terms) after the picks arrived. It counts in
business days (Monday to Friday; a holiday counts like any other weekday) or in calendar days, as you choose there. If you
wrote your own agreement, have it say that the days count from the client's choices, and write "[DELIVERY DAYS] days"
exactly like that, so business days are written in. Drop the retouched photos on that row,
then press **Build download gallery** (or **Deliver without picks** if the client never sends any). The download
gallery takes the proofs' place at the same link when you press **Upload**, after payment. It holds every photo twice
(one by one and in the zip), so it needs about twice as much space on the web host as the photos themselves.

The delivery row, **Get the photos to** and the client's name, has one button, **Choose how to deliver**, which opens
the ways in place, the type's usual one first: **Mail the QR letter** (print it, then **Mark mailed**), **Email the
link** (after a warning that an emailed link is only as safe as their inbox), or **Handed over in person** on a USB
drive or SD card, with the day and a note. Whichever you use closes the step, and History records how. Until the
gallery is online, the letter and the email can't be chosen and say why: the letter's QR code is the gallery's link.
**Print a draft letter**, under the letter's More, prints one marked DRAFT for checking the layout; it can't be
recorded as mailed.

Rebuilding a gallery that is already online updates it at the same link. The old photo files are removed from the
host as soon as the new build is up. A page the client already has open notices the new build and asks them to
reload.

**A gallery already online.** A gallery made by Lumen Aureum that this install has no record of (made on another
install, say) can be adopted: on the client's page, under Gallery, More, **Adopt a gallery already online**, then paste its
full link. The app adopts it only if its folder is on your own web host, the app can write there with its own
credentials, and the link's key opens it; otherwise it says why. Nothing on the host changes. An adopted gallery is a
download gallery with prints off and a closing date like any other. **Bring this gallery up to date** rebuilds it at
the same link with the current gallery page, from the edited photos uploaded to the session or, without them, from the
gallery's own photos. After that, each new version updates it like any other gallery.

**Galleries that open with the link alone.** Each gallery asks for its passphrase. To change that for one kind of
session, open its page in Settings, What you shoot, and tick **Open with the link alone (anyone with the link can see
it)**. It is off for every kind. When it is on, anyone the link reaches, by a forwarded email or a shared post, can see
and download the photos. It applies to galleries built from then on; one already online keeps what it has.

## If your web host goes away
When your web host closes, or you move: set up the new host in Settings, Online galleries, then open **Move galleries**
from your Today page. One button puts every gallery there, built from the copies on this computer, with its days,
the client's picks and the same link. Point your gallery address at the new host and every link keeps working. If the
address has to change, the same page lists the clients who need the new link. When the earlier host can still be
reached, Move first takes the client's latest picks from it, and its copies stop taking picks (they say the gallery
has moved and give your email). Until you take the old copies down from the same page, each check still looks there
for picks sent anyway (an earlier host that can't be reached is tried once a day).

Every earlier host is kept until its copies are down. What happens to each one, and to a host that is gone for good, is in
[Changing web hosts](where-it-runs.md#changing-web-hosts).

## Sealed file delivery
For a client who needs more privacy than an online gallery gives (a private or sensitive session, a public figure),
a session can deliver by **sealed file** instead. The client gets one file that holds the photos and the page that
opens them. They open it on their own Windows or Mac computer, without internet, and type a passphrase of ten words (or 12 or 14, if you choose a longer one in Settings) that
reaches them separately. Nothing is fetched from anywhere when it opens, and your web host never sees anything but the
sealed file itself. It is not for everyone: most clients are better served by an online gallery.

**The trade.** Choose it on **Edit session details**, under **Sealed file delivery**. It is for this session only,
and it can't be turned off later: no online gallery, no gallery link or QR letter for one, no Download all, no print
orders, no emailed previews, nothing on your studio page, and no back-and-forth through the file (no picks, messages
or orders). Everything after delivery happens offline. It is offered only while the session's photos were never shown
to the client another way, and never for a session in a group event. Most phones and tablets can't open the
file: the client needs a Windows or Mac computer.

**Making one.** On the client page, the session's delivery block has **Make a sealed file**. Choose the photos (every
photo in the selection, or the ones you tick), the size (**Delivery size**, the default, sharp on any screen and
for prints to about 10 inches, with no camera details at all, or **Full size**: your JPEG exactly as you made it,
with its camera, lens, exposure and date, but not the camera's and lens's serial numbers, which are taken out; where
each photo was taken is taken out too, unless you tick **Keep photo location (GPS)**: anyone the photos are shared with
can then see where they were taken) and how it reaches the client. A large set comes in several parts,
each a complete file of its own, all opened by the same passphrase. Each file has a fingerprint (the SHA-384 of the
file): its start is listed in History, and the letter prints it in full with the commands that let the client check the
file on Windows or a Mac, as a step before typing the passphrase. The letter also says, in a few plain
sentences, why the photos come this way. The passphrase is made by the app and shown under Sealed file delivery
on Edit session details; each sealed file after the first gets a new one, so always send the newest letter. It is
kept only while the session's original photos are kept, and goes at once if you purge the client.

**Collect link.** The file waits on your web host, and the letter carries one link and QR code for the whole set. The
client opens the link on their computer and presses Collect: each file can be collected once. If two people try, one
of them is refused. You'll see "collected" in History whoever collected
it. If the client says the file never arrived, someone else may have it: make a new sealed file. A file nobody
collects within the session's gallery days is deleted from the web host. If you move to another web host in Settings, Online galleries, a
sealed file already sent stays on the old one (its link keeps working); that page warns, and if it has to come down,
you'll see a note on your Today page until you remove it there and confirm it, or set that host up again. You'll see in
History when each file was collected, or that the
client started collecting and didn't finish. If the download stalls (Safari, for one, first asks whether to allow downloads from
the site), the client can try again in the same browser within a day: pressing Collect again, or reopening the link,
which then shows **Resume download**, picks up the same file without counting as collected twice. A collect link needs a web host that runs PHP over https and passed the check for
sealed files (Settings, Online galleries, under **What this host can do**); otherwise the app says why and offers the USB drive. Behind a
proxy or CDN, the host itself must be reached over https too (on Cloudflare, SSL mode Full (strict)).

**Deliver on a USB drive.** Nothing goes to any web host, so it works with any host, or none. Tick that the
passphrase will reach the client separately (in person, or mailed on its own, never with the drive), then download
each file and **How to open.txt** (it names nobody) and copy them to the top of the drive. Use a new or freshly wiped
drive: deleting files is not wiping. exFAT opens on Windows and Mac. Once the files are on the drive, delete the
downloaded copies from your computer. With a drive, nothing tells you if someone copied it. If a package arrives opened or goes missing, assume
the file was copied (the passphrase still protects it). Mark the set **Delivered** or **Lost or canceled**, with a short
note if you like. **Mark delivered** closes the session's delivery step, and so does a collect link once every part is
collected. Retouched photos the client asked for keep their own step until they are sent.

**The letter.** Each set has its letter: the passphrase, every file's fingerprint with how to check it, and plain instructions (with the
collect link and QR code for a collect link). Mail it on its own. If anything goes wrong, **Make a sealed file** again,
by either route. The new file has a new passphrase, so print its new letter: the earlier letter's passphrase doesn't
open it. A set still waiting is replaced (taken off the web host, or its drive files deleted here), and History keeps
what became of each; it says a set was taken off the web host only once the app has checked it is gone, and keeps
trying at every check until it is. The web host is checked first: a file the client already collected
is recorded as collected, not replaced, and while the client is downloading one the app won't replace it (it says when
you can). What a sealed file protects, and what it doesn't, is in
[Security](security.md#sealed-file-delivery).

## Print orders, Equipment, Crew, and Send to your calendar
These four are plugins you add when you want them: they are not part of Lumen Aureum itself. Add one from **Settings,
Plugins, Browse plugins** (see [Adding a plugin](#adding-a-plugin)). A studio that used one in an earlier version keeps
everything it recorded, and the alert bell says how to add it again until you add it or dismiss the notice.

- **Print orders.** Clients order prints from their download gallery on a host that runs PHP: in Settings, Print
  prices, check the sample price list and your shipping, press Save, then turn prints on. To sell prints without giving
  the files away, a proofing gallery can offer prints from its proofs (**Offer prints from these proofs** in its Gallery
  block): the full-size files stay on your computer. Without the plugin, or with it off, orders clients already sent
  are still collected and print money stays in Finances. See [Print orders](print-orders.md).
- **Equipment and packing lists.** Equipment, in the top bar, lists what your studio owns (serial numbers, prices,
  receipts). A session type's page gets a **Packing list**; booked sessions of that type show it in The shoot, to tick
  off on the shoot day.
- **Crew and call sheets.** A booked session shows a **Crew** fold in The shoot. **Add someone new to the crew** (a
  name, and if you like a role, phone, email, and call time) puts them on the session and on **Your crew list**; anyone
  on the list is added with **Add to this session**. **Pay** with their first name adds what you paid them as an
  ordinary expense on that session, and nothing more: there is no payroll. **Show the call sheet** opens one page for
  the crew, to print or download as a PDF: the date and start, the places, each person's call time, role, and contact,
  a wedding's timeline, and your **Notes for the crew**. The client's phone and email are on it only when you tick
  **Put the client's phone and email on the call sheet** for that session. The app never sends the call sheet: you
  print it or share the PDF. The crew list is kept in the encrypted database and its backups, not in the settings file.
- **Send to your calendar.** Adds each session to your Google, Outlook, or iCloud calendar (or any CalDAV calendar) as
  you book or change it, as "Session" with its day, start time, and length. Set it up in Settings, Send to your calendar.

Turning a plugin off later hides it and keeps everything it recorded.

## Adding a plugin
Open **Settings, Plugins**. Three ways to add a plugin, all for plugins signed by Lumen Aureum only: anything else is
refused, and nothing changes. Each asks for your current password and a two-factor code.

- **Discover.** Press **Browse plugins** and the app gets Lumen Aureum's list of plugins, then shows it as a card
  for each plugin, with a search box and a chip for each kind of plugin. Each card opens the plugin's own page: what
  it adds, what it can reach, pictures of it, its version and license, and a link to its code. **Get** adds it (or
  **Update**, once a newer version is out); a plugin you have shows **Open**. The app asks for the list when you
  press the button, and once a week if you said yes to checking for new versions: never at start. The list is signed by
  Lumen Aureum, and the app checks that signature before it shows anything. Where it comes from is in
  [Security](security.md#plugins).
- **Add a plugin from a file or a link.** Under Discover, **Add a plugin** opens a dialog. Use **Add from a link**:
  paste the plugin's link. Or, for a studio without internet access, choose the plugin file (a .zip) you downloaded
  elsewhere under **Or add from a file**; nothing is downloaded. One or the other, not both, then your password and
  two-factor code, once, and **Add the plugin**.

Adding, updating, or removing a plugin restarts Lumen Aureum to load it, so you sign in again; it asks before it
does. **Turn it on now** is ticked when you add one, so the same restart turns it on and you sign in only once. Untick
it and the plugin stays off until you turn it on in **Installed** (a plugin that was built into an earlier version and
on there is on again at once), and none of it runs while it is off. Turning it on or off later restarts Lumen Aureum
again, so sign in once more. It is kept in your studio's database, so
your backups carry it and a restore brings it back. It never updates itself: to get a newer version, use Discover or
add it again. A version Lumen Aureum has withdrawn is refused and stops loading, with a line in Settings, Plugins
saying to update it. To remove one, press **Remove** on its line in **Installed**; what it recorded stays in your
records, and a document a plugin had signed keeps its **Download the signed ... and its record** on Paperwork while the
plugin is off or removed.

**A plugin made just for you** can come sealed to your studio, so nobody else can read it, wherever the file is kept.
Under **Add a plugin** you'll find **This studio's plugin key**: give it (or the file **Save as a file** makes) to
whoever makes the plugin. It is safe to share, because it opens nothing by itself. They seal the plugin to it and send
you a link or a file, which you add exactly as above. The app opens it itself and checks Lumen Aureum's signature as
for any plugin: a file sealed for another studio, or changed on the way, is refused and never runs.

### Plugins not made by Lumen Aureum
Whoever runs your install can also put plugin files in a folder of its own (the `CRM_PLUGIN_DIRS` setting). Nobody has
signed those, so Lumen Aureum treats them as made by someone else, whoever wrote them. Each line in **Installed** says
where its plugin came from, in a label a plugin can't change: **Built in**, **From Lumen Aureum
(signed)**, or **Not from Lumen Aureum**.

- **Off until you turn it on.** A plugin not from Lumen Aureum shows under **From your plugin folders** by its file name
  (with the name it gives itself, when that can be read without running it), and what it says it connects to. While it
  is off, its file is never run at all.
- **Turn on** asks first: "Lumen Aureum did not make this plugin. Once it is on, it can read every client, session,
  photo, and document in your studio. Turn it on only if you trust whoever made it." It also asks for your password
  and a two-factor code, as adding a plugin does. Turning it on restarts Lumen Aureum (so sign in again), and History
  records it, with when.
- **If its file changes**, it goes back to off at the next start and the new file is not run: you'll see that in
  History, on your Today page, and on its line. Look at it, and turn it on again only if you still trust it.
- **Its connections are watched.** It may connect only to the places it said, and never run other programs. Anything
  else is blocked, written to History, and counted on its line.
- **A server you type into its settings.** A plugin that says it connects to "a server you set in this plugin's
  settings" (a calendar server, say) may connect to the one you save in its own settings form, and to no other: its
  line shows that server, and History records each change.

That watch catches a plugin that connects to more than it said it would. It can't stop one written to get around it,
because a plugin runs inside your studio. Turn on only plugins from someone you trust.

## Getting paid
Every amount says what it is for and shows cents. Nothing is owed until you send the invoice: until then the row is
"Invoice ($100.00 balance, Headshots session)" with **Send the invoice**, and Finances counts it as To invoice. After that
it reads "The Sample Family owes $100.00 · invoice INV-2026-0014 sent Mon Nov 16", with **Record payment ($100.00)**. When
your terms release the photos on payment, the delivery row reads "Collect the $100.00 balance first", with the same
**Record payment ($100.00)**.

**Record payment** offers the payment methods you set, and **Other (say what)** for a trade or anything else, at the
value you received. **Waive the balance**, under More on the balance, writes it off with a reason. Finances counts it as a
write-off, and the gallery is released. If the client pays after all, record it as usual and the write-off is reversed
by as much. When a canceled booking has money to give back, its row
reads like this: "The Sample Family canceled. Refund owed: $10.00. Deposit of $100.00 is retained." **Record refund
issued** is on the same row.

**The balance after a deposit.** When the invoice you sent asked for the deposit, **Send the invoice** opens again for
the balance once the session is shot. The balance invoice has its own number. It shows the deposit as paid, asks only
for what is left, and names the invoice it replaces, whose copy is kept.

In Finances, **Year summary for your accountant** makes a one-page PDF: your business details, the year, the basis
(cash: money received), income by kind, refunds, sales tax collected, expenses, miles driven, and balances waived.
**Details (CSV)** gives the CSV files as one sealed file: it asks for your studio password, then shows a passphrase
made for that file, once. Keep the passphrase. The file opens in a browser on any computer, without internet, and
offers each CSV file to save; send the file and the passphrase to your accountant separately. The totals in `summary.csv`
count print orders too; in a year that has any, columns of their own say how much of each total is theirs. The page with the
passphrase also shows the file's fingerprint and how to check it: give that with the passphrase, never with the file.

### Closing a year
The money year is the calendar year. Last year stays open through January 31, so a check that arrived in late December
can still be dated in December. In January, Finances says "2026 is open through January 31." with **Close 2026** beside
it, for closing it sooner once everything is in (it asks first, and can't be undone). On February 1 the year closes on
its own. From January 25, you'll get a reminder to enter last year's money first.

Nothing more can be dated in a closed year, and its payments and expenses can't be voided, restored, or removed, so its
figures stay as they are. Instead:
- **Correct**, on the payment's or expense's row, asks what the amount should have been and why, and records the
  difference as a new entry in the open year, naming the one it corrects. Finances lists these under **Corrections to
  closed years**, and the CSV files have a "correction of" column.
- **Add a late expense**, on the closed year's Finances, is for an expense found after the year closed: it is recorded
  today, in the open year, marked as from the closed one.

## Clients and the calendar
Clients is a table for finding someone: **Name**, **Phone**, **Email**, **Where they stand** (such as "Booked · shoot
Sun Apr 18"), **Owes** (invoiced and not paid yet, in red once overdue) and **To invoice** (a balance whose invoice
hasn't gone out yet). Tap a column's header to sort by it, and again to reverse. One filter box above it narrows
the table as you type, across every column; digits match phone numbers whatever their punctuation. The email and
phone are links that start a message or a call; tap anywhere else on a row to open the client. On a phone each row
shows the name and where they stand.

**Export clients**, beside **Import clients from a file**, makes one sealed file with your client list in it, in the
columns the import reads. It asks for your studio password, then shows a passphrase and a fingerprint for that file.
The passphrase is shown once. **Export everything about them**, on a client's page, makes one the same way with what
you keep about that client, for a client who asks. Once you save the list or the record out of the sealed file, that
copy is no longer encrypted.

Labels, **Check in** (a short mail draft to a past client) and **End contact** are on the client's page. Labels are
ones you make up for a client; they are part of what a client gets if they ask for their data, and never show on a
document, a gallery, or an email.

On the month calendar, tap a day to see its shoots and steps, under the month on a phone and beside it
on a wider screen. A crowded day shows the first few and
"+ 3 more". A lead's date shows lighter, as "Penciled in" or, when you have not penciled it, "Date not held"; the year
view and its free Saturdays count only bookings and penciled dates.

### Your sessions on your phone's calendar (optional)
Settings, Calendar link, **Turn on the calendar link** makes a private link your phone's calendar app can subscribe
to (on an iPhone, Add Subscribed Calendar, among the calendar accounts in the phone's Settings; on Android, an app
that subscribes to calendar links, such as ICSx5). **Subscribe on this device** does it in one tap where the phone offers it. Each
session shows only as "Session", with its day, start time, and length: never the kind of session, a name, a place, or
a note. A
penciled date shows as tentative. It is off until you turn it on.

The phone reaches the link only where it can reach the studio itself: on your home network, or a private network you
set up for it (Tailscale, for example). Away from both, the phone keeps what it last had and catches up when it is
back. Calendar services that fetch links from their own servers, such as Google Calendar on the web, can't reach it.
The phone must trust the studio's certificate (a certificate for a name you own, or the studio's own, installed on the
phone). After a restart the link answers again once you sign in. **Make a new link** stops the old one at once (if it
got out, or a phone was lost); **Turn off the calendar link** stops it altogether. See
[security.md](security.md#the-calendar-link).

## Your studio page (optional)
A small public website for your studio, posted to your web host in the folder above your galleries: a few photos
you pick, an About page, how to reach you, and an inquiry form. Off until you switch it on in Settings, Studio page.
See [studio-page.md](studio-page.md).

## Hard to change later
| Decision | Why it is sticky |
|---|---|
| Master key | With the password also lost, the data and every backup are gone |
| Gallery address | Printed in every QR letter already mailed |
| Backup location (the vault) | Moving copies every sealed file |
| Time zone | Every date and deadline is stored in it |
