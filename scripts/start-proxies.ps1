[CmdletBinding(DefaultParameterSetName='Serve')]
param(
    [switch]$Copilot,
    [switch]$Muse,
    [Parameter(ParameterSetName='Serve')][switch]$Mock,
    [Parameter(ParameterSetName='Login')][switch]$Login,
    [Parameter(ParameterSetName='Probe')][switch]$Probe,
    [string]$Selectors,
    [ValidateSet('msedge', 'chrome')][string]$Channel,
    [string]$Profile
)

$ErrorActionPreference = 'Stop'
if ([bool]$Copilot -eq [bool]$Muse) { throw 'Choose one of -Copilot or -Muse per terminal.' }
$module = if ($Copilot) { 'm365_proxy.cli' } else { 'muse_proxy.cli' }
$action = if ($Login) { 'login' } elseif ($Probe) { 'probe' } else { 'serve' }
$options = @('-m', $module, $action)
if ($Mock) { $options += '--mock' }
if ($Channel) { $options += @('--channel', $Channel.ToLowerInvariant()) }
if ($Profile) {
    $options += @('--profile', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Profile))
}
if ($Selectors) {
    $options += @('--selectors', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Selectors))
}

Push-Location (Join-Path $PSScriptRoot '..')
try {
    $python = '.\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Create .venv first (see PROXY_SETUP_README.md).' }
    & $python @options
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
