$nodeRoot = 'C:\Users\YUJ228\AppData\Local\Programs\node'
$node = Join-Path $nodeRoot 'node.exe'
$cli = Join-Path $nodeRoot 'node_modules\npm\bin\npm-cli.js'

# On Windows npm 10 treats `--prefix DIR install` as a self-install.
$inPrefix = $args.Count -gt 2 -and $args[0] -eq '--prefix'
if ($inPrefix) {
    Push-Location -LiteralPath $args[1] -ErrorAction Stop
    $args = $args[2..($args.Count - 1)]
}
try {
    if ((Test-Path -LiteralPath $node) -and (Test-Path -LiteralPath $cli)) {
        & $node $cli @args
    } else {
        $npm = Get-Command npm.cmd, npm -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $npm) { throw 'Install Node.js and npm before running this script.' }
        & $npm.Source @args
    }
    $result = $LASTEXITCODE
} finally {
    if ($inPrefix) { Pop-Location }
}
exit $result
