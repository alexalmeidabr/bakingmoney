# No app restart, deployment, router configuration or UPnP. Inspect is read only.
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Inspect', 'Firewall', 'RemoveFirewall')][string]$Action = 'Inspect',
    [string]$PythonPath
)
$ErrorActionPreference = 'Stop'
$ruleName = 'BakingMoney-Mobile-HTTPS'

function Get-Subnet([string]$Address, [int]$Prefix) {
    $bytes = [System.Net.IPAddress]::Parse($Address).GetAddressBytes()
    for ($i = 0; $i -lt 4; $i++) {
        $bits = [Math]::Max(0, [Math]::Min(8, $Prefix - 8 * $i))
        $mask = if ($bits -eq 0) { 0 } else { 256 - [Math]::Pow(2, 8 - $bits) }
        $bytes[$i] = $bytes[$i] -band [int]$mask
    }
    return ($bytes -join '.') + '/' + $Prefix
}

function Test-PortOverlap($Ports, [int]$Port) {
    foreach ($entry in $Ports) {
        if ($entry -eq 'Any' -or $entry -eq [string]$Port) { return $true }
        if ($entry -match '^(\d+)-(\d+)$' -and $Port -ge [int]$Matches[1] -and $Port -le [int]$Matches[2]) { return $true }
    }
    return $false
}

function Test-SpecificPackageSid([string]$Package) {
    # Specific AppContainer package SIDs have seven hash subauthorities.
    # Broad groups (e.g. All Application Packages), aliases and unknown values
    # must not be used to dismiss a possibly applicable rule.
    if ($Package -notmatch '^S-1-15-2-(\d+-){6}\d+$') { return $false }
    try { return ([System.Security.Principal.SecurityIdentifier]::new($Package).Value -eq $Package) }
    catch { return $false }
}

function Test-PersistentPackageFamilyScope($Rule) {
    # Windows 11 can store a family-name (PFN) condition separately from the
    # Package SID. Older NetSecurity/COM projections omit that condition.
    # Only use the exact local record when ActiveStore traces it to this store;
    # a same-named local rule must never exempt an effective GPO/dynamic rule.
    if ($Rule.PolicyStoreSourceType -ne 'Local' -or $Rule.PolicyStoreSource -ne 'PersistentStore') { return $false }
    $key = $null
    try {
        $key = Get-Item -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules' -ErrorAction Stop
        if ($key.GetValueKind([string]$Rule.Name) -ne [Microsoft.Win32.RegistryValueKind]::String) { return $false }
        $raw = $key.GetValue([string]$Rule.Name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
    } catch { return $false }
    finally { if ($null -ne $key) { $key.Dispose() } }
    # Support the observed Windows schema only. Unknown/malformed records stay
    # conflicts. Do not interpret PFN text in a display name or conditional ACE.
    if ($raw -isnot [string] -or $raw -cnotmatch '^v2\.33\|.+\|$' -or $raw -match '[\x00-\x1f"]') { return $false }
    $parts = $raw.Split('|')
    for ($i = 1; $i -lt $parts.Count - 1; $i++) {
        if ($parts[$i] -cnotmatch '^[A-Za-z][A-Za-z0-9_]*=[^|]+$') { return $false }
    }
    foreach ($required in @('Action=Allow', 'Active=TRUE', 'Dir=In')) {
        $name = $required.Split('=')[0]
        $conditions = @($parts | Where-Object { $_ -imatch ('^' + $name + '=') })
        if ($conditions.Count -ne 1 -or $conditions[0] -cne $required) { return $false }
    }
    $families = @($parts | Where-Object { $_ -imatch '^PFN=' })
    # Exact family name, including a 13-character publisher ID; no wildcard,
    # alias, duplicate condition or guessed identity derived from a rule name.
    return ($families.Count -eq 1 -and $families[0] -cmatch '^PFN=[A-Za-z0-9.-]{3,50}_[0-9a-hjkmnp-tv-z]{13}$')
}

if ($Action -eq 'Inspect') {
    foreach ($profile in Get-NetConnectionProfile) {
        if ($profile.NetworkCategory -ne 'Private') { continue }
        foreach ($ip in Get-NetIPAddress -InterfaceIndex $profile.InterfaceIndex -AddressFamily IPv4) {
            if ($ip.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)') {
                [pscustomobject]@{ Interface = $profile.InterfaceAlias; IPv4 = $ip.IPAddress
                    Subnet = Get-Subnet $ip.IPAddress $ip.PrefixLength; Profile = 'Private' }
            }
        }
    }
    return
}
if ($Action -eq 'RemoveFirewall') {
    if ($PSCmdlet.ShouldProcess($ruleName, 'Remove only the mobile HTTPS inbound rule')) {
        Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    }
    return
}

$statePath = Join-Path $env:LOCALAPPDATA 'BakingMoney\MobileAccess\mobile.json'
$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
if (-not $PythonPath) { throw 'Supply -PythonPath with the exact venv python.exe that will run the gateway.' }
$launcher = (Resolve-Path -LiteralPath $PythonPath).Path
if ([System.IO.Path]::GetFileName($launcher) -ne 'python.exe') { throw 'PythonPath must name python.exe.' }
# Windows venv python.exe redirects to the base interpreter. Firewall application
# filters must use that listening process image, including the overlap audit.
# This isolated stdlib-only probe imports no app/site packages and opens no socket.
$runtime = & $launcher -I -S (Join-Path $PSScriptRoot 'mobile_runtime_image.py') | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $runtime.image -or -not [System.IO.Path]::IsPathRooted([string]$runtime.image)) {
    throw 'Unable to identify the actual Python process image. No firewall rules were changed.'
}
if ($null -eq $runtime.PSObject.Properties['packaged'] -or $runtime.packaged -isnot [bool]) {
    throw 'Unable to verify Python package identity. Update both mobile setup scripts; no rules were changed.'
}
if ($null -eq $runtime.PSObject.Properties['appcontainer'] -or $runtime.appcontainer -isnot [bool]) {
    throw 'Unable to verify Python AppContainer identity. Update both mobile setup scripts; no rules were changed.'
}
$program = (Resolve-Path -LiteralPath ([string]$runtime.image)).Path
if ([System.IO.Path]::GetFileName($program) -ne 'python.exe') { throw 'Runtime image must name python.exe.' }
if ($state.bind -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)' -or
    [int]$state.port -lt 1024 -or [int]$state.port -gt 65535 -or [int]$state.port -in @(8080, 8081)) {
    throw 'Invalid mobile bind address or port.'
}
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -eq $state.bind)
if ($addresses.Count -ne 1) { throw 'Configured local IP is not assigned to exactly one interface.' }
$address = $addresses[0]
$profile = Get-NetConnectionProfile -InterfaceIndex $address.InterfaceIndex
if ($profile.NetworkCategory -ne 'Private') { throw 'The selected interface must already be Private. No profile was changed.' }
$subnet = Get-Subnet $address.IPAddress $address.PrefixLength
if ($subnet -ne $state.subnet -or $address.PrefixLength -lt 16) { throw 'Configured subnet must match the selected private interface exactly (/16 or smaller).' }
$firewall = Get-NetFirewallProfile -PolicyStore ActiveStore -Name Private
if (-not $firewall.Enabled -or $firewall.DefaultInboundAction -ne 'Block') {
    throw 'Private firewall must be enabled with default inbound Block. No firewall profile was changed.'
}
# Fail closed on overlapping allow rules rather than silently relying on our
# narrow rule while a broad Python/port exception also permits the listener.
$conflicts = @()
foreach ($rule in Get-NetFirewallRule -PolicyStore ActiveStore -TracePolicyStore -Enabled True -Direction Inbound -Action Allow) {
    if ($rule.Name -eq $ruleName) { continue }
    $apps = @($rule | Get-NetFirewallApplicationFilter)
    if ($apps.Count -ne 1) { throw 'Unable to inspect firewall application scope; no rules were changed.' }
    $app = $apps[0]
    $ruleProgram = [Environment]::ExpandEnvironmentVariables([string]$app.Program)
    if (-not $ruleProgram) { $ruleProgram = 'Any' }
    if ($ruleProgram -ne 'Any' -and $ruleProgram -ne $program) { continue }
    if (Test-SpecificPackageSid ([string]$app.Package)) {
        if ($runtime.packaged -or $runtime.appcontainer) {
            throw 'Package-scoped rules require an identity-aware audit for packaged or AppContainer Python. Use an unpackaged, non-AppContainer runtime for mobile setup; no rules were changed.'
        }
        # Program=Any is still restricted by Package. A confirmed unpackaged
        # AND non-AppContainer interpreter cannot match this package SID.
        continue
    }
    $port = $rule | Get-NetFirewallPortFilter
    if ($port.Protocol -notin @('TCP', '6', 'Any', '256')) { continue }
    if (-not (Test-PortOverlap $port.LocalPort ([int]$state.port))) { continue }
    if ((-not $app.Package -or $app.Package -eq 'Any') -and (Test-PersistentPackageFamilyScope $rule)) {
        if ($runtime.packaged -or $runtime.appcontainer) {
            throw 'Package-family rules require an identity-aware audit for packaged or AppContainer Python. Use an unpackaged, non-AppContainer runtime for mobile setup; no rules were changed.'
        }
        continue
    }
    $conflicts += $rule.Name
}
if ($conflicts.Count) { throw ('Review overlapping inbound rules before setup; no rules were changed: ' + ($conflicts -join ', ')) }
if ($PSCmdlet.ShouldProcess("$($state.bind):$($state.port), $subnet, $($profile.InterfaceAlias), $program", 'Create private-subnet HTTPS rule')) {
    Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -Name $ruleName -DisplayName 'BakingMoney mobile read-only HTTPS' `
        -Direction Inbound -Action Allow -Enabled True -Profile Private -Protocol TCP `
        -LocalAddress $state.bind -LocalPort ([int]$state.port) -RemoteAddress $subnet `
        -InterfaceAlias $profile.InterfaceAlias -Program $program -EdgeTraversalPolicy Block | Out-Null
    $saved = Get-NetFirewallRule -Name $ruleName -PolicyStore ActiveStore
    $saved | Select-Object Name, Enabled, Direction, Action, Profile, EdgeTraversalPolicy
    $saved | Get-NetFirewallAddressFilter | Select-Object LocalAddress, RemoteAddress
    $saved | Get-NetFirewallPortFilter | Select-Object Protocol, LocalPort
    $saved | Get-NetFirewallApplicationFilter | Select-Object Program
}
