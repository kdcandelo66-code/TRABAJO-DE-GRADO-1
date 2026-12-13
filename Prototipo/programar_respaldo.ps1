param(
    [Parameter(Mandatory=$true)][string]$ClavePublica,
    [string]$Base = "producapp",
    [string]$Usuario = "producapp",
    [string]$Servidor = "localhost",
    [string]$Puerto = "5432",
    [string]$BinPostgres = "C:\Program Files\PostgreSQL\18\bin"
)
$ErrorActionPreference = "Stop"
$nombre = "ProducApp - respaldo diario"
if (Get-ScheduledTask -TaskName $nombre -ErrorAction SilentlyContinue) {
    throw "La tarea '$nombre' ya existe. No se reemplazará."
}
if (-not (Test-Path -LiteralPath $ClavePublica -PathType Leaf)) { throw "No se encontró la clave pública." }
if (-not (Test-Path -LiteralPath (Join-Path $BinPostgres "pg_dump.exe") -PathType Leaf)) { throw "No se encontró pg_dump.exe." }
$carpeta = Join-Path $env:LOCALAPPDATA "ProducApp\Respaldo"
if (Test-Path -LiteralPath $carpeta) { throw "La configuración $carpeta ya existe. No se sobrescribirá." }
$clave = Read-Host "Contraseña de PostgreSQL para $Usuario" -AsSecureString
New-Item -ItemType Directory -Path $carpeta | Out-Null
$configuracion = @{
    Base = $Base; Usuario = $Usuario; Servidor = $Servidor; Puerto = $Puerto
    BinPostgres = $BinPostgres; ClavePublica = (Resolve-Path -LiteralPath $ClavePublica).Path
}
$configuracion | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $carpeta "configuracion.json") -Encoding UTF8
ConvertFrom-SecureString $clave | Set-Content -LiteralPath (Join-Path $carpeta "clave.dpapi") -Encoding ASCII
$ejecutor = Join-Path $PSScriptRoot "ejecutar_respaldo.ps1"
$accion = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ('-NoProfile -NonInteractive -File "{0}"' -f $ejecutor)
$disparador = New-ScheduledTaskTrigger -Daily -At "20:00"
$opciones = New-ScheduledTaskSettingsSet -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $disparador -Settings $opciones -Principal $principal | Out-Null
Write-Host "Tarea creada para las 20:00 con el usuario actual. Compruebe el resultado con ejecutar_respaldo.ps1."
