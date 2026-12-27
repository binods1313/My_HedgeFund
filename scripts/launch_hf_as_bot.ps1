#Requires -Version 5.1
$ErrorActionPreference = 'Continue'

# --- Read HEdgeFundBot password from DPAPI-encrypted file (machine-scope, no plaintext on disk) ---
Add-Type -AssemblyName System.Security
$protected = [System.IO.File]::ReadAllBytes("$PSScriptRoot\bot_cred.enc")
$unprotected = [System.Security.Cryptography.ProtectedData]::Unprotect($protected, $null, [System.Security.Cryptography.DataProtectionScope]::LocalMachine)
$raw = [System.Text.Encoding]::Unicode.GetString($unprotected)
$pw = ConvertTo-SecureString -String $raw -AsPlainText -Force
$botCred = New-Object System.Management.Automation.PSCredential('HEdgeFundBot', $pw)

$engine = 'E:\HedgeFund_Binod_v2\.venv\Scripts\python.exe'
$args = @('-m','engine','--config','config_demo.yaml','--live')
$workdir = 'E:\HedgeFund_Binod_v2'

# Launch the D: MT5 terminal as the bot if it is not already running.
$termRunning = Get-Process -Name terminal64 -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like 'D:\MetaTrader 5 HF\*' }
if (-not $termRunning) {
    Start-Process -FilePath 'D:\MetaTrader 5 HF\terminal64.exe' -Credential $botCred `
        -ArgumentList '/portable' -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 12
}

# Launch the HF engine as the bot if it is not already running.
$engineRunning = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'HedgeFund_Binod_v2' -and $_.CommandLine -match '\-m engine' }
if (-not $engineRunning) {
    Start-Process -FilePath $engine -Credential $botCred -ArgumentList $args `
        -WorkingDirectory $workdir -WindowStyle Hidden | Out-Null
}
