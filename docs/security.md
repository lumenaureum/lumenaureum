# Security and privacy

Lumen Aureum holds names, addresses, children's details, payments, and photos. It is built so that losing the
machine, a disk, or a copy of its data folder exposes no client records.

## What is encrypted
Every kind of cryptography the app uses, where, and with which library, is listed in
[crypto-inventory.md](crypto-inventory.md). What we do about quantum computers is in
[Post-quantum readiness](#post-quantum-readiness).

| Data | Where | How |
|---|---|---|
| The database (every client, session, payment, note, and your crew list) | the app's data folder | SQLCipher: every page, plus its journal |
| Face photos of clients | the app's data folder | AES-256-GCM, each tied to its household |
| Storage settings (SFTP/S3 credentials) | the app's data folder | AES-256-GCM |
| Daily backups | the vault (and the second location) | `age`, to your master key |
| Uploaded photos (RAWs and edited exports), and equipment receipts | the photos folder, and one mirror copy on the backup location | The STREAM construction with AES-256-GCM in 1 MiB records, a random key per file kept in the database and sealed beside the photo to your master key with `age`; encrypted as each piece arrives, before anything is written; the mirror holds the same ciphertext. Specified in [photo-format.md](photo-format.md), with test vectors |
| Delivered sessions (RAWs and exports) | the vault | The same files, moved into the vault 7 days after the files are marked delivered (or when you seal it); the app then forgets their keys, so only the master key opens them |
| A sealed file session kept out of off-site backups (its choice, off unless turned on) | the photos folder, and backup locations on the studio's own server only (a folder or a mounted NAS); never an SFTP or S3 location | The same encryption as every uploaded photo (AES-256-GCM, its key record sealed with `age` to the master key); the photo files and key records simply never leave for an off-site location. The database backup, sealed to the master key, still holds the session's records and its photos' file keys |
| Client galleries | your web host | AES-256-GCM, each file bound to its name; decrypted in the browser. The key is in the link on the letter you mail, after the `#`, which browsers never send to a server (the app keeps a copy to rebuild the link) |

**Links in a sealed folder.** A sealed archive holds the files themselves, never links: a link keeps only where a file
was, and the folder is removed once it is sealed. A link to a file is sealed as that file. A link to a folder, or one
that leads nowhere, stops the seal before anything is removed, and the message names it (a backup's face photos folder
leaves such a link out instead, so the backup still happens). Opening an archive or a backup never creates a link that
leads outside the folder it opens into.

**Face photos** are the optional picture you can add on a client's page, so you recognize them when you meet. They
appear only inside the app (a client without one shows initials instead), never in a gallery or on the studio page,
and nothing in the app analyzes or recognizes faces.

One random **data key** encrypts everything in the data folder. It is never written down in the clear: the
`keyring.json` file holds it wrapped by your **password** and by your **master key** (both standard `age`, so the
stock `age` tool can recover it without this software). The keyring carries a check value, so a keyring edited
outside the app (for example, someone swapping in their own master key) is refused at the next sign-in. The check
cannot tell an older, genuine copy of the keyring from the current one: see "Rotating the data key".

## Signing in unlocks
After any restart the app holds no key: it is **locked**, and every page asks you to sign in. Your password unwraps
the data key; it stays in memory only after your two-factor code is accepted (a key waiting for the code is dropped
after five minutes, and at once whenever the password, the master key, or the recovery codes change, or you sign out
every other device, so a sign-in started before the change can't finish after it). Recovery codes stand in for the two-factor code only; they never unlock the data without your
password. `/healthz` reports `"locked": true` so a NAS can show it, and still answers healthy: a NAS that restarted a
locked studio would only lock it again, in a loop. `/healthz` needs no sign-in on purpose (the container's own probe
and your monitor ask it). It says whether the studio is locked and, when the database, the data or photos folder, or
background work is in trouble, which of those; never a path, an error, or anything about a client. A
failing check never makes the container unhealthy: the alert bell tells you instead.

**A wrong email answers like a wrong password, in the same time.** If the sign-in page checked the email by opening
the database, a right password with a wrong email would take measurably longer than a wrong password, and that
difference would tell someone guessing that the password was right. So the keyring also holds a keyed hash of the
owner's email (keyed by the data key, so it reveals nothing to anyone without it, and covered by the keyring's check
value, so editing or removing it is refused like any other change). The password unwraps the key, the email is
compared with that hash, and the database is never opened for a wrong email. A keyring from before 1.5.5 has no hash
yet: until the next sign-in that passes two-factor (or the master key) adds it, the app checks the email in the
database as it did before. Rotating the data key makes the hash again under the new key.

The app never unlocks itself. Earlier versions had an optional unattended unlock from a key
file on another volume; 1.5 removed it, so a restart always leaves the studio locked until you sign in.

**Idle sign-out.** A sign-in ends after a time with no tap and no page opened (8 hours by default; Settings, Security,
**Sign out when idle**, 1 to 72 hours). About 2 minutes before, a warning offers **Stay signed in**. Only a real tap
counts: a page's own background requests (status checks, refreshes) never keep a sign-in alive. What you typed and did
not save stays on the page, and the sign-in page says why you were signed out. Updating to a new version signs every
device out.

**Choose a long password.** The keyring's password wrap uses `age`'s passphrase mode (scrypt), which sets how slow
each guess is from the speed of the machine it runs on; on a slow NAS each guess is cheaper for an attacker who has a
copy of the keyring. The library the app uses has no setting for a minimum, and the app does not build its own
encryption to get one. A passphrase of several unrelated words is what protects it, so the app enforces a strong one
wherever a password is set (first setup, Settings > Security, and the forgotten-password page): at least 16
characters; not one of the 100,000 most used passwords (the UK NCSC's list, from Have I Been Pwned, bundled with the
app and never looked up online), nor one with numbers or symbols added before or after it, nor one that repeats
itself; and not containing your email name or your studio's name. Each form offers **Suggest a strong passphrase**:
six words drawn at random from the app's word list (about 60 bits; add words of your own for more). On the
forgotten-password page the recovery code and the master key are checked first, and a wrong one counts like a wrong
sign-in; only then are these rules checked, so they never tell someone without both whether a guess holds your email
name. At first setup the studio's name is usually not known yet (it is asked for next); the sign-in checks it instead.
At sign-in the database stays closed until the two-factor code is accepted, so the studio-name rule is checked right
after it (the password's letters wait in memory beside the data key until then, and go with it). An owner whose
password was set before these rules, or whose password holds the studio's name, is asked to set a new one at that
sign-in, before anything else.

The password wraps the data key with `age`, whose work factor follows the speed of the machine that set the password. A
slow machine gives it a lower one than the 18 the standard `age` tool uses. To strengthen such a wrap: stop the app,
copy `keyring.json` to a faster computer with Lumen Aureum's code, run `python -m vault.cli rewrap-password <path to the
copy>` there and enter your password, then put the copy back in the data folder and start the app. The password stays
the same. The command changes nothing when the faster computer is no faster, or when it is so much faster (more than 3
above the current work factor) that the slower machine might be unable to check the password: `age` refuses a work
factor more than 4 above the one it would choose itself. If that ever happens, the sign-in page says so, and Forgot your
password sets the password again.

**Forgot your password?** "Forgot your password?" on the sign-in page takes your master key plus a one-time code it
writes to `RECOVERY-CODE.txt` in your data folder (it lasts 15 minutes), and lets you set a new one. The master key
alone is not enough: whoever resets the password must also be able to open the data folder on the machine.
This signs you in without the two-factor code, on purpose. The master key plus the data folder already open
everything without signing in at all: the stock `age` tool unwraps the data key from `keyring.json` with the master
key, offline, and the data key opens the database and every file. A two-factor check on this page would stop no one
who holds both, and would only lock you out if you lost your phone along with your password. The master key opens
everything without the password or the two-factor code, which is why it lives on paper: keep it as carefully as the
data itself. It is not the top of a ladder, though: while signed in, the password plus one two-factor code or recovery
code is enough to ask for a new master key (see "Lost your master key?"), so guard those as closely. Such a key takes
effect only 48 hours later, and any signed-in device can cancel it until then.

**Lost your master key?** While you can still sign in, Settings > Security > **Replace a lost master key** makes a new
one. A lost key matters two ways. Without it, the next forgotten password or broken machine would be final, because
the master key is the one way back. And whoever finds it can open any backup made before the replacement, and with the
keyring inside one, your data as it is today, until you also rotate the data key (see below). The page asks for your password and a two-factor
code (or a recovery code), since the new key opens everything, then shows the new key the way first setup does: copy
it, print it, and paste or type the whole key back from your saved copy (one wrong character is refused). Nothing
changes until you do, and the key is never stored, logged, or shown again. Then the new key waits 48 hours (see "The 48-hour wait" below). When it takes effect, the data key in
`keyring.json` is wrapped to the new key (your password's wrap stays as it was),
each sealed session's key is replaced by a fresh one wrapped to the new key, the key kept beside each photo in the
photos folder is sealed again to the new key and copied over the one beside that photo's copy on the backup location
(so those copies open with the new key alone; one that can't be copied is copied again, photo and key, by the next
photo copy), a backup is made, every device is signed out (the one that asked for it too, so it signs in again under
the new key), every known browser is forgotten (see "Failed sign-ins") and Account activity records it. The key
files and the backup run as a background job, and its result is one plain line.

**The 48-hour wait.** Someone who learns your password and gets one code (a look over your shoulder, a family member
with your phone, a phished pair) could otherwise make a master key of their own in a minute. Every backup and sealed
session after that would be sealed to their key, a password change would not undo it, and nothing would tell you. So a
new master key asked for without the old one does not take effect for 48 hours:

- Only its public half waits, in the encrypted settings, with the time it was asked for and the time it takes effect.
  Both are kept in UTC, so changing the studio's time zone doesn't shorten or lengthen the 48 hours.
  The secret half was shown once and has left memory; nothing on disk can open anything with it.
- Until then the current key keeps working: backups, sealed sessions, and photo keys are still sealed to it, and it
  still opens the keyring.
- You'll see "A new master key takes effect on ..." in Settings > Security, in the alert bell, and on your Today page,
  with **Cancel the new master key**. Any signed-in device can cancel it, without the password, since canceling only
  keeps the key in use.
  Every sign-in says so too. When phone notices are set up, the phone gets "A new master key was asked for. It takes
  effect in 48 hours. If it wasn't you, sign in and cancel it in Settings, Security." (title "Studio master key"),
  once per request, in those words only. This one is always on, with no box to untick (Settings, Phone notices lists
  it, ticked and grayed out): it goes whenever a notice server is set up, so someone with your password and a code
  can't turn it off before asking. Removing or replacing the server doesn't stop it either: for 30 days the first
  server removed or replaced keeps getting this one notice, and nothing else, as well as any server set up now.
- A second request while one waits is refused, before a recovery code is used up; cancel the waiting one first. The
  first one keeps its time, so a request can't be swapped for another or pushed back quietly.
- The app checks at each sign-in, on page loads, and every few minutes. A restart during the wait changes nothing:
  the wait is in the database, and if its time passed while the app was locked, it takes effect at the next sign-in.
  A wait found more than a week past its time (for example in a database restored from a backup made during a wait
  that was later canceled) is dropped, not applied, and Account activity says so.
- The rotation ask (below) and the sign-in change notice come when the key takes effect, not when it is asked for.
- When it takes effect, every device is signed out, the one that asked for it too, and every known browser is
  forgotten. Whoever asked signs in again with the password and two-factor; someone who slipped in during the wait
  loses that sign-in.
- After it takes effect, every sign-in says "Master key replaced on <date>" for 30 days.

Giving the old key (below), or `python -m vault.cli new-master`, proves you hold the key in use, so it takes effect at
once and cancels any new key still waiting.

What was sealed with the lost key no longer opens for you: sessions and photos already moved into the vault, and every
backup made before the replacement. The app can't open them for you, because it never held the key. They still open
for whoever holds the lost key. Such a session says "Sealed with a master key that was replaced; it can't be opened" on its page instead of
offering a reprint, and a reprint of a session with some of each opens the rest and says how many it couldn't.

**Still have the old key?** Type it in **Old master key, if you have it** on the same form, and nothing stays closed
to you. It is checked first, against the keyring: a wrong one changes nothing (and
counts as a wrong guess, like a wrong password), and no recovery code is used up. Then every session key is opened with
the old key and wrapped to the new one (a key the old one doesn't open stops the whole change before anything is
written), so sealed sessions open with the new key; and the background job opens each key file in the vault sealed to
the old key (a sealed photo's key, the session key kept beside each archive) and seals it again to the new key, in
place; the second location takes the new copies at its next daily run. The old key is held in memory only, from the
form until that job ends, and never stored or logged. Backups made before the change are sealed whole to the old key
and are not re-made: they still open with the old key, so keep it until they age out (the 30 most recent daily
backups are kept), then destroy it. `python -m vault.cli new-master` does the same from the command line, without the
vault's key files.

**No photo is sealed to the replaced key.** The key file beside a photo moves to the new key in that background job,
which takes a while on a large photo store. A photo sealed into the vault before the job got to it would carry a key
file only the replaced key opens, and its key in the database is forgotten at that moment, so it would be lost. So
sealing always writes the photo's key file again, from the database, to the master key in use right then, just before
copying it; a seal waits (and is tried again later) while that job runs; one photo the job can't write doesn't stop
the others, and the job's result names it; and a second replacement while the job runs gets a job of its own, run
after the first.

A new master key shown for confirming, and the old key if it was typed, leave memory when the app locks and once
their ten minutes run out, whether or not the page is opened again.

**After replacing the master key, rotate the data key.** Replacing the master key wraps the same data key to the new
key; it does not change the data key. Every `keyring.json` from before the change, including the one inside each sealed
backup, still opens that data key with the old master key, and the data key opens the live database and photos,
clients added later included. So a replaced key stops opening anything new only once the data key is rotated. If the
old key may have been found or seen, stop the app and rotate (see "Rotating the data key" below, and "If you suspect a
compromise" in [operations.md](operations.md#if-you-suspect-a-compromise)). Replace the master key first, then rotate:
the rotation wraps the new data key to whichever master key is in use. Until a rotation runs, the alert bell and
Settings > Security say so, with the steps; the rotation clears it. Backups made before the rotation still open with
the old key, holding the data as it was then, until they age out.

**Quantum computers, and the master key's kind.** Everything the master key protects (the keyring's wrap of the
data key, the key beside each photo and its copies, the session keys, every backup) is sealed with standard `age` to
the master *public* key. Before 1.8 that was an X25519 key: a large enough quantum computer could open such a file,
including a copy someone saves today to open later. Since 1.8 every master key is the post-quantum kind: `age`'s
hybrid ML-KEM-768 + X25519 recipient (`age1pq1...`, secret `AGE-SECRET-KEY-PQ-1...`), which stays closed unless both
halves are broken. The photos themselves, the database, face photos and the password's wrap were already protected
with keys and passphrases alone (AES-256, scrypt), which quantum computers don't open; their algorithms are unchanged,
though the upgrade gives them new keys (below).

- A new studio gets the new kind at setup.
- An older studio **must** upgrade at its first sign-in after the update. The steps are in
  [operations.md](operations.md#the-master-key-upgrade-18).
  - The upgrade stands on a backup it has checked first; without one, nothing changes.
  - Until it is done, nothing new is sealed to the pre-1.8 key either (below), and the studio's pages lead to the
    upgrade. While it waits for a backup that checks out, only Backups, the backup location's settings, the upgrade
    page and signing out open; an upload or anything else that would seal is refused with "Finish the master key
    upgrade first". (Before 1.8.0's second review, a blocked upgrade left Lumen Aureum running as before, sealing new
    uploads and backups to the pre-1.8 key.)
  - Free space is checked before it starts and before each heavy stage, on every folder and backup location it writes
    a temporary copy to (S3 and SFTP servers that can't say are skipped): too little refuses up front, naming how much
    is needed and where, rather than stopping part way through a stage.
  - Each key record is opened with the new key before it replaces the old one, and everything is checked again at the end.
  - A crash part way continues from where it stopped, and every record opens with one of the two keys meanwhile.
  - Moving the key records rewrites no photo; replacing the data key (below) then encrypts each photo again, one at a
    time, each new copy checked against the original before it takes its place.
- **Nothing new is sealed to the old kind, before the upgrade or after.** The one module that seals (`agecrypt.py`)
  refuses an X25519 key whenever the studio has a keyring: its master key post-quantum, or still classic with the 1.8
  upgrade not done. A classic key can't replace a post-quantum one (Settings, the command line, an edited database).
  The keyring's check value covers its kind, so a keyring edited back fails at the next sign-in. And one file is never sealed to both kinds (it would be only as strong as its classic half).
- **A backup from before 1.8 restored after the upgrade** puts a classic keyring back. A mark beside the keyring
  (`pq-floor`, written when the key first went post-quantum, and by any restore made in the app) stays, so from that
  moment nothing new is sealed to the pre-1.8 key: uploads, backups, new session keys and key records are refused until
  the upgrade runs again at the next sign-in. The one exception is the backup the upgrade stands on, a copy of data
  whose only key is still the pre-1.8 one. No keyring ever holds a mix of the two kinds. Records already on the first
  post-quantum key (the vault's key files) stay as they are, and the upgrade says so: keep that key too.
- **Confirming the key was saved:** the key is shown once, with a QR code of it (high error correction, so a camera
  reads it back even from a creased or faded print), and you paste or type the whole key back from the copy you saved,
  not from the screen. It must match exactly: one wrong character is refused (only letter case and spaces around it
  are forgiven). The app keeps only a SHA-256 of the key for this check, never the key. This applies to first setup, a
  new master key, and the upgrade.
- **Nothing in the clear after a crash.** The upgrade never writes a key unencrypted: secret keys reach the age
  program through a pipe; key records are written encrypted, whole (temporary file, fsync, rename); a backup opened to
  check it holds only encrypted files, and any scratch folder a kill leaves behind is removed at the next run.
- **The data key is replaced as part of the upgrade**, and every earlier backup is sealed again to the new master key.
  A copy of an old backup someone saved before the upgrade holds only the old data key: it opens nothing in the studio
  as it is now (every photo has a new key, the database a new data key).
- **The vault moves too.** Each plain-folder session archive (`CRM_PHOTO_FOLDERS=1`) is sealed again to a new
  post-quantum session key, streamed, its new copy opened and compared with the original before it replaces it; when
  all of a session's archives are moved, the old session key is deleted from the database and from the key file
  beside each archive. Each photo sealed into the vault gets a new file key, rewritten, opened and compared, then
  swapped in with its new key file, so a key file or database backup from before the upgrade opens none of the
  current copies. Both happen on the vault and its second location, and continue from where they stopped after a
  crash. A session whose seal never finished before the update gets a post-quantum key pair and can be sealed again.
- **A stop part way through replacing a file loses nothing.** A checked new copy (a backup, a session archive, a vault
  photo or its key file) replaces its original only after its size and SHA-256 are recorded in the encrypted database.
  On a local folder and on an SFTP server that offers it, the copy is renamed over the original in one step; on S3,
  which has no rename, it is copied over. Either way the original is then read back whole from the storage location
  itself (not from anything kept here) and compared, and the copy beside it is removed only after that. After a crash
  or a kill, the next run reads each recorded file whole: one that doesn't match is put back from the copy beside it
  and checked again. A file is never judged done by its first bytes.
- **What stays on the old kind:**
  - copies the app can't reach: old versions your storage provider keeps on its own (S3 versioning), snapshots (on
    TrueNAS, ZFS snapshots keep every old block until they are deleted, and replication copies them on), old blocks an
    SSD or a copy-on-write filesystem hasn't reused yet, and any copy taken before the upgrade. Once you are satisfied
    with the upgrade, delete snapshots of your studio's data taken before it, here and anywhere they are replicated, so
    old copies are gone too;
  - backups, session archives and vault photos from before the upgrade when the old master key wasn't given (a
    notice asks for it, and typing it later moves them);
  - anything the upgrade named as missing, damaged, or sealed to an earlier post-quantum key: left exactly as it was;
  - a photo you chose to leave on its key because it couldn't be given a new one (named in the summary).
- The app uses the `age` program (v1.4.0; recovery needs age 1.3.0 or later) for the new kind. The image builds it
  from the age project's v1.4.0 source with the project's own release recipe and Go 1.27.5 (newer than the release used), so the program
  carries the Go standard library's security fixes that the official v1.4.0 download (built with Go 1.27.0) lacks.
  The recipe is reproducible: with Go 1.27.0 it gives the official programs byte for byte, so anyone can check the
  build. The programs are checked by SHA-256 at build and again before first use, and age gets your key through a
  pipe, never on a command line or on disk. Since 1.8.3 it also reads and writes the older kind (X25519), so one age
  implementation handles every key: two implementations means two sets of parsing code that could each have a flaw.
  Files made by every earlier release are kept as tests and must open. Only the password wrap stays on the pyrage
  library, because the age program reads a passphrase only from a terminal.

## Notices while locked
While the app is locked, backups and gallery checks wait, so a restart while you are away (a power cut, a NAS update)
can go unnoticed for days. The locked-studio notice sends a message to your phone when that happens. It is optional and off until you set it up in Settings,
Phone notices: the address of an ntfy server, a topic, and an access token if the server needs one. **Send a test
notice** checks it. Once ntfy is set up, **Studio locked after a restart** shows as a ticked box that stays on. The
first time Lumen Aureum restarts locked without it, the app suggests it once.

When Lumen Aureum starts locked, it sends a notice, then one a day until you sign in: "Your studio restarted and
has been locked since <day and time>. Backups and gallery closings are waiting until you sign in." The notice never
carries a link, a client's name, a count, an amount, or anything else from your data. Sign in from the app's own
address as usual. It goes over HTTPS only. A notice that fails is written to the app's log and tried again an hour
later at the soonest. A restart while the studio is still locked keeps the time it first locked and sends nothing
more than the one a day. When you sign in after 15 minutes or more locked, you're told once since when the studio was
locked; the backups and gallery closings that waited catch up then.

## The studio inbox notice
Beside **Studio locked after a restart**, **Something new in the studio inbox** is a second, optional notice through
the same ntfy server and topic. It is off until you tick it. When it is on, the app sends a notice when a new website
inquiry, a client's picks, or a print order comes in. The notice says only "Something new came in. Sign in to your
studio to see it." It never says what came in or how many, and never carries a name, an email address, a session
title, an ID, an amount, a date, or a link, because anyone who knows the topic can read it, and anyone near your phone
can read its lock screen.

What comes in together is one notice, and there is at most one every 30 minutes; the next one carries everything that
came in meanwhile. Spam and form posts the app throws away never set it off. What is waiting to be told is kept in
the encrypted settings, so a restart neither loses nor repeats them, and turning the notice off or on starts afresh. It
runs only while the studio is unlocked: while it is locked, the app can't read its settings, and the locked-studio
notice covers that time. A notice that fails is written to the app's log and tried again ten minutes later at the
soonest; counting never holds up or breaks taking in the inquiry, picks, or order. The audit log records only that the
notice was turned on or off.

**A backup failed or is late** is a third optional box, off until you tick it. It sends "The last backup failed" or
"No backup has been made in over a day", with nothing else: never the error message, a folder, or a server. It is
sent when backups go wrong, then at most once a day while they stay that way; once a backup works again, the next
problem is told at once. Like the inbox notice, it runs only while the studio is unlocked.

Five more boxes work the same way, each with its own title so you can tell them apart on your phone. The first four
are off until you tick them; the last one, sign-in changes, is on until you untick it, from the moment a notice server
is set up (an install that turned it off keeps it off). What each one sends is the whole message; nothing from your data is ever added to it:

- **Storage running low** ("Studio storage"): the disk that holds the studio's data or photos has less than 10%
  free. Never a folder, a disk name, or how much is used. At most once a day while it lasts.
- **A gallery closes tomorrow** ("Gallery closing"): "One or more galleries close tomorrow." Never how many, which
  gallery or whose. Once a day, between 9 in the morning, and 9 at night, never at midnight.
- **An update was installed** ("Studio updated"): the studio was updated to a new version. Not the version number:
  the topic is readable by anyone who knows it, and a version tells a stranger which known weaknesses to try. You'll see
  which version and what changed on your Today page and in About. Ticking the box after an update doesn't send a notice
  for that update.
- **A gallery page on your web host changed** ("Gallery page changed"): the served-page check found a gallery's page or
  scripts on the web host differ from what the app put there, at two checks in a row. Never how many or which.
  You'll see which on your Today page and in the gallery's panel, with Take down now. At most once a day while it lasts,
  and at once when
  another gallery is found.
- **Your password, master key, or recovery codes changed** ("Studio sign-in changed"): "A way into your studio was
  changed. If it wasn't you, sign in and look at Account activity." Sent when the password is changed (in Settings, or
  with the master key after a forgotten password), the master key is replaced, or new recovery codes are made. Never
  which one, when or from where: someone who has just taken over the account learns nothing from your lock screen, and
  you learn to look. The change is noted in the same step that makes it and told by the next minute's check, once per
  change. The app has no other way to change two-factor than new recovery codes; signing in with a recovery code is not
  a change. Someone with your password and a code could turn the box off first: the audit log records that, and the
  change itself. A change made before a notice server is set up is never told later, and stopping the notices forgets
  the last change. A new master key asked for without the old one is told when it is asked for by its own notice
  ("Studio master key", see "The 48-hour wait"), and by this one when it takes effect.

**A new master key was asked for** ("Studio master key") is not one of the boxes: like the locked-studio notice it is
always on, with no way to turn it off, whenever a notice server is set up, and for 30 days it also goes to the first
server removed or replaced. See "The 48-hour wait".

Each one's last notice is kept in the encrypted settings, so a restart doesn't repeat it, and turning a box off or on
starts afresh. One notice that fails, or a check behind it that fails, is written to the app's log and never stops
the others, the backups, the gallery checks, or anything else the studio is doing. The audit log records only that a
notice was turned on or off.

The app has no key while it is locked, so it can't read the server address, topic, and token from the encrypted
database. It keeps a copy of them, with the studio's time zone, in a small plain file in the data folder,
`ntfy.json`, and anyone who can read the data folder can read them. Use a topic nobody could guess, and an access
token where the server takes one.

Use a private ntfy server: one you run yourself (it is also in the TrueNAS app catalog) or one you trust, with a
private topic and a token. On the public server, ntfy.sh, a topic is open to anyone who learns or guesses its name, and
the notices pass through a service you don't control. Settings, Phone notices says so beside a saved ntfy.sh address.
The notices are written so that even a stranger reading them learns little: no counts, names, amounts, dates, or links,
only that something of a kind happened. With your own server, your phone must be able to reach it when you are away
from home, over a VPN for example, or notices arrive only at home.

## What is not encrypted by the app
- **The copy on your own computer.** Photos are uploaded into the app and sealed on arrival; a download (to edit again)
  is decrypted as it is sent. The files on the computer you edit on, and your memory cards, are yours to look after.
- **Plain photo folders, if you turn them on.** `CRM_PHOTO_FOLDERS=1` lets you pick RAW and export folders on a share
  instead of uploading. Those files are ordinary files, readable by anyone who can open the share; uploading is the
  safer way.
- **A reprint copy** opened from the vault is plain for the 7 days it exists, then removed.
- **A download gallery's Download all zip while it is built.** The full-size zip is written plain beside the gallery
  build, sealed in pieces, and removed as soon as the build ends. A build stopped partway (a crash, a power cut) can
  leave it behind; the app removes any such leftover, and any half-built gallery folder, at the next unlock, before a
  build can start.
- **The studio page's builds.** Preview, and Upload, build the site as plain files in `data/site/` (pages, and photos
  at web size with their copyright mark, as they appear online). The preview stays until the next upload, a take-down,
  or the app locking or restarting; an upload's build stays only until it has gone up (or, while it is on hold, until
  the app locks). Thumbnails on the Studio page are kept in memory only, and cleared on lock.
- **PDFs** you open in the browser (quotes, agreements, letters) may be kept by the browser in its cache or
  Downloads. Delete downloads you don't need; on a laptop, use full-disk encryption.
- **A secret typed on a setup step that was refused** (a storage password or key) waits in the app's memory, never
  on disk or in the page, so the retry needn't ask for it again. It is gone after 15 minutes, once the retry uses it,
  or when the app locks or restarts, whichever comes first.
- **Memory.** While unlocked, the data key is in the app's memory. A swap or hibernation file can hold memory on disk;
  use encrypted swap, or run on a machine that doesn't hibernate. The app never writes its memory to disk itself: core
  dumps are off (the process is marked not dumpable and its core file size is 0, and `compose.yaml` sets the same), so
  a crash leaves no copy of a key or of client data on the machine's disk.
- **The ntfy settings** (server, topic, access token, time zone), in `ntfy.json` in the data folder, so the locked
  studio can send its notice, and `lock-state.json` beside it: when the studio locked and when the last notice went,
  times only. See [Notices while locked](#notices-while-locked).
- **Added plugins' files that are not code** (pictures, styles, browser scripts, data tables), while the studio is
  unlocked and only for a plugin that is on: written at sign-in to a folder only the running app can read, in memory
  where the system offers it (`/dev/shm`), and removed when the app stops. Their code is never on disk in the clear;
  it stays in the encrypted database. They hold nothing of yours. See [Plugins](#plugins).
- **Kept copies of web host files.** When the studio page replaces files of yours on the web host (Replace these
  files), a copy of each old file is kept in `data/site-kept/` as it was on the host, so it can be put back. They are
  the public files of your website.
- **A running, unlocked machine** that is taken while on is protected only by the network allow-list and sign-in.

**What others can still see.** Encryption keeps the content private; some facts around it stay visible:
- **Your working schedule, to an outside calendar service.** Sending sessions to Google, Outlook or another calendar
  service shows each only as "Session", with its day, start time and length, but that service still sees when you
  work. The calendar link, kept on your own network, doesn't involve any outside service.
- **Ordinary traces on a client's computer.** Opening a gallery or a sealed file leaves what any web page or download
  leaves: the browser's history, the computer's list of recent files, and the mark the system puts on a file
  downloaded from the internet. Lumen Aureum can't remove those from someone else's computer.
- **Which web host a client visits, to their network.** A network operator (a workplace, a hotel, an internet
  provider) can see that a client connected to your web host's address, though not what they looked at: everything
  on it is encrypted, and the connection is HTTPS.
- **Visits, in your web host's own logs.** Like any web server, your web host's ordinary access logs record each
  visitor's IP address, the time, and the files fetched (their names and sizes, never their content, which is
  encrypted). That covers gallery visits and collecting sealed files alike, and those logs are kept by the host, outside
  Lumen Aureum's control.
- **Photos a client has saved, to their own cloud.** Once a client saves their photos, their own phone or computer may
  upload them automatically to iCloud Photos, Google Photos or OneDrive, outside the photographer's control.
  Lumen Aureum's protection ends where the client's own copy begins. Every sealed file letter tells the client so in
  one plain sentence.
- **Camera details in your own JPEG files.** A download gallery normally delivers photos made again from their
  pixels, with no location and no camera details. When you deliver your own JPEG files instead (Settings, Branding,
  Delivered photos; a sealed card; a sealed file at Full size), the picture is untouched and the camera, lens, exposure
  and date stay, but the camera's and lens's serial numbers, the owner's name and the maker's notes are taken out, and
  so is the GPS position unless you tick **Keep photo location (GPS)** (off by default). Galleries online whose photos
  still carry location or serial numbers (your own files, delivered before 1.8) are listed on your Today page with
  Rebuild.
- **Your studio's name in delivered photos.** Each delivered photo names your studio as its creator (and carries your
  copyright notice when you keep the copyright), so a photo that is passed around still says where it came from. That
  is intended.

**Running the studio safely.** Run Lumen Aureum on a computer or server set aside for it, and keep that system up to
date. Only install plugins you trust: a plugin runs with the same full access to your studio as the app itself.

Galleries on a web host that runs PHP expire by themselves: the gallery page fetches every encrypted file through a
small gate script that refuses once the window is over (or if its window file is missing). The host keeps only a hash
of the key proof, never the proof or the key. Galleries on a host with PHP turned off, and galleries still on S3
storage from before 1.9, are removed by the app, which needs to be unlocked to do it. The app also removes every gallery on its first check after the window ends, on any host.
Outside the encrypted files, a gallery's host holds only its dates and your studio email: the gate gives the email to
a visitor once the gallery has closed, and the page left at an expired gallery's link shows your studio name and email.
The client's name and the photos are never on it.

**A client closing their gallery** (1.8, on a web host that runs PHP) sends a request sealed in the browser under the
gallery's key and bound to the gallery, like picks, 1024 bytes at most, through the same key proof and guess limit as
picks. Someone without the link can't send one. The host closes the gallery at once on the key proof alone, but the app
takes it down only when the sealed request opens with the gallery's key; one that doesn't is removed and the gallery
opens again, with a History entry. The request names the gallery's generation (a random value in its window file, which
changes whenever the gallery goes back online), so a close sent before you reopened it, or sent again later, never
closes it again. Closing only takes the copy on the web host down: the photos and the build in the app are kept. The
closed state is kept in a file that begins with a PHP exit line, like the gallery's other state.

**Adopting a gallery already online** reads it with the key in the link you paste, and writes nothing on the host. It
is refused unless the gallery's folder is on the web host in your settings, the app can write there with its own
credentials (it writes and removes a small test file in that folder), and the key opens the gallery's manifest.
Bringing it up to date rebuilds it at the same link only after the old gallery has been read in full.

**Gallery folders this studio doesn't know.** Once after an update, the app looks through the web host in use for
gallery folders no record here names, and offers them on Move galleries. Such a folder may be a live gallery whose
clients still use its link: one made by another install, or after the backup this database was restored from. So a
folder counts only when it holds a sealed manifest and a gallery page made for that very folder (a website's folder is
never listed), Adopt a gallery already online is shown before Remove, and the app never removes one on its own. If this
database had never put a gallery on that web host when it looked (a fresh install, or an older backup restored), the
app does not offer removal at all, and refuses it if asked. A folder named in the link ID form every gallery has had since
1.4 is never offered for removal on any database, and the app refuses to remove it even when asked: a real leftover of
a move carries an ID from before 1.4, and a restored backup that did use the host knows nothing of the galleries made
after it. Such a folder can be adopted with the link its client received; removing it by hand on the host is the
owner's choice.

Deleting a session or client takes its gallery down from the host in use (the delete stops if that fails) and from any
earlier web host that still holds a copy. A copy that can't be removed then (the host can't be reached) is kept in
a list of gallery folders still to come down, tried again by the regular check (an unreachable host once a day) and by
Take the old copies down; it is noted on your Today page until it is down. While a delete runs, the session's gallery
can't be put
back online, uploaded, or rebuilt, and the delete checks once more, just before the records go, that it is down.

What a gallery link can and can't protect:
- **The link is the key, and a gallery has a passphrase unless you turned that off.** Every gallery asks for a
  passphrase, except those of a kind of session you set to open with the link alone: anyone who has such a link can
  open the gallery. The app always makes the passphrase: five words drawn at random (Python's `secrets`) from a public list of 1,054, about 50 bits.
  Nobody types their own, so there are no short or guessable ones; New passphrase draws another until one reads well,
  and only before the gallery first goes online (after that, the link and letter already sent must keep opening it).
  The gallery key is PBKDF2-SHA256 of the passphrase, salted with the link's 32-byte secret and the gallery's ID, at
  600,000 rounds, fixed (changing the rounds would break every link). So the link alone opens nothing, and the
  passphrase alone opens nothing. The passphrase is never printed on the QR letter and never put in the email that
  carries the link.
  **What protects a leaked link is the passphrase's strength, on every host.** Someone holding only the link can
  guess passphrases offline once they have a sealed file to test against, or online by deriving each guess's file
  names. Each guess costs the full 600,000 rounds; 2^50 guesses at that cost is far beyond what any attacker would
  spend on a photo gallery. The files a guess could be tested against (the manifest, the print offer, the client's
  picks, and draft) are kept on the web host under names made from the key, so someone holding only the link can't
  even find them by name, on any web server.
  **Where PHP runs, the gate adds a speed bump on top.** The gate refuses those files to anyone who can't prove they
  hold the key; each guess is one request through it, and after 10 wrong guesses in an hour at one gallery, every
  request must carry a small proof of work (about a second in a browser, once an hour), so guessing gets slower and
  nobody is ever locked out, whoever else shares their address.
  **Where no gate runs, there is no guess limit.** On a host with PHP turned off, on galleries still on S3 storage from
  before 1.9, and on a host whose web server hands gallery files out without asking for the key (Setup's host check tests a real gallery for this), nothing
  counts or slows wrong guesses. Galleries go there anyway: the generated passphrase under PBKDF2's 600,000 rounds is
  what protects a leaked link, and Setup says that such a host doesn't limit guesses. Before 1.7 the app
  refused passphrase galleries on these hosts and let the owner turn passphrases off there instead; with a generated
  50-bit passphrase that trade no longer makes sense, so both are gone.
  **Galleries from before 1.7.** A gallery online at the update with no passphrase, or one that is not five words from
  today's list (typed by hand, or made by the old 64-word generator, about 30 bits), is flagged. It stays online and
  keeps working as it is, with no deadline and nothing taken down; it is on your Today page as "Give <client>'s gallery
  a new passphrase" until it has one, and meanwhile it can't be updated, extended (or given a later closing day), moved,
  or
  put back online. Give it a new passphrase draws one (with New passphrase to draw again), builds the gallery again
  with it at the same link, updates the copy online, and then drafts an email to the client with the new passphrase
  and without the link (the client opens it from the link they already have; a link sent before the gallery had a
  passphrase lacks the flag that says one is asked, so the page asks for it once the link's key alone doesn't open
  the gallery). The app never sends that email itself.
- **The host serves the page.** A web host that turns hostile (or is broken into) could change the gallery page so
  that it sends the key somewhere when a client opens it. No web page can fully prevent that, whoever serves it: it
  is a limit of encryption delivered by a web page, not something a setting or a choice of host protects against.
  What the app does: about once an hour, at the regular gallery check, it fetches each online gallery's page from its
  public address and reads the page and the gallery's scripts back from the host, and compares every byte with what it
  put there. A difference seen at two checks in a row shows on your Today page and in the Gallery block on the client
  page, with Take down now
  and Put the published page back. This finds a change after it happens; it can't stop a client opening a changed
  page before the next check.
- **Expiry needs the host's help.** The window is kept in two small files on the host (the first-visit stamp and the
  limits file). A host that alters them can keep a gallery up longer, and one that hands out gallery files without the
  gate doesn't close a gallery by itself; the app still removes it on its next check.
  Nothing a visitor writes to the gallery folder (picks, a draft) can stop that check. The first-visit stamp is never
  trusted to start the photo deletion clock: delivery is recorded on the host's day only when that day falls after
  the gallery went up and within two days of the check that saw it, and otherwise on the day the app saw it, with a
  History entry. A one-time download's end time from the host is believed only between the day it was put back and now.
- **Known limits on the web host (by design).** Wrong key proofs are counted for the gallery as a whole, so anyone who
  has a gallery's address (not its key) can send wrong proofs and make real visitors do the proof of work (16 to 20
  bits, about a second in a browser, once an hour) for that hour. It slows them, never locks them out, and reveals
  nothing. The proof of work only slows guessing: it is cheap on purpose-built hardware, so a passphrase's
  strength still rests on its own 600,000 rounds. On a web server that ignores `.htaccess`, a gallery's expiry is
  advisory between the app's checks: someone holding the link can fetch its sealed files by name after its last day
  until the app's next check takes the folder down. Neither limit lets someone without the key read anything.
- **A link holder speaks for the client.** Anyone the link reaches can send picks from a device of their own. The app
  never decides between devices: a "don't show" from any device stands, and where one device said don't show and
  another picked the same photo, the client page (Picks by device) and History flag the photo with what each device
  said, so you can ask the client which they mean. A gallery keeps at most 64 picks and draft files. Ignore this device
  stops a device's picks counting and removes its files from the web host at the next check, which frees their places;
  the photos it said not to show stay listed beside it, and in History, so ignoring one never hides a no.
- **What was downloaded stays downloaded.** A client who saved photos while the gallery was open keeps them.

### What is sealed, and how
Everything a gallery sends back to the app, and everything a visitor writes in the studio page's form, is sealed in
the browser in one shared format, LAS2 from 1.8 (LAS1 before; [Sealed formats](sealed-format.md)), before it leaves the device. The host
keeps it as a `.las` file it can't open, and checks only its shape. Each gallery is a link: its folder on the web host
is named by its link ID (`g-` and 23 random characters), and its link key (the part of the client's link after "#")
is its own, made at random for it alone.

| Item | Sealed by | File on the host | Who can open it |
|---|---|---|---|
| The client's picks | the gallery page, on Send my picks | `<link ID>/picks-<device>.las` (`picks.las` from a page before 1.6) | the app, and the device that sent them (to show what was really sent) |
| The picks still being made | the gallery page, a moment after each change | `<link ID>/draft-<device>.las` (`draft.las` from a page before 1.6) | the app, and the device that made them |
| A studio page inquiry | the visitor's browser | `inquiries/<sender>-<content>.las` | only the app |

Picks and drafts are sealed under a key derived (HKDF-SHA384; HKDF-SHA256 in LAS1) from the link key for that one purpose and that one
link (its kind included), so a draft can't be passed off as sent picks, and one gallery's picks can't be passed off as
another's. Every item carries its own item ID: the app takes each in once, and an older one a host hands back never
replaces a newer one.

Each device keeps its own picks and draft, so two people picking on two devices (a couple) never overwrite each other.
`<device>` is 16 random hex characters the browser chose the first time it saved a pick there; it says nothing about
who is picking, and it is also sealed inside the item. The app opens every picks file in the folder with the gallery's
key, takes one only when it sits under exactly the name its sealed device ID gives, and puts them together: every
photo anyone picked, and a Please don't show from anyone wins over a portfolio suggestion.
A device new to the gallery (another phone, or the same one after a move to a new address) shows what everyone picked
so far: it reads every device's file through the gate with the key proof, the same files the app reads, and keeps only
the photos this gallery shows. It writes nothing of its own until the client changes or sends a pick; from then on its
file names the item IDs it started from (`rp`), and the app sets those older files aside, so what the client took off
stays off. Nothing marks which pick came from which device.
Inquiries are sealed to the studio's public key with a one-time key (ECDH P-384, HKDF-SHA384, AES-256-GCM; P-256 and
HKDF-SHA256 before 1.8), and carry the studio key's ID, so the key can be changed later without losing an inquiry on its way. Every envelope's header is
authenticated in full; the host's address is in none of them, so a gallery moved to another host keeps working.

The link files (`manifest.bin`, and the photo and Download all files with random names) are not envelopes: each is a
12-byte nonce, then AES-256-GCM under the link key, with the file's own name as associated data, so the host can't
serve one file in place of another. Anyone with the link (and the word, if set) can open them; nobody else.

On the web host, `manifest.bin`, `offer.bin` and the picks and drafts are kept under names made from the key
proof: the first 24 hex characters of SHA-256("lumen-aureum file name", 0, the plain name, 0, the proof), with the
same extension. The gate and `picks.php` work the name out from the proof a visitor sends; the page does too, where no
gate runs. The photo and Download all files already have random names that only the sealed manifest lists. So none of
a gallery's sealed files sits at a name anyone can guess. (Below, each is called by its plain name.)

Galleries online before 1.4 had shorter folder names and sealed picks in an earlier form. The 1.4 update moves every
gallery to its link ID and carries every pick, draft, and order sent before over once (see
[Operations](operations.md#the-14-update)); the old folder keeps only a page that sends the browser on to the new one.
1.4 reads only the new form.

### The PHP files on a web host
Each gallery folder holds a few small PHP files beside the encrypted photos. Every file that keeps the gallery's state
begins with a PHP exit line (`<?php exit; ?>`), so on a host that runs PHP, fetching it shows nothing, whatever web
server the host runs; nothing in the folder depends on `.htaccess` to stay private. Every script answers with an
`X-Host-Scripts` header naming its set (1.5.0), on every answer, so the app can tell the scripts it put there are the
ones running. What each does:

| File | What it does |
|---|---|
| `limits.php` | The gallery's window: how many days after the first visit (whole days, counted in your time zone, which it names), its last day once the app knows it, and the date it closes if nobody opens it (with the exact instant that day ends in your time zone, written again when the time zone changes). The app writes it at upload and on every change. After Move galleries, the copy left on the earlier host is marked moved (with your email, which earlier copies didn't carry), and a page built before 1.3 there is replaced with this version's, which reads the same files and tells the client the gallery moved. It also says whether the gallery has a passphrase, and whether the host sits behind a proxy or CDN. Galleries from before 1.4 had it as `limits.txt`; the 1.4 update moves it. |
| `seen-key.php` | The SHA-256 of the key proof (the proof is the first 32 hex characters of the SHA-256 of the link key). It starts with `<?php exit; ?>`, so fetching it shows nothing. |
| `seen.php` | Records the first visit in `seen-at.php` (before 1.4, `seen.txt`), once, and only for a visitor who sends the key proof. A stamp left empty is replaced. |
| `gate.php` | Serves the encrypted photo files, `manifest.bin`, `offer.bin` and the client's picks and drafts (each device's own, and `picks.las` and `draft.las` from before 1.6), and only while the window is open. A missing or unreadable `limits.php` counts as closed. It asks for the key proof for every file, and finds the sealed files by the names the proof gives. A one-time download's list and end go in `once.php` and `done.php`. It never serves anything else. |
| `picks.php` | Saves the client's picks or the picks still being made, each device's under its own name (`picks-<device>.las`, `draft-<device>.las`; a page before 1.6 writes `picks.las` and `draft.las`). It takes one form field holding a sealed envelope (LAS2 only from the 1.8.0 scripts: a LAS1 one is refused; purpose picks or draft, bound to this gallery's folder name, its link ID), up to 256 KB, that doesn't look like readable text, from a visitor who sends the key proof, and only while the window is open, under the name the proof gives. Wrong proofs count toward the same limit as the gate's. A gallery holds at most 64 picks and draft files: past that a new device is refused (a device already there still saves), so whoever holds the link can't fill your web host with a new 256 KB file for every made-up device; the app reads and keeps no more than 64 either, whatever the host holds. On a copy marked moved it saves nothing and answers with your email. |
| `orders.php` | Keeps a print order sent from a gallery that offers prints, as `orders/<hash>.las`, for the app to collect. It takes one sealed envelope (LAS2 only from the 1.8.0 scripts: a LAS1 one is refused; purpose print-order: sealed to your studio key with the link key mixed in, bound to this gallery's folder name and the studio key's ID, at most 64 KB and padded to one of five sizes), with the key proof, a proof of work, and only while the window is open, more than 24 hours before the gallery closes, and prints are on (`offer-kid.php` is there). 5 orders an hour and 10 waiting from one sender (behind a proxy or CDN, where every client seems to share an address, only the gallery's own limits), 100 files and 6.5 MB waiting in all. Past the hourly limit it answers with Retry-After (when the oldest of the five is an hour old), so the gallery page tells the client when to try again. It never reads, lists, or serves an order, and `orders/` holds an empty `index.html`, so a web server that lists folders shows nothing there. |
| `offer.bin` | The print offer: your price list (prices only, never your cost), the shipping lines, your email, and the studio's public key, sealed under the link key like `manifest.bin`, so the host can't swap the key the page seals to. Only on a gallery that offers prints. |
| `offer-kid.php` | The studio key's ID `orders.php` checks. It starts with `<?php exit; ?>`, so fetching it shows nothing. |
| `sealed.php` | The shape check `picks.php` and `inquiry.php` use (the sealed format's checks, steps 1 to 15). It holds no key and opens nothing; fetched on its own it prints nothing. |
| `tries.php` | Written by the gate, `picks.php` and `orders.php`: the times of recent wrong key proofs at this gallery (no address, not even hashed). It starts with `<?php exit; ?>`, so fetching it shows nothing. |
| `.htaccess` | For web servers that read it (Apache): the same files refused once more, the `orders/` folder refused, and every photo file sent through `gate.php`, so a gallery also closes on time when a file is fetched by its name. Nothing a client needs kept private depends on it. |

How the gate answers:
- A request with no key proof is refused at once.
- A right key proof is never refused because of what anyone else sent: no address is ever locked out.
- A wrong key proof is refused at once. In a gallery with a passphrase it is counted, for the gallery as a whole: after
  10 wrong proofs in an hour, every request must carry a proof of work (`SHA-256(SHA-256("lumen-aureum gate work", 0,
  proof, 0, hour) . w)` starting with 16 zero bits, one more for each doubling of the wrong proofs, at most 20). The
  gate answers 429 with the number of bits, the page works it out (about a second, once an hour) and asks again. So
  each guess at a passphrase costs work on top of the passphrase's own 600,000 rounds, and a client sharing an address
  with someone guessing (an office network, a phone carrier, a proxy or CDN in front of the host) still gets in.
  Nothing waits on the host, so a script sending wrong proofs can't tie up its PHP workers. A gallery without a
  passphrase counts nothing: its proof can't be guessed.
- The gallery page reads its own device's picks (or `picks.las` from before 1.6) through the gate, with the proof, to
  check what was really sent. The app reads them over the upload connection, not through the gate. With `manifest.bin`, and only for a visitor who sent the right
  proof, the gate says whether `draft.las` and `picks.las` are there, so the page asks only for the ones that are,
  and lists the web host names of every device's picks and drafts (names made from the key proof, nothing about who
  or which device; the files stay sealed under the gallery key), so a device new to the gallery starts from what
  everyone picked so far. Only a visitor with the right proof gets the list or any of the files.

**On any web server.** None of this depends on how the web host is set up. The sealed files sit under names only the
key gives, the state files print nothing, and the folders a client's things wait in hold an empty `index.html`. What a
web server that ignores `.htaccess` (nginx with PHP-FPM, LiteSpeed without rewrite support, `AllowOverride None`)
changes is only this: someone who has a gallery's link could fetch its files by their names without going through the
gate, so the gate can't close the gallery on its last day by itself (the app takes it down at its next check), and
could try passphrases without the gate's proof of work. So Setup's host check fetches a real gallery's manifest by its
name without the proof: on a host that hands it out, Setup says so (and you're told, if it starts later):
galleries there don't close by themselves, and nothing there limits guesses at a passphrase. Galleries still go there,
as to a host with PHP turned off: since 1.7 every passphrase is five words the app made, and its strength under 600,000 rounds of PBKDF2, not
the gate, is what protects someone's leaked link. The 1.4 update and every
later gallery update move each gallery's files to these names, and the refit's first check of each host tries it the
same way.
The app puts an empty `index.html` and an `.htaccess` (`Options -Indexes`, and no file whose name starts with a dot is
served) into the galleries folder itself, never overwriting one already there (the one earlier releases wrote is
brought up to date), and the host check reports when the folder still lists its galleries. On a web server at home,
the galleries folder lets the web server's own user pass through it but not list it (0711), and its `.vault-root`
marker is readable by the app's user alone, so no web server hands it out even without `.htaccess`. A studio set up
before gets both at its next host check.

### The sealed card
A session delivered on a "Sealed card (SD or USB)" gets its download gallery written onto the card (or into a zip to
copy onto it), with no web host. The threat is a card that goes astray: in the mail, left in a car, handed to the
wrong person. So the card holds only the page, a plain "Read me" and the sealed files under random names, sealed the
same way as an online gallery. The key is never written to the card: it comes from a 27-character code printed only in
the card letter (128 random bits, with a check character so a typo is told apart from a wrong code). Without the
letter, a lost card is only sealed bytes; that is why the letter says to keep it apart from the card. The page opens
from the card in a desktop browser; it reads nothing from any network and runs under the same strict policy as an
online gallery. The app keeps the code in its own encrypted database, so it can print the letter again. A zip made
for copying is removed from the app's folder once it has been saved.

### Print orders
Print orders are sealed in the client's browser so that only your Lumen Aureum can open them; your web host holds
them only as unreadable files until the app collects them. When you prepare an order for the lab, the app cuts the
print files at home and hands them straight to your browser as a download, with an order sheet; nothing readable is
saved on your NAS or put on your web host. What you save on your own computer, and what you send to your lab, is
yours to look after, under your lab's own terms.

- **Prints from a proofing gallery.** A gallery that offers prints from its proofs puts only the proofs on your web
  host, as any proofing gallery does. The threat it answers: a print store whose visitors could save every full-size
  file would give away what it sells. Each full-size file is sealed under the gallery key in the gallery's folder on
  the NAS and is never uploaded; the app opens it, in memory, only to prepare an order for the lab.
- **Who can open an order.** Only the app: it is sealed to your studio key (the same key as the studio page's
  inquiries; the app keeps the private half only in its encrypted database, unless you write it out yourself). The link key is mixed in, so only someone
  holding the gallery link could have made it: the host, which knows the public key, can't invent an order. Nobody
  can read one back from the host, the client's own browser included; the client gets the details from you.
- **How long a ship-to is kept in full.** Only two kinds of address are ever reduced: an address a client sent prints
  to for someone else ("ship to someone else"), and the address on a guest order whose orderer was never accepted as a
  client. Each is kept in full until one year after its order closed (closed, canceled, or expired), then reduced to
  city, state, and ZIP (the daily rules do it, and it's recorded in History). A client's own address is never reduced: that
  includes an orderer matched to a client by email, added to the client's family, or made a client of their own from
  the review list. Issued invoices are never changed: they keep the address they were issued with.
- **What an order does not prove** is who typed it. Links get forwarded, and anyone holding the link can order in any
  name, to any address. An order is a request to you, not an instruction: it is reviewed and invoiced to whoever
  ordered, and nothing goes to a lab before it is paid in full (unless you choose Order before payment for that
  order). Someone not already your client lands on a review list; the app never makes a client by itself.
- **What the host can do** is withhold an order, or send it again (the app records every order id it ever took in and
  ignores a repeat). The padding hides an order's size.
- **Collection before deletion.** No path removes a gallery folder from a host (going dark, a take-down, an update, a
  move, taking old copies down) before every order waiting there, and the picks and draft, have been collected on the
  same connection. If that fails, nothing is deleted and it is tried again. Forgetting a host as gone for good warns
  that orders not yet collected there may be lost.
- **The client's browser keeps** only the order being put together (photos, sizes, quantities, crops: no names, no
  address, no prices) and, after sending, a small marker per order (date, number of prints, total), sealed like the
  picks (below).

**What the client's browser keeps is sealed.** The gallery page keeps the client's picks, notes included, the print
cart and order markers, and the gallery's colors in the browser's storage, so they survive a reload. Each is sealed
(AES-256-GCM) under a key derived (HKDF-SHA256, "lumen-aureum local storage") from the gallery key, which comes from
the link (and the passphrase) on every visit and is never stored; each entry's name is itself a keyed hash, so nothing
there says which galleries the browser opened. So a gallery in a folder of your main website is safe from that
site's other scripts (a plugin, an analytics script), and nothing readable about a client stays on their device.
Older entries are sealed (and the readable copy removed) the first time the gallery is opened with this version.

## Sealed file delivery
A session set to Sealed file delivery (see [Getting started](getting-started.md#sealed-file-delivery)) gives the
client one file that holds the photos, each sealed exactly as an online gallery's files are (AES-256-GCM), and the page
that opens them. The key comes from a passphrase of 10 words by default (about 100 bits), or 12 or 14 if you choose
(Settings, Branding, **Passphrase length**; never fewer than 10), drawn by the app at random and never typed by
anyone, through PBKDF2-HMAC-SHA-512 with 600,000 rounds. There is no public-key cryptography in a sealed file at all,
so nothing in it is exposed to a future quantum computer: AES-256 and the passphrase's 100 bits or more stay out of reach (see
[Sealed files](sealed-format.md#sealed-files-laa), and Latens Arca's `docs/absoluta.md` for the exact construction). The file opens on the client's own
computer, without internet: the page's own policy forbids it to fetch or send anything at all. Nothing about the client
is readable in the file without the passphrase: names, titles and dates are sealed with the photos. The passphrase
reaches the client by letter and is never in a client export. With the collect route, that one letter carries the
collect link, its QR code and the passphrase together: whoever holds the letter can collect the file and open it, and
the one-time collect is the only signal that someone did. The USB drive route keeps them apart: the drive goes in one
package and the letter with the passphrase in another. Each sealed file after a session's first gets a new passphrase,
so a replacement is never opened by an earlier letter (a lost drive's, or one intercepted on its way); only the newest
set's letter can be printed. The passphrase is kept (in the encrypted
database) only while the session's originals are kept, so a new file can be made; it goes with the originals, and at
once on Purge.

**What the photos carry.** Delivery size photos are made again from their pixels and carry no metadata at all. Full
size photos are your JPEGs with the picture itself untouched (its coded data bit for bit, not re-encoded). Of their
metadata, exactly this is kept:
- EXIF, rebuilt from a fixed list: camera make and model, lens make, model and specification, exposure (shutter,
  aperture, ISO, program, bias, metering, flash, focal length, white balance and similar settings), the dates taken
  and digitized with their time offsets, orientation, resolution, color space, pixel size, and your Artist and
  Copyright. The GPS position stays only if you tick **Keep photo location (GPS)** for that sealed file (off by
  default; "location kept" is then recorded in History).
- The color profile (ICC), bit for bit, once it checks out as one: its chunks numbered in order, its header's size
  within what is there, the `acsp` signature, its tag table and every tag inside the profile. Anything after the size
  its header declares is cut off. A profile that doesn't check out makes the whole photo go out made again with no
  metadata at all, as any photo too odd to trim does.
- The JFIF header without any thumbnail, and Adobe's color segment (needed to show CMYK files).

Everything else is removed: the GPS position (unless kept), the camera body's and lens's serial numbers, the camera
owner's name, the maker's own notes, the embedded EXIF thumbnail (it can show the uncropped original), free-text EXIF
tags (description, user comment, Windows XP tags, host computer, software, image ID), XMP, IPTC, comments, makers' own
segments, and anything after the picture (a second picture, a trailer). These go wherever they sit in the file,
before the picture data or between the scans of a progressive JPEG. A photo whose EXIF can't be read and rebuilt
safely loses all of it, and a JPEG with a part the app doesn't recognize is made again with no metadata at all. The
same rule applies to your own JPEG files in a download gallery (Settings, Branding, Delivered photos).

**What it protects.** Your web host, honest or not, only ever holds the sealed file and the record of what was collected: without
the passphrase it can open nothing, and unlike an online gallery it never serves the page that does the opening, so it
can't change that page to capture what the client types. Someone who obtains the file later (a lost drive, a copied
download) has to guess a passphrase of at least ten words; at 600,000 rounds per guess that is far beyond any plausible attacker. Someone who
intercepts a collect link can collect the file first, but then the client can't, and they tell you.
The passphrase still protects the file.

**What it does not protect.**
- **The fingerprint check is part of the instructions.** The letter prints the SHA-384 of each file and, as a step
  before typing the passphrase, the commands that compute it on Windows (`Get-FileHash -Algorithm SHA384 ... |
  Format-List`) and a Mac (`shasum -a 384`), both built in. A client who runs them knows the file is the one you
  made; the app can't make anyone run them, and a client who doesn't is trusting the file. That a file can be
  collected only once is a second signal: if someone else collected it first, the client can't. The file itself shows no fingerprint, since a forged file
  could show any.
- **A dishonest web host can keep a copy** of the sealed file, or serve it again. It still can't open it without the
  passphrase.
- **That a file can be collected only once shows that someone else got it, and only the client sees that.** If someone else
  collects it first, the client is refused, but nothing tells the photographer: either way you'll see "collected" in History. You
  learn of it only if the client tells you, or if they say they never got the file while the app shows it as
  collected. It can't stop the web host itself, and a forged file swapped in on the way could ask for the passphrase. Collecting is
  HTTPS only (as the web server reports it, never a header a client can send), so nobody on the network can take
  it on the way. "Collected" means the host sent every byte once: behind a buffering proxy or CDN a client may not
  have received it all, and can resume in the same browser for a while ([Collecting from the web
  host](sealed-format.md#collecting-from-the-web-host)).
- **Taken off the web host means checked, on the host it was put on.** A replaced, ended or purged set is deleted
  parts first and `.htaccess` last, then the folder is listed and every name checked again. A listing that fails is
  an error, never an empty folder. It's recorded in History as taken off only once it is proved gone; until then the app tries
  again at every check, and you'll see a note on your Today page if it keeps failing. Each set records the web host it
  went on, and removal
  is tried and proved only there. After you move to another web host in Settings, Online galleries, a set still on the earlier one is
  never called removed on the strength of the new host's listing: that page warns when you change hosts, and you're told
  the file is still on your previous host until you remove it there (and confirm it in the app, which History records
  as your confirmation, not a check) or set that host up again so the app removes it. Its collect link keeps working
  there meanwhile. Your web host or its backups may still keep copies the app can't see, which the passphrase still
  protects.
- **A USB drive has no tripwire at all.** If the package arrives opened or goes missing, treat the file as copied (the
  passphrase still protects it) and make a new one. The passphrase never goes on the drive or in the same package.
- **The letter is the key.** Whoever has the letter and the file has the photos; a client who loses the letter should
  ask for a new sealed file. With the collect route the letter carries the link, the QR code and the passphrase
  together, so before the file is collected, the letter alone is enough to collect and open it. The USB drive route
  separates them: the drive and the letter travel apart.
- **The client's computer.** Once opened, the photos are on the client's computer, and a compromised computer sees
  whatever its owner sees.
- **Your own originals** are outside the promise: they stay sealed in the app and the vault as for every session.

## The calendar link
An optional, private address a phone's calendar app subscribes to (Settings, Calendar link). One-way and read-only:
the calendar app asks, the studio answers with a standard calendar file, and the calendar app sends nothing back.

- **What it carries.** Each session as "Session" with its day, start time, and length (never its type); a penciled date marked tentative; a
  group event as one entry a day. Never a client's name, contact details, a place, a note, a session title, an event's
  name, an amount, or a link, and nothing to choose here that would add them: the file is built from those four facts
  only. Entry ids are derived from the link's secret, so they carry no record number. Demo clients, lost sessions, and
  leads not penciled are left out, and so is anything older than 90 days.
- **Off by default.** Turning it on makes a random secret (256 bits) that is part of the address. It is kept only in
  the encrypted settings: never in a settings file, never in History (which records only that the link was turned on,
  made new or turned off), and the app keeps no access log. An error while answering is logged without the address.
  A reverse proxy in front of the app keeps its own access log, which would hold the link: turn that log off for
  `/calendar-feed/`, or make a new link if one ever landed there.
- **Replace or stop in one step.** **Make a new link** replaces the secret, and the old address stops at once (every
  phone must subscribe again); nothing else does, so turning it on again from a page opened earlier keeps the link
  phones use. **Turn off the calendar link** deletes it.
- **Who can reach it.** The same as the app: the network allow-list and HTTPS still apply; only the sign-in is
  replaced by the secret. A wrong address counts toward the same limits as a wrong password (5 in 15 minutes locks
  that address, 20 an hour per network), on its own count, so a phone still asking with an old link never locks you
  out of signing in. Keep the studio home-only: subscribe from your home network or a private network such as
  Tailscale. Anyone who learns the link, and can reach the studio, sees when your sessions are and what kind.
- **While locked.** After a restart the secret is in the encrypted settings the app can't read, so it can't tell a
  right link from a wrong one: every request gets "locked, try again later" (HTTP 503) and nothing about the link.
  Calendar apps keep what they last had. A copy kept for the locked time was considered and left out: even sealed, it
  would be data on disk the sign-in doesn't protect, for a calendar that is at most a few hours behind.

## Sending sessions to your calendar
Optional: a plugin you add from Settings, Plugins (Browse plugins), off until you turn it on. While it isn't added,
or is off, the studio connects to nothing for it; a sign-in kept from an earlier version, when it was built in, stays
sealed in the encrypted database until the plugin is added again and you stop sending. With it on, the studio
also connects to the calendar service you chose (Google Calendar, Microsoft Outlook, or a CalDAV service such as iCloud
or Fastmail), sending only "Session" and each session's day, start time, and length. Off, it connects to nothing.

- **What it carries.** Exactly what the calendar link carries, built by the same code from the same sessions: the
  title "Session" (never the kind of session: a wedding, a family or a newborn session all read the same), the day, the
  start time, and the length, tentative for a penciled date, a group event as one entry a
  day. Never a client's name, contact details, a place, a note, an amount, or a link. An inquiry appears only once its
  date is penciled. Each event is marked private and carries an id derived from a secret salt kept in the studio, so
  no record number leaves. The id starts with a mark of this studio's own, and the studio lists, changes, and removes
  only events with its own mark: two studios sending to one calendar never touch each other's events.
- **One calendar, one direction.** The studio writes events to the calendar you picked, and reads that calendar only
  to find the events it wrote there (to change or remove them, and so that nothing is added twice). It never reads
  what your other events say, and never changes an event it didn't write. (Outlook's list also gives each other
  event's id and start time in that calendar; the studio drops them at once.)
- **What the sign-in can reach.** A Google service account reaches only the calendars shared with it, and asks only
  for permission to change events. Microsoft has no permission for a single calendar: the sign-in can reach every
  calendar of that account, though the studio only writes to the one you picked. An iCloud app password reaches all
  of that Apple Account's calendars and other iCloud data; Fastmail can limit an app password to calendars. Use a
  calendar kept for sessions where you can.
- **The sign-in.** The service account key, Microsoft's refresh token, or the app password is sealed under the data
  key (AES-256-GCM, its own subkey) inside the encrypted database: never in a settings file, never in History, never
  logged, never shown on a page. Microsoft's sign-in uses a code you enter on Microsoft's own site, so your Microsoft
  password never reaches the studio. Stop sending deletes the sign-in, after asking whether the events it sent should
  come out of your calendar too; switching the plugin off deletes it as well.
- **How it connects.** HTTPS only (plain http is accepted for a CalDAV server on your own network), with a time limit
  on every connection and every answer, an overall limit on each request, and answers of a sane size only. A redirect
  is never followed to another host, so the sign-in is never sent anywhere but the service; a CalDAV server's own
  addresses are followed only on its own host (for iCloud, also iCloud's own pNN-caldav.icloud.com hosts), over HTTPS.
  A CalDAV server's XML answer is refused if it declares entities, whatever encoding it is in.
- **A setup left unfinished.** A Microsoft sign-in or a CalDAV app password waiting for its calendar to be picked is
  deleted 30 minutes after the setup started, or at once with Cancel.
- **When it sends.** In the background, never inside a page: after a change is saved, every 15 minutes, and after the
  studio is unlocked following a restart. Nothing is sent while the studio is locked. A failure shows on its settings
  page, on your Today page after an hour, and as a phone notice if you tick that one. After a failure the app
  waits before trying again by itself: longer after each failure in a row, and at least as long as the service asks.
  Send now tries at once. Setting up and Send a test event talk to the service while you wait, without holding up
  saves anywhere else in the studio.

## The studio page
The studio page is public and unencrypted, like any website; see [Studio page](studio-page.md). What it guards:
- **Client photos.** Only from sessions whose client allows portfolio use, never one on the client's Don't show list
  (a retouched version of it included), and none from a session whose list has any entry that isn't exactly one of
  the session's file names (two names in one entry, a range, a name with words after it). Permissions are checked
  again when a held upload goes ahead, and the site built again without a photo its client stopped allowing. Each
  photo is saved again from its pixels, so no camera data or location goes up.
- **Its files on the host.** Only files it put there, and only while each still matches the SHA-256 recorded when it
  went up. Anything edited there since is left. A client's photo its client no longer allows stays on the list while
  it is on the host, edited or not: you're reminded (with the page switched off too), and Remove it anyway deletes it.
- **Inquiries.** Sealed in the visitor's browser to the studio's key (the sealed format LAS2, purpose inquiry: ECDH
  P-384, HKDF-SHA384, AES-256-GCM, with the studio key's ID in the header; LAS1 and P-256 before 1.8, and a short-term
  measure, see "Post-quantum readiness" below); the host keeps `.las` files it can't open,
  and `inquiry.php` (with `sealed.php` beside it) refuses anything not sealed to this studio's key ID.
  Because the public key reaches the visitor inside a page the host serves, a hostile host could hand out a key of its
  own and read what visitors type: that is true of any form on a host you don't run. `inquiry.php` needs a small proof
  of work from the browser (`SHA-256(SHA-256(envelope) . w)` starting with 17 zero bits, about a second on a phone),
  keeps the same envelope once, and holds at most 200 in all. Past 5 an hour or 10 waiting from one sender (an IPv4
  address, or one IPv6 /56), a sender is never simply refused: each further inquiry needs 20 bits of work (a few
  seconds, asked for by the host and done by the form), so visitors who share an address (an office, a phone
  network, a proxy) still get through and a script sending many pays for each. When full it drops the newest of the
  sender with the most waiting rather than refusing everyone. Behind a proxy or CDN that the host check saw, where
  everyone seems to share an address, no sender is counted: every inquiry needs the 20 bits, and a full folder refuses
  more rather than drop one already kept. Senders are kept only as an HMAC keyed
  with a random value per install, written into `inquiry.php` (PHP source is never served). The app collects up to
  200 per check with no daily cap, holds them in the encrypted database for you to Add or mark as Spam (none becomes a
  client record by itself), and you're warned about more than 10 in a day.
- **The inquiry form on another website** (`inquiry-form.php`). The threat: a page built elsewhere (a site builder,
  its plugins, its analytics) runs scripts the photographer doesn't control; a form placed inside that page with a
  script tag would let every one of them read what visitors type, or swap the key the form seals to. The fix: the form
  is never put inside their page. The snippet is an `<iframe>` (or, for the button, a link to a tab of its own) of a
  page served from the studio's own web host, so the form, its script, and the visitor's typing belong to that host's
  origin, which the other page's scripts can't reach. It is the Contact page's form: sealed in the browser, posted to
  the same `inquiry.php`. The page is sent with the site's content policy plus `frame-ancestors` naming only the
  websites listed in Settings (https only, each checked again before it goes into the header), and
  `frame-ancestors 'none'` for the button, so another site can't frame it to trick visitors. Nothing from the other
  website comes back to the app, and nothing of the app's goes to it but that address.
- **The Contact page in a frame.** The threat: another site shows the studio's Contact page inside a frame and
  overlays its own buttons, so a visitor's clicks or typing go somewhere they didn't intend. A page's own content
  policy can't forbid framing, so on a host that reads `.htaccess` (Apache), `contact/.htaccess` sends
  `frame-ancestors 'none'` and `X-Frame-Options: DENY` for that folder (only when the server has mod_headers, so a host
  without it serves the page unchanged rather than an error). It stays out of the site's top folder on purpose: there
  it would also reach `inquiry-form.php`, whose own header lists the sites allowed to frame it. Other hosts: the
  Contact page can be framed there; the form still seals to the studio's key in the browser.
- **The inquiries folder** holds only sealed files, the rate list `.rate.php` (hashed addresses and times, behind a
  PHP exit line, so fetching it shows nothing) and an empty `index.html` (so a web server that lists folders shows
  nothing), on any web server; `inquiries/.htaccess` closes it once more where the server reads it. Taking the site
  down collects what waits, then removes the folder's own files and the folder.

## On the network
- HTTPS only, always: a certificate the app makes on first start (ECDSA P-384, signed with SHA-384; its SHA-256
  fingerprint is printed in the container log to check against the browser), or your own. A P-256 certificate an
  earlier version made is replaced once, at the next start. Lumen Aureum never serves plain HTTP. Session
  cookies are marked Secure.
- TLS 1.3 only. Key exchange: the post-quantum hybrids X25519MLKEM768 and SecP384r1MLKEM1024 first (the TLS hybrid
  groups of RFC 10024), then ECDH P-384 for a browser that offers no hybrid; never P-256 or X25519 alone. **Require post-quantum connections** (Settings,
  System, off by default) refuses every connection without a hybrid, so older browsers can't open the studio
  ([which ones](where-it-runs.md#the-apps-https)). It can't be turned on from a browser whose own connection didn't
  use a hybrid, so turning it on can't lock you out on the spot; it takes effect at once, and is kept beside the certificate
  (`data/tls/require-pq`) so the listener can read it while the studio is locked. Python 3.13 can't set a TLS group list itself, so the app
  hands the list to the same OpenSSL its `ssl` module uses (`gunicorn_tls.py`). That needs a pointer read at a known
  place inside Python's own structures, so at every start a self-test in a separate process confirms the reading on a
  real handshake first. With an OpenSSL older than 3.5, or when the self-test fails, it keeps OpenSSL's defaults and
  says so in the log, Require post-quantum connections can't be turned on, and you'll see in Settings that it can't be enforced. Where the app is the
  client over HTTPS (the web host's checks, S3, calendar services), it offers X25519MLKEM768 first (OpenSSL 3.5's
  default) and still accepts what the other side supports. Over SFTP it offers the post-quantum SSH key exchange
  `mlkem768x25519-sha256` first, and likewise accepts what the server supports.
- Requests must name the app by an IP address, `localhost` or a name in `CRM_HOSTNAMES` (DNS-rebinding defense).
- Forwarded headers are believed only from `CRM_TRUSTED_PROXIES` and refused from anyone else; the Docker gateway is
  refused unless listed, so a proxy can never silently pass the allow-list. The proxy must replace those headers, never
  add to what the visitor sent ([why, and how](operations.md#behind-a-reverse-proxy)).
- Another website can't make the app save something, or download something that leaves a History entry (a client
  export, the sealed exports), through your signed-in browser. The browser says where each request came from
  (`Sec-Fetch-Site`, or on an older browser `Origin` or `Referer`); a save or one of those downloads is accepted only
  from the app's own pages, or from an address you typed or bookmarked. One that says nothing about where it came
  from is refused too, so an older browser following a link that hides where it came from can't slip through. Every
  browser that runs the app says where a request came from, and clients never reach the app itself (galleries and
  inquiries go through your web host), so nothing you use is affected.
- A new install can only be claimed with the one-time setup code written to `SETUP-CODE.txt` in the data folder (and
  the log); the file is deleted once the owner account exists.
- Failed sign-ins: five wrong tries from one address within 15 minutes lock that address out for 15 minutes, and no
  sender gets more than 20 wrong tries an hour. One password check runs at a time, and the owner is told of
  failed attempts, with the exact address of each, at the next sign-in. The 15-minute lock lands on the exact address
  only, so a device on the same network never puts the owner's own devices behind it. The hourly count is kept per
  sender: an IPv4 address, or an IPv6 /64. One IPv6 device is handed a whole /64 and can take a new address from it
  for every try; counted by exact address, it would get a fresh allowance each time and could keep the password
  check busy so the owner's own sign-in waits. Counting the /64 holds it to 20 an hour. The threat that leaves: on
  IPv6, every device on a home network usually shares one /64, so a device on the owner's own network (a compromised
  smart TV, a guest's laptop) that keeps sending 20 or more wrong passwords an hour would keep every other device on
  that network waiting. The fix: a browser that has signed in fully (password and two-factor code) in the last 30 days
  is a known browser, and the /64's hourly count never holds it back. Nothing else changes for it: it still needs the
  password and the two-factor code, the five-tries lock on its exact address still applies, and its wrong tries still
  count toward the /64. The browser keeps a random 32-byte token in a cookie that pages can't read, that is sent only
  over HTTPS and only by the app's own pages (HttpOnly, Secure, SameSite=Strict). This machine keeps only the token's
  SHA-256 hash, its expiry date, and a fingerprint of the keyring's password and master-key wraps, in
  `known-browsers.json` in the data folder (no client data, and nothing in it is a token). So a token can't be forged,
  guessed or taken from that file; it stops working after 30 days, when the password or the master key changes
  (however it was changed, `vault.cli` included), and when every other device is signed out or new recovery codes are
  made. The browser that changes the password or signs out every other device is given a fresh token at that moment
  (it signed in with two-factor and has just given the password again); every other token is revoked. When a new
  master key asked for without the old one takes effect, every token goes, that browser's too. And one sent with five wrong passwords or codes is thrown away at once, so a stolen token is worth at most five
  guesses past the /64's ceiling, once. A browser that has not signed in for 30 days, or a new one, is still held to
  the /64's count until it signs in. IPv6 reaches the app only through a reverse proxy you set up. An IPv4 address
  written the IPv6 way (`::ffff:a.b.c.d`) is counted as the IPv4 address.
- Two-factor codes are also counted for the account, wherever they come from (someone with the password and many
  addresses): after 10 wrong codes in a day, each further try waits, 30 seconds after the last wrong one, then twice
  as long with each further wrong code, never more than 15 minutes. It slows a guesser and never locks the owner out
  for longer than that. A right code clears it. Every place a two-factor or recovery code is asked for shares this one
  count: sign-in, a new master key, a restore, adding or removing a plugin, and the command line's `studio-key` and
  `remove-archive`. While it waits, no code is checked anywhere (a recovery code is not used up), and each place says
  how long to wait.
- The count is kept in `code-ceiling.json` beside `keyring.json`, so restarting the app, or a crash, does not reset
  it. It is readable while the studio is locked and holds only times (when each wrong code of the last day was typed,
  at most 500 of them, when the owner was last told, and whether a new password is due); it is written whole and
  flushed to disk before it replaces the old one, under a lock (`code-ceiling.lock`) that the app and the command
  line share, so wrong codes typed in both at once are all counted. A file that can't be read counts as empty, and the per-address
  limits still hold then.
- From the 10th wrong code the owner is told, at most once an hour: on the phone when the locked-studio notice (ntfy)
  is set up, and in History while the data is unlocked (or from the command line); the next sign-in also lists each
  failed try as before. A code is only asked for after the right password, so the notice says that the
  password has likely been compromised and to change it. From then on, the next sign-in goes to Settings > Security
  and asks for a new password before anything else (signing out still works); setting one, there or with the master
  key, ends that.
- A two-factor code works once. Signing out ends the session on the server; changing the password or recovery codes
  signs out every other device; Settings > Security can sign out every other device.
- A sign-in turned away because both password checks are already running ("Busy checking other sign-ins") does
  not count as a failed try. No password was checked, so nothing was guessed; counting it meant an owner who kept
  trying while someone flooded the sign-in page could lock their own address out. The flood itself is still counted:
  every password that is actually checked and wrong counts against the address that sent it. Tries sent at the same
  moment get no more checks than the same tries sent one after another.
- Checking a password holds up nothing else: no save and no page waits for it, and while someone floods the sign-in
  page, a browser that signed in before (below) and the owner's own pages get the next free check before any stranger.
- Pages carry a Content Security Policy (no framing; scripts and connections only from the app itself; no inline
  script without the page's own nonce), nosniff and no-framing headers. Inline styles are still allowed.
- Galleries: client galleries are linked over https only; the viewer refuses to open on an insecure page. The gallery
  page carries its own Content Security Policy, which allows only its own script, pinned by its SHA-256 hash: a script
  added to the page (by a web host, or anything that can write there) does not run. Galleries already online get this
  page at the app's next gallery update, like any change to the gallery page; nothing needs rebuilding.
- Web host certificates: the app checks the web host over its https address with the system's normal certificate
  checks (the authority and the name). A certificate that isn't publicly trusted (self-signed, or from your own
  authority) is shown in Settings, Online galleries with its SHA-256 fingerprint and accepted only once you confirm it; from then on only
  its public key (SHA-256 of the SubjectPublicKeyInfo) is accepted at that address, in a certificate that still names
  the address, checked before anything is sent. A certificate for another name is never offered or accepted. A new
  key stops every check of the host until you confirm or refuse it there; it is never accepted by itself. The
  checks never follow a redirect, and every connection and read has a time limit. The confirmed
  certificate is kept with your storage settings, encrypted like the SFTP host key. Certificate checks are never
  simply turned off: there is no setting for it. See [Where it runs](where-it-runs.md#the-web-hosts-certificate).
- Addresses only this machine reaches: a gallery address that leads to loopback (`localhost`, 127.0.0.0/8, ::1), to
  "this host" (0.0.0.0/8 and `::`, which a connection sends to this machine; a name that resolves to 0.0.0.0 too) or a
  link-local address (169.254.0.0/16, fe80::/10, where cloud servers keep their own settings service) is saved with a
  warning, on the save and on the web host's card in Settings, Online galleries. Clients can never open such an address, and the app's
  own checks of the host (its certificate, what the host can do) would be sent to this machine instead. Only the
  owner can set it, so it is a warning, not a refusal. Private network ranges (192.168.x.x and the like) get no
  warning. Storage and S3 endpoints get none either: only the app talks to them, a test checks each one before it
  is saved, and storage on the same machine is a real choice.
- S3 storage: every request is signed (AWS Signature Version 4, the content's hash included), and the secret key never
  crosses the network. A self-signed certificate is trusted the same way as the web host's: shown in Settings, Backups, accepted
  only once you confirm it, and only its key from then on; a new key stops backups there until you decide. Plain
  `http://` is accepted only to an address on your own network (checked against the address actually reached, on
  every connection), never to one on the internet. See [Where it runs](where-it-runs.md#s3-storage).
- Connection errors: when a storage, backup, or web host connection fails in a way the app has no plain words for, it
  shows that error's own text and keeps it with the connection's last test. A library could put a login or a signed
  address in such text, so before it is shown or kept, an address is cut to its host (its login, path, and query
  string dropped), a `user:password@` login and any value named like a credential (key, token, secret, signature,
  password, an Authorization header) read `[hidden]`, and the text is cut short.

Pages are sent with `Cache-Control: no-store`, so the browser does not keep client pages on disk, and the app keeps
no access log (request lines can carry search terms).

### Reaching the web host
Whoever can write to the web host can change the gallery page that unlocks the photos (see The host serves the page,
above). The photos themselves are sealed before they leave, so the sign-in to the host guards that page, not the
photos. Each way of reaching the host is judged by what it does with that sign-in, best first:

- **SFTP with a key** (the default and the recommendation). Nothing secret crosses the network: the server sees a
  signature, never the key, and a copied signature is useless. The app's own key is kept encrypted with your data.
- **SFTP with a password**, for a web host whose control panel has no way to add a key. The password crosses the
  network inside the SSH connection, encrypted, and only after the server has proved it holds the key you trusted
  in Settings (first contact shows its fingerprint; a changed key is refused until you trust it again), so it can't be
  handed to a server pretending to be yours. It is kept with your storage settings, encrypted with your data key,
  never shown again (the field reads "saved"), never written to a log, a settings file, or an error, and dropped from
  memory when the studio locks. A saved password is only ever sent to the server, port, and user it was typed for:
  change any of them and it must be typed again. A settings file never carries the password.
  Nor does it carry, or bring, which server key to trust, for a password or a key sign-in alike (a file from someone
  else could otherwise say which server to believe, and point a saved password at theirs): the key you trusted on
  this machine stays for the same server and user, and any other server has none until Setup has shown its
  fingerprint here and you have trusted it. The weaker point is the host's side: a password can be guessed,
  reused elsewhere or leaked by the host, so use a long one that is used nowhere else. Backup locations stay key-only.
- **S3-compatible storage: backups only, since 1.9.** It is no longer a web host for galleries or the studio page: a
  bucket served as a static website runs no scripts, so there is no gate, and nothing limits guesses at a gallery's
  passphrase there. Galleries put on S3 storage before 1.9 stay online as they are (still sealed, still asking for a
  passphrase the app made) until the studio moves them to a web host; nothing new goes up there (see
  [Where it runs](where-it-runs.md#galleries-on-s3-storage)). Backups and the second copy still go to S3 storage:
  requests are signed, and the secret key never crosses the network. What every upload checks, on every host and every path (Upload,
  an update, Move galleries, putting a gallery back online), is that the gallery has a passphrase the app made and was
  built with it.
- **Left out: plain FTP.** It sends the sign-in in the clear, and whoever holds the sign-in can change the page that
  unlocks the photos. **Left out: WebDAV.**
- **Not built yet: FTPS.** It can be made safe (TLS asked for first with AUTH TLS, the certificate checked or trusted
  once like the web host's, the file channel encrypted too, and no fallback to plain FTP), but building and testing
  it to that standard needs a test FTPS server the app doesn't have yet. Until then, a host that offers FTPS almost
  always offers SFTP with a password as well.

## Deleting a session, and purging a client
Delete on a session never destroys records you have to keep. A session with an issued invoice or receipt, a signed agreement
or release, or any payment ever recorded (voided ones too) is archived instead: kept whole and read only, left off the
client page's list, your Today page and the session lists, its documents still found by number in Search, and brought
back with
one click on Unarchive. A session with none of these is deleted with its own History entries (one entry without a name
stays, listing any issued document numbers), but kept aside under Recently deleted on Edit client details for 7 days,
where Bring back restores all of it. Only after those days are its photos, gallery files and sealed archive destroyed.

Reset client deletes every session of a client under the same rules (those with an invoice, a signature, or a payment are archived, and the confirm lists
them) and keeps the client and their contact details. Remove History of deleted sessions removes only the History entries
of sessions that no longer exist, leaving one entry without a name.

Purge this client is the one path past the archive: for a client who asks that everything about them be removed. There is no undo: their
galleries come down, their photos and archives are destroyed, and every session, document, record and History entry
about them is removed. One thing stays with their name: what they signed on another client's session (a second
shooter's agreement, say) is that client's record too, and one signed online keeps their email as well. The form lists each one before you
confirm. Nothing else that stays has a name on it: the money they paid as lines in your yearly totals (date, amount,
tax, session type), their session expenses as overhead, the numbers of their issued documents (never used again), and
one History entry saying a client was purged. Sealed daily backups still contain the record until they age out (the 30 most recent daily backups are kept, and the
second location's copies on the same schedule). A small list of deletions, `deletions.json`, is kept outside the
database: if an older backup is ever restored, those clients are purged again at the next sign-in. Deleted sessions
are on the same list once their 7 days are up, and are deleted again the same way. The
list holds only record numbers and creation times, no names.

Their sealed photo archives are deleted from every backup location and the key that opens them is destroyed. That key
is also inside each database backup made before the delete (sealed to your master key), so until those backups age out, a
copy of an archive kept somewhere else (a versioned bucket, a snapshot of the vault disk) could still be opened with
the master key and one of those backups. After that, the app holds no key that opens them.

A purge can't take everything off a web host by itself in two cases. If your web host can't be reached, a link you sent
for signing still opens until the app reaches it again. If the plugin that made the link is off or removed, it stays up until
you turn the plugin on again or take the link down yourself: Settings, Online galleries, **Signing links still online**. The
app says so when you purge.

Each entry in that list is signed with a key kept inside the encrypted database, so someone who can write to the data
folder but has no key cannot add an entry and have a client deleted at the next sign-in. An entry whose signature does
not check is never applied: it is moved to `deletions.unverified.json` and an entry in History says how many were
set aside. The key outlives a data-key rotation and comes back with any backup, so a restored backup still honors
deletions made after it (a backup from before 1.0.1, restored after a key rotation, cannot check them; those entries
are set aside the same way, not applied). Lists written by 1.0.0 carry no signatures: at the first sign-in on 1.0.1,
an entry whose client is already gone is signed (the deletion already happened), and an entry whose client is still
there is set aside and noted on that client's history instead of deleting them, because an unsigned file cannot prove
you asked for it.

Nothing set aside is ever applied on its own, but it isn't forgotten either. If a set-aside entry names a client who is
still here (for example after restoring a backup from before 1.0.1 following a key rotation, where genuine deletions
can't be checked), you'll see a note on your Today page, with a link to a page listing those clients by name, with the
date each was deleted
when it is known. **Apply these deletions** deletes them through the normal Delete, so each deletion is recorded again,
signed with the current key. **Keep them** leaves the clients as they are and marks those entries dismissed in
`deletions.unverified.json`, so the notice doesn't come back. Both are ordinary signed-in forms.

## Private notes
Any note on a client or a session can be marked private: a note in the Notes list (one tap, Make private, or the
Private note tick when it is written), or the Notes box in a client's or a session's details. A private note shows as
"Private note, hidden" until the studio password is typed again (Show private notes). Then private notes show on that
one sign-in for 5 minutes and hide again, on the page too; Hide private notes ends it sooner, and so does signing out
or a restart.

What it protects against: someone at a screen where the studio was left signed in. They can open every page, search
and print, but they cannot read a private note without the password. Typing it goes through the same check as signing
in, with the same limits: wrong passwords count against the address as wrong sign-ins do (five in 15 minutes lock it
out), and the next sign-in reports them. Showing private notes is recorded under Account activity.

How it is hidden everywhere: the note's text leaves the place the rest of the app reads. The note itself holds only
the words "Private note, hidden", and the text sits in a column only the show path reads. So search, History, printed
documents and PDFs, letters, the Today page and every plugin see the placeholder, without each needing its own check.
Search
never matches a private note's words, even while they show. A History entry that quoted a logged call or text when it
was written stops quoting it once the note is private. The one place the text goes is the client's own data export
(Export everything about them, on the client's page), which holds everything kept about that client: from 2.0 it is
one sealed file, made only after your studio password.

Erase when the session ends (for a private note on a session, such as a lockbox or gate code; off unless ticked):
when the session is closed, canceled, or not booked, the note is deleted, and the database overwrites what it
deletes. Never without a warning first: moving a session to one of those by hand stops and says how many private notes
will be erased, with Erase them and continue, Keep them and continue (the marks come off, the notes stay private), or
leaving the session where it is. A session that ends with no one there to ask (it closes by itself once delivered and
paid, or moves with its event) erases nothing: its page then asks, Erase them now or Keep them. The number erased
is recorded in History, never what they said.

Its limits:
- It adds no encryption. A private note is in the same encrypted database as every other note, under the same key. Anyone
  who can open the database (your password, or the master key with a backup) can read it. Encrypting it again to a key
  only the password opens would add nothing against the person at the open screen, who still needs the password, and
  would put the notes at risk of loss if the password is reset through the master key.
- It isn't removed from backups. Backups made while a note was there still hold it until they age out, as for any deleted
  record.
- The person who types the password can read it. Once shown, the text is on the page for those minutes, and in
  anything they copy from it.
- Only the notes you mark. Other text (the place of the shoot, intake answers, a call sheet's notes for the crew) is
  never private.

## Clients in a file
**Import clients from a file** treats the file as untrusted. It refuses a file over 2 MB, more than 5,000 rows or more
than 60 columns, and anything that is not text. It reads UTF-8 (with or without the mark spreadsheets put first),
UTF-16 with its mark, or else the Windows/Latin-1 encoding older spreadsheets save in. Every value has control and
text-direction characters removed and is cut to a set length; nothing in the file is ever run, opened, or followed.
The uploaded file is kept only in the app's memory while you check the columns and the preview (an hour at most,
and gone at a restart): it is never written to disk outside the encrypted database. Nothing is written until you
press Import, and a client already here is never merged on its own: you pick Skip or Update for each. On Update, a
person in the file is the person here with the same email, else the same name, else the same phone; a phone a family
shares never writes one partner's email or birth date over the other's (the new person is added instead), and notes
are added to, never replaced. **Remove this import** takes back the clients an import added that you have not worked
with since (a session, note, label, or event among them); each one is recorded on the deletions list like any other
deleted client.

**Export clients** (on Clients, beside Import) never hands out a bare spreadsheet: it asks for your studio password
(a wrong one counts as a wrong sign-in) and makes one sealed file holding `clients.csv`, in exactly the columns Import
reads, so the list can be imported again. The sealed file opens offline in a browser with a passphrase made for that
export alone (10 words or more from the letters' word list), shown once and kept nowhere; it is not your studio key or
your master key. Private notes stay out. The list is built, sealed, and kept until you save it in the app's memory
only, never on disk; History records the export with the file's short fingerprint. Finances' **Details (CSV)** for
your accountant works the same way, and so does **Export everything about them** on a client's page (for a client
who asks what you keep): one sealed file holding `client-N.json`, under its own passphrase, which you give the client
apart from the file. Keys, passphrases, and codes that open something stay out of it: a sealed memory card's code, the
keys of a session in the vault, and any such column of a plugin's own records. The page that shows the passphrase also
shows the file's fingerprint, and how to check it on Windows and a Mac, as the letter for a sealed photo file does: give
both to whoever gets the file, apart from it. If the fingerprint doesn't match, the file was replaced on the way, and the
passphrase must not be typed into it. The format is in [sealed-format.md](sealed-format.md),
"Files to save (LAA 2)".
Once you save a CSV file from the sealed file, that copy is no longer sealed.

A file's **Minor** column never quietly turns a child into an adult. Minor status protects children (a parent or
guardian signs for them, and agreements keep the clause about a child turning 18), so the app reads a Minor value the
way it reads the Minor box on the person form: when it agrees with the birth date, nothing is stored over the birth
date and the mark keeps moving with it; only a value that disagrees is kept as an explicit choice. A blank Minor cell
says nothing, so the birth date decides. Update on a client already here goes through the same rule, so the minor mark
the preview promises is the one the app uses afterward.

## Record numbers
Session, client, step (to-do), and event numbers are never handed out twice, even after the newest one is deleted. A
page left open on a deleted session, client, step, or event can't save into a new, unrelated one: anything sent from it
gets a page saying it was deleted, and nothing is changed. The highest number issued is kept in `doc-numbers.json` beside the
database (it survives restoring an older backup) and in a small table inside it (the database alone is enough if that
file is lost); at each sign-in both are raised to at least every number the database, its History, and the deletions
list have seen.

## Rotating the data key
Changing your password stops the old password from opening the *current* keyring, but anyone who kept a copy of an
older `keyring.json` (with the old password) can still unwrap the same data key. Only a rotation revokes that. So if
a password, a keyring copy, an unlock key file from before 1.5, or a master key you have since replaced may have
leaked, stop the app and run `python -m vault.cli rotate`. Everything is
re-encrypted under a new key, uploaded photos included (each gets a fresh key and is rewritten; their mirror
copies are refreshed afterwards; a photo whose file here is missing is fetched back from its mirror copy first, and
if one can't be fetched the rotation stops before anything is changed) - staged and checked first, swapped in last; an interrupted rotation is finished by
running the command again, or by the app itself at its next start (everything was staged and checked before the
swap began, so finishing is only putting the staged files in place, the keyring last). It refuses to run while the app
is running. The 1.8 upgrade replaces the data key the same way, inside the running app (see operations.md).
Older backups keep their own keyring and still open with the master key.

## Keeping a session out of off-site backups

A sealed file session has one more choice, off unless you turn it on: **Keep this session out of off-site backups**
(the session's Photo storage). With it on, the session's photos stay on your studio's own server. Off-site means a
backup location on another machine reached over the network, SFTP or S3; a folder location (the studio's own disk,
or a NAS mounted into it) is your own server.

- Never copied off-site: the photo files, the key record beside each one, a sealed session archive, the copies the
  daily pass sends to the second location. Every later copy pass leaves them out too.
- Turning it on removes what was already sent, where the app can: the photo copies (and their key records) on the
  backup location, and the second location's copies. A photo already **sealed into an off-site vault** is the only copy
  there is, so it stays there, and the app says how many. While the choice is on, the session is never sealed into an
  off-site vault: its photos stay here, and sealing it says why.
- What still travels: the database backup, sealed to your master key, holds the session's details and its photos'
  file keys, as it holds every session's. Without the photo files those keys open nothing. Leaving the session out of
  the database backup would make that backup restore a studio with holes in it, so it isn't done.
- The trade, said on the page: a fire, a theft or a failed disk at home could lose these photos for good.
- A studio restored from an off-site backup has the session, and its Photo storage says "Kept only on your studio's
  server, not in this backup." The nightly passes skip the missing photos instead of failing.
- History records each change, with what was removed.

## Restoring a backup
Follow **Restoring a backup** in [operations.md](operations.md#restoring-a-backup). It is the one place with the
steps, and it lists every file a restore involves. Moving only the database and its keyring is not enough: without
`deletions.json` and `doc-numbers.json`, clients you deleted come back and invoice and receipt numbers repeat.

What matters for security: `restore` asks for the master key, checks the backup, and writes into a new folder; it
never touches the running install. The master key opens the backup, and the keyring inside it opens the database, so
on a new machine the vault folder and the master key are all you need.

**In the app** (Settings, Backups, Restore from a backup; or a new install's first screen), the same checks apply,
and a few more, because a page can be reached by anyone on your network while a command needs the machine:
- Restoring replaces every record, so an existing studio asks for your current password as well as the master key,
  and wrong passwords and wrong master keys count toward the same limits as sign-in.
- A new install, which has no password yet, asks for the setup code from the data folder instead (as owner setup
  does), so only someone who can open the machine's folders can claim it with a backup. Once a studio exists, the
  new-install restore page is gone.
- Before the setup code is typed, that page lists only the backups in the folder the app itself offers (`/vault`,
  or a vault folder beside the data): the names, dates, and sizes of the sealed files in its `db` folder, nothing
  inside them. The threat: a folder typed into the address, such as the top of the disk, made the app read every
  folder under it, and show which backups lie where, for anyone on an allowed network. The fix: any other folder is
  listed only once the setup code is given with it, and only its own `db` folder is ever read, never anything under
  or beside it.
- The backup is opened in a scratch folder inside the data folder; nothing live changes until you confirm. The plain
  copy of your settings that each backup holds is never written to disk there (the database already holds them), nor
  while a backup is made or checked. Only the command line's `restore` writes it, into the folder you name.
- Every name inside a file is checked before anything in it is written. A backup holds a few files by fixed names, and
  a face photos file holds only face photos: any other name, a path that leads out, or a link refuses the whole file. A
  session's archive (which holds your folders, by their own names) is unpacked apart and moved in only once all of it
  passed. The threat: sealing takes only the master key's public half, so a face photos file made by someone else could
  replace the restored studio's storage settings.
- The restore itself is a few renames, written down in `restore.pending` in the data folder before the first. If the
  machine stops in the middle, the next start finishes the restore, or takes it back when it can't be finished, and the
  sign-in page says which. It never starts half restored.
- If the data key was changed after the backup was made (a rotation, or the 1.8 upgrade), the review page says so: the
  restore brings the earlier key back, and the password that opened it then. Afterwards the alert bell and Settings,
  Security ask you to rotate again, with the steps. On a new machine there is no key in use to compare with, so nothing
  can be said there: if you rotated because something was seen, rotate again after restoring an older backup.
- The data it replaces is moved, whole and still encrypted, into `set-aside` in the data folder, so a wrong restore
  can be undone (choose it under Data set aside at an earlier restore). Like a backup, each one keeps clients you have
  since deleted, so the app removes it 30 days after it was made (never while the clock check has paused automatic
  deletions), and you'll get a reminder five days before.
- The face photos are encrypted under the data key, so they come back from the faces file made with the backup (its
  fingerprint checked like the backup's), and the ones here are set aside with the rest.
- A new master key waiting out its 48 hours refuses a restore: the restored keyring and session keys belong to the
  key the backup was sealed to, and the wait would then apply a key to data it was never asked for. Cancel it, or
  restore after it takes effect. A wait recorded inside the restored backup is dropped, never applied (it may have
  been canceled since). A rotation the studio still asks for (a replaced master key) is still asked for afterwards.
- The app then locks and restarts, so every part of it starts again from the restored data.

Opening with the master key proves a backup was sealed to it, not who sealed it: `age` has no sender authenticity, and
sealing takes only the master key's public half, which the app and its database hold. So when a backup is made, its
fingerprint (SHA-256 of the sealed file) is recorded, and `restore` on this install refuses a backup whose bytes differ
(swapped, rolled back, or altered). Where there is no record to compare with (a new machine restoring with `--from`, a
backup the restored database never heard of, a file found in the backup folder that the app has no record of making
(it is kept and listed, with a fingerprint taken when it was found, which says nothing about who made it), a file chosen from your computer in the app, or an archive opened with
`open-orphan`), the command and the app's review screen say first that it was not checked; use it only if it came from your own vault folder, and check its date and contents.

If the data key was rotated after the backup was made, `python -m vault.cli relink-photos` puts each photo's current
key back into the restored database. The key sealed beside each photo is sealed to the master *public* key, so anyone
able to write to the photos folder could write one, with a photo to match. Relink only takes a key whose record carries
a tag made with the key the restored database holds (each rotation adds one, with the key it retires); anything else is
refused and left for `recover-photos <folder> --from <photos folder>`, which decrypts photos into a separate folder without touching the database.
Photos rotated under 1.0.0 have no such tag, so relink refuses them too; that command still opens them.

## Plugins
A plugin runs inside Lumen Aureum with full access: once you sign in, it can read and change every record and see your
keys. So adding one is held to these rules:
- **The signature is the boundary.** Settings, Plugins adds a plugin only when it carries Lumen Aureum's signature: an
  ML-DSA-87 signature (FIPS 204, post-quantum) over its name, its version, the oldest app version it runs on, and the
  size and SHA-256 of every file in it. It is the only signature that counts. The older Ed25519 key, used beside it
  in 1.7 and 1.8, is retired from 1.8.3: the app no longer carries it, and an Ed25519 signature still in a package is
  not read (the package installs on its ML-DSA-87 signature alone). A package signed only with Ed25519 is refused,
  and a plugin added with only that signature doesn't load until an updated package is added (Settings, Plugins says
  so). The public key is part of the app. There is no setting to add another key or to skip the check. A plugin that
  is unsigned, signed with any other key, or holds a file the signature doesn't cover is refused whole. A signature
  says who published a plugin; it can't make a plugin harmless.
- **Owner only, and confirmed.** Adding or removing a plugin asks for your current password and a two-factor code, as
  a new master key does, and wrong ones count toward the sign-in limits.
- **One download, nothing about you.** Adding from a link fetches the link's small manifest, checks its signature, and
  then fetches the package it names: over HTTPS only (a redirect to anything else is refused), each with a size cap,
  a timeout on every read, and one deadline for the whole add. Those two requests are the only traffic, and they carry
  nothing about your clients or your studio. Adding from a file downloads nothing. A package is read with limits on its
  size, the number of files, and each file's unpacked size, and a file that would land outside the plugin's own
  folder, or a link, is refused.
- **Kept only in the encrypted database, checked again at every sign-in.** An added plugin's package is kept in the
  encrypted database and nowhere else, so every backup carries it, a restore brings it back, and its code is never on
  disk in the clear. Lumen Aureum starts locked, so added plugins wait: at sign-in, each one is checked again from the
  database's copy (the signature, every file's size and SHA-256, nothing the signature doesn't list, its name, the
  app version it needs), and its code runs from memory, the very bytes that were checked. Its files that are not code
  are written to a folder only the running app can read (see [What is not encrypted by the app](#what-is-not-encrypted-by-the-app)), so the
  plugin can serve them; a file ending in `.py` is never written. A plugin that fails isn't run: Settings, Plugins
  says it didn't load. Up to 1.8.2, a plain copy of each added plugin was kept in `plugins/` in the data folder so it
  could be checked before sign-in; from 1.8.3 nothing there is read, and that folder is removed at the first sign-in.
- **No updates on their own.** The studio never fetches a plugin by itself. (It learns of a newer version of a plugin
  bought from a seller from that seller's page, but fetches it only when you press Update.) A newer signed
  version replaces the one you have only when you add it; an older one is refused while a newer one is installed. (To go
  back to an older version, remove the plugin first, then add that version from its file or link. A withdrawn version is
  always refused.)
- **The plugin list is asked for when you press, or weekly if you said yes, and at only two places.** The list of
  plugins Lumen Aureum publishes is fetched when the owner presses Browse plugins (or Check now, to confirm the link a
  plugin from a seller came with; see Messages from a seller). It is also fetched once a week in the background if you
  said yes to weekly checks for new versions (off unless you did), and again the next day if that check failed. Never
  otherwise: not at start, and not on a page load. Each time contacts
  `https://github.com/lumenaureum/plugins/releases/latest/download/catalog-2.json` (GitHub's release download, which
  sends the studio on to GitHub's file host), and only if that fails, `https://lumenaureum.org/plugins/catalog-2.json`:
  no other address, no setting to change them. (1.9.0 reads `catalog.json` at the same two places. That list stays in
  the shape 1.9.0 reads, free plugins only; from 2.0 the app reads its own list, which can also name paid plugins
  and each release's image digests. Both are signed with the same key, and the list 2.0 reads says inside its signed
  text which list it is, so neither can be served in place of the other.) The request carries nothing about your clients or your studio, over HTTPS
  only, with the same size cap, timeouts, deadline and redirect rules as adding from a link. Adding a plugin from the
  list fetches its manifest and package from the addresses the list gives, in order (GitHub, then lumenaureum.org), and
  every check below is the same whichever host answers.
- **Pictures in the store come from the same two places, and are checked too.** Discover and each plugin's page show
  an icon and pictures of the plugin. Each is named in the signed list by its SHA-256. The studio fetches one only when
  Discover or that plugin's page is open (the browser asks the studio, never another site: every picture is served
  from the studio's own address), from the folder the list came from, on the same two hosts in order. It keeps a
  picture only if its SHA-256 is the one listed, it is under its size cap (256 KB for an icon, 2 MB for another), and
  it is the PNG or JPEG its name says; it is served as that type only, with `nosniff`. A picture the list no longer
  names is never served. Kept pictures sit in `plugin-pictures/` beside the database: they are public.
- **The list is signed, and can't be passed off as a plugin.** The list carries an ML-DSA-87 signature by the same
  Lumen Aureum key that signs plugins, over everything in it written in one fixed form (sorted keys, no spaces), made
  with its own context string
  (`lumenaureum-catalog`, where a plugin's is `lumenaureum-plugin`; FIPS 204 domain separation). So a plugin's
  signature never checks out as a list, nor a list's as a plugin. A list whose signature does not check out is shown
  not at all.
- **No going back, and an end date.** Each list has a serial number that grows with every publish; the app keeps the
  highest one it has seen and refuses a list with a lower one, so an old list (with old versions in it) can't be
  served again in place of a newer one. Each list also has an expiry date, normally a year after it is issued: a list
  past it still shows, marked out of date, so a host that keeps serving a stale list is noticed.
- **The list and the plugin must agree.** Add and Update from the list go through the same add as a link: the plugin's
  own signature, your password and two-factor code, History. On top of that, the manifest must name the plugin and
  version on the list, and the package's SHA-256 must be the one the list gives.
- **Messages from a seller.** A plugin you bought may come sealed to your studio with a link to your own page at the
  seller (Walk Up Web, for Lumen Aureum's paid plugins), where you ask questions in a browser. The app keeps that
  link only if that seller is on Lumen Aureum's signed plugin list and the link is exactly under the seller's host and
  folder (https only, no other port, no subdomain, nothing else in the address). If the seller isn't on the list
  Lumen Aureum already has, adding the plugin fetches nothing: the app asks first ("One more thing"), and
  checks the list once only if you press Check now (or later, Check now in Settings, Plugins, or Browse plugins). Until
  then the link is kept aside and never used; a link the list doesn't confirm is dropped, and the plugin stays. The page is sealed under a passphrase
  that your studio and the seller each work out from their own key and the other's public key (static ECDH on P-384,
  then HKDF-SHA384), so it is never emailed or sent anywhere; Messages from the seller shows it, to open the page in a
  browser. Every half hour, as the gallery check does, the app fetches that one page's sealed contents from the
  seller's host and opens them itself; a new answer shows on your Today page until you read it. That request carries the
  page's
  ID and the key proof the page itself would send, and nothing about your studio, your clients or you. The seller's
  host only ever holds and serves ciphertext. If the host refuses the proof, the app waits a day before asking
  again. No other seller, host or address is ever asked. The same check reads which plugin versions your page lists:
  when one is newer than the plugin you have from that seller, you're told it is ready, and nothing is downloaded until
  you press Update (with your password and two-factor code); the sealed file then comes from your page's own folder
  and goes through every check a sealed plugin gets, and must be the version the page named. When you remove the last
  plugin you have from a seller, the app stops checking that seller and forgets the link and the messages. Before
  the list confirms a link, the app names it only by its host, as written in the link (an international name shows
  in its xn-- form, so no look-alike letters); after, by the name the signed list gives the seller. A link to your page
  pasted into Add from a link is recognized from the link alone (its form, or a seller's folder in the list the studio
  already has) and nothing is fetched. A seller's note on what changed in a version is shown as plain text, one line,
  at most 300 characters, with control and text-direction characters removed.
- **Buying a plugin.** Buy opens the seller's store page in your browser, with this studio's plugin key in the address
  (a public key: it can only lock things to this studio). The app itself sends nothing. From then on it looks for the
  order at the seller's host every half hour for two weeks. It asks for plain files (`pickup/<name>.bin`) whose names only
  this studio and the seller can work out: one for each plugin it waits for, and one for its newest order from that seller.
  An order finished by its Transaction ID names no plugin, so then it asks for each paid plugin the seller has on the list.
  The requests carry nothing about you, but the names are the same each time, so the seller's host can tell that the same
  studio is asking, and sees its internet address. A file found there is
  checked like any sealed plugin, and is added only when you press Add.
- **The paid note.** So that the studio can say an order was paid, the store link also carries a random number (192 bits,
  a new one for each order), after the `#`, a part of the address that browsers don't send to any server. When the
  checkout is complete, the store page sends that number to a small script on the seller's host. The script leaves an
  empty file named by a SHA-256 hash of the number, and keeps nothing else: not the number, and nothing about you, the
  order or the studio. While the app looks for its order, it looks for that file too. For the first half hour after the store
  opened it also looks each time you come back to the Plugins page, at most once in ten seconds for each seller. Once it finds it, it shows
  "Ordered, waiting for approval" and asks the host to delete the file. If it is never read, it goes after 30 days.
  What the host can learn: at some moment a checkout was completed in a browser at one internet address, and a studio at
  some address then asked about it, so it can connect the two. It can't tell from the note who you are or what you bought.
  A host that wanted to keep the number could. The note only changes what this screen says. A forged or missing one never
  makes, approves, matches or stops an order; without it, Buy stays, with **Already paid?** beside it.
- **Finishing an order.** For an order paid without the studio's key (on a phone, say), Finish the order sends the seller
  the Transaction ID on the receipt and this studio's plugin key, sealed so that only the seller can read them. The page
  shown after paying has the same ID. It is long and random, so having it shows that the order is yours. An invoice
  number counts up and could be guessed, so it is not accepted, and never gives an order to anyone.
- **Signed copies.** A plugin that has documents signed hands the studio the signed copy and its record when it is
  signed; the app keeps it in its encrypted database beside the document and deletes it with the document. While
  that plugin is off or removed, the app serves it itself from the document's row, so a signed document never needs
  the plugin's code to get out.
- **Withdrawn versions.** Each release of Lumen Aureum carries a list of plugin versions Lumen Aureum withdrew
  (`plugin_withdrawn.json`). A withdrawn version is never added, and an added one stops loading at the next sign-in,
  with a line in Settings, Plugins saying to update it.
- **If Lumen Aureum's signing key were stolen.** Adding a plugin no longer depends on a server setting (the
  `CRM_PLUGIN_ADD` switch is retired, with no replacement), so the signature, your password and two-factor code are
  what stand in the way. Someone holding the key could sign a plugin, or a list naming it, that the studio accepts. They
  still could not add it to your studio by themselves: adding needs you, signed in, with your password and a two-factor
  code, and it is written to History. They could not change a plugin you already added (it is checked from the
  database's own copy at every sign-in), turn one on (the switch is in the encrypted database), or make the studio fetch
  anything on its own but these: a seller's sealed page, at the address the signed list and your plugin's own link name;
  for two weeks after you open the store or finish an order, the order's file at that same seller; and the plugin list
  itself, weekly, if you said yes. A forged list could only offer a plugin under a believable name, with the same
  serial rules, at Lumen Aureum's own two addresses or one they control by other means. The answer to a stolen key is
  a release of Lumen Aureum with a new public key and the affected versions withdrawn.
- **Off until you turn it on.** An added plugin stays off until you turn it on in Settings, Plugins, or tick Turn it on
  now as you add it (after your password and two-factor code, like the add itself). While it is off,
  none of it runs: the app doesn't execute its code at all, and none of its files are written out. The switch is kept
  only in the encrypted database, so nothing in the data folder can turn a plugin on. Turning a plugin on or off
  restarts Lumen Aureum.
- **Its name is its own.** An added plugin can't take the name of a plugin built into Lumen Aureum, or of one loaded
  from `CRM_PLUGIN_DIRS`.
- `CRM_PLUGIN_DIRS` stays the developer's way in: plugins in those folders load unsigned, as before, because whoever
  can change the container's mounts and settings already controls the app.
- **Where it came from is the app's to say.** Settings, Plugins shows each plugin's origin on a line of its own:
  built into Lumen Aureum; added from Lumen Aureum (every added plugin is signed); or your own plugin, not signed, with its folder. A plugin
  sets its own name and description, so one from a `CRM_PLUGIN_DIRS` folder could call itself anything; the origin
  line is never taken from the plugin, so it can't pass itself off as one of Lumen Aureum's.

## Post-quantum readiness
Quantum computers able to break today's public-key encryption do not exist yet, but encrypted data can be copied now
and kept until they do. So Lumen Aureum protects anything long-lived with post-quantum encryption where a standard,
well-tested option exists. The table below names the parts that are not post-quantum yet. Every algorithm, where it is used and which
library does it is listed in [crypto-inventory.md](crypto-inventory.md).

### What we do
- Your photos, the database and both kinds of client delivery (online galleries and sealed files) use AES-256, which
  quantum computers do not meaningfully weaken.
- Your master key, each photo's key record, each session's key and your backups are sealed with ML-KEM-768 (NIST FIPS
  203) combined with X25519, in the standard `age` format, by the `age` program (v1.4.0).
- Sealed files use no public-key cryptography at all: a passphrase of ten words or more, PBKDF2-SHA-512, AES-256-GCM,
  and a SHA-384 fingerprint.
- Picks, drafts and a client closing their gallery are sealed under the gallery's link key alone (symmetric).
- Plugins, and the list of plugins Browse plugins shows, are signed with ML-DSA-87 (NIST FIPS 204).
- Connections to your studio use TLS 1.3 and prefer post-quantum key exchange (X25519MLKEM768, then
  SecP384r1MLKEM1024). The app's SFTP connections offer post-quantum key exchange first too.

### What we require
- Every studio upgrades its master key at the first sign-in after updating to 1.8, standing on a backup the app has
  checked first. The data key is replaced too, every earlier backup is sealed again to the new master key, every
  plain-folder session archive in the vault is sealed again to a new post-quantum session key (the old session key
  then deleted), and every photo sealed into the vault gets a new key, at home and on the second location. New studios
  start with post-quantum keys. Copies outside the app's reach (a provider's saved versions, snapshots, copies made
  elsewhere) keep the old seals: see operations.md.
- Nothing new is sealed to the older X25519 kind of key, from the moment 1.8 starts: not while the upgrade waits, and
  not after it. The one exception is the backup the upgrade stands on. Older keys are kept only to read what was
  sealed to them.
- Plugins must carry an ML-DSA-87 signature. A package signed only with Ed25519 is refused.
- Every new message sealed to your studio key (inquiries, print orders, private plugins) uses P-384. Older P-256
  messages can still be read but are never written.
- Your studio's own certificate is ECDSA P-384 (a P-256 one an earlier version made is replaced once, at the first
  start of 1.8).
- Connections to your studio are TLS 1.3 only, and never use P-256 or X25519 key exchange on their own.

### Where we give flexibility
- **Require post-quantum connections** (Settings, System; off by default). When on, a browser without post-quantum key
  exchange cannot connect to your studio. Current Chrome, Edge and Firefox can; older browsers, such as Safari on macOS
  Monterey, would be refused. With it off, those browsers connect with ECDH P-384. It can't be turned on from a
  browser that doesn't already connect with post-quantum key exchange; there is no server setting to get past it, since
  another browser is the way back in.
- **Sealed file delivery** is optional, per session. Choosing it gives up the online gallery for that session. Its
  passphrase is ten words by default; you can choose 12 or 14 (Settings, Branding), never fewer.
- **The old master key.** Without it at hand, the upgrade still runs; what only the old key opens (earlier backups,
  sessions and photos already sealed into the vault) stays on it until you type it.
- **A photo that doesn't check out** at the end of the upgrade is named; you may finish the upgrade after saying you
  know it doesn't open, and every page names it until it does.

### Where we stand (2.0)

| Area | What we use | Best standard option available today | Status |
|---|---|---|---|
| Photos, database, galleries | AES-256 | AES-256 | Up to date |
| Sealed files, and the sealed exports (client list, accountant files, one client's record) | AES-256, PBKDF2-SHA-512, SHA-384; no public keys | same | Up to date |
| Master key, key records, backups | ML-KEM-768 + X25519 (`age`) | same | Up to date |
| Picks, drafts, a client closing their gallery | the link key only (symmetric) | same | Up to date |
| Plugin signatures | ML-DSA-87 | ML-DSA-87 | Up to date |
| Connections to your studio | TLS 1.3, post-quantum key exchange preferred; ECDSA P-384 certificate | same; browsers do not accept post-quantum certificates yet | Key exchange up to date; certificate waiting on browsers |
| Messages sealed to your studio key (inquiries, print orders, private plugins) | ECDH P-384 (print orders also mix in the link key) | browsers offer no post-quantum encryption in WebCrypto yet | Interim: waiting on browsers |
| Your page at a plugin's seller, and orders finished from the studio | ECDH P-384 (the page's key comes from it, and its link travels inside the plugin sealed to your studio) | same as above | Interim, as above. Holds your name, order and questions, never client data |
| SFTP to your web host | post-quantum key exchange offered first | same | Depends on your web host |
| Your web host and storage provider | their own settings | varies | Outside our control; everything stored there is already encrypted |
| Release image signatures | Sigstore (ECDSA) | not post-quantum yet | Waiting on Sigstore |

### Keeping it current
- Every release refreshes this table and the inventory; anything "interim" says what it is waiting on.
- When a post-quantum option is standardized and offered by the standard libraries and browsers we rely on, we move
  to it, and retire the older algorithm with notice in the release notes.
- We aim to be well ahead of the industry's 2030-2031 targets.

### Browser messages and plugins, in detail
What each public-key step guards, what it uses from 1.8, and what is still to come. (The master key, photo key
records and backups are covered under "Quantum computers, and the master key's kind" above.)

| What | Guards | From 1.8 | Quantum computer | Next |
|---|---|---|---|---|
| Studio page inquiries (LAS2 mode 02) | a visitor's name, contact and message, while they wait on the web host and in its backups | ECDH **P-384**, HKDF-SHA384, AES-256-GCM | **broken**, as P-256 is: someone who keeps a copy today could read it once one exists | LAS3 on a standardized ML-KEM construction once every browser has ML-KEM in WebCrypto |
| Print orders (LAS2 mode 03) | an order's details | P-384 **and** the gallery's 256-bit link key, mixed into one key | safe while the link stays private (the link key is symmetric) | LAS3 with inquiries |
| Picks, drafts, a client closing their gallery (LAS2 mode 01) | the client's choices | the link key only, HKDF-SHA384 | safe (symmetric) | none needed |
| Plugin packages sealed to one studio (LAS2 mode 02) | a private plugin's code, on whatever host carries it | P-384 | broken (code, not client data) | LAS3; the sealer is a Python tool, so it need not wait for browsers |
| Plugin signatures | which code may run inside the studio | **ML-DSA-87** required; from 1.8.3 the only one | safe (ML-DSA-87, FIPS 204) | none needed |

**P-384 is a short-term measure, not post-quantum protection.** Browsers offer no post-quantum key exchange in their
built-in cryptography yet, and Lumen Aureum ships no homemade or script-library cryptography, so the inquiry form
cannot use ML-KEM today. P-384 is the larger standard curve for the interim where post-quantum is not yet possible: it
answers the concern about smaller curves such as P-256, and does nothing against a quantum computer (a larger curve is
not a quantum fix). What it protects in practice: inquiries are small, are collected and removed from the host at the
next check, and from then on are kept only in the encrypted database (AES-256, which a quantum computer does not
break). The exposure is a copy someone takes from the host, or a host's backup, before collection.

**No P-256 sealing left.** From 1.8 nothing in the app or its pages seals to a P-256 key. Messages sealed before
(LAS1) still open: the app keeps the older P-256 studio key only for that, and a key opens only its own version, so a
LAS1 message can't be passed off as LAS2. The studio page's form uses the P-384 key once the page is uploaded again
(Settings, Studio page asks for it while the form on the host is an earlier one); the host then accepts only the new
key's ID. Gallery pages get the new script at the release's refit, without anything to do. From the 1.8.0 host
scripts the web host refuses any new LAS1 message, whatever its purpose (the refit puts the 1.8 pages and scripts up
together); the app still opens the LAS1 messages it already kept.

**Plugin signing moved to one post-quantum key.** In 1.8 a package carried two independent signatures over the same
bytes, ML-DSA-87 (required) and Ed25519 (optional, checked when present), so one package still installed on 1.7.
From 1.8.3 the Ed25519 key is retired: the app carries only the ML-DSA-87 key, and new packages are signed with it
alone, so they no longer install on 1.7. A studio still on 1.7 accepts Ed25519-only packages, which is why staying
current matters.

## The demo studio
A fresh install's first page offers **Try the demo** beside **Set up my studio** (added in 1.8.3). The demo opens a
studio of made-up clients, sessions, and a gallery without the setup walk. It is never a real studio, and nothing in
it can become one.

**What we do.** The demo has no owner account, password, two-factor, master key, or keyring file. Its data key is
random, made when the demo starts, and held in memory only; the database, photos, and gallery files it writes are
encrypted with it as a real studio's are, so once the app stops nothing the demo wrote can be read. A plain marker
file beside the data (`demo.json`, holding only what each data folder held before the demo started, and no secrets)
says a demo is open; at the next start the app erases what the demo left, since its key is gone. The demo's sample
photos are drawn by the app itself (skies and hills, no people) and its clients are made up.

**Who can open it.** Only the browser that started it: a random token (256 bits) in a cookie that scripts can't read,
sent only over HTTPS and only to this site, compared with its SHA-256 hash in memory. We chose this over a one-time
password shown on screen: a NAS install is on the network, and a password on a screen is a thing someone nearby can
read and type; the cookie never shows. Any other browser on the network gets a page saying a demo is open; it can't
see the demo, and it can erase it only with the **setup code** (from the app's log, or `SETUP-CODE.txt` in the data
folder), the same proof the owner account asks for, with the same limit on tries. So a demo started by someone else
on the network never keeps the owner out, and the setup code stays required to set up the studio. A browser whose
cookie was cleared uses the same page.

**What we require.** Nothing leaves a demo studio: no backup location, web host, or second copy can be set up (and
every backup or web host connection is refused underneath, whatever asks for it); no phone notices; no sending to a
calendar; no studio page; no plugin added; no settings file or client list brought in; no restore. There are no
backups, since there is no master key to seal them to. Gallery emails and letters open in your own mail program, as
always; the demo's addresses are all at example.com, which no one receives.

**Leaving it.** **Set up my studio for real**, on every page of the demo, erases it entirely: the key leaves memory,
every sign-in ends, and every file and folder that appeared after the demo started is removed (what was there before
is left as it was). Then normal setup starts, with the setup code, password, two-factor, and master key. A demo is
never converted into a studio: real client data never lives in a studio that skipped setup. The erase refuses to run
once an owner's keyring exists, so a real studio is never erased as a demo.

## One process
The data key lives in the memory of one process. Run the app as a single process (threads are fine); several worker
processes would each need their own sign-in.

Adding or removing a plugin restarts that process gracefully: the server starts a new one, then the old one finishes
what it is doing and stops (the server itself keeps running). The new process holds no key, so Lumen Aureum is locked
until you sign in again. Where the app can't ask the server for this, Settings, Plugins says to restart Lumen Aureum.

## What is in the image
Only what the app runs on: Python, the libraries PDFs are drawn with (Pango and the fonts), and time zone data. Each
extra system package is one more set of security fixes to keep up with. From 1.6.0 the image has no curl: it, and the
LDAP, Kerberos, SSH, and RTMP libraries it pulls in, carried every critical known vulnerability in the image. The health
check is the app's own probe (`healthcheck.py`, standard library only), which asks `/healthz` on the container's own
address and nothing else. Every image build takes the Debian security fixes published up to that day.

**SQLCipher is built in the image, without library loading.** The database's encryption comes from the `sqlcipher3`
package. The image does not use its ready-made wheel: it builds it from the source package pinned (with its hash) in
`requirements.lock`, with `SQLITE_OMIT_LOAD_EXTENSION`, so the database engine has no way to load a native library (no
`enable_load_extension`, no SQL `load_extension()`, for any connection, a plugin's `ctx.connect()` included). The build
stops unless the driver it made refuses. Built so, it uses the system's OpenSSL (`libcrypto`), the same Debian copy HTTPS
uses: Debian's security updates reach it with every image build, and the image scans see it. A test
(`tests/test_sqlcipher_openssl.py`, run on every build) checks that SQLCipher uses that copy and that it is no older than
a pinned minimum. (The ready-made wheel a developer's virtualenv uses carries its own OpenSSL, 3.6.0 in sqlcipher3 0.6.5;
there the same test pins that copy's minimum instead.)
`cryptography` carries its own too (4.0.3 in 50.0.2), pinned the same way by `tests/test_cryptography_openssl.py`.

**Release checks.** Every release image is scanned before it is published: Python packages with pip-audit, the image
with Trivy, and its list of contents (the SBOM) with Grype. Grype's full report goes into the release's summary, and
any critical vulnerability that already has a fix stops the release until the image is rebuilt with it.

If your compose file or app catalog runs its own health check with curl, it fails from 1.6.0: use
`python /app/healthcheck.py` instead (it works on 1.5.2 and later).
