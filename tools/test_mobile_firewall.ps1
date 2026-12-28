# Behavioral tests with mocked NetSecurity cmdlets. Never changes the host firewall.
param([Parameter(Mandatory)][string]$PythonPath)
$ErrorActionPreference = 'Stop'
$launcher = (Resolve-Path -LiteralPath $PythonPath).Path
$runtime = & $launcher -I -S (Join-Path $PSScriptRoot 'mobile_runtime_image.py') | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $runtime.image) { throw 'Runtime image test probe failed.' }
$global:bmMobileTestimage = $runtime.image
$global:bmMobileTestcreated = $null
$global:bmMobileTestremoved = 0
$global:bmMobileTestprofile = 'Private'
$global:bmMobileTestconflict = $false
$global:bmMobileTestinbound = 'Block'
$global:bmMobileTeststate = '{"bind":"192.168.10.40","subnet":"192.168.10.0/24","port":8443}'
$global:bmMobileTestrulePackage = 'Any'
$global:bmMobileTestmixed = $false
$global:bmMobileTestappFailure = $false
$specificPackage = 'S-1-15-2-100-200-300-400-500-600-700'
# Only this disposable helper copy uses synthetic probe responses. The real
# runtime image above is still used for all program-filter assertions.
# Keep generated .ps1 files beside the checked-out test. Some isolated Windows
# temp paths contain URI-special characters and PS 5.1 classifies them as remote
# under RemoteSigned even though these files were created locally.
$testRoot = Join-Path $PSScriptRoot ('bm-mobile-firewall-' + [guid]::NewGuid().ToString('N'))
[System.IO.Directory]::CreateDirectory($testRoot) | Out-Null
$helper = Join-Path $testRoot 'mobile_access.ps1'
$probe = Join-Path $testRoot 'mobile_runtime_image.py'
[System.IO.File]::WriteAllText($helper, [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot 'mobile_access.ps1')))
$fakeProbe = @'
import json, os, sys
state = {'launcher': sys.executable, 'image': os.environ['BM_MOBILE_TEST_IMAGE']}
kind = os.environ.get('BM_MOBILE_TEST_IDENTITY', 'unpackaged')
if kind == 'invalid':
    state['packaged'] = 'False'
elif kind != 'missing':
    state['packaged'] = kind in ('packaged', 'packaged-appcontainer')
if kind == 'container-invalid':
    state['appcontainer'] = 'False'
elif kind != 'container-missing':
    state['appcontainer'] = kind in ('appcontainer', 'packaged-appcontainer')
print(json.dumps(state))
'@
[System.IO.File]::WriteAllText($probe, $fakeProbe)
$oldImage = $env:BM_MOBILE_TEST_IMAGE
$oldIdentity = $env:BM_MOBILE_TEST_IDENTITY
$env:BM_MOBILE_TEST_IMAGE = $runtime.image
$env:BM_MOBILE_TEST_IDENTITY = 'unpackaged'
function Get-Content { param($LiteralPath, [switch]$Raw) return $global:bmMobileTeststate }
function Get-NetIPAddress { param($InterfaceIndex, $AddressFamily) return [pscustomobject]@{IPAddress='192.168.10.40';PrefixLength=24;InterfaceIndex=7} }
function Get-NetConnectionProfile { param($InterfaceIndex) return [pscustomobject]@{NetworkCategory=$global:bmMobileTestprofile;InterfaceIndex=7;InterfaceAlias='Synthetic Wi-Fi'} }
function Get-NetFirewallProfile { param($PolicyStore, $Name) return [pscustomobject]@{Enabled=$true;DefaultInboundAction=$global:bmMobileTestinbound} }
function Get-NetFirewallRule {
    param($PolicyStore, $Enabled, $Direction, $Action, $Name, $ErrorAction)
    if ($Name) { return [pscustomobject]@{Name=$Name;Enabled=$true;Direction='Inbound';Action='Allow';Profile='Private';EdgeTraversalPolicy='Block'} }
    if ($global:bmMobileTestmixed) {
        return @([pscustomobject]@{Name='Package-only'}, [pscustomobject]@{Name='Broad-Python-Rule'})
    }
    if ($global:bmMobileTestconflict) { return [pscustomobject]@{Name='Microsoft.WindowsStore-In-Allow-ServerCapability'} }
    return @()
}
function Get-NetFirewallApplicationFilter {
    process {
        if ($global:bmMobileTestappFailure) { throw 'Synthetic application-filter query failure' }
        $package = $global:bmMobileTestrulePackage
        if ($global:bmMobileTestmixed) { $package = if ($_.Name -eq 'Package-only') { $specificPackage } else { 'Any' } }
        if ($package -eq 'missing') { return [pscustomobject]@{Program=$global:bmMobileTestruleProgram} }
        return [pscustomobject]@{Program=$global:bmMobileTestruleProgram;Package=$package}
    }
}
function Get-NetFirewallPortFilter { process { return [pscustomobject]@{Protocol='TCP';LocalPort='8000-9000'} } }
function Get-NetFirewallAddressFilter { process { return [pscustomobject]@{LocalAddress='192.168.10.40';RemoteAddress='192.168.10.0/24'} } }
function Remove-NetFirewallRule { process { $global:bmMobileTestremoved++ } }
function New-NetFirewallRule {
    param($Name,$DisplayName,$Direction,$Action,$Enabled,$Profile,$Protocol,$LocalAddress,$LocalPort,$RemoteAddress,$InterfaceAlias,$Program,$EdgeTraversalPolicy)
    $global:bmMobileTestcreated = $PSBoundParameters
}
function Assert($Condition, $Message) { if (-not $Condition) { throw $Message } }
function Expect-Failure($Message) {
    $global:bmMobileTestcreated = $null
    $failed = $false
    $removed = $global:bmMobileTestremoved
    try { & $helper -Action Firewall -PythonPath $launcher -Confirm:$false | Out-Null } catch { $failed = $true }
    Assert $failed $Message
    Assert ($null -eq $global:bmMobileTestcreated) 'Unsafe firewall mutation occurred'
    Assert ($global:bmMobileTestremoved -eq $removed) 'Failure removed a rule'
}
try {
& $helper -Action Inspect | Out-Null
Assert ($null -eq $global:bmMobileTestcreated -and $global:bmMobileTestremoved -eq 0) 'Inspect mutated firewall'
& $helper -Action Firewall -PythonPath $launcher -WhatIf | Out-Null
Assert ($null -eq $global:bmMobileTestcreated -and $global:bmMobileTestremoved -eq 0) 'WhatIf mutated firewall'
& $helper -Action Firewall -PythonPath $launcher -Confirm:$false | Out-Null
Assert ($global:bmMobileTestcreated.Profile -eq 'Private') 'Profile must be Private only'
Assert ($global:bmMobileTestcreated.RemoteAddress -eq '192.168.10.0/24') 'Remote source subnet not restricted'
Assert ($global:bmMobileTestcreated.LocalAddress -eq '192.168.10.40') 'Listener address not restricted'
Assert ($global:bmMobileTestcreated.LocalPort -eq 8443 -and $global:bmMobileTestcreated.Protocol -eq 'TCP') 'Wrong port/protocol'
Assert ($global:bmMobileTestcreated.InterfaceAlias -eq 'Synthetic Wi-Fi') 'Wrong interface'
Assert ($global:bmMobileTestcreated.Program -eq $global:bmMobileTestimage) 'Rule must target the actual runtime image, not its venv launcher'
Assert ($global:bmMobileTestcreated.EdgeTraversalPolicy -eq 'Block') 'Edge traversal enabled'
$global:bmMobileTestprofile = 'Public'; Expect-Failure 'Public profile was accepted'
$global:bmMobileTestprofile = 'Private'; $global:bmMobileTestconflict = $true
$global:bmMobileTestruleProgram = 'Any'; Expect-Failure 'Broad port rule was accepted'
$global:bmMobileTestruleProgram = $global:bmMobileTestimage
Expect-Failure 'Broad rule for the actual interpreter was accepted'
# Program=Any is not a wildcard for all applications when Package is specific.
$global:bmMobileTestruleProgram = 'Any'; $global:bmMobileTestrulePackage = $specificPackage
$global:bmMobileTestcreated = $null; $before = $global:bmMobileTestremoved
& $helper -Action Firewall -PythonPath $launcher -WhatIf | Out-Null
Assert ($null -eq $global:bmMobileTestcreated -and $global:bmMobileTestremoved -eq $before) 'Package WhatIf mutated firewall'
& $helper -Action Firewall -PythonPath $launcher -Confirm:$false | Out-Null
Assert ($global:bmMobileTestcreated.Program -eq $global:bmMobileTestimage) 'Package exemption widened the program rule'
$global:bmMobileTestmixed = $true
Expect-Failure 'A package rule hid an accompanying broad rule'
$global:bmMobileTestmixed = $false
foreach ($unknown in @('Any', '', 'missing', '*', 'unresolved-package', 'S-1-15-2-1', 'S-1-15-2-2')) {
    $global:bmMobileTestrulePackage = $unknown
    Expect-Failure ('Unscoped or unknown package was ignored: ' + $unknown)
}
$global:bmMobileTestrulePackage = $specificPackage
foreach ($identity in @('packaged', 'missing', 'invalid', 'appcontainer', 'packaged-appcontainer', 'container-missing', 'container-invalid')) {
    $env:BM_MOBILE_TEST_IDENTITY = $identity
    Expect-Failure ('Unproven unrelated runtime was accepted: ' + $identity)
}
$env:BM_MOBILE_TEST_IDENTITY = 'unpackaged'
$global:bmMobileTestappFailure = $true
Expect-Failure 'Application-filter query failure was ignored'
$global:bmMobileTestappFailure = $false
$global:bmMobileTestrulePackage = 'Any'
$global:bmMobileTestconflict = $false; $global:bmMobileTestinbound = 'Allow'; Expect-Failure 'Default inbound allow was accepted'
$global:bmMobileTestinbound = 'Block'; $global:bmMobileTeststate = '{"bind":"192.168.10.40","subnet":"192.168.0.0/16","port":8443}'
Expect-Failure 'Mismatched interface subnet was accepted'
$global:bmMobileTeststate = '{"bind":"0.0.0.0","subnet":"192.168.10.0/24","port":8443}'
Expect-Failure 'Wildcard bind was accepted'
$before = $global:bmMobileTestremoved
& $helper -Action RemoveFirewall -Confirm:$false | Out-Null
Assert ($global:bmMobileTestremoved -eq $before + 1) 'Removal did not target mobile rule'
Write-Output 'PASS: actual runtime image, interpreter rule conflict rejection, inspection, WhatIf, exact private/subnet/program/interface rule, public/default-allow/subnet/wildcard rejection and removal.'
Write-Output 'PASS: package-scoped false positives, mixed broad rules, unknown filters, packaged/unknown runtime rejection and zero mutation on failure.'
Write-Output 'PASS: unpackaged AppContainer and missing/invalid token identity cannot exempt package rules.'
} finally {
    $env:BM_MOBILE_TEST_IMAGE = $oldImage
    $env:BM_MOBILE_TEST_IDENTITY = $oldIdentity
    # Delete only the two known files and our empty, uniquely named directory.
    Remove-Item -LiteralPath $helper, $probe -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $testRoot -Force -ErrorAction SilentlyContinue
}
