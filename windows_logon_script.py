"""Template of the Windows logon script (apply_sweetspot.ps1): apply + crash canary + self-healing + driver profiles +
cold-boot check. v3.5.33: moved out of autotuner.py unchanged; autotuner.logon_script_text() fills in the folders.
Placeholders: __DIR__ (tuner folder), __SECURE__ (admin-only folder), __LSV__ (LOGON_SCRIPT_VERSION)."""

LOGON_SCRIPT_VERSION = "3.5.35.2"   # bump when the logon script changes: the app then refreshes an installed older copy

TEMPLATE = r"""# RDNA 4 Sweet-Spot Tuner – logon apply with crash canary + self-healing (generated, safe to read)
# logon-script __LSV__
# v3.5.30: this script and the bridge run from an admin-only folder; only the data lives in the tuner folder.
$dir = '__DIR__'
$bridge = Join-Path '__SECURE__' 'rdna4_adlx_bridge.exe'
$valsFile = Join-Path $dir 'sweetspot_values.json'
$canary = Join-Path $dir 'boot_canary.lock'
$log = Join-Path $dir 'watchdog.log'
function Note($m) { Add-Content -LiteralPath $log -Value ("[" + (Get-Date -Format s) + "] " + $m) }
function Run-Worker([string]$exe, [string[]]$params, [int]$timeout) {
    # Arguments are protocol tokens and numeric settings, never command lines from the profile.
    if (@($params | Where-Object { $_ -notmatch '^[a-zA-Z0-9,:.+-]+$' }).Count) { throw 'Invalid worker argument' }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = $params -join ' '
    $psi.CreateNoWindow = $true
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $proc = [Diagnostics.Process]::Start($psi)
    try {
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (!$proc.WaitForExit($timeout * 1000)) {
            $proc.Kill()
            if (!$proc.WaitForExit(5000)) { throw 'Worker termination unconfirmed' }
            throw 'Worker timeout'
        }
        if (!$stdout.Wait(2000) -or !$stderr.Wait(2000)) { throw 'Worker output timeout' }
        $payload = $stdout.Result.Trim()
        if (!$payload.StartsWith('{') -or !$payload.EndsWith('}')) { throw 'Expected one JSON object' }
        $obj = ConvertFrom-Json -InputObject $payload -ErrorAction Stop
        if ($obj -isnot [pscustomobject]) { throw 'Missing JSON object' }
        return [pscustomobject]@{code=$proc.ExitCode; data=$obj}
    } finally { $proc.Dispose() }
}
function Invoke-Bridge([string[]]$bArgs) {
    for ($retry = 0; $retry -lt 2; $retry++) {
        try {
            $run = Run-Worker $bridge ($gpuArgs + $bArgs) 12
            if ($run.code -eq 0 -and $run.data.status -ceq 'ok' -and !$run.data.error) { return $run.data }
        } catch { Note ("Bridge failure: " + $_) }
        if ($retry -eq 0) { Start-Sleep -Milliseconds 500 }
    }
    throw ("Bridge call failed: " + ($bArgs -join ' '))
}
function Check-Device {
    $id = Invoke-Bridge @('--status')
    if ($null -eq $v.gpu_id -or $null -eq $v.pci_bus -or [int]$v.pci_bus -lt 0 -or
        "$($id.unique_id)" -cne "$($v.gpu_id)" -or "$($id.pci_bus)" -cne "$($v.pci_bus)" -or
        ($v.gpu_name -and $id.gpu_name -ne $v.gpu_name)) { throw 'GPU identity mismatch' }
    return $id
}
function Reset-Checked {
    $null = Check-Device
    $reset = Invoke-Bridge @('--reset')
    if ($reset.action -ne 'reset_to_factory' -or $reset.at_factory -isnot [bool] -or !$reset.at_factory) { throw 'Reset not acknowledged' }
}
function Check-Readback {
    $null = Check-Device
    $limits = Invoke-Bridge @('--get-limits')
    $expectedVolt = $v.uv_mv
    if ($v.legacy_abs) {
        if (!$limits.volt_has_default) { throw 'Legacy stock voltage unavailable' }
        $expectedVolt += $limits.volt_default
    }
    if ($limits.volt_cur -ne $expectedVolt) { throw 'Voltage readback mismatch' }
    if ($limits.power_cur -ne $v.power_pct) { throw 'Power readback mismatch' }
    $expectedRam = if ($v.vram_oc) { $v.vram_mhz } else { $v.base_vram_mhz }
    if ($limits.vram_cur -ne $expectedRam) { throw 'Memory readback mismatch' }
    if ($v.vram_oc -and $limits.timing_cur -ne $v.fast_timing) { throw 'Timing readback mismatch' }
    $freq = Invoke-Bridge @('--get-clock')
    $expectedClock = $v.clock_cap
    if ($null -eq $expectedClock) {
        if ($freq.has_default) { $expectedClock = $freq.default }
        elseif ($freq.min -lt 0) { $expectedClock = 0 }
        else { throw 'Default clock unavailable' }
    }
    if ($freq.current -ne $expectedClock) { throw 'Clock readback mismatch' }
    if ($null -ne $v.fan) {
        $fan = Invoke-Bridge @('--get-fan')
        $curve = @($fan.curve | ForEach-Object { $_ -join ':' }) -join ','
        if ($fan.zero_rpm -ne $v.fan[0] -or $curve -ne $v.fan[1]) { throw 'Fan readback mismatch' }
    }
}
function Apply-Checked {
    if ($v.power_pct -ne 0) {
        $power = Invoke-Bridge @('--set-power', "$($v.power_pct)")
        if ($power.power_limit_pct -ne $v.power_pct) { throw 'Power request not confirmed' }
    }
    $uv = @('--set-uv', "$($v.uv_mv)")
    if ($v.legacy_abs) { $uv += '--legacy-abs' }
    $voltage = Invoke-Bridge $uv
    if ($voltage.applied_uv_mv -ne $v.uv_mv) { throw 'Voltage request not confirmed' }
    if ($v.vram_oc) {
        $ram = Invoke-Bridge @('--set-vram', "$($v.vram_mhz)", "$($v.fast_timing)")
        if ($ram.vram_mhz -ne $v.vram_mhz -or $ram.fast_timing -ne $v.fast_timing) { throw 'VRAM request not confirmed' }
    }
    if ($null -ne $v.clock_cap) {
        $freq = Invoke-Bridge @('--set-clock', "$($v.clock_cap)")
        if ($freq.applied_max_freq -ne $v.clock_cap) { throw 'Clock request not confirmed' }
    }
    if ($null -ne $v.fan) {
        $fan = Invoke-Bridge @('--set-fan', "$($v.fan[0])", "$($v.fan[1])")
        if ([int]$fan.fan_points -le 0) { throw 'Fan curve not confirmed' }
    }
    Check-Readback
}
function Profile-Key {
    return (@($v.gpu_id,$v.pci_bus,$v.driver,$v.uv_mv,$v.vram_mhz,$v.vram_oc,$v.fast_timing,
              $v.power_pct,$v.clock_cap,$v.legacy_abs,($v.fan -join '/')) -join '|')
}
function Pause-Apply([string]$why, [bool]$reset) {
    $v.blocked = $true
    $v.last_apply = $null
    $v.coldboot_verified = $null
    $v.coldboot_profile = $null
    Note ("Auto-apply paused: " + $why)
    $saved = $true
    try { SaveVals } catch { Note ("Profile write failed: " + $_); $saved = $false }
    if ($reset) {
        try {
            Reset-Checked
            Note 'Reset acknowledged. Auto-apply remains paused.'
            if ($saved -ne $false -and (Test-Path -LiteralPath $canary)) {
                Remove-Item -LiteralPath $canary -Force -ErrorAction Stop
            }
        } catch { Note ("RESET INCOMPLETE: " + $_) }
    }
}
function Counter($n) { return ($n -is [int] -or $n -is [long]) -and $n -ge 0 }
$tmp = $valsFile + '.tmp'
# v3.5.32: the values in use are also remembered per AMD driver version (driver_profiles), so switching on purpose between
# known drivers (e.g. one for gaming, an older one for AI work) restores that driver's own values instead of safer ones
function SaveVals {
    if ($v.driver) {
        if ($null -eq $v.driver_profiles) { $v | Add-Member -NotePropertyName driver_profiles -NotePropertyValue ([pscustomobject]@{}) -Force }
        $v.driver_profiles | Add-Member -MemberType NoteProperty -Name "$($v.driver)" -Force -Value ([pscustomobject]@{
            uv_mv = $v.uv_mv; vram_mhz = $v.vram_mhz; vram_oc = $v.vram_oc; fast_timing = $v.fast_timing
            power_pct = $v.power_pct; clock_cap = $v.clock_cap; saved = (Get-Date).ToString('o') })
    }
    $v | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $tmp -Encoding UTF8 -ErrorAction Stop
    [IO.File]::Replace($tmp, $valsFile, ($valsFile + ".bak"))
}
try {
    $lease = [IO.File]::Open((Join-Path '__SECURE__' 'apply.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch { Note 'Apply already running or lock unavailable.'; exit 3 }
try {
$v = Get-Content -LiteralPath $valsFile -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
if (!$v -or $null -eq $v.uv_mv -or $null -eq $v.power_pct) { throw 'Profile missing or invalid' }
foreach ($key in @('blocked','coldboot_verified','coldboot_profile','coldboot_failures','coldboot_tool_errors',
                   'coldboot_pending','coldboot_attempts','last_apply','clock_cap','fan','fast_timing','driver','healed_reports')) {
    if ($v.PSObject.Properties.Name -notcontains $key) { $v | Add-Member -NotePropertyName $key -NotePropertyValue $null }
}
$gpuArgs = @('--gpu', "$($v.gpu_id)")
try { $null = Check-Device } catch { Pause-Apply "$_" $false; exit 2 }
if (Test-Path -LiteralPath $canary) {
    Pause-Apply 'Previous logon was interrupted.' $true
    exit 1
}
if ($v.blocked) { Note 'Auto-apply paused. Review the saved profile.'; exit 2 }
New-Item -ItemType File -Path $canary -ErrorAction Stop | Out-Null
try {
Reset-Checked
$healed = $false
try {
    $since = [datetime]::Parse($v.last_apply)
    $ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=$since} -ErrorAction SilentlyContinue |
            Where-Object { ($_.Id -eq 4101 -and $_.ProviderName -eq 'Display') -or ($_.ProviderName -match 'amdkmdag|amduw' -and $_.Level -in 1,2) -or
                           # v3.5.30: GPU blue screens (0x116 VIDEO_TDR_FAILURE, 0x117, 0x141) - e.g. at boot, when the driver
                           # restores the tuned values before sign-in - are no Display 4101 event and were missed
                           ($_.Id -eq 41 -and $_.ProviderName -match 'Kernel-Power' -and [int64]$_.Properties[0].Value -in 278,279,321) -or
                           ($_.Id -eq 1001 -and $_.ProviderName -match 'BugCheck|WER-SystemErrorReporting' -and $_.Message -match '0x0000011[67]|0x00000141') })
    # v4.3.1: a GPU timeout that Windows recovers from (LiveKernelEvent 117/141, typical for AI work) is reported only in
    # the Application log. Windows logs the same report again after its upload -> each report id counts once.
    $seen = @($v.healed_reports | Where-Object { $_ })
    $wer = @(Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Windows Error Reporting'; Id=1001; StartTime=$since} -ErrorAction SilentlyContinue |
             ForEach-Object {
                 $p = @($_.Properties | ForEach-Object { "$($_.Value)" })
                 if ($p -contains 'LiveKernelEvent' -and ($p -contains '116' -or $p -contains '117' -or $p -contains '141' -or $p -contains '142')) {
                     $id = @($p | Where-Object { $_ -match '^\{?[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?$' })
                     if ($id.Count) { $id[0] } else { "$($_.RecordId)" }
                 }
             } | Select-Object -Unique | Where-Object { $seen -notcontains $_ })
    if ($wer.Count) { $ev += $wer; $v.healed_reports = @(@($seen) + $wer | Select-Object -Last 20) }
    if ($ev.Count -gt 0 -and ($v.uv_mv -lt 0 -or ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz))) {
        $old = "$($v.uv_mv) mV / $($v.vram_mhz) MHz"
        $v.uv_mv = [math]::Min(0, $v.uv_mv + $v.heal_mv)
        if ($v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) { $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - $v.heal_vram_mhz) }
        $v.heals = $v.heals + 1
        $healed = $true
        Note ("GPU driver reset / GPU timeout / GPU blue screen seen in the event log (" + $ev.Count + "x since last apply) -> safer values: " + $old + " -> $($v.uv_mv) mV / $($v.vram_mhz) MHz")
    }
} catch { Note ("Event log check failed: " + $_) }
# v3.5.7: a new AMD driver can change how far a card undervolts (Reddit reports with 26.11.2). New driver -> safer
# values once (+15 mV, -25 MHz VRAM) and a message to re-tune. v3.5.32: a driver this PC already ran the tuner's values
# with (driver_profiles) gets exactly those values back - no penalty for switching between known drivers.
$drvCtl = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*Radeon*' })
$matching = @($drvCtl | Where-Object { $v.gpu_name -and $_.Name -eq $v.gpu_name })
$drvNow = if ($matching.Count -eq 1) { $matching[0].DriverVersion } else { $null }
if (!$drvNow) { throw 'Driver identity unavailable or ambiguous' }
if (!$v.driver) { $v.driver = $drvNow }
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
if (!$v.coldboot_verified -or $v.coldboot_profile -cne (Profile-Key)) {
    $v.coldboot_verified = $null
    $v.coldboot_pending = $true
}
Apply-Checked
Start-Sleep -Seconds 15
$msg = $null
$stress = Join-Path '__SECURE__' 'rdna4_stress.exe'
if ($v.coldboot_pending) {
    $v.coldboot_verified = $null
    $st = Check-Device
    $hot = [double]$st.hotspot_c
    $busyMb = 0
    try {
        $c = Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue
        if ($c) { $busyMb = [int](($c.CounterSamples | Measure-Object -Property CookedValue -Sum).Sum / 1MB) }
    } catch {}
    # "cold" = the card's hotspot, not the uptime: with Windows Fast Startup a shutdown keeps the old boot time
    if ($busyMb -gt 1500) {
        Note ("Cold-boot check postponed: GPU already busy (" + $busyMb + " MB VRAM in use) - runs at the next idle cold start.")
    } elseif ($hot -gt 0 -and $hot -le 50) {
        $v.coldboot_attempts = [int]$v.coldboot_attempts + 1
        SaveVals
        $failure = $null
        $coreOnlyFail = $false
        foreach ($t in @(@('boost',15), @('idlejump',20), @('vram',30), @('gfxburst',20))) {
            Check-Readback
            try {
                $task = Run-Worker $stress @('--test', $t[0], '--seconds', $t[1], '--quiet', '--pci-bus', $v.pci_bus) ($t[1] + 90)
                $rc = $task.code
                $j = $task.data
                if ($j.tool -cne 'rdna4_stress' -or $j.test -cne $t[0] -or $j.ok -isnot [bool] -or
                    "$($j.info.pci_bus)" -cne "$($v.pci_bus)" -or $j.hang -isnot [bool] -or $j.device_lost -isnot [bool] -or
                    !(Counter $j.errors) -or !(Counter $j.pcie_errors) -or !(Counter $j.checks)) {
                    throw 'Malformed or mismatched stress result'
                }
                if (!$j.ok -and (($rc -eq 4 -and ($j.device_lost -or $j.hang)) -or
                        ($rc -eq 2 -and ($j.errors -gt 0 -or $j.pcie_errors -gt 0)))) {
                    $failure = $t[0]
                    $coreOnlyFail = ($failure -eq 'vram' -and $j.parts.gfx -gt 0 -and !$j.parts.vram -and !$j.pcie_errors)
                    break
                }
                if ($rc -ne 0 -or !$j.ok -or $j.hang -or $j.device_lost -or $j.errors -or $j.pcie_errors -or
                    $j.checks -lt 1 -or (!(Counter $j.seconds) -and $j.seconds -isnot [double]) -or
                    [double]::IsNaN($j.seconds) -or [double]::IsInfinity($j.seconds) -or $j.seconds -lt (0.95 * $t[1])) {
                    throw "Unconfirmed stress result (exit $rc)"
                }
            } catch {
                $v.coldboot_tool_errors = [int]$v.coldboot_tool_errors + 1
                throw ("Cold-boot tool failure at " + $t[0] + ": " + $_)
            }
        }
        if ($null -eq $failure) {
            Check-Readback
            $v.coldboot_pending = $false
            $v.coldboot_failures = 0
            $v.coldboot_profile = Profile-Key
            $v.coldboot_verified = (Get-Date).ToString('o')
            Note 'Cold-boot check passed. All four stages completed.'
        } else {
            $v.coldboot_failures = [int]$v.coldboot_failures + 1
            if ($v.coldboot_failures -ge 3) {
                $v.uv_mv = 0; $v.vram_oc = $false; $v.vram_mhz = $v.base_vram_mhz
                $v.fast_timing = 0; $v.power_pct = 0; $v.clock_cap = $null; $v.fan = $null
                $v.coldboot_pending = $false
                Pause-Apply 'Three confirmed cold-boot failures' $true
                exit 2
            }
            Reset-Checked
            $v.uv_mv = [math]::Min(0, $v.uv_mv + 10)
            if (!$coreOnlyFail -and $v.vram_oc -and $v.vram_mhz -gt $v.base_vram_mhz) {
                $v.vram_mhz = [math]::Max($v.base_vram_mhz, $v.vram_mhz - 25)
            }
            Apply-Checked
            $msg = "The cold-boot check failed at $failure. Adjusted values are pending another cold check."
            Note $msg
        }
    } else { Note 'Cold-boot check postponed. No cold hotspot reading.' }
}
Check-Readback
$v.last_apply = (Get-Date).ToString('o')
SaveVals
Remove-Item -LiteralPath $canary -Force -ErrorAction Stop
} catch {
    Pause-Apply "$_" $true
    exit 2
}
} finally { $lease.Dispose() }

# Only show dialogs after releasing the lease and clearing the canary.
if ($drvChanged) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("A new AMD graphics driver was installed.`n`nA new driver can change how far your card undervolts, so the Sweet-Spot Tuner applied safer values: $($v.uv_mv) mV / $($v.vram_mhz) MHz.`nRe-run the tuner for verified values with this driver.", 'RDNA 4 Sweet-Spot Tuner') | Out-Null
}
if ($healed) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("Windows reported a graphics driver reset or a GPU blue screen since the last start.`n`nThe Sweet-Spot Tuner applied safer values: $($v.uv_mv) mV / $($v.vram_mhz) MHz.`nRe-run the tuner (preset Stable) for new verified values.", 'RDNA 4 Sweet-Spot Tuner') | Out-Null
}
if ($msg) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($msg, 'RDNA 4 Sweet-Spot Tuner') | Out-Null
}
"""
