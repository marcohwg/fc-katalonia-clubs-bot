# FC Katalonia Statistik - Einrichtung (einmalig ausführen über einrichten.cmd)
$ErrorActionPreference = 'Stop'
$ordner = $PSScriptRoot
$skript = Join-Path $ordner 'statistik_pc.py'
$config = Join-Path $ordner 'config.json'

Write-Host ''
Write-Host '=== FC Katalonia Statistik - Einrichtung ===' -ForegroundColor Cyan

# 1. Python finden
$python = $null
$ErrorActionPreference = 'Continue'
foreach ($kandidat in @(@('py', '-3'), @('python'))) {
    try {
        $befehl = $kandidat[0]; $extra = @($kandidat | Select-Object -Skip 1)
        $pfad = & $befehl @extra -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $pfad -and (Test-Path $pfad.Trim())) { $python = $pfad.Trim(); break }
    } catch { }
}
$ErrorActionPreference = 'Stop'
if (-not $python) {
    Write-Host 'Python wurde nicht gefunden. Bitte zuerst installieren:' -ForegroundColor Red
    Write-Host '  winget install Python.Python.3.12'
    Write-Host 'Danach dieses Fenster schliessen und einrichten.cmd nochmal starten.'
    exit 1
}
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { $pythonw = $python }
Write-Host "Python gefunden: $python" -ForegroundColor Green

# Pillow fuer die Bilder (Spielbericht, Tagesupdate)
Write-Host 'Installiere Pillow fuer die Bilder...'
$ErrorActionPreference = 'Continue'
& $python -m pip install --user --upgrade --quiet --disable-pip-version-check pillow
$pillowOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($pillowOk) { Write-Host 'Pillow installiert.' -ForegroundColor Green }
else { Write-Host 'Pillow ging nicht - es werden dann Text-Kaesten statt Bilder gepostet.' -ForegroundColor Yellow }

# 2. Webhooks eintragen (fehlende werden abgefragt, vorhandene bleiben)
function Frage-Webhook($text) {
    Write-Host ''
    Write-Host $text
    $w = (Read-Host).Trim()
    if ($w -eq '') { return $null }
    if ($w -notmatch '^https://(discord|discordapp)\.com/api/webhooks/') {
        Write-Host "Das sieht nicht wie eine Webhook-URL aus: $w" -ForegroundColor Red
        exit 1
    }
    return $w
}
$daten = [ordered]@{}
if (Test-Path $config) {
    $alt = Get-Content -Path $config -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($eig in $alt.PSObject.Properties) { $daten[$eig.Name] = $eig.Value }
}
$fragen = [ordered]@{
    'webhook_statistik'       = 'FC KATALONIA: Webhook-URL fuer den STATISTIK-Channel einfuegen (Rechtsklick), dann Enter:'
    'webhook_daten'           = 'FC KATALONIA: Webhook-URL fuer STATISTIK-DATEN einfuegen, dann Enter:'
    'team2_webhook_statistik' = 'FC KATALONIA 2: Webhook-URL fuer den Channel STATISTIK-2 einfuegen (leer lassen = Team 2 spaeter), dann Enter:'
    'team2_webhook_daten'     = 'FC KATALONIA 2: Webhook-URL fuer STATISTIK-DATEN-2 einfuegen, dann Enter:'
}
$geaendert = $false
foreach ($schluessel in $fragen.Keys) {
    if ($daten.Contains($schluessel) -and "$($daten[$schluessel])".StartsWith('https://')) { continue }
    if ($schluessel -eq 'team2_webhook_daten' -and -not $daten.Contains('team2_webhook_statistik')) { continue }
    $w = Frage-Webhook $fragen[$schluessel]
    if (-not $w) {
        if ($schluessel.StartsWith('team2_')) { Write-Host 'Team 2 uebersprungen.' -ForegroundColor Yellow; continue }
        Write-Host 'Ohne diese URL geht es nicht.' -ForegroundColor Red; exit 1
    }
    $daten[$schluessel] = $w
    $geaendert = $true
}
$urls = @($daten.Values | Where-Object { "$_".StartsWith('https://') })
if (($urls | Select-Object -Unique).Count -ne $urls.Count) {
    Write-Host 'Zwei Webhook-URLs sind gleich - jeder Channel braucht seinen eigenen Webhook.' -ForegroundColor Red
    exit 1
}
if ($geaendert) {
    $daten | ConvertTo-Json | Set-Content -Path $config -Encoding UTF8
    Write-Host 'config.json gespeichert.' -ForegroundColor Green
} else {
    Write-Host 'Alle Webhooks sind schon eingetragen.' -ForegroundColor Green
}
if ($daten.Contains('team2_webhook_statistik')) { Write-Host 'FC Katalonia 2 ist eingerichtet.' -ForegroundColor Green }

# 3. Aufgabe in der Aufgabenplanung anlegen
$aktion = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$skript`"" -WorkingDirectory $ordner
$abends = New-ScheduledTaskTrigger -Daily -At '23:30'
$stuendlich = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Hours 1)
$anmeldung = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$anmeldung.Delay = 'PT2M'
$einstellungen = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName 'FC Katalonia Statistik' -Action $aktion `
    -Trigger $abends, $stuendlich, $anmeldung -Settings $einstellungen `
    -Description 'Holt FC-Katalonia-Spiele von EA und postet um 23:30 das Tagesupdate in Discord' -Force | Out-Null
Write-Host 'Aufgabe "FC Katalonia Statistik" angelegt: stuendlich, 23:30 und bei der Anmeldung.' -ForegroundColor Green
Write-Host ''
Write-Host 'Fertig. Bilder ansehen ohne zu posten: vorschau.cmd doppelklicken.' -ForegroundColor Cyan
