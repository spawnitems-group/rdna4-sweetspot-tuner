# v3.5.33: PowerShell syntax check of the generated sign-in script (crash canary, self-healing, cold-boot check).
# A syntax error there would silently switch off every safety net at Windows start - so it is parsed on every push.
param([Parameter(Mandatory = $true)][string]$Path)
$tokens = $null
$errors = $null
[void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $Path).Path, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) {
    foreach ($e in $errors) { Write-Host ("{0}:{1}: {2}" -f $e.Extent.StartLineNumber, $e.Extent.StartColumnNumber, $e.Message) }
    exit 1
}
Write-Host "PowerShell syntax OK: $Path"
exit 0
