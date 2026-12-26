<?php
// The client closes their own gallery (1.8, backlog 338: "I'm done, close my gallery"). The page sends a sealed
// request in the shared sealed format (LAS2, purpose close, see sealed.php and docs/sealed-format.md), bound to this
// gallery's ID (this folder's name) and sealed under the gallery key, 1024 bytes at most, and not readable text. Only a
// visitor holding the key can send it: the X-Proof header, checked as picks.php checks it (the same wrong-proof count
// and proof of work). It names the gallery's generation (form field g, limits.php gen, which the gate gives a visitor
// with the key as X-Gen): the photographer gives the gallery a new one when they reopen it, so a close sent before
// then, or sent again later, never closes it again (409).
// Accepted, it is kept as closed.php (it begins with a PHP exit line, so fetching it shows nothing): from then on
// gate.php serves nothing of the gallery, and picks.php and orders.php take nothing more, so the link stops opening at
// once. Lumen Aureum reads closed.php at its next check, opens the request with the gallery key, and only then takes
// the gallery down; a request it can't open is not taken as one, and the gallery opens again. Nothing else is
// written, and once closed nothing more is: a second request changes nothing. Orders already sent stay to be collected.
header('X-Host-Scripts: 2.0.0');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') { http_response_code(405); exit; }
// A state file: its PHP form, after the exit line, or (a folder from before this layout) its plain one
function st($n) {
    $m = ['limits.txt' => 'limits.php', 'seen.txt' => 'seen-at.php', 'once.txt' => 'once.php', 'done.txt' => 'done.php',
          'closed.txt' => 'closed.php'];
    $raw = @file_get_contents(__DIR__ . '/' . $m[$n]);
    if ($raw !== false) { return strncmp($raw, "<?php exit; ?>\n", 15) === 0 ? (string)substr($raw, 15) : $raw; }
    return @file_get_contents(__DIR__ . '/' . $n);
}
// The same window as gate.php: once the gallery has closed, nothing more is written (missing or unreadable limits.php
// means closed, never open; so does an unreadable date).
$t = st('limits.txt');
$lim = $t === false ? false : @parse_ini_string($t);
if ($lim === false || !isset($lim['days'], $lim['unopened_until'])) { http_response_code(410); exit; }
function day_end($lim, $ts, $day) {             // as in gate.php: the exact instant, else the date's end in UTC (before 1.3)
    if (isset($lim[$ts]) && ctype_digit((string)$lim[$ts])) { return (int)$lim[$ts]; }
    return isset($lim[$day]) ? strtotime($lim[$day] . 'T23:59:59Z') : false;
}
function visit_end($lim, $seen) {               // as in gate.php: whole days in the studio's time zone
    $t = strtotime(trim($seen));
    if ($t === false) { return false; }
    $tz = isset($lim['tz']) ? @timezone_open((string)$lim['tz']) : false;
    if ($tz === false) { return $t + 86400 * (int)$lim['days']; }
    $day = date_create('@' . $t)->setTimezone($tz)->format('Y-m-d');
    $next = gmdate('Y-m-d', strtotime($day . 'T00:00:00Z') + 86400 * ((int)$lim['days'] + 1));
    return date_create($next . ' 00:00:00', $tz)->getTimestamp() - 1;
}
$seen = st('seen.txt');
$end = $seen ? visit_end($lim, $seen) : day_end($lim, 'unopened_ts', 'unopened_until');
if (isset($lim['until']) || isset($lim['until_ts'])) { $end = day_end($lim, 'until_ts', 'until'); }   // put back online: a fixed last day
if ($end === false || time() > $end) { http_response_code(410); exit; }
$raw = @file_get_contents(__DIR__ . '/seen-key.php');
$want = $raw === false ? false : trim(substr($raw, strpos($raw, "\n") + 1));
// The key proof, as gate.php (the same in gate.php, picks.php and orders.php). A right proof is never refused because of
// what anyone else sent. A wrong one is refused (403). In a gallery with a codeword (limits.php codeword=1, or a
// gallery written before that line), wrong proofs are counted for the gallery as a whole in tries.php (it starts
// with a PHP exit line, so fetching it shows nothing, and keeps only times): after 10 in an hour, every proof must
// come with a proof of work (X-Work: <hour>-<16 hex>, so SHA-256(SHA-256("lumen-aureum gate work" 0 proof 0 hour) .
// work) starts with 16 zero bits, one more for each doubling of the wrong proofs, at most 20). Without it the answer is
// 429 with X-Work: <bits> <hour>, which the page works out (a second or so, once an hour) and sends again. So each
// guess at a codeword costs work, and nobody, on a shared address or behind a proxy, is ever locked out. Nothing ever
// waits on the host.
function need_work($lim) {
    if (isset($lim['codeword']) && (string)$lim['codeword'] === '0') { return 0; }
    $fh = @fopen(__DIR__ . '/tries.php', 'r');
    if ($fh === false) { return 0; }
    $raw = (string)stream_get_contents($fh);
    fclose($fh);
    $all = json_decode((string)substr($raw, (int)strpos($raw, "\n") + 1), true);
    $now = time();
    $n = 0;
    foreach ((is_array($all) && isset($all['t']) && is_array($all['t'])) ? $all['t'] : [] as $t) { if (is_int($t) && $t > $now - 3600) { $n++; } }
    if ($n < 10) { return 0; }
    return min(20, 16 + (int)floor(log($n / 10, 2)));
}
function work_ok($proof, $bits) {
    $w = (string)($_SERVER['HTTP_X_WORK'] ?? '');
    $hour = intdiv(time(), 3600);
    if (!preg_match('/^(\d{1,12})-([0-9a-f]{16})$/', $w, $m) || ((int)$m[1] !== $hour && (int)$m[1] !== $hour - 1)) { return false; }
    $h = hash('sha256', hash('sha256', "lumen-aureum gate work\0" . $proof . "\0" . $m[1], true) . hex2bin($m[2]), true);
    $need = $bits;
    for ($i = 0; $need >= 8; $i++, $need -= 8) { if ($h[$i] !== "\0") { return false; } }
    return $need === 0 || (ord($h[$i]) >> (8 - $need)) === 0;
}
function proof_ok($want, $proof, $lim) {
    $bits = need_work($lim);
    if ($bits > 0 && !work_ok($proof, $bits)) {
        http_response_code(429);
        header('X-Work: ' . $bits . ' ' . intdiv(time(), 3600));
        header('Access-Control-Expose-Headers: X-Work');
        exit;
    }
    $ok = hash_equals($want, hash('sha256', $proof));
    if (!$ok && !(isset($lim['codeword']) && (string)$lim['codeword'] === '0')) {
        $fh = @fopen(__DIR__ . '/tries.php', 'c+');
        if ($fh !== false && flock($fh, LOCK_EX)) {
            $raw = (string)stream_get_contents($fh);
            $all = json_decode((string)substr($raw, (int)strpos($raw, "\n") + 1), true);
            $now = time();
            $t = (is_array($all) && isset($all['t']) && is_array($all['t'])) ? $all['t'] : [];
            $t = array_values(array_filter($t, function ($x) use ($now) { return is_int($x) && $x > $now - 3600; }));
            $t[] = $now;
            $t = array_slice($t, -4096);
            ftruncate($fh, 0); rewind($fh); fwrite($fh, "<?php exit; ?>\n" . json_encode(['t' => $t]) . "\n"); fflush($fh);
            flock($fh, LOCK_UN);
        }
        if ($fh !== false) { fclose($fh); }
    }
    return $ok;
}
// Closed by the client already (closed.php for this generation): nothing more to do
function closed_by_client($lim) {
    $c = st('closed.txt');
    if ($c === false || !isset($lim['gen'])) { return false; }
    $c = @parse_ini_string($c);
    return is_array($c) && isset($c['gen']) && hash_equals((string)$lim['gen'], (string)$c['gen']);
}
$proof = trim((string)($_SERVER['HTTP_X_PROOF'] ?? ''));
if (!preg_match('/^[0-9a-f]{32}$/', $proof) || $want === false || !proof_ok($want, $proof, $lim)) { http_response_code(403); exit; }
if (!empty($lim['moved'])) {                    // moved to another web host: closing this copy would never be read
    http_response_code(409);
    header('Content-Type: application/json');
    $c = isset($lim['contact']) ? (string)$lim['contact'] : '';
    $ok = $c !== '' && strlen($c) <= 254 && filter_var($c, FILTER_VALIDATE_EMAIL) && !preg_match('/["\'<>\\\\]/', $c);
    echo json_encode($ok ? ['moved' => 1, 'contact' => $c] : ['moved' => 1]);
    exit;
}
if (!empty($lim['updating'])) {                 // being moved to its link ID: send again in a minute
    http_response_code(503);
    header('Retry-After: 60');
    exit;
}
if (closed_by_client($lim)) { http_response_code(204); exit; }
// The generation: this gallery's own, as the gate gave it. A gallery without one (limits.php from before 1.8) can't be
// closed from here yet; the app writes one at its next check.
$gen = isset($lim['gen']) ? (string)$lim['gen'] : '';
$g = (string)($_POST['g'] ?? '');
if (!preg_match('/^[0-9a-f]{16}$/', $gen) || !preg_match('/^[0-9a-f]{16}$/', $g) || !hash_equals($gen, $g)) {
    http_response_code(409);
    header('Content-Type: application/json');
    echo json_encode(['stale' => 1]);
    exit;
}
if (!isset($_POST['d']) || !is_string($_POST['d'])) { http_response_code(400); exit; }
require __DIR__ . '/sealed.php';
list($body, $err) = sealed_decode($_POST['d'], 'close');
if ($err === '') { $err = sealed_host_check($body, 'close', basename(__DIR__), null); }
if ($err !== '') { http_response_code(sealed_status($err)); exit; }
// closed.php: the generation, when, and the sealed request as it came (base64url: no character the ini format reads)
$f = __DIR__ . '/closed.php';
$tmp = $f . '.' . bin2hex(random_bytes(6)) . '.tmp';
$text = "<?php exit; ?>\n" . 'gen=' . $gen . "\nat=" . time() . "\nd=" . $_POST['d'] . "\n";
if (@file_put_contents($tmp, $text, LOCK_EX) !== strlen($text) || !@rename($tmp, $f)) {
    @unlink($tmp);
    http_response_code(500);
    exit;
}
http_response_code(204);
