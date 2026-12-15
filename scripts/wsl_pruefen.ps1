# WSL im Konto des späteren Programmbenutzers prüfen.
$ErrorActionPreference = 'Stop'
try {
    $pfad = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
    # Ohne registrierte Distribution kann wsl.exe selbst eine Installation anbieten.
    if (-not (Test-Path $pfad)) { exit 10 }
    $systeme = @(Get-ChildItem $pfad | Where-Object { $_.GetValue('DistributionName') })
    if (-not $systeme.Count) { exit 10 }
    $systemordner = if ([Environment]::Is64BitProcess) { 'System32' } else { 'Sysnative' }
    $wsl = "$env:SystemRoot\$systemordner\wsl.exe"
    if (-not (Test-Path $wsl)) { exit 30 }
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $wsl
    $start.Arguments = '--exec bash -c "command -v wslpath && test -x /bin/sh"'
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $prozess = [System.Diagnostics.Process]::Start($start)
    try {
        $prozess.StandardInput.Close()
        if (-not $prozess.WaitForExit(20000)) {
            # Nur den eigenen Prüfprozess beenden. Andere WSL-Sitzungen bleiben aktiv.
            $prozess.Kill()
            exit 20
        }
        if ($prozess.ExitCode -eq 0) { exit 0 }
        exit 30
    } finally {
        $prozess.Dispose()
    }
} catch {
    Write-Warning $_.Exception.Message
}
exit 20
# © 2026 Erik Schauer, do1ffe@darc.de
