$ErrorActionPreference = "Stop"
$base = "http://127.0.0.1:8090"

$checks = [ordered]@{
    "1. HTML 200 OK"        = (Invoke-WebRequest "$base/" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200
    "2. CSS & JS Assets"    = ((Invoke-WebRequest "$base/static/css/style.css" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200) -and ((Invoke-WebRequest "$base/static/js/app.js" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200)
    "3. Deye Live (RO)"     = { $l = Invoke-RestMethod "$base/api/live" -TimeoutSec 5; $l.deye.online -eq $true -and $l.deye.grid_v -gt 0 }.Invoke()[0]
    "4. Deye TOU (6 slots)" = { $c = Invoke-RestMethod "$base/api/inverter/config" -TimeoutSec 5; $c.ok -eq $true -and $c.read_only -eq $true -and $c.tou_slots.Count -eq 6 }.Invoke()[0]
    "5. Weather (24h+14d)"  = { $w = Invoke-RestMethod "$base/api/weather" -TimeoutSec 8; $w.ok -eq $true -and $w.hourly_today.Count -eq 24 -and $w.daily_14d.Count -eq 14 }.Invoke()[0]
    "6. Outages (Grp 2)"    = { $o = Invoke-RestMethod "$base/api/outages" -TimeoutSec 8; $o.ok -eq $true -and $o.group_id -eq 2 -and $o.slots.Count -eq 48 -and $o.actual_slots.Count -eq 48 }.Invoke()[0]
    "7. SQLite + Logs API"  = { $h = Invoke-RestMethod "$base/api/history/summary?days=30" -TimeoutSec 5; $lg = Invoke-RestMethod "$base/api/logs" -TimeoutSec 5; $h.stats.deye_samples -gt 0 -and $lg.file -like "*energy.log" }.Invoke()[0]
}

$passed = 0
foreach ($k in $checks.Keys) {
    $ok = [bool]$checks[$k]
    if ($ok) { $passed++ }
    Write-Host ("{0,-24} : {1}" -f $k, $(if ($ok) { "PASS" } else { "FAIL" }))
}
Write-Host "`nResult: $passed / $($checks.Count) passed"
if ($passed -ne $checks.Count) { exit 1 }
