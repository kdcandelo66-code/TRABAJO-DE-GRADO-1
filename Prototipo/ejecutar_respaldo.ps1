$ErrorActionPreference = "Stop"
$carpeta = Join-Path $env:LOCALAPPDATA "ProducApp\Respaldo"
$configuracion = Get-Content -Raw -LiteralPath (Join-Path $carpeta "configuracion.json") | ConvertFrom-Json
$clave = Get-Content -Raw -LiteralPath (Join-Path $carpeta "clave.dpapi") | ConvertTo-SecureString
$puntero = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($clave)
try {
    $env:BD_CLAVE = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($puntero)
    $env:BD_NOMBRE = $configuracion.Base
    $env:BD_USUARIO = $configuracion.Usuario
    $env:BD_SERVIDOR = $configuracion.Servidor
    $env:BD_PUERTO = $configuracion.Puerto
    $env:PG_BIN = $configuracion.BinPostgres
    Remove-Item Env:\PRUEBAS_SQLITE -ErrorAction SilentlyContinue
    & (Join-Path $PSScriptRoot ".venv\Scripts\python.exe") (Join-Path $PSScriptRoot "respaldo.py") crear --publica $configuracion.ClavePublica
    if ($LASTEXITCODE -ne 0) { throw "El respaldo falló con código $LASTEXITCODE." }
    Add-Content -LiteralPath (Join-Path $carpeta "registro.log") -Value ("{0} Respaldo completado" -f (Get-Date -Format o))
} catch {
    Add-Content -LiteralPath (Join-Path $carpeta "registro.log") -Value ("{0} ERROR: {1}" -f (Get-Date -Format o), $_.Exception.Message)
    throw
} finally {
    Remove-Item Env:\BD_CLAVE -ErrorAction SilentlyContinue
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($puntero)
}
