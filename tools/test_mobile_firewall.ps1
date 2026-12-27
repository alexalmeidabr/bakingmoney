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
function Get-Content { param($LiteralPath, [switch]$Raw) return $global:bmMobileTeststate }
function Get-NetIPAddress { param($InterfaceIndex, $AddressFamily) return [pscustomobject]@{IPAddress='192.168.10.40';PrefixLength=24;InterfaceIndex=7} }
function Get-NetConnectionProfile { param($InterfaceIndex) return [pscustomobject]@{NetworkCategory=$global:bmMobileTestprofile;InterfaceIndex=7;InterfaceAlias='Synthetic Wi-Fi'} }
function Get-NetFirewallProfile { param($PolicyStore, $Name) return [pscustomobject]@{Enabled=$true;DefaultInboundAction=$global:bmMobileTestinbound} }
function Get-NetFirewallRule {
    param($PolicyStore, $Enabled, $Direction, $Action, $Name, $ErrorAction)
    if ($Name) { return [pscustomobject]@{Name=$Name;Enabled=$true;Direction='Inbound';Action='Allow';Profile='Private';EdgeTraversalPolicy='Block'} }
    if ($global:bmMobileTestconflict) { return [pscustomobject]@{Name='Broad-Python-Rule'} }
    return @()
}
function Get-NetFirewallApplicationFilter { process { return [pscustomobject]@{Program=$global:bmMobileTestruleProgram} } }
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
    try { & "$PSScriptRoot\mobile_access.ps1" -Action Firewall -PythonPath $launcher -Confirm:$false | Out-Null } catch { $failed = $true }
    Assert $failed $Message
    Assert ($null -eq $global:bmMobileTestcreated) 'Unsafe firewall mutation occurred'
}
& "$PSScriptRoot\mobile_access.ps1" -Action Inspect | Out-Null
Assert ($null -eq $global:bmMobileTestcreated -and $global:bmMobileTestremoved -eq 0) 'Inspect mutated firewall'
& "$PSScriptRoot\mobile_access.ps1" -Action Firewall -PythonPath $launcher -WhatIf | Out-Null
Assert ($null -eq $global:bmMobileTestcreated -and $global:bmMobileTestremoved -eq 0) 'WhatIf mutated firewall'
& "$PSScriptRoot\mobile_access.ps1" -Action Firewall -PythonPath $launcher -Confirm:$false | Out-Null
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
$global:bmMobileTestconflict = $false; $global:bmMobileTestinbound = 'Allow'; Expect-Failure 'Default inbound allow was accepted'
$global:bmMobileTestinbound = 'Block'; $global:bmMobileTeststate = '{"bind":"192.168.10.40","subnet":"192.168.0.0/16","port":8443}'
Expect-Failure 'Mismatched interface subnet was accepted'
$global:bmMobileTeststate = '{"bind":"0.0.0.0","subnet":"192.168.10.0/24","port":8443}'
Expect-Failure 'Wildcard bind was accepted'
$before = $global:bmMobileTestremoved
& "$PSScriptRoot\mobile_access.ps1" -Action RemoveFirewall -Confirm:$false | Out-Null
Assert ($global:bmMobileTestremoved -eq $before + 1) 'Removal did not target mobile rule'
Write-Output 'PASS: actual runtime image, interpreter rule conflict rejection, inspection, WhatIf, exact private/subnet/program/interface rule, public/default-allow/subnet/wildcard rejection and removal.'
