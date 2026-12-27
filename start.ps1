param(
    [int]$Port = 8765,
    [string]$PythonPath = "",
    [ValidateSet('serve','backup','add-user')][string]$Action = 'serve',
    [string]$Username = '',
    [string]$DisplayName = '',
    [ValidateSet('admin','cashier','inventory')][string]$Role = 'cashier'
)
$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $PythonPath) {
    $candidate = Get-Command py -ErrorAction SilentlyContinue
    if ($candidate) { $PythonPath = $candidate.Source }
}
if (-not $PythonPath) {
    $nodeCommand = Get-Command node -ErrorAction SilentlyContinue
    if ($nodeCommand) {
        $dependencies = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $nodeCommand.Source))
        $bundledPython = Join-Path $dependencies 'python\python.exe'
        if (Test-Path -LiteralPath $bundledPython) { $PythonPath = $bundledPython }
    }
}
if (-not $PythonPath) {
    $candidate = Get-ChildItem -LiteralPath 'C:\Program Files\WindowsApps' -Directory -Filter 'OpenAI.CodexPrimaryRuntime*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if ($candidate) { $PythonPath = Join-Path $candidate.FullName 'dependencies\python\python.exe' }
}
if (-not $PythonPath -or -not (Test-Path -LiteralPath $PythonPath)) {
    throw 'Python 3 is required. Run .\start.ps1 -PythonPath C:\path\to\python.exe'
}
Push-Location $appDir
try {
    if ($Action -ne 'serve') {
        if (-not (Test-Path -LiteralPath '.\data\pharmacy.db')) { throw 'Start the app once before managing users or backups.' }
        if ($Action -eq 'backup') {
            & $PythonPath 'app.py' 'backup'
            if ($LASTEXITCODE -ne 0) { throw 'Backup failed.' }
            return
        }
        if (-not $Username -or -not $DisplayName) { throw 'Provide -Username and -DisplayName.' }
        $secure = Read-Host 'New user password (at least 12 characters)' -AsSecureString
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $env:PHARMACY_NEW_USER_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
        try { & $PythonPath 'app.py' 'add-user' $Username $DisplayName $Role; if ($LASTEXITCODE -ne 0) { throw 'User creation failed.' } }
        finally { Remove-Item Env:PHARMACY_NEW_USER_PASSWORD -ErrorAction SilentlyContinue }
        return
    }
    if (-not (Test-Path -LiteralPath '.\data\pharmacy.db')) {
        Write-Host 'First setup: create the owner password (at least 12 characters).'
        $secure = Read-Host 'Owner password' -AsSecureString
        $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $env:PHARMACY_ADMIN_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
        $productFile = Join-Path $env:USERPROFILE 'Downloads\Products.csv'
        $stockFile = Join-Path $env:USERPROFILE 'Downloads\stocks-520330258.csv'
        $initArgs = @('app.py', 'init')
        if (Test-Path -LiteralPath $productFile) { $initArgs += @('--products', $productFile) }
        if (Test-Path -LiteralPath $stockFile) { $initArgs += @('--stocks', $stockFile) }
        try { & $PythonPath @initArgs; if ($LASTEXITCODE -ne 0) { throw 'Setup failed.' } }
        finally { Remove-Item Env:PHARMACY_ADMIN_PASSWORD -ErrorAction SilentlyContinue }
    }
    Write-Host "Open http://127.0.0.1:$Port and sign in as admin."
    & $PythonPath 'app.py' 'serve' '--port' $Port
}
finally { Pop-Location }
