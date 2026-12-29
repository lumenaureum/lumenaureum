# Running it: upgrades, rollback, and if something goes wrong

## Upgrading
Before any update, read what changed on its release page, and make sure a recent backup exists (Settings, Backups shows
the last one) and that you have your master key. Then follow the steps for how you installed Lumen Aureum.

### TrueNAS app catalog
When the Apps screen shows an update for lumenaureum, press **Update**. Then open the app and sign in.
The Update button usually appears a day or two after a release, once the TrueNAS catalog has run its own checks on
the new version, so the app's "is out" note on your Today page may come first.

### Docker Desktop on Windows or Mac
Nothing updates on its own. In the folder with `compose-desktop.yaml`:
1. If the `image:` line names an exact version, change it to the new one, pinned by its digest:
   `ghcr.io/lumenaureum/lumenaureum:<version>@sha256:<digest>` ([Checking the image you pulled](verify-image.md) shows
   how to get the digest and check it against the signed list). If it ends in `:2`, leave it. If it ends in `:1`, change it to `:2`.
2. Run `docker compose pull`, then `docker compose up -d`.
3. Open the app and sign in.

### Docker Compose on a server
In the folder with `compose.yaml`:
1. If the `image:` line names an exact version, change it to the new one, pinned by its digest:
   `ghcr.io/lumenaureum/lumenaureum:<version>@sha256:<digest>` ([Checking the image you pulled](verify-image.md)).
   If it ends in `:2`, leave it. If it ends in `:1`, change it to `:2`.
2. Run `docker compose pull`, then `docker compose up -d`.
3. Open the app and sign in.

### Pinning a version, or following `:2`
Each release is published under its exact version (`ghcr.io/lumenaureum/lumenaureum:2.0.0`) and, when it is the
newest of its major version, also as `:2`; both name the same signed image. **An exact version is the careful
choice:** nothing changes until you change the tag, and with the digest beside it (`:<version>@sha256:<digest>`)
Docker pulls exactly the image that was signed, whatever the registry says later. With `:2`, updating is just
`docker compose pull`, then `docker compose up -d`, and it never moves to 3.x on its own. `:1` stays on the newest 1.x:
to move from it to 2.0, change `:1` to `:2`. Going back is a restore either way (Rolling back, below).

### What happens at the first sign-in
At the first sign-in after every update (any change of version, newer or older), the app makes an encrypted backup
before it changes anything, listed under Settings, Backups as **Before the update**, with the version it came from (its
kind is `upgrade`). If that backup can't be made, nothing is changed and sign-in says why. The database also records
which version of its layout it has; when a new version needs to change it, the change runs right after that backup. The
change runs all at once or not at all. After an update, you'll see a note on your Today page with the new version
number, a link to what's new (also on About), and which backup was made
before it. The note stays until you hide it or until the next day. An older
version never opens a database whose layout number a newer one has moved on: it says so and points here.

### Knowing when a new version is out
Settings, Updates shows your version, a **Check for updates** button, and a link to this page. After your first sign-in,
you're asked once: "Check for new versions once a week? This asks Lumen Aureum's public list (on GitHub, or
lumenaureum.org if GitHub is down) and nothing else." It is off unless you say yes; change it in Settings, Updates.
A check downloads Lumen Aureum's signed plugin list (the same one Browse
plugins uses, from GitHub, or lumenaureum.org if GitHub doesn't answer), which also names the newest version of the
app. Nothing about your studio is sent.

- When a newer version is out, you'll see it on your Today page, with links to what changed and to this page.
- When the list says the version you run was withdrawn, you'll see a red notice there with the reason and a link here.
- With no checking at all, you're told when your version is about four months old ("This version is 4 months old"),
  from the build date inside the image. After a check finds you're up to date, you won't be reminded for two months.

### The master key upgrade (1.8)
Lumen Aureum 1.8 moves every studio to a new kind of master key, one that resists quantum computers (the official
`age` tool's post-quantum keys: hybrid ML-KEM-768 and X25519). It is required, and it runs once, at the first sign-in
after the update:
1. The usual **Before the update** backup is made, as for every update.
2. Until it is done, the studio's pages lead to **Upgrading your master key** (signing out stays open; while the
   upgrade's own background work runs, the other pages open again, see step 4). From the moment 1.8 starts on an
   older studio, nothing new is sealed to the old key: an upload, a backup or a seal that would need it is refused
   with "Finish the master key upgrade first". The one exception is the backup the upgrade stands on. Type your
   password and your current master key (it starts `AGE-SECRET-KEY-1`).
   - **Free space first.** Before anything starts, the app checks each place the upgrade writes a temporary copy:
     the data folder (the database under its new key, vault photos being given new keys), the photos folder (each
     photo's new copy beside it), the system's temporary folder (a backup opened to check it), and the backup
     location and second location (a `.pq-new` copy beside each backup, archive or vault photo while it is replaced).
     Each needs room for its largest copy plus 64 MB; folders on one disk add up. A local or SFTP backup location says
     how much is free (an SFTP server that doesn't offer it is skipped, as is S3, which can't say). Too little
     refuses at once, naming how much is needed and where (for example "the backup location (/mnt/vault) needs 2.1
     GB free, and 900 MB is free there"). Each heavy stage checks again before it starts (the backup, the photos, the
     vault, the data key, the earlier backups), so a disk that fills meanwhile stops the upgrade between stages,
     never in the middle of one. Free some space, then continue: it picks up from where it stopped.
   - The app opens that backup with the key in a scratch folder and checks it whole. If the backup can't be made or
     doesn't check out, nothing changes and the upgrade waits. Meanwhile still nothing new is sealed (uploads,
     backups and seals wait), and only **Backups**, its backup location settings, the upgrade page and signing out
     open; every other page leads to the upgrade page, which says why it waits. **Try again** runs the check again
     once the backup location is fixed.
3. Your new master key is shown once (it starts `AGE-SECRET-KEY-PQ-1`, 77 characters), with a QR code for the
   printed copy. Save it in your password manager and print it, then paste or type the whole key back from where you
   saved it: it must match exactly.
4. A background job then does the rest, with its progress and an estimate of the time left on the page (a large
   studio can take hours; you can keep working):
   - every key record moves to the new master key (the keyring, each sealed session's key, the key beside each
     uploaded photo and its copy on the backup location, the key files in the vault), each checked with the new key
     before it replaces the old one, then all checked again;
   - photo copies left on a backup location from before you added a second location (the copies moved there, and the
     app never reads the old ones again) are removed, unless the photo's own file is missing here;
   - the **data key** is replaced too. Each photo is written again under a new key into a temporary file beside it,
     that copy is opened and compared with the original, and only then put in place, one photo at a time. Then the
     database, face photos, storage settings and keyring move to the new data key; saving pauses for a few seconds
     while that happens. The copies on the backup location follow at once;
   - a fresh backup is made, sealed to the new master key, and opened to check it;
   - every **earlier backup**, at home and on each backup location, is sealed again to the new master key, one at a
     time: a new copy is made beside it (streamed, no readable copy on disk), opened and compared with the original,
     and only then put in its place. The backup the upgrade stood on goes last. Each keeps its old data key inside, so
     nothing in the studio today can be opened from it;
   - before the data key, the **vault**: each session archived from plain folders (`CRM_PHOTO_FOLDERS=1`) gets a new
     post-quantum session key, and each of its archives is sealed again to it the same way as the backups (streamed,
     a new copy beside it opened and compared with the original, then put in place and checked; the key file beside
     each archive follows). Once all of a session's archives are moved, the database takes the new key and the old
     session key is deleted. Each photo sealed into the vault (a delivered session) gets a new file key: its vault copy
     is fetched still encrypted, written again under the new key, opened and compared, then the new photo and its new
     key file are put beside the old ones, read back, and swapped in. The second location takes the new copies at
     once. A session whose seal never finished before the update gets a new key pair and can be sealed again;
   - last, every photo here is opened with its key.
   A copy replaces its original only after its size and SHA-256 are written down, and the copy beside it goes only
   once the original reads back whole from the storage location. If the upgrade stops part way through replacing a
   file (a power cut, a kill), the next run checks that file whole and puts it back from the copy beside it if needed.
   History lists what moved. If a photo, an archive or a backup doesn't check out, it is kept exactly as it was, and
   named. A session with an archive that couldn't be moved (missing, damaged, or on a location not set up here) takes
   its new key for everything else and new seals, and keeps its earlier key only for that archive; the session is named
   on your Today page.
   Repair the archive (put it back from a copy) or remove it with `python -m vault.cli remove-archive <archive>`
   (password and two-factor code; refused for an archive that is whole), then open Settings, Security, Upgrading your
   master key, and press **Continue** with your master key: the move finishes and the earlier key goes. A copy of a vault photo
   on a second vault location the upgrade couldn't bring onto its new key is named the same way.

**A photo that doesn't check out.** If a photo here doesn't open with its key at the final check (or can't be given a
new key), the upgrade stops and the page lists each one by name, with what to do: if you restored a backup made before
a key change, run `python -m vault.cli relink-photos` with your master key; otherwise delete the photo and upload it
again. Press **Continue** to try again. If you tick "I know these photos don't open now. Finish the upgrade without them", the
upgrade finishes, History records your choice, and every page (your Today page and History included) names those photos
until
each opens or is deleted. A photo that couldn't be given a new key but still opens can be left on the key it has, the
same way; the summary names it.

If the app stops part way (a restart, a power cut), nothing is lost: everything opens with either master key, at
most one photo here and one photo in the vault wait for their new keys (recorded in the encrypted database), and a
session part way through has its new key recorded there too (opening it meanwhile tries both). At the next sign-in the
page asks for your password, the new key, and the old one for whatever is still on it, and continues from where it
stopped. While the vault part runs, a seal, purge or gallery build of a session waits for that session's turn, and the
nightly backup waits for the archive or photo being swapped.

If you don't have the current key at hand, choose "I don't have it here": the upgrade still runs, but sessions and
photos already sealed in the vault, and the earlier backups, stay on the old key, and a notice asks for it until you
type it. Typing it later moves them the same way.

**Copies to an SFTP second location.** Before 1.8, the daily copy to a second location reached over SFTP did not
land. 1.8 fixes it: the first nightly run after the update copies everything the second location lacks.

**The old key afterwards.** Once every earlier backup is sealed again, the old master key opens nothing kept by the
studio; the upgrade page says so, or how many backups still need it. After the upgrade nothing new is ever sealed to
the old kind of key.

**Going back to an older version** after the upgrade means restoring the **Before the update** backup (now sealed to
the new master key, holding the old data key) and an older image. Versions before 1.8 can't use the new kind of key,
so this is a restore with the 1.8 image first; see Rolling back. Restoring a backup from before the upgrade that was
never sealed again (a copy kept elsewhere) puts the old key back in charge, and the next sign-in runs the upgrade again.

**Copies the app doesn't control.** A storage provider's saved versions of a file (S3 "versioning"), or snapshots of
your backup location or your SFTP host, still hold the earlier copies of your backups, key files, session archives
and vault photos, sealed the old way. The app can't delete those. When an S3 bucket says it keeps old versions, the upgrade's summary names it. Let them
expire under the provider's own rules, or delete them there.

**Snapshots.** Once you are satisfied with the upgrade, delete snapshots of your studio's data taken before it, here and
anywhere they are replicated, so old copies are gone too. On TrueNAS (ZFS), a snapshot keeps every block as it was, for
as long as the snapshot exists: the old key records, the photos under their old keys and the old backups are all still
in a snapshot from before the upgrade, and replication carries them to the other machine. The upgrade's summary names
ZFS when your data folder is on it. Lumen Aureum never creates or deletes snapshots itself.

**Disks.** An SSD (and any copy-on-write filesystem) writes a changed file to new places and may keep the old blocks
until they are reused: wear leveling and TRIM decide when. Deleting a file doesn't wipe its old blocks at once. This is
why the upgrade re-seals and re-keys rather than relying on overwriting: what is left behind on the disk is encrypted
under keys that are retired. A disk you retire should still be wiped or destroyed as usual.

### Galleries online get each new version's page
Whenever a new version changes the gallery page or the host's small scripts, the app gives every gallery online the
new ones, one at a time, by itself (the photos are never touched). Before replacing anything on a host it checks the
host runs PHP 7.4 or later, keeps the gallery's current page and scripts as a way back, and puts the scripts up before
the page. It then proves the new scripts are the ones running, reads the new page back at its public address, and,
for the first gallery on each host, opens it the way a client would. If that check fails, that gallery goes back to its
previous page and scripts, the others on that host wait, and you'll see why on your Today page. A gallery whose client
is picking right
now waits until they have been quiet for 6 hours (at most a week); its Gallery block says so, with **Update it now**. If a client
says "Send" failed in that moment, ask them to reload the page: their choices are still on their device.

### The 2.0 update
2.0 changes the database's layout (number 13 in 1.9.0, 15 in 2.0), so 1.9.0 refuses the database afterwards. The first
sign-in makes the Before the update backup first, as above. To go back to 1.9.0, restore that backup (see [Rolling
back](#rolling-back)).

Then, from the first sign-in:
- **Plugins in a folder of your own** (`CRM_PLUGIN_DIRS`) are off. Turn on each one you trust in Settings, Plugins,
  with your password and a two-factor code. Plugins added in Settings, Plugins stay as they were.
- **Your studio page.** If it is online, press **Upload** on Settings, Studio page: its scripts changed. You'll see a reminder
  on the Studio page and in Alerts until you do. A mailing address already online stays on it.
- **Galleries.** Every gallery online gets 2.0's page and scripts the usual way (above). The folder that holds them on
  your web host gets an empty page, so it can't be browsed.
- **Your delivery time** (Photos ready within) stays what it was, in calendar days, and so does every agreement. New
  studios start with 15 business days. To count in business days too, choose it in Settings, Payments and terms: your
  agreements then say "15 business days (Monday to Friday)", also the ones that are out and not signed yet; the page
  says how many those are. For sessions added before the update the days count from the session, as their agreement says.
- **Your agreement.** Wording you approved is unchanged. You're told once that the sample agreement has improved, with
  **See what's new** to compare the two. Sessions added before the update keep the wording they had.
- **The to-do "Send retouched photos"** is now due when your agreement says the photos are ready. You can see in History how many
  dates moved.

### The 1.6 update
1.6 adds tables and columns to the database and changes nothing that was there, so the database's layout number stays
the same. Its first sign-in still makes the Before the update backup first, as above. 1.5.4 does not refuse the
database afterwards, but it reads none of what 1.6 added (taxes by name, payment plans, corrections to a closed year,
deposit credits, crew). To go back to 1.5.4, restore the Before the update backup the app made at your first 1.6.0
sign-in (see [Rolling back](#rolling-back)); never just set the older tag.

Then, from the first sign-in:
- **Taxes.** Your one sales tax rate becomes a tax named Sales tax, added on top of the price and applying to every
  session (Settings, Taxes). Booked sessions keep the rate they were booked with.
- **Closed years.** Each year now closes after the next January 31 (or sooner, when you close it on Finances in
  January). Nothing more can be dated in a closed year, and its payments and expenses are corrected with a new entry
  in the open year instead of being changed (see [Closing a year](getting-started.md#closing-a-year)).
- **Galleries.** Every gallery online gets 1.6's page and scripts the usual way (above): from then on each device
  keeps its own picks.
- **Health check.** The image has no curl: see the note on your own health check, just above Rolling back.

### The 1.5 update
1.5 changes the database (new tables only), so its first sign-in makes the **upgrade** backup first, as above, and
1.4.1 refuses the database afterwards. Then, once:
- **Stages.** The new stage rules are applied to every open session. A session that already qualifies moves or
  closes (picks already in move a session to Delivered; delivered and paid in full, with nothing owed either way,
  closes it), each change is written in that session's History, and they are listed in the note on your Today page. Open
  steps are dated from the shoot again, never from the update day. The clocks that delete photos after delivery
  start from the day the files were delivered.
- **Prices.** A price list already used on a sent quote counts as approved. Any other prints SAMPLE until you
  approve it, and you'll see **Review your prices** until you do.
- **Unattended unlock is removed.** An install that had it on starts locked, and the sign-in page says once why.
  The old key file is no longer used: delete it from its separate volume or USB key, and take the
  `CRM_UNLOCK_KEY_FILE` line and its volume line out of `compose.yaml` (1.5 ignores them). To hear about a locked restart instead, set up
  the notice in Settings, Phone notices (see [Notices while locked](security.md#notices-while-locked)).
- **Signing in.** The update signs every device out; each one asks you to sign in again.
- **Galleries.** Every gallery online gets 1.5's page and scripts the usual way (above): print ordering now closes 24
  hours before a gallery does, and the gallery credit carries the Lumen Aureum mark, including on galleries built
  before, without a rebuild.

### The 1.4 update
1.4 gives every gallery a new address and seals the client's picks and drafts, and studio page inquiries, in one new
format. Each gallery's folder on your web host gets a new name, its link ID (`g-` and 23 random characters). At the
first sign-in after the update, a job (shown in the jobs panel, and on your Today page until it is done: "Updating
galleries: 12
of 15 done") moves everything over:
- A gallery not online (never uploaded, taken down, gone dark) just takes its new ID here. A gone-dark gallery's page
  stays at its old address and comes down with it.
- Each gallery online gets a new folder beside its old one, on the same host: this version's page and scripts, its
  photos and Download all pieces as they are online, its days, first-visit stamp, passphrase, and one-time download. The
  app then opens it the way a client would; only if that works does the gallery take its new address. Its old folder
  then stops taking anything, gets a small page that sends the browser on to the new folder (the key in the client's
  link comes along), and what the client sent there (picks, a draft, a print order) is read and carried over before
  anything else in that folder is removed. Nothing a client sent is lost or announced twice. The link your client
  already has keeps working for the gallery's whole life; the old folder comes down when the gallery does.
- Copies a move left on an earlier web host are read the same way, once; anything newer there comes over.
- The studio page's form gets its 1.4 script; inquiries that were waiting are collected first, as usual.

A gallery whose host can't be reached stays exactly as it was (the 1.3 page keeps working at its address, and the
client's picks wait on the host, read at every check) and is tried again at each check; the host is named on your Today
page. If that
host is gone for good, say so on Move galleries. A host running PHP below 7.4 keeps its galleries on 1.3's page and
scripts at their old addresses; it is named there too, with its version. A gallery whose client is picking right now
waits until
they are done (its Gallery block says so, with Update it now). Going back to 1.3.1 after 1.4 has run is refused, as for every
update; restore the upgrade backup instead.

Each release's digests are also signed with Lumen Aureum's own offline key, in the plugin list: [Checking the image
you pulled](verify-image.md) shows the check.

Images are signed. To check one before running it:
`cosign verify ghcr.io/lumenaureum/lumenaureum:<version> --certificate-identity-regexp 'https://github.com/lumenaureum/lumenaureum/' --certificate-oidc-issuer https://token.actions.githubusercontent.com`

From 1.4.0, each image also carries two signed records made by the release build: how it was built (this repository, its release workflow, and the exact commit) and a list of everything inside it (an SPDX software bill of materials). To check both with the GitHub command-line tool:
`gh attestation verify oci://ghcr.io/lumenaureum/lumenaureum:<version> --owner lumenaureum`
(add `--predicate-type https://spdx.dev/Document/v2.3` to check the list of contents).

The release build also checks that list's system libraries (the Debian packages under the app, such as OpenSSL and the
ones PDFs are drawn with, and the Go program `age`) against known vulnerabilities, at every severity and whether or not
a fix exists yet. The findings go in the release run's summary on GitHub, and from 1.8 any critical finding that
already has a fix stops the release. The image scan before it also stops a release on any fixable critical or high
finding. Python packages are checked on every change. SQLCipher uses Debian's OpenSSL in the image (it is built there
from source), so the scans see it too ([What is in the image](security.md#what-is-in-the-image)).
A build of your own takes the Debian fixes published up to the day its system-library step last ran. Docker reuses
that step from an earlier build when nothing above it changed, so build with `docker build --no-cache` to pick up
newer fixes.

The container's health check is the app's own probe, `python /app/healthcheck.py` (Docker runs it every minute). From
1.6.0 the image has no curl ([What is in the image](security.md#what-is-in-the-image)), so if your compose file or app
catalog sets its own health check with curl, change it to `["CMD", "python", "/app/healthcheck.py"]` before updating
(it works on 1.5.2 and later). The `curl` commands elsewhere in these docs run on your own computer, not in the container.

## Rolling back
Going back to an earlier version is always a restore, never just setting the older tag: the app backs up at the first
sign-in after every update, and going back means restoring that backup. The app deletes a Before the update backup after 30 days. To be able to go back
later than that, copy the file from your backup folder and keep it somewhere safe.
1. Keep the newer version running (an older one may refuse the database or misread it). Follow **Restoring a backup**
   below, steps 1 to 9. In step 1, pick the line whose kind is `upgrade` (Before the update, from the version you are
   going back to): the backup made at the first sign-in on the newer version, just before it changed anything.
2. After step 3, set the older tag in `compose.yaml`, so step 8 starts the older version.

Those steps move only the restored files into your existing data folder. Everything else in it stays, including the
`tls` folder that holds the app's HTTPS certificate, so your devices don't warn about a new certificate. Keep the data
folder's own `deletions.json` and `doc-numbers.json` and move the restored copies in beside them (step 6): they are
merged at sign-in, so clients and sessions deleted since the upgrade stay deleted and numbers don't repeat. (A version from before 1.0 reads these as `deletions.enc` and `doc-numbers.enc`, so on those,
check the clients list and the next invoice number.)

Going back is always this restore because each version that changes the database updates it at the first sign-in (1.0.1 turned refunds recorded the 1.0.0 way into credits; 1.1 added the gallery draft fields; 1.1.1
keeps a copy of each issued invoice and receipt; 1.2 marks the data as using download galleries; 1.3 keeps each payment's sales tax and each statement charge as recorded; 1.5 adds tables for client labels, End
contact, replaced quotes, and the studio page's kept files, and applies the new stage rules once; 1.6 adds tables and columns an earlier version would ignore; 2.0 adds the studio's own documents), and an earlier
version refuses the updated database or reads only part of it. Anything
entered or received after the upgrade is not in that backup, including website inquiries and print orders the newer
version collected (the web host no longer keeps them) and picks or messages clients sent: the restore's review screen
counts the website inquiries and the print orders. Before rolling back, look through the Inbox on your Today page, each client's History and the audit log for
what changed
since, and note it.

A rollback cannot undo a leak: if you rolled back because of a security
problem, also follow "If you suspect a compromise".

## Restoring a backup
Each nightly backup holds your data (the database, with clients, money, and settings), the key that opens it, your
settings as a separate file, and your storage settings (where backups go and how to sign in there).
Keep a copy of your `compose.yaml`. Uploaded photos are not in the nightly backup (they are large). Instead each one
is mirrored, still encrypted, to your second backup location (or the vault when there is none): one copy, kept while
the photo is kept and deleted with it, so photos take twice their size. Their keys are in the database, so after
restoring the database the app fetches any photo missing from the photos folder back from the mirror.

The app marks your photos folder with a small hidden file, `.photos-folder`. A disk or share that isn't connected looks
like an empty folder, so without the mark and without any photo in it, nothing is uploaded or copied, and you find a
line about it under Alerts. On a new machine or a new disk, press **This is the right folder** there: the app then
fetches your photos back.

This section is the one place with the restore steps; docs/security.md points here. Settings, Backups has **Check
the newest backup opens**, which tests a backup with your master key without changing anything.

### In the app
**An existing studio:** Settings, Backups, **Restore from a backup**.
1. Choose a backup from the list (newest first; the copy made before a reset is there too, as Before a reset), or a
   backup file from this computer, and paste your master key
   (the one the studio had when the backup was made). Press **Check this backup**. The app opens it in a scratch
   folder in the data folder and checks it: a backup from the list must match the fingerprint recorded when it was
   made; a file from your computer, or one the app only found in the backup folder, has no such record, so the next
   screen says it was not checked. A backup or a face photos file that holds anything besides its own files is refused.
2. The next screen shows what changes, side by side: clients, sessions, galleries online, payments, uploaded photos,
   the newest client and session, and the last change. It also says when the photos are not in the backup, when website
   inquiries arrived after it, and when your data key was changed since: after such a restore, Alerts and Settings,
   Security ask you to change the key again, with the steps. Type your current password and a two-factor code, and press **Restore and restart**.
   Only the last backup checked can be restored: if you check another one (in another tab or on another device),
   Restore and restart on the earlier review restores nothing and asks you to check again.
3. The data here now (`crm.db`, `keyring.json`, `storage.json`, the face photos, the added plugins' folder, and a copy
   of `deletions.json` and `doc-numbers.json`) moves into `set-aside/<date and time>` in the data folder, with a README.txt saying what it is.
   The face photos made with the backup come back with it. A file from your computer holds no face photos: choose the
   face photos file made at the same time in **Face photos backup (if you have it)** and they come back too (when the
   studio has a record of the backup, that file must match the fingerprint recorded for it, or nothing is restored);
   without it, the face photos here stay. The review screen says which. Nothing is deleted at once: the app removes a
   set-aside folder after 30 days, and you'll get a reminder five days before. Copy it somewhere else to keep it longer.
   While that folder is there, and for a week after, photos are not deleted on their scheduled dates, because you would
   need them if you go back to that data. The Today page shows the end date, with a button to resume scheduled deletion.
   Photos you delete yourself are removed at once.
   The backup takes its place, with its two `.restored.json` lists (step 6 below happens for you),
   and Lumen Aureum restarts. Sign in with the password you had when the backup was made (or reset it with the
   master key).

Galleries stay in step with your web host: a gallery online now that the backup doesn't have online comes down at
the next gallery check (you'll see it on your Today page until then), and one the backup has online that was taken down
since shows
as taken down, with Put back online. Backups made after the restored one stay listed, so you can go forward again.
To undo a restore, do the same with the copy under **Data set aside at an earlier restore** on the first screen, within
30 days. A new master key waiting to take effect stops a restore: cancel it, or restore after it takes effect.

**A new install** (a new machine, or after a loss): mount your old backup folder at `/vault` (the example compose
file and the TrueNAS app already do), start the app, and on the first screen choose **Restore from a backup**
instead of setting up the account. Type the setup code (in `SETUP-CODE.txt` in the data folder, or the app's log),
pick the backup (the list is the folder's `db` files, newest first; if one turns out to hold only face photos, pick
the one made at the same time), paste the master key, check it, and restore. It was not checked (a new machine has no
record of the backup), so make sure it came from your own backup folder.

A backup file chosen from your computer can be up to 40 MB. Larger ones, and anything below, use the command line.

### If a backup reports damage
Restore the newest backup that passes its check, then enter again what came after it. Before you restore, note anything
newer than that backup. Check the disk your data folder is on, too. Your photos are separate files.

If no backup passes, the app also keeps one rescue copy of the database as it is now. Someone who knows SQLCipher
databases can work from it. This opens it into a new folder, with your master key:

    docker compose exec lumenaureum python -m vault.cli open-rescue /data/rescue

That folder holds all your client records, so delete it when you are done. The app removes the rescue copy 30 days
after backups work again.

### On the command line
Each step below is one command or one file move; type them as shown, in a terminal on the machine that runs Docker.

**The files.** A restore writes these into a new folder, each in the place shown:

| File | What it is | Where it goes |
|---|---|---|
| `crm.db` | Your data: clients, sessions, money, and settings | Into the data folder |
| `keyring.json` | The key that opens `crm.db` | Into the data folder |
| `storage.json` | Where backups go and how to sign in there | Into the data folder |
| `deletions.restored.json` | The backup's copy of `deletions.json`: the clients and sessions you deleted, so they stay deleted | Into the data folder (step 6) |
| `doc-numbers.restored.json` | The backup's copy of `doc-numbers.json`: the highest invoice, receipt, session, and client numbers used, so none repeat | Into the data folder (step 6) |
| `settings.json` | A copy of your settings, for Settings, Import settings | Leave it; `crm.db` already holds your settings |
| `deletions.unverified.json` | Deletions that could not be confirmed. Never in a backup | Leave the data folder's own copy where it is |

A backup made before you ever deleted a client has no `deletions.restored.json`. That is expected: there was nothing to list.
Backups from before settings were included have only `crm.db` and `keyring.json`.

**Everything (on this machine, or after a loss).** Run each command in the folder that holds your `compose.yaml`.
1. **Find the backup's name.** `docker compose exec lumenaureum python -m vault.cli backups`. It asks for your password
   (or the master key), because the list is kept in the encrypted database. Each line shows the date, the kind, the
   size, and last the name, for example `db/3f9c1e7a5b2d4c6e8a0b1c2d3e4f5a6b.age`. Pick a line whose kind is `db`,
   `manual`, or `upgrade` (`faces` lines hold only face photos: the optional picture on a client's page) and copy the whole name, `db/` included. Settings,
   Backups (the Vault page) shows the same dates and sizes, so you can match them up there. On a new
   machine there is no database to ask yet: start the app once (`docker compose up -d`) and use the newest file in
   the `db` folder of your vault.
2. **Restore it.** `docker compose exec lumenaureum python -m vault.cli restore db/3f9c...6b.age /data/restored`, with your
   backup's full name. It asks for your master key. On a new machine, add `--from /vault` (the vault folder as the
   app sees it). The files appear in a folder named `restored` inside your data folder. On a new machine it first says
   the backup was not checked: there is no record here of the backup's fingerprint to compare with, so make sure it
   came from your own vault folder (see Restoring a backup in docs/security.md).
3. **Stop the app.** `docker compose stop`.
4. **Move three files.** Move `crm.db`, `keyring.json`, and `storage.json` from `restored` into the data folder,
   replacing the ones there. If the data folder has `crm.db-wal` or `crm.db-shm`, delete them: they belong to the
   database you are replacing.
5. **Leave `settings.json`** in `restored`. You need it only for a settings-only restore (below).
6. **`deletions.restored.json` and `doc-numbers.restored.json`.** Move them into the data folder too, and keep the
   data folder's own `deletions.json` and `doc-numbers.json` if it still has them. At the next sign-in the two are
   merged: every deletion in either list is kept (each is checked before it is applied), and every number continues
   from the higher of the two. The `.restored.json` files go once merged.
   - Restoring an older backup after the data folder was lost: restore the newest backup too, into another folder
     (for example `/data/restored-newest`), and move its two `.restored.json` files in instead: they are the newest lists.
   - Leave `deletions.unverified.json` where it is, if the data folder has one.
   - Going back to a version before 1.3, which doesn't merge: keep the data folder's own two files, or if it lost
     them, move the restored ones in under the names `deletions.json` and `doc-numbers.json`.

   With these, clients and sessions deleted after the backup was made are deleted again, and numbers continue instead
   of repeating.
7. **Check the owner (only if you copied files some other way).** `restore` writes as the app's own user, so moving
   is enough. Otherwise give the files the same owner as the rest of the data folder (see it with
   `ls -ln <data folder>`; 568 on TrueNAS, 10001 with the example compose file), for example
   `sudo chown 10001:10001 <data folder>/*.db <data folder>/*.json`.
8. **Start and sign in.** `docker compose up -d`, then sign in with the password that was current when the backup
   was made (or reset it with the master key). Plugins added in Settings, Plugins are kept in `crm.db` and run from
   it at this sign-in.
9. **Tidy up.** Delete the `restored` folder.

**If the machine stops during a restore in the app** (a power cut), start Lumen Aureum again: it finishes the restore,
or takes it back, before anything else, and the sign-in page says which. If it says files are missing, look for the
data from before in `set-aside` and for the restored data in `restore-check`, both in the data folder. Nothing is
deleted.

After restoring:
- **If you rotated the data key after this backup was made**, the earlier key and the password of that time open your
  data again: rotate again once the photos are right (`python -m vault.cli rotate`, with the app stopped). The photos' keys in the restored database are older
  than the photos. Run `python -m vault.cli relink-photos` (it asks for your master key): each photo's current key,
  sealed beside it to your master key, goes back into the database. It takes only keys that trace back to the
  key the restored database holds; any it refuses are listed, and `python -m vault.cli recover-photos <folder> --from <photos folder>` still
  decrypts those into a separate folder.
- **If you see a note that clients you may have deleted are back**, this copy of your data couldn't confirm some deletions
  (usually a backup from before 1.0.1 restored after a key rotation). Open the list, and either apply the deletions
  or keep the clients. Nothing is deleted until you choose.

**Settings only.** Add `--settings-only` to the restore command. It writes just `settings.json`; import it in
Settings (Import settings). Your clients and money are not touched.

**Data, keeping today's settings.** Export your settings first (Settings, Settings file), restore everything as
above, then import the file you exported.

### Without the app: the standard age tool
The master key and the vault folder are all you need, even with no Lumen Aureum at all. Every sealed file is a standard
`age` file. You need `age` **1.3.0 or later** (or `rage` 0.13 or later) for keys that start `AGE-SECRET-KEY-PQ-1`. Your
Linux distribution's own package may be older: get the release for your computer from
https://github.com/FiloSottile/age/releases. The Lumen Aureum image carries the right one (`docker compose exec
lumenaureum age --version`). For a backup made before the 1.8 upgrade, use the old key (`AGE-SECRET-KEY-1`); any age
version opens those.

1. Put your master key in a file only you can read: `umask 077; nano master-key.txt` (one line, the whole key).
2. A backup: `age -d -i master-key.txt <vault>/db/<name>.age > backup.tar`, then `tar -xf backup.tar`. You get
   `crm.db` and `keyring.json` (and the other files listed above).
3. The data key: the `master` field of `keyring.json` is the data key sealed to your master key:
   `python3 -c "import json,base64,sys; sys.stdout.buffer.write(base64.b64decode(json.load(open('keyring.json'))['master']))" | age -d -i master-key.txt > data-key.bin`
   (32 bytes). The database is SQLCipher, keyed with HKDF-SHA256 of that key (salt `lumen-aureum`, info `sqlcipher`;
   see datakey.py).
4. A photo: Beside each photo (`<photos>/sealed/xx/<id>.lap`, on the backup location `photos/<id>.lap`, and in the vault
   `p/<session>/<id>.lap`) lies `<id>.key`: `age -d -i master-key.txt <id>.key` prints a small JSON record whose
   `fkey` is that photo's key. Latens Arca's `docs/perennis.md` describes the photo file exactly, and
   `reference/la_decode.py` opens it. Or, with this
   software, `python -m vault.cli recover-photos <folder> --from <photos folder>` does it for every photo.
5. Delete `master-key.txt` and `data-key.bin` when you are done.

### On a TrueNAS catalog install
In the app, nothing differs: the app sees the data and vault datasets as `/data` and `/vault`, as with compose, and
restarts itself (the Apps screen shows it running throughout). On the command line, the same steps, with the app's shell in place of `docker compose exec lumenaureum`, the Apps screen in place of
`docker compose stop` and `up -d`, and the TrueNAS shell for moving files.
1. Open the app's shell: Apps, lumenaureum, then in **Workloads** the shell button beside the container. Type the
   commands of steps 1 and 2 above without `docker compose exec lumenaureum`, for example
   `python -m vault.cli backups`, then `python -m vault.cli restore db/3f9c...6b.age /data/restored` (on a new install,
   add `--from /vault`). The files appear in a folder named `restored` inside your data dataset.
2. Stop the app: Apps, lumenaureum, **Stop**.
3. Move the files in the TrueNAS shell (System, Shell). Go to the data dataset you chose under Storage, for
   example `cd /mnt/tank/lumenaureum/data`, then:
   `mv restored/crm.db restored/keyring.json restored/storage.json .` and, if they are there,
   `mv restored/deletions.restored.json restored/doc-numbers.restored.json .` (step 6 above explains them). Delete
   `crm.db-wal` and `crm.db-shm` if they are there. The restored files already belong to the app's user (568); check
   with `ls -ln`, and if any shows another owner, `chown 568:568` it.
4. Start the app (Apps, lumenaureum, **Start**), sign in, and delete the `restored` folder
   (`rm -r restored` in the TrueNAS shell).

## Behind a reverse proxy
The app serves HTTPS itself, so most installs need no proxy. If you put your own HTTPS reverse proxy in front of it
(`CRM_TLS=off`, with the proxy's address in `CRM_TRUSTED_PROXIES`), the proxy must **replace** two headers on every
request, never add to what the visitor sent:
- `X-Forwarded-For`: one address, the visitor's.
- `X-Forwarded-Proto`: one word, `https` (or `http`), how the visitor reached the proxy.

**Why.** The app believes these headers only from the addresses in `CRM_TRUSTED_PROXIES`, and refuses any request that
carries them from anywhere else. It reads `X-Forwarded-For` from the right, passes over addresses listed in
`CRM_TRUSTED_PROXIES`, and takes the first one that isn't listed as the visitor (if all are listed, it takes the first).
That address decides whether the allow-list lets the visitor in, and which address failed sign-ins lock out.
- A proxy that adds its own entry keeps whatever the visitor typed in front of it. That is safe only while the visitor's
  address is never in `CRM_TRUSTED_PROXIES`. List a whole network there (`192.168.1.0/24`), or sign in from the
  proxy's own machine, and the visitor's real address is passed over, so the address they made up is taken instead.
- A proxy that passes the visitor's headers on unchanged lets every visitor choose their address, and lets a visitor
  who reached the proxy over plain HTTP claim HTTPS, so the app answers a connection that isn't encrypted.
- `X-Forwarded-Proto` must be exactly `http` or `https`. A value with more than one entry (`https, http`) is not
  believed, and the request is refused as not HTTPS.

So set `CRM_TRUSTED_PROXIES` to the proxy's own address only, not a network, and make the proxy replace both headers.
If your proxy can only add to `X-Forwarded-For`, listing only its own address keeps the visitor's real address the one
the app reads.

**nginx.** Use `$remote_addr`, not `$proxy_add_x_forwarded_for` (that one adds to what the visitor sent):
```nginx
location / {
    proxy_pass http://192.168.1.10:8780;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

**Caddy.** From version 2.5, Caddy replaces both headers by itself unless the visitor is in its own `trusted_proxies`,
so leave your visitors' networks out of that. The two `header_up` lines say it outright:
```caddy
studio.example.com {
    reverse_proxy 192.168.1.10:8780 {
        header_up X-Forwarded-For {remote_host}
        header_up X-Forwarded-Proto {scheme}
    }
}
```

**Traefik.** Traefik replaces both headers by itself unless the entry point trusts the sender. Leave
`forwardedHeaders.insecure` off, and leave your visitors' networks out of `forwardedHeaders.trustedIPs`.

**To check it,** from a computer on your network (not the proxy's machine), run
`curl -H "X-Forwarded-For: 203.0.113.9" https://studio.example.com/healthz`. The answer should be
`{"locked":...,"ok":true}`: the made-up address was not believed. A 403 means the app took the made-up address as the
visitor's: fix the proxy before using the app this way.

## Watching it from outside
The locked-studio notice ([Notices while locked](security.md#notices-while-locked)) comes from the app itself, so it
can't tell you the app has stopped, or that the whole machine is off. A monitor elsewhere can: it asks the app's
`/healthz` address every minute or so, and sends a notice when the app doesn't answer or answers locked.

`/healthz` answers without signing in: `{"locked":false,"ok":true}` while the studio is unlocked, and
`{"locked":true,"ok":true}` while it is locked. A locked studio is healthy: it is waiting for you to sign in, and a
restart would only lock it again. Behind that answer the app checks that its database opens (while locked, that the
file is there and readable), that the data and photos folders take a new file, and that no background work (the
backup, the gallery check, a long job) has gone a day without moving on (a week for a first backup or photo copy).
When one of those fails, the app tells you on the alert bell. `/healthz` still answers
200, so the container stays healthy and the NAS does not restart it (a restart would lock the studio and fix none of
these); its answer says `"ok":false` and which checks failed, for example
`{"failing":["photos folder"],"locked":false,"ok":false}`. It carries nothing else: no paths, no errors, nothing
about your clients. It looks at most every 10 seconds, however often it is asked. Like every page, it answers only the networks
the app allows (every private network, unless `CRM_ALLOW_ONLY` says otherwise). Never open it to the internet.

Run the monitor on a different machine from the app if you can (a small computer that stays on), so a machine that is
off is noticed too; for the same reason, a notice server on that same machine goes quiet with it.

**With Uptime Kuma** (it is also in the TrueNAS app catalog):
1. Add a new monitor of type **HTTP(s) - Keyword**.
2. URL: the address you open the app by, with `/healthz`, for example `https://192.168.1.10:8780/healthz` (through
   your proxy if you use one).
3. Keyword: `"locked":false`, quotes included.
4. If the app uses the certificate it made itself, tick **Ignore TLS/SSL error for HTTPS websites**.
5. Under notifications, set up ntfy: the server address, a topic, and an access token if the server takes one. Give
   the monitor a name that says nothing about your clients, such as "Studio": the notice shows it.

That one monitor goes down both when the app stops answering and when it answers locked. To hear of a failing check
too, use the keyword `"ok":true` in a second monitor. To tell the two apart, add a
second monitor of type **HTTP(s)** with the same address and no keyword: it goes down only when the app stops
answering. After a restart you may hear twice, from the monitor and from the app's own locked-studio notice.

**Any other monitor** works the same way: fetch `/healthz` over HTTPS (the app speaks only TLS 1.3, as every current
monitor and `curl` do), accept the app's own certificate, and alert when
the answer isn't a 200 or doesn't contain `"locked":false`. From a scheduled job, for example:
`curl -fsk https://192.168.1.10:8780/healthz | grep -q '"locked":false' || curl -H "Authorization: Bearer <token>" -d "Studio down or locked" https://ntfy.example.com/<topic>`

A 403 means the app doesn't allow the monitor's address, or a name it doesn't know: see
[Reaching the app](where-it-runs.md#reaching-the-app).

## If you suspect a compromise
Signs: sign-in attempts you didn't make (you are told at sign-in), devices you don't recognize, settings you didn't
change (every change is in each client's History and in the audit log), or a "Sign-in codes" notice. That notice
means 10 or more wrong two-factor codes were typed in a day, and a code is only asked for after the right password:
treat the password as known to someone else. Your next sign-in asks for a new one before anything else; do that, then
work through the steps below. The count behind it is in `code-ceiling.json` in the data folder (times only, no
secrets). It survives a restart. Deleting it with the app stopped clears the waits and the request for a new password,
so do that only once you know the wrong codes were your own.
1. **Contain.** Stop the container, or take the machine off the network.
2. **Rotate the data key.** `docker compose run --rm lumenaureum python -m vault.cli rotate` (the app stopped): everything is
   re-encrypted under a new key; old copies of the keyring stop working.
3. **New password and recovery codes; sign out everywhere** (Settings > Security). Re-add two-factor in your
   authenticator app if the phone or its backup may be exposed.
4. **Replace the master key** if it may have been seen: `python -m vault.cli new-master` (asks for the old one). If
   the old one is lost instead, use Settings > Security > Replace a lost master key (see Security in the docs).
   Backups made before that still open only with the old key until they age out (the 30 most recent daily backups are kept).
   Then **rotate the data key again** (step 2): a replaced master key still opens the data key through every keyring
   from before, so until a rotation after the replacement, the old key plus an earlier backup opens your data today.
5. **Change the storage credentials** (SFTP key, S3 keys) at your provider, then enter the new ones in setup.
6. **Review** the history for changes you didn't make, and take down any gallery you didn't publish.
7. **Tell people if you have to.** If client information may have been seen by someone else, you may have legal duties
   to tell your clients (and in some places a regulator) within a set time. Check the rules where you work; a
   template is below.

### Template: telling a client
This template is one of the documents that come with Lumen Aureum: see the notice under
[Example documents](../README.md#example-documents).

> Dear [name], on [date] I learned that [what happened]. The information involved may include [what]. It did not
> include [what it did not]. I have [what you did]. You may want to [what they can do]. If you have questions,
> contact me at [contact]. I am sorry this happened.

## A privacy notice you can give clients (edit to fit)
This template is one of the documents that come with Lumen Aureum: see the notice under
[Example documents](../README.md#example-documents).

> **How I keep your information.** I keep your contact details, session details, agreements, and photos to do your
> session and deliver your photos. I keep them encrypted on equipment I own. No online service stores them. Your online
> gallery is encrypted; only the link in your letter, with the passphrase I give you, opens it, and it is removed [N]
> days after you first open it.
> I keep your original photo files for one year after delivery, then delete them; you can ask me to delete them
> sooner, in writing. I keep your client record for [N] years for my business records, then delete it. You can ask me
> what I hold about you, ask me to correct it, or ask me to delete it. I do not sell or share your information.
> [If provided to me, I may keep a photo of you on your client record so I recognize you when we meet. It stays
> encrypted on my own equipment and is never shown anywhere else.]
> Contact: [your details].

## Who can do what
Lumen Aureum has one owner account. Keep your master key, password manager, and recovery codes where someone you trust
could reach them if you can't (an executor, a business partner), with instructions; there is no other way in.
