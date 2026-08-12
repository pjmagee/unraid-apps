<?php
/*
  npustat - JSON status endpoint polled by scripts/npustat.js.

  npu_busy_time_us is a cumulative counter, so utilization is the busy delta
  over the wall-clock delta between polls. The previous sample is kept in
  /var/local/emhttp (tmpfs) — first poll after boot reports 0%.
*/
header('Content-Type: application/json');

$dev = null;
foreach (glob('/sys/class/accel/accel*/device') ?: [] as $d) {
    if (file_exists("$d/npu_busy_time_us")) { $dev = $d; break; }
}
if ($dev === null) {
    echo json_encode(['error' => 'No Intel NPU (intel_vpu) device found']);
    exit;
}

$read = function ($f) use ($dev) {
    $v = @file_get_contents("$dev/$f");
    return $v === false ? null : trim($v);
};

$busy = (int)$read('npu_busy_time_us');
$now  = microtime(true);

$state_file = '/var/local/emhttp/npustat.state';
$util = 0.0;
$prev = @json_decode(@file_get_contents($state_file), true);
if (is_array($prev) && isset($prev['busy'], $prev['ts']) && $now > $prev['ts']) {
    $delta_busy = $busy - $prev['busy'];      // µs the NPU was busy since last poll
    $delta_wall = ($now - $prev['ts']) * 1e6; // µs elapsed; counter resets go negative and report 0
    if ($delta_busy >= 0 && $delta_wall > 0) {
        $util = min(100.0, ($delta_busy / $delta_wall) * 100);
    }
}
@file_put_contents($state_file, json_encode(['busy' => $busy, 'ts' => $now]));

$freq     = (int)$read('npu_current_frequency_mhz'); // reads 0 while runtime-suspended
$freqmax  = (int)$read('npu_max_frequency_mhz');
$membytes = (float)$read('npu_memory_utilization');

echo json_encode([
    'util'    => round($util, 1),
    'freq'    => $freq,
    'freqmax' => $freqmax,
    'mem'     => $membytes,
    'memfmt'  => $membytes >= 1073741824
        ? sprintf('%.2f GiB', $membytes / 1073741824)
        : sprintf('%.0f MiB', $membytes / 1048576),
]);
