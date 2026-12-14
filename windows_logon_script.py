"""Template of the Windows logon script (apply_sweetspot.ps1): apply + crash canary + self-healing + driver profiles +
cold-boot check. v3.5.33: moved out of autotuner.py unchanged; autotuner.logon_script_text() fills in the folders.
Placeholders: __DIR__ (tuner folder), __SECURE__ (admin-only folder), __LSV__ (LOGON_SCRIPT_VERSION)."""

LOGON_SCRIPT_VERSION = "3.5.34.1"   # bump when the logon script changes: the app then refreshes an installed older copy

TEMPLATE = r"""# RDNA 4 Sweet-Spot Tuner – logon apply with crash canary + self-healing (generated, safe to read)
# logon-script __LSV__
# v3.5.30: this script and the bridge run from an admin-only folder; only the data lives in the tuner folder.
$dir = '__DIR__'
$bridge = Join-Path '__SECURE__' 'rdna4_adlx_bridge.exe'
$valsFile = Join-Path $dir 'sweetspot_values.json'
$canary = Join-Path $dir 'boot_canary.lock'
$log = Join-Path $dir 'watchdog.log'
function Note($m) { Add-Content -Path $log -Value ("[" + (Get-Date -Format s) + "] " + $m) }
function Invoke-Bridge([string[]]$bArgs) {
    # v3.5.34: verify exit code + JSON status and retry once on transient ADLX hiccups instead of silently ignoring failures
    for ($try = 0; $try -lt 2; $try++) {
        $raw = (& $bridge @gpuArgs @bArgs 2>$null | Out-String).Trim()
        $rc = $LASTEXITCODE
        if ($rc -eq 0 -and $raw) {
            try {
                $obj = $raw | ConvertFrom-Json
                if ($obj -and $obj.status -eq 'ok') { return $obj }
            } catch {}
        }
        if ($try -eq 0) { Start-Sleep -Milliseconds 500 }
    }
    Note ("Bridge call failed (" + ($bArgs -join ' ') + "): exit=" + $rc)
    return $null
}
$tmp = $valsFile + '.tmp'
# v3.5.32: the values in use are also remembered per AMD driver version (driver_profiles), so switching on purpose between
# known drivers (e.g. one for gaming, an older one for AI work) restores that driver's own values instead of safer ones
function SaveVals {
    if ($v.driver) {
        if ($null -eq $v.driver_profiles) { $v | Add-Member -NotePropertyName driver_profiles -NotePropertyValue ([pscustomobject]@{}) -Force }
        $v.driver_profiles | Add-Member -NotePropertyName "$($v.driver)" -Force -NotePropertyValue ([pscustomobject]@{
            uv_mv = $v.uv_mv; vram_mhz = $v.vram_mhz; vram_oc = $v.vram_oc; fast_timing = $v.fast_timing
            power_pct = $v.power_pct; clock_cap = $v.clock_cap; saved = (Get-Date).ToString('o') })
    }
    $v | ConvertTo-Json -Depth 6 | Set-Content -Path $tmp -Encoding UTF8
    Move-Item -Path $tmp -Destination $valsFile -Force
}
$v = $null
$gpuArgs = @()
if (Test-Path $valsFile) {
    try {
        $v = Get-Content $valsFile -Raw | ConvertFrom-Json
        if ($null -ne $v.gpu_id -and "$($v.gpu_id)" -ne "") { $gpuArgs = @('--gpu', "$($v.gpu_id)") }
    } catch {}
}
if (Test-Path $canary) {
    Invoke-Bridge @('--reset') | Out-Null
    Remove-Item $canary -Force
    Note 'Previous logon crashed right after applying -> factory values this time.'
    exit 1
}
if ($null -eq $v) { $v = Get-Content $valsFile -Raw | ConvertFrom-Json }
$healed = $false
try {
    $since = [datetime]::Parse($v.last_apply)
    $ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=$since} -ErrorAction SilentlyContinue |
            Where-Object { ($_.Id -eq 4101 -and $_.ProviderName -eq 'Display') -or ($_.ProviderName -match 'amdkmdag|amduw' -and $_.Level -in 1,2) -or
                           # v3.5.30: GPU blue screens (0x116 VIDEO_TDR_FAILURE, 0x117, 0x141) - e.g. at boot, when the driver
                           # restores the tuned values before sign-in - are no Display 4101 event and were missed
                           ($_.Id -eq 41 -and $_.ProviderName -match 'Kernel-Power' -and [int64]$_.Properties[0].Value -in 278,279,321) -or
                           ($_.Id -eq 1001 -and $_.ProviderName -match 'BugCheck|WER-SystemErrorReporting' -and $_.Message -match '0x0000011[67]|0x00000141') })
    if ($ev.Count -gt 0 -and ($v.uv_mv -lt 0 -or ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz))) {
        $old = "$($v.uv_mv) mV / $($v.vram_mhz) MHz"
        $v.uv_mv = [math]::Min(0, $v.uv_mv + $v.heal_mv)
        if ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) { $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - $v.heal_vram_mhz) }
        $v.heals = $v.heals + 1
        $healed = $true
        Note ("GPU driver reset / GPU blue screen seen in the event log (" + $ev.Count + "x since last apply) -> safer values: " + $old + " -> $($v.uv_mv) mV / $($v.vram_mhz) MHz")
    }
} catch { Note ("Event log check failed: " + $_) }
New-Item -ItemType File -Path $canary -Force | Out-Null
Invoke-Bridge @('--reset') | Out-Null
# v3.5.7: a new AMD driver can change how far a card undervolts (Reddit reports with 26.11.2). New driver -> safer
# values once (+15 mV, -25 MHz VRAM) and a message to re-tune. v3.5.32: a driver this PC already ran the tuner's values
# with (driver_profiles) gets exactly those values back - no penalty for switching between known drivers.
$drvCtl = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*Radeon*' })
$drvNow = ($drvCtl | Where-Object { $v.gpu_name -and $_.Name -eq $v.gpu_name } | Select-Object -First 1).DriverVersion
if (-not $drvNow) { $drvNow = ($drvCtl | Where-Object { $_.Name -match 'RX\s*\d' } | Select-Object -First 1).DriverVersion }
if (-not $drvNow) { $drvNow = ($drvCtl | Select-Object -First 1).DriverVersion }
$drvChanged = $false
if ($v.driver -and $drvNow -and ($drvNow -ne $v.driver)) {
    $old = "$($v.uv_mv) mV / $($v.vram_mhz) MHz"
    $prof = $null
    if ($null -ne $v.driver_profiles) { $prof = $v.driver_profiles.PSObject.Properties[$drvNow] }
    SaveVals                                         # keep the values (incl. a heal above) for the driver being left
    if ($prof) {
        $q = $prof.Value
        $v.uv_mv = [int]$q.uv_mv; $v.vram_mhz = [int]$q.vram_mhz; $v.vram_oc = [bool]$q.vram_oc
        $v.fast_timing = [int]$q.fast_timing; $v.power_pct = [int]$q.power_pct; $v.clock_cap = $q.clock_cap
        if ($healed) {                               # a crash since the last start: stay on the safe side with these too
            $v.uv_mv = [math]::Min(0, $v.uv_mv + $v.heal_mv)
            if ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) { $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - $v.heal_vram_mhz) }
        }
        Note ("AMD driver switched (" + $v.driver + " -> " + $drvNow + "), known on this PC -> its own values: " + $old + " -> $($v.uv_mv) mV / $($v.vram_mhz) MHz")
    } else {
        $v.uv_mv = [math]::Min(0, $v.uv_mv + 15)
        if ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) { $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - 25) }
        Note ("AMD driver changed (" + $v.driver + " -> " + $drvNow + ") -> safer values: " + $old + " -> $($v.uv_mv) mV / $($v.vram_mhz) MHz")
        $drvChanged = $true
    }
    $v.driver = $drvNow
}
if ($v.power_pct -ne 0) { Invoke-Bridge @('--set-power', "$($v.power_pct)") | Out-Null }
if ($v.legacy_abs) { Invoke-Bridge @('--set-uv', "$($v.uv_mv)", '--legacy-abs') | Out-Null } else { Invoke-Bridge @('--set-uv', "$($v.uv_mv)") | Out-Null }
if ($v.vram_oc) { Invoke-Bridge @('--set-vram', "$($v.vram_mhz)", "$($v.fast_timing)") | Out-Null }
if ($null -ne $v.clock_cap) { Invoke-Bridge @('--set-clock', "$($v.clock_cap)") | Out-Null }
if ($null -ne $v.fan) { Invoke-Bridge @('--set-fan', "$($v.fan[0])", "$($v.fan[1])") | Out-Null }
$v.last_apply = (Get-Date).ToString('o')
SaveVals
if ($drvChanged) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("A new AMD graphics driver was installed.`n`nA new driver can change how far your card undervolts, so the Sweet-Spot Tuner applied safer values: $($v.uv_mv) mV / $($v.vram_mhz) MHz.`nRe-run the tuner for verified values with this driver.", 'RDNA 4 Sweet-Spot Tuner') | Out-Null
}
if ($healed) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("Windows reported a graphics driver reset or a GPU blue screen since the last start.`n`nThe Sweet-Spot Tuner applied safer values: $($v.uv_mv) mV / $($v.vram_mhz) MHz.`nRe-run the tuner (preset Stable) for new verified values.", 'RDNA 4 Sweet-Spot Tuner') | Out-Null
}
Start-Sleep -Seconds 15
Remove-Item $canary -Force -ErrorAction SilentlyContinue
# v3.5.32 cold-boot check (owner PC 2026-12-08: blue screen 0x116 at a COLD boot with values that had passed every hot
# test). The AMD driver restores the tuned values itself at boot, so the first start after tuning with a cold card is
# the real test: (1) the event-log check above already caught a crash during the boot itself; (2) here, with the card
# still cold, a short idle -> load-jump -> memory test runs at the tuned values. Wrong results / a GPU hang -> safer
# values at once (+10 mV, -25 MHz VRAM), the next cold start checks again; 3 failures -> factory values.
$stress = Join-Path '__SECURE__' 'rdna4_stress.exe'
if ($v.coldboot_pending -and (Test-Path $stress)) {
    $st = Invoke-Bridge @('--status')
    $hot = if ($st -and $st.hotspot_c) { [double]$st.hotspot_c } else { 0 }
    # v3.5.34: skip/postpone if the user already started a game or heavy GPU app (> 1500 MB dedicated VRAM)
    $busyMb = 0
    try {
        $c = Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue
        if ($c) { $busyMb = [int](($c.CounterSamples | Measure-Object -Property CookedValue -Sum).Sum / 1MB) }
    } catch {}
    # "cold" = the card's hotspot, not the uptime: with Windows Fast Startup a shutdown keeps the old boot time
    if ($busyMb -gt 1500) {
        Note ("Cold-boot check postponed: GPU already busy (" + $busyMb + " MB VRAM in use) - runs at the next idle cold start.")
    } elseif ($hot -gt 0 -and $hot -le 50) {
        Note ("Cold-boot check: card at " + $hot + " C - testing " + $v.uv_mv + " mV / " + $v.vram_mhz + " MHz cold...")
        # count the attempt BEFORE testing: if the test itself crashes the PC, the event-log check above makes the values
        # safer at the next logon and this check runs again - after 3 attempts it ends with factory values
        $v.coldboot_attempts = [int]$v.coldboot_attempts + 1
        SaveVals
        $sArgs = @(); if ($null -ne $v.pci_bus -and "$($v.pci_bus)" -ne "" -and [int]$v.pci_bus -ge 0) { $sArgs = @('--pci-bus', "$($v.pci_bus)") }
        $fail = $null
        $coreOnlyFail = $false
        foreach ($t in @(@('boost', '15'), @('idlejump', '20'), @('vram', '30'), @('gfxburst', '20'))) {
            $out = & $stress --test $t[0] --seconds $t[1] --quiet @sArgs 2>$null | Out-String
            $rc = $LASTEXITCODE
            if ($rc -eq 2 -or $rc -eq 4) {
                $detail = ""
                try {
                    $j = ($out.Trim() -split "`n" | Where-Object { $_.Trim() -match '^\{.*\}$' } | Select-Object -Last 1) | ConvertFrom-Json
                    $partsStr = ""; $vramErr = 0; $gfxErr = 0
                    if ($j.parts) {
                        $psList = @()
                        foreach ($prop in $j.parts.PSObject.Properties) {
                            if ([int64]$prop.Value -gt 0) {
                                $psList += ($prop.Name + ":" + $prop.Value)
                                if ($prop.Name -eq 'vram') { $vramErr += [int64]$prop.Value }
                                if ($prop.Name -eq 'gfx') { $gfxErr += [int64]$prop.Value }
                            }
                        }
                        $partsStr = $psList -join ","
                    }
                    if ($rc -eq 2 -and $t[0] -eq 'vram' -and $gfxErr -gt 0 -and $vramErr -eq 0 -and [int64]$j.pcie_errors -eq 0) { $coreOnlyFail = $true }
                    $detail = "errors=" + $j.errors + ($(if ($partsStr) { " parts=[" + $partsStr + "]" } else { "" })) + ($(if ($j.first_error) { " (" + $j.first_error + ")" } else { "" }))
                } catch {
                    $o = ($out.Trim() -replace '\s+', ' ')
                    $detail = $o.Substring(0, [math]::Min(180, $o.Length))
                }
                $fail = $t[0] + " (exit " + $rc + "): " + $detail
                break
            }
            if ($rc -eq 3) { Note ("Cold-boot check: " + $t[0] + " could not run - skipped") }
        }
        if ($null -eq $fail) {
            $v.coldboot_pending = $false
            $v.coldboot_verified = (Get-Date).ToString('o')
            Note "Cold-boot check passed - the values hold on a cold card too."
            $msg = $null   # a pass is logged only (watchdog.log + app); users see a window only when something was changed
        } else {
            Invoke-Bridge @('--reset') | Out-Null
            $old = "$($v.uv_mv) mV / $($v.vram_mhz) MHz"
            if ($v.coldboot_attempts -ge 3) {
                $v.uv_mv = 0; $v.vram_oc = $false; $v.coldboot_pending = $false
                $msg = "The cold-boot check failed 3 times.`n`nThe Sweet-Spot Tuner switched to factory voltage and memory clock. Please re-run the tuner with the preset Safest."
            } else {
                $v.uv_mv = [math]::Min(0, $v.uv_mv + 10)
                if (-not $coreOnlyFail -and $v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) { $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - 25) }
                $msg = "The cold-boot check found a problem with your tuned values on a cold card ($fail).`n`nThe Sweet-Spot Tuner applied safer values: $($v.uv_mv) mV / $($v.vram_mhz) MHz. The next cold start checks them again."
            }
            Note ("Cold-boot check FAILED: " + $fail + " -> " + $old + " -> $($v.uv_mv) mV / $($v.vram_mhz) MHz (VRAM OC " + $v.vram_oc + ")")
            if ($v.power_pct -ne 0) { Invoke-Bridge @('--set-power', "$($v.power_pct)") | Out-Null }
            if ($v.legacy_abs) { Invoke-Bridge @('--set-uv', "$($v.uv_mv)", '--legacy-abs') | Out-Null } else { Invoke-Bridge @('--set-uv', "$($v.uv_mv)") | Out-Null }
            if ($v.vram_oc) { Invoke-Bridge @('--set-vram', "$($v.vram_mhz)", "$($v.fast_timing)") | Out-Null }
            if ($null -ne $v.clock_cap) { Invoke-Bridge @('--set-clock', "$($v.clock_cap)") | Out-Null }
            if ($null -ne $v.fan) { Invoke-Bridge @('--set-fan', "$($v.fan[0])", "$($v.fan[1])") | Out-Null }
            $v.last_apply = (Get-Date).ToString('o')   # a driver reset caused by this test is already handled - not twice
        }
        SaveVals
        if ($msg) {
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.MessageBox]::Show($msg, 'RDNA 4 Sweet-Spot Tuner') | Out-Null
        }
    } elseif ($hot -gt 50) {
        Note ("Cold-boot check postponed: card already at " + $hot + " C - it runs at the next start after a full shutdown.")
    } else {
        Note "Cold-boot check postponed: no temperature reading from the driver."
    }
}
"""
