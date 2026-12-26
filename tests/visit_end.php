<?php
$src = file_get_contents($argv[1]);
if (!preg_match('/^function visit_end\(.*?^\}/ms', $src, $m)) { fwrite(STDERR, "no visit_end\n"); exit(1); }
eval($m[0]);
error_reporting(E_ALL);
ini_set('display_errors', '1');
$out = [];
foreach (json_decode($argv[2], true) as $c) {
    $out[] = visit_end(($c[0] === null ? [] : ['tz' => $c[0]]) + ['days' => (string)$c[2]], $c[1]);
}
echo json_encode($out);

