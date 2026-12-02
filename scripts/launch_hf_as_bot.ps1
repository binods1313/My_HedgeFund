$ErrorActionPreference = 'Continue'
$pw = ConvertTo-SecureString '***REMOVED***' -AsPlainText -Force
$cred = New-Object System.Management.Automation.PSCredential('HEdgeFundBot', $pw)
$engine = 'E:\HedgeFund_Binod_v2\.venv\Scripts\python.exe'
$args = @('-m','engine','--config','config_demo.yaml','--live')
$workdir = 'E:\HedgeFund_Binod_v2'

# Launch the D: MT5 terminal as the bot if it is not already running.
$termRunning = Get-Process -Name terminal64 -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like 'D:\MetaTrader 5 HF\*' }
if (-not $termRunning) {
    Start-Process -FilePath 'D:\MetaTrader 5 HF\terminal64.exe' -Credential $cred `
        -ArgumentList '/portable' -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 12
}

# Launch the HF engine as the bot if it is not already running.
$engineRunning = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'HedgeFund_Binod_v2' -and $_.CommandLine -match '\-m engine' }
if (-not $engineRunning) {
    Start-Process -FilePath $engine -Credential $cred -ArgumentList $args `
        -WorkingDirectory $workdir -WindowStyle Hidden | Out-Null
}
