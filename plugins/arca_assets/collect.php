<?php
// The one-time collect of a sealed file (one folder c-<id>/ per set of parts). The only script in the folder and the
// only way to its files: the parts wait as arca-<n>.bin, a collected part becomes claimed-<n>-<16 hex>.bin, and the
// state (state.php) begins with a PHP exit line, so fetching it shows nothing. .htaccess refuses every name but this
// script. The files are ciphertext; the passphrase reaches the client by letter, never through this host.
//
//   GET  (no p)        the landing page: each part's live state. A GET never collects anything (link previews).
//   POST part=<n>      the collect: rename arca-<n>.bin to claimed-<n>-<h>.bin. rename() in one folder is atomic, so
//                      exactly one of two simultaneous collects wins; the other is told the part was already
//                      collected (410). The winner gets a token (32 random bytes) in a cookie that only this folder,
//                      only over HTTPS, only from this site and never a script can read; its SHA-384 is kept in the
//                      state. Answer: 303 See Other to collect.php?p=<n>, so the download starts from the client's
//                      own click. Only when the browser sent no cookie on the page (cookies refused) does the token
//                      travel in the address instead (?t=). The state notes which way the token went (m<n>), and a part
//                      whose token went in the cookie never takes ?t= (the address form is for cookie-less browsers only).
//   GET  ?p=<n>        the download, for the token holder only, with byte ranges (resume, parallel and repeated
//                      ranges). Once every byte has gone out at least once the part is done (collected).
//   GET  ?s=1          nothing but the clean-up below (the app's regular check asks it, then reads state.php).
//
// The clean-up runs on every request: a collected part is deleted 1 hour after it was done, an unfinished one 24 hours
// after it was collected, and a part nobody collected once the set's window has passed (state until=, from the app).
// HTTPS only (as the web server reports it, never a request header): over plain HTTP every answer is 403, so the
// cookie's Secure flag always holds. Without the lock, or when the state can't be saved, the answer is 503 (try again).
header('X-Collect-Script: 1');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
// same-origin, not no-referrer: under no-referrer a browser sends the Collect form's POST with Origin: null (Safari
// 17.6 and Edge 158 seen 2026-12-03), which the Origin check below refuses. The link still never leaves this site.
header('Referrer-Policy: same-origin');
header('X-Robots-Tag: noindex, nofollow');
header('X-Frame-Options: DENY');
define('EXIT_LINE', "<?php exit; ?>\n");
define('HOLD_DONE', 3600);          // a collected part stays this long after it was done (resume, a second save)
define('HOLD_CLAIMED', 86400);      // an unfinished collect stays this long after the collect
define('MAX_PARTS', 99);

// HTTPS as the web server itself says it, never as a request says it: a client can send X-Forwarded-Proto,
// X-Forwarded-SSL, CF-Visitor or Forwarded with any value, so none of them is read (security review, 2026-12-03). Behind
// a proxy or CDN, the host must be reached over HTTPS from the proxy too (Cloudflare: Full (strict)), or the server
// itself must be set to report HTTPS (most hosts' control panels do it for their own proxy).
function is_https() {
    $s = $_SERVER;
    if (!empty($s['HTTPS']) && strtolower((string)$s['HTTPS']) !== 'off') { return true; }
    if (isset($s['REQUEST_SCHEME']) && strtolower((string)$s['REQUEST_SCHEME']) === 'https') { return true; }
    if ((string)($s['SERVER_PORT'] ?? '') === '443') { return true; }
    return false;
}

// The answer when the lock can't be taken or the state can't be saved: nothing is collected or changed, and the
// client is asked to try again (security review L5: never carry on without the lock or with a state that says
// something other than what happened).
function busy() {
    http_response_code(503);
    header('Retry-After: 60');
    header('Content-Type: text/plain; charset=utf-8');
    echo "Something went wrong on the website, so nothing was collected. Please try again in a minute.\n";
    exit;
}

// The state: after the exit line, one "name=value" a line. parts, until (the window, a Unix time), studio (its name,
// base64url of UTF-8, optional), contact (an email, optional), and per part p<n>:
//   waiting | claimed:<sha384(token)>:<claimed at> | done:<sha384(token) or ->:<claimed at>:<done at>
//   | unfinished:<claimed at>:<deleted at> | expired:<deleted at>
// and while it is claimed, r<n>: the byte ranges sent so far (a-b,c-d), so "done" means every byte went out once.
// While a token is held, m<n>: how it reached the browser, cookie or url (a claim from before 1.8.0 has none, and keeps
// taking ?t= as it did).
function read_state() {
    $raw = @file_get_contents(__DIR__ . '/state.php');
    if ($raw === false || strncmp($raw, EXIT_LINE, 15) !== 0) { return false; }
    $st = [];
    foreach (explode("\n", (string)substr($raw, 15)) as $line) {
        $i = strpos($line, '=');
        if ($i === false) { continue; }
        $k = substr($line, 0, $i);
        if (preg_match('/^(v|parts|until|studio|contact|[prm][0-9]{1,2})$/', $k)) { $st[$k] = rtrim(substr($line, $i + 1), "\r"); }
    }
    if (!isset($st['parts'], $st['until']) || !ctype_digit($st['parts']) || !ctype_digit($st['until'])) { return false; }
    $n = (int)$st['parts'];
    if ($n < 1 || $n > MAX_PARTS) { return false; }
    return $st;
}

function write_state($st) {
    $out = EXIT_LINE;
    foreach ($st as $k => $v) { $out .= $k . '=' . $v . "\n"; }
    $tmp = __DIR__ . '/state.php.' . bin2hex(random_bytes(6)) . '.tmp';
    if (@file_put_contents($tmp, $out) === false) { @unlink($tmp); return false; }
    if (!@rename($tmp, __DIR__ . '/state.php')) { @unlink($tmp); return false; }
    return true;
}

// Every change to the state is made under one lock (lock.php, empty), then written whole (a temporary file renamed
// over it), so a reader never sees half of it. The collect itself does not rely on the lock: rename() decides it. No
// lock, no change: locked() returns 'busy' without running $work, and the request is refused (busy()) rather than
// carried on without it (only after a download has gone out is there nothing left to refuse).
function locked($work) {
    $fh = @fopen(__DIR__ . '/lock.php', 'c');
    if ($fh === false) { return 'busy'; }
    if (!flock($fh, LOCK_EX)) { fclose($fh); return 'busy'; }
    try {
        $st = read_state();
        $r = $st === false ? false : $work($st);
    } finally {
        flock($fh, LOCK_UN);
        fclose($fh);
    }
    return $r;
}

function part_of($st, $n) {
    $v = isset($st['p' . $n]) ? (string)$st['p' . $n] : 'waiting';
    $f = explode(':', $v);
    $s = ['state' => $f[0], 'hash' => '', 'claimed' => 0, 'done' => 0, 'at' => 0];
    if ($f[0] === 'claimed' && count($f) === 3 && preg_match('/^[0-9a-f]{96}$/', $f[1]) && ctype_digit($f[2])) {
        $s['hash'] = $f[1]; $s['claimed'] = (int)$f[2];
    } elseif ($f[0] === 'done' && count($f) === 4 && preg_match('/^([0-9a-f]{96}|-)$/', $f[1]) && ctype_digit($f[2]) && ctype_digit($f[3])) {
        $s['hash'] = $f[1] === '-' ? '' : $f[1]; $s['claimed'] = (int)$f[2]; $s['done'] = (int)$f[3];
    } elseif ($f[0] === 'unfinished' && count($f) === 3 && ctype_digit($f[1]) && ctype_digit($f[2])) {
        $s['claimed'] = (int)$f[1]; $s['at'] = (int)$f[2];
    } elseif ($f[0] === 'expired' && count($f) === 2 && ctype_digit($f[1])) {
        $s['at'] = (int)$f[1];
    } elseif ($f[0] !== 'waiting') {
        $s['state'] = 'waiting';           // unreadable: treated as waiting, so only a real file can be collected
    }
    return $s;
}

function claimed_name($n, $hash) {
    return __DIR__ . '/claimed-' . $n . '-' . substr($hash, 0, 16) . '.bin';
}

function drop_claimed($n) {
    foreach ((array)glob(__DIR__ . '/claimed-' . $n . '-*.bin') as $f) {
        if (preg_match('/^claimed-[0-9]{1,2}-[0-9a-f]{16}\.bin$/', basename((string)$f))) { @unlink($f); }
    }
}

// The clean-up (every request): what has passed its time is deleted and the state says so.
function expire() {
    return locked(function ($st) {
        $now = time();
        $changed = false;
        for ($n = 1; $n <= (int)$st['parts']; $n++) {
            $p = part_of($st, $n);
            if ($p['state'] === 'waiting' && $now > (int)$st['until']) {
                @unlink(__DIR__ . '/arca-' . $n . '.bin');
                drop_claimed($n);
                $st['p' . $n] = 'expired:' . $now;
                $changed = true;
            } elseif ($p['state'] === 'waiting' && !is_file(__DIR__ . '/arca-' . $n . '.bin')) {
                // collected, but the state was never written (the script stopped between the two): the claimed
                // file's time (set at the collect) stands for when, and it goes after the unfinished hold
                foreach ((array)glob(__DIR__ . '/claimed-' . $n . '-*.bin') as $f) {
                    $t = (int)@filemtime((string)$f);
                    if ($t > 0 && $now > $t + HOLD_CLAIMED) {
                        drop_claimed($n);
                        $st['p' . $n] = 'unfinished:' . $t . ':' . $now;
                        unset($st['m' . $n]);
                        $changed = true;
                    }
                }
            } elseif ($p['state'] === 'claimed' && $now > $p['claimed'] + HOLD_CLAIMED) {
                drop_claimed($n);
                $st['p' . $n] = 'unfinished:' . $p['claimed'] . ':' . $now;
                unset($st['r' . $n], $st['m' . $n]);
                $changed = true;
            } elseif ($p['state'] === 'done' && $p['hash'] !== '' && $now > $p['done'] + HOLD_DONE) {
                drop_claimed($n);
                $st['p' . $n] = 'done:-:' . $p['claimed'] . ':' . $p['done'];
                unset($st['m' . $n]);
                $changed = true;
            }
        }
        if ($changed && !write_state($st)) { return 'busy'; }
        return $st;
    });
}

function cookie_path() {
    $u = (string)parse_url((string)($_SERVER['REQUEST_URI'] ?? '/'), PHP_URL_PATH);
    if (substr($u, -12) === '/collect.php') { $u = substr($u, 0, -11); }
    elseif (substr($u, -1) !== '/') { $u = substr($u, 0, (int)strrpos($u, '/') + 1); }
    return preg_match('#^/[A-Za-z0-9/._~-]*$#', $u) && strpos($u, '//') === false ? $u : false;
}

function set_cookie($name, $value, $age) {
    $path = cookie_path();
    if ($path === false) { return false; }
    header('Set-Cookie: ' . $name . '=' . $value . '; Max-Age=' . $age . '; Path=' . $path . '; Secure; HttpOnly; SameSite=Strict', false);
    return true;
}

function cookie_token($n) {
    $c = isset($_COOKIE['t' . $n]) ? (string)$_COOKIE['t' . $n] : '';
    return preg_match('/^[A-Za-z0-9_-]{43}$/', $c) ? $c : '';
}

function holds($p, $tok) {
    return $tok !== '' && $p['hash'] !== '' && hash_equals($p['hash'], hash('sha384', $tok));
}

function e($s) { return htmlspecialchars((string)$s, ENT_QUOTES, 'UTF-8'); }

function studio_bits($st) {
    $name = '';
    if (isset($st['studio']) && preg_match('/^[A-Za-z0-9_-]{1,400}$/', $st['studio'])) {
        $d = base64_decode(strtr($st['studio'], '-_', '+/'), true);
        if ($d !== false && preg_match('//u', $d) && !preg_match('/[\x00-\x1f\x7f]/', $d)) { $name = $d; }
    }
    $c = isset($st['contact']) ? (string)$st['contact'] : '';
    if (!($c !== '' && strlen($c) <= 254 && filter_var($c, FILTER_VALIDATE_EMAIL) && !preg_match('/["\'<>\\\\]/', $c))) { $c = ''; }
    return [$name, $c];
}

function contact_line($st) {
    list($name, $c) = studio_bits($st);
    $who = $name !== '' ? e($name) : 'the studio';
    return 'Please contact ' . $who . ($c !== '' ? ' at <a href="mailto:' . e($c) . '">' . e($c) . '</a>' : '') . '.';
}

// The small script that covers the collect buttons on a phone or tablet (a touch-only screen, or a phone's browser
// name). The page's own Content-Security-Policy allows this script and no other (its SHA-384).
define('PHONE_JS', "(function(){var u=navigator.userAgent||'',m=window.matchMedia,t=m&&m('(pointer: coarse)').matches&&!m('(any-pointer: fine)').matches;if(t||/iPhone|iPad|iPod|Android|Mobile/.test(u)||(navigator.maxTouchPoints>1&&/Macintosh/.test(u)))document.body.className+=' phone';})();");
define('PAGE_CSS', "body{font:17px/1.5 -apple-system,BlinkMacSystemFont,\"Segoe UI\",sans-serif;margin:0;padding:32px 16px;color:#222;background:#fafaf8}"
    . "main{max-width:34em;margin:0 auto}code{font:15px ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}h1{font-size:1.5em;font-weight:600;margin:0 0 .3em}.from{color:#666;margin:0 0 1.4em}"
    . ".parts{margin:1.4em 0}.part{margin:.6em 0}button,.btn{font:inherit;font-size:1.05em;padding:.7em 1.3em;border:0;border-radius:6px;background:#1d4f91;color:#fff;cursor:pointer;display:inline-block;text-decoration:none}"
    . ".got{display:inline-block;padding:.7em 0;color:#555}.gone{display:inline-block;padding:.7em 0;color:#8a4b00}"
    . ".how{border-top:1px solid #ddd;padding-top:1em;color:#333}.how li{margin:.3em 0}"
    . ".pc{position:absolute;opacity:0;width:1px;height:1px}.ask{display:none;background:#fff3d6;border-radius:8px;padding:1em 1.2em}"
    . ".phone .ask{display:block}.phone .parts{display:none}.phone .pc:checked~.ask{display:none}.phone .pc:checked~.parts{display:block}"
    . "@media (prefers-color-scheme:dark){body{background:#1b1b1b;color:#e6e6e6}.from,.got{color:#aaa}.how{color:#ddd;border-color:#444}.ask{background:#3a3220}a{color:#9cc2ff}}");

function page($code, $title, $body, $st, $extra_head = '') {
    http_response_code($code);
    header('Content-Type: text/html; charset=utf-8');
    $phone = preg_match('/iPhone|iPad|iPod|Android|Mobile/', (string)($_SERVER['HTTP_USER_AGENT'] ?? '')) ? 'phone' : '';
    header("Content-Security-Policy: default-src 'none'; script-src 'sha384-" . base64_encode(hash('sha384', PHONE_JS, true))
        . "'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'");
    list($name) = $st === false ? [''] : studio_bits($st);
    echo '<!doctype html><html lang="en" data-collect="1"><head><meta charset="utf-8">'
        . '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">'
        . '<meta name="referrer" content="same-origin">' . $extra_head . '<title>' . e($title) . '</title><style>' . PAGE_CSS . '</style></head>'
        . '<body class="' . $phone . '"><main>' . ($name !== '' ? '<p class="from">' . e($name) . '</p>' : '') . $body
        . '</main><script>' . PHONE_JS . '</script></body></html>';
    exit;
}

function refuse($code, $title, $line, $st) {
    page($code, $title, '<h1>' . e($title) . '</h1><p>' . $line . '</p>' . ($st !== false ? '<p>' . contact_line($st) . '</p>' : '')
        . '<p><a href="./">Back to the collect page</a></p>', $st);
}

if (!is_https()) {
    http_response_code(403);
    header('Content-Type: text/plain; charset=utf-8');
    echo "This page opens only over a secure connection (https).\n";
    exit;
}

$method = (string)($_SERVER['REQUEST_METHOD'] ?? 'GET');
$st = expire();
if ($st === 'busy') { busy(); }
if ($st === false) { http_response_code(410); header('Content-Type: text/plain; charset=utf-8'); echo "Nothing to collect here.\n"; exit; }
$parts = (int)$st['parts'];

if (isset($_GET['s'])) { http_response_code(204); exit; }            // the app's check: the clean-up above, nothing else

// ---------------------------------------------------------------------------------------------------------- collect
if ($method === 'POST') {
    // only from this site's own page (Origin, as inquiry.php checks it); no Origin at all (an older browser) is let through
    $org = (string)($_SERVER['HTTP_ORIGIN'] ?? '');
    if ($org !== '') {
        $oh = strtolower((string)parse_url($org, PHP_URL_HOST));
        $op = parse_url($org, PHP_URL_PORT);
        $mine = [];
        foreach (['HTTP_HOST', 'HTTP_X_FORWARDED_HOST'] as $k) {
            foreach (explode(',', (string)($_SERVER[$k] ?? '')) as $h) { $h = strtolower(trim($h)); if ($h !== '') { $mine[] = $h; } }
        }
        if ($oh === '' || (!in_array($oh . ($op ? ':' . $op : ''), $mine, true) && !in_array($oh, $mine, true))) { http_response_code(403); exit; }
    }
    if (strtolower((string)($_SERVER['HTTP_SEC_FETCH_SITE'] ?? '')) === 'cross-site') { http_response_code(403); exit; }
    $n = isset($_POST['part']) && is_string($_POST['part']) && preg_match('/^[1-9][0-9]?$/', $_POST['part']) ? (int)$_POST['part'] : 0;
    if ($n < 1 || $n > $parts) { refuse(404, 'Not found', 'There is no such part here.', $st); }
    $p = part_of($st, $n);
    if (holds($p, cookie_token($n)) && is_file(claimed_name($n, $p['hash']))) {   // this browser collected it: resume
        http_response_code(303);
        header('Location: collect.php?p=' . $n);
        exit;
    }
    $tok = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
    $h = hash('sha384', $tok);
    // the page's own cookie (ck) came with this collect, so the browser keeps cookies: the token stays out of the address
    $by_cookie = isset($_COOKIE['ck']);
    $won = locked(function ($st2) use ($n, $h, $by_cookie) {
        $p2 = part_of($st2, $n);
        if ($p2['state'] !== 'waiting') { return false; }
        if (!@rename(__DIR__ . '/arca-' . $n . '.bin', claimed_name($n, $h))) {
            return is_file(__DIR__ . '/arca-' . $n . '.bin') ? 'busy' : false;   // still there: the host refused
        }
        @touch(claimed_name($n, $h));                     // its time is the collect's (expire(), if the state is lost)
        $st2['p' . $n] = 'claimed:' . $h . ':' . time();
        $st2['m' . $n] = $by_cookie ? 'cookie' : 'url';
        unset($st2['r' . $n]);
        if (!write_state($st2)) {                         // the state can't say so: the part goes back, nothing collected
            @rename(claimed_name($n, $h), __DIR__ . '/arca-' . $n . '.bin');   // if even that fails, expire() ends it
            return 'busy';
        }
        return true;
    });
    if ($won === 'busy') { busy(); }
    if (!$won) {
        $p = part_of(read_state() ?: $st, $n);
        if ($p['state'] === 'expired') {
            refuse(410, 'No longer available', 'This sealed file was not collected in time and has been removed.', $st);
        }
        refuse(410, 'Already collected', 'This part was already collected.', $st);
    }
    set_cookie('t' . $n, $tok, 2 * HOLD_CLAIMED);
    http_response_code(303);
    header('Location: collect.php?p=' . $n . ($by_cookie ? '' : '&t=' . $tok));
    exit;
}

if ($method !== 'GET' && $method !== 'HEAD') { http_response_code(405); header('Allow: GET, HEAD, POST'); exit; }

// ---------------------------------------------------------------------------------------------------------- download
if (isset($_GET['p'])) {
    $n = is_string($_GET['p']) && preg_match('/^[1-9][0-9]?$/', $_GET['p']) ? (int)$_GET['p'] : 0;
    if ($n < 1 || $n > $parts) { refuse(404, 'Not found', 'There is no such part here.', $st); }
    $p = part_of($st, $n);
    $tok = cookie_token($n);
    // ?t= only without the cookie, and only for a part whose token went out in the address (a browser that refuses
    // cookies): a part collected in cookie mode never takes a token from the address
    $url_ok = !isset($st['m' . $n]) || $st['m' . $n] === 'url';
    if ($tok === '' && $url_ok && !isset($_COOKIE['t' . $n]) && isset($_GET['t']) && is_string($_GET['t']) && preg_match('/^[A-Za-z0-9_-]{43}$/', $_GET['t'])) {
        $tok = $_GET['t'];
    }
    $f = $p['hash'] !== '' ? claimed_name($n, $p['hash']) : '';
    if (!holds($p, $tok) || !is_file($f)) {
        if ($p['state'] === 'waiting') {
            refuse(403, 'Not collected yet', 'Press the collect button on the collect page first.', $st);
        }
        refuse(403, 'Already collected', 'This part was collected in another browser, or its time to download has passed.', $st);
    }
    $size = (int)filesize($f);
    $etag = '"' . substr($p['hash'], 0, 16) . '-' . $size . '"';
    $lm = gmdate('D, d M Y H:i:s', (int)$p['claimed']) . ' GMT';
    $start = 0;
    $end = $size - 1;
    $ranged = false;
    $range = trim((string)($_SERVER['HTTP_RANGE'] ?? ''));
    $ifr = trim((string)($_SERVER['HTTP_IF_RANGE'] ?? ''));
    // one range (bytes=a-b, a-, -n) is answered 206; several in one request, or one that names another copy
    // (If-Range), get the whole file (200), which every browser accepts
    if ($range !== '' && ($ifr === '' || $ifr === $etag || $ifr === $lm) && preg_match('/^bytes=([0-9]{0,15})-([0-9]{0,15})$/', $range, $m)
        && ($m[1] !== '' || $m[2] !== '')) {
        if ($m[1] === '') {
            $start = max(0, $size - (int)$m[2]);
            if ((int)$m[2] === 0) { $start = $size; }
        } else {
            $start = (int)$m[1];
            if ($m[2] !== '') { $end = min((int)$m[2], $size - 1); }
        }
        if ($start >= $size || $start > $end) {
            http_response_code(416);
            header('Content-Range: bytes */' . $size);
            exit;
        }
        $ranged = true;
    }
    $file = $parts > 1 ? 'Sealed photos - Part ' . $n . ' of ' . $parts . '.html' : 'Sealed photos.html';
    http_response_code($ranged ? 206 : 200);
    header('Content-Type: application/octet-stream');
    header('Content-Disposition: attachment; filename="' . $file . '"');
    header('Accept-Ranges: bytes');
    header('ETag: ' . $etag);
    header('Last-Modified: ' . $lm);
    header('Content-Length: ' . ($end - $start + 1));
    if ($ranged) { header('Content-Range: bytes ' . $start . '-' . $end . '/' . $size); }
    if ($method === 'HEAD') { exit; }
    @ini_set('zlib.output_compression', '0');
    if (function_exists('apache_setenv')) { @apache_setenv('no-gzip', '1'); }
    while (ob_get_level() > 0) { ob_end_clean(); }
    @set_time_limit(0);
    ignore_user_abort(true);                         // to note what went out, even when the browser stops it
    $fh = @fopen($f, 'rb');
    $sent = 0;
    if ($fh !== false) {
        fseek($fh, $start);
        $left = $end - $start + 1;
        while ($left > 0 && !feof($fh)) {
            $buf = fread($fh, (int)min(262144, $left));
            if ($buf === false || $buf === '') { break; }
            echo $buf;
            flush();
            if (connection_aborted()) { break; }
            $sent += strlen($buf);
            $left -= strlen($buf);
        }
        fclose($fh);
    }
    if ($sent > 0) {
        // what went out joins the ranges sent so far; once they cover the file, the part is done (its first time only)
        locked(function ($st2) use ($n, $start, $sent, $size, $p) {
            $p2 = part_of($st2, $n);
            if ($p2['state'] !== 'claimed' || $p2['hash'] !== $p['hash']) { return false; }
            $got = [[$start, $start + $sent - 1]];
            foreach (explode(',', isset($st2['r' . $n]) ? (string)$st2['r' . $n] : '') as $r) {
                if (preg_match('/^([0-9]{1,15})-([0-9]{1,15})$/', $r, $m2)) { $got[] = [(int)$m2[1], (int)$m2[2]]; }
            }
            usort($got, function ($a, $b) { return $a[0] <=> $b[0]; });
            $merged = [];
            foreach ($got as $g) {
                $k = count($merged) - 1;
                if ($k >= 0 && $g[0] <= $merged[$k][1] + 1) { $merged[$k][1] = max($merged[$k][1], $g[1]); }
                else { $merged[] = $g; }
            }
            if ($merged[0][0] === 0 && $merged[0][1] >= $size - 1) {
                $st2['p' . $n] = 'done:' . $p2['hash'] . ':' . $p2['claimed'] . ':' . time();
                unset($st2['r' . $n]);
            } else {
                $st2['r' . $n] = implode(',', array_map(function ($g) { return $g[0] . '-' . $g[1]; }, array_slice($merged, 0, 64)));
            }
            write_state($st2);
            return true;
        });
    }
    exit;
}

// ---------------------------------------------------------------------------------------------------------- landing
// The page's own cookie: when it comes back with the collect, the browser keeps cookies (the token stays out of the
// address). Nothing about the parts changes on a GET.
set_cookie('ck', '1', 30 * 86400);
$live = false;
$rows = '';
for ($n = 1; $n <= $parts; $n++) {
    $p = part_of($st, $n);
    $label = $parts > 1 ? 'Part ' . $n . ' of ' . $parts . ': ' : '';
    if ($p['state'] === 'waiting' && is_file(__DIR__ . '/arca-' . $n . '.bin')) {
        $rows .= '<form class="part" method="post" action="collect.php"><input type="hidden" name="part" value="' . $n . '"><button type="submit">'
            . ($parts > 1 ? 'Collect part ' . $n : 'Collect your sealed file') . '</button></form>';
    } elseif (($p['state'] === 'claimed' || $p['state'] === 'done') && $p['hash'] !== '' && is_file(claimed_name($n, $p['hash']))
              && holds($p, cookie_token($n))) {
        $rows .= '<p class="part"><a class="btn" href="collect.php?p=' . $n . '">' . e($label) . 'Resume download</a></p>';
    } elseif ($p['state'] === 'expired') {
        $rows .= '<p class="part"><span class="gone">' . e($label) . 'No longer available</span></p>';
    } else {
        if (($p['state'] === 'claimed' || $p['state'] === 'done') && $p['hash'] !== '') { $live = true; }
        $rows .= '<p class="part"><span class="got">' . e($label) . 'Collected</span></p>';
    }
}
// A part collected in a browser that came here from a link in an email or a message: such a visit carries none of this
// page's cookies (SameSite=Strict), so the page reloads itself once from here, and the browser that holds the part
// sees Resume download
$again = $live && !isset($_COOKIE['ck']) && !isset($_GET['r']) ? '<meta http-equiv="refresh" content="0;url=collect.php?r=1">' : '';
$one = $parts === 1;
$body = '<h1>' . ($one ? 'Your sealed file' : 'Your sealed files') . '</h1>'
    . '<input type="checkbox" id="pc" class="pc">'
    . '<div class="ask"><p>Save this file to your computer first, then open it. It may not open on a phone. Are you on a computer right now?</p>'
    . '<p><label for="pc" class="btn">I\'m on a computer - show the collect buttons</label></p>'
    . '<p>If not, open this link on your computer.</p></div>'
    . '<div class="parts">' . $rows . '</div>'
    . '<div class="how"><ul>'
    . '<li>Collect ' . ($one ? 'the file' : 'each part') . ' on the computer where you want your photos. '
    . ($one ? 'It can be collected once.' : 'Each part can be collected once.') . '</li>'
    . '<li>Check the file\'s fingerprint, as shown under Check your file below.</li>'
    . '<li>Double-click the saved file. It opens in your web browser, without internet.</li>'
    . '<li>Type the passphrase from your letter, then save your photos. If Safari asks whether to allow downloads, choose Allow.</li>'
    . '<li>Keep your letter and the file.</li>'
    . '<li>If something goes wrong, ' . lcfirst(contact_line($st)) . ' We can send a new one.</li>'
    . '</ul><p><strong>Check your file</strong></p><p>The fingerprint in your letter proves the file is exactly the one we made. '
    . 'If it doesn\'t match, the file may have been replaced on the way to you. <strong>STOP:</strong> do not type your '
    . 'passphrase. Contact us for a replacement.</p><p>To see the file\'s fingerprint: on Windows, in Terminal, '
    . '<code>Get-FileHash -Algorithm SHA384 "Sealed photos.html" | Format-List</code>; on a Mac, in Terminal, '
    . '<code>shasum -a 384 "Sealed photos.html"</code> (with the name the file was saved under). Compare the fingerprint '
    . 'the command prints with the one in your letter. If they differ, '
    . lcfirst(contact_line($st)) . '</p></div>';
page(200, $one ? 'Your sealed file' : 'Your sealed files', $body, $st, $again);
