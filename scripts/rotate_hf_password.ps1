#Requires -RunAsAdministrator
<#
  Atomic rotation of the HEdgeFundBot Windows account password.

  Updates all stores in ONE elevated run so nothing drifts:
    1) Local user account password
    2) E:\HedgeFund_Binod_v2\scripts\bot_cred.enc (DPAPI, LocalMachine scope)
    3) Credential Manager target HF_Bot_BotUser
    4) Scheduled task HF_Engine_Bot (via schtasks /Change /RP)

  The new password is generated randomly and NEVER written to console, log,
  or chat — it persists only inside the three protected stores. A status
  marker (no secret) is written to C:\ProgramData\HFProbe\rotate_marker.txt.
#>
$ErrorActionPreference = 'Stop'
$mark = 'C:\ProgramData\HFProbe\rotate_marker.txt'
$user = 'HEdgeFundBot'
$task = 'HF_Engine_Bot'
$credTarget = 'HF_Bot_BotUser'
$credFile = 'E:\HedgeFund_Binod_v2\scripts\bot_cred.enc'
$probeDir = 'C:\ProgramData\HFProbe'
$venvPython = 'E:\HedgeFund_Binod_v2\.venv\Scripts\python.exe'

function New-RandomPassword {
    param([int]$Length = 28)
    $upper = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    $lower = 'abcdefghijklmnopqrstuvwxyz'
    $digits = '0123456789'
    $spec = '!@#$%^&*()-_=+[]{};:,.<>?'
    $all = $upper + $lower + $digits + $spec
    $rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
    $sb = New-Object System.Text.StringBuilder
    function Get-RandChar([string]$set) {
        $b = New-Object byte[] 1
        $rng.GetBytes($b)
        return $set[$b[0] % $set.Length]
    }
    # Guarantee one char from each class (Windows complexity requirement).
    foreach ($set in @($upper, $lower, $digits, $spec)) {
        [void]$sb.Append((Get-RandChar $set))
    }
    while ($sb.Length -lt $Length) {
        [void]$sb.Append((Get-RandChar $all))
    }
    # Shuffle so the guaranteed classes aren't at a predictable prefix.
    $arr = $sb.ToString().ToCharArray()
    for ($i = $arr.Length - 1; $i -gt 0; $i--) {
        $bx = New-Object byte[] 1
        $rng.GetBytes($bx)
        $j = $bx[0] % ($i + 1)
        $tmp = $arr[$i]; $arr[$i] = $arr[$j]; $arr[$j] = $tmp
    }
    return (-join $arr)
}

try {
    $newPwPlain = New-RandomPassword
    $secureNew = ConvertTo-SecureString -String $newPwPlain -AsPlainText -Force

    # 1) Local account password.
    Set-LocalUser -Name $user -Password $secureNew

    # 2) Re-encrypt bot_cred.enc (machine-scope DPAPI) with the new password.
    Add-Type -AssemblyName System.Security
    $data = [System.Text.Encoding]::Unicode.GetBytes($newPwPlain)
    $enc = [System.Security.Cryptography.ProtectedData]::Protect(
        $data, $null,
        [System.Security.Cryptography.DataProtectionScope]::LocalMachine)
    [System.IO.File]::WriteAllBytes($credFile, $enc)

    # Round-trip sanity: decrypt what we just wrote and compare.
    $check = [System.Security.Cryptography.ProtectedData]::Unprotect(
        $enc, $null,
        [System.Security.Cryptography.DataProtectionScope]::LocalMachine)
    $checkPlain = [System.Text.Encoding]::Unicode.GetString($check)
    if ($checkPlain -ne $newPwPlain) { throw 'DPAPI round-trip mismatch' }

    # 3) Replace Credential Manager entry.
    cmdkey /delete:$credTarget 2>$null | Out-Null
    cmdkey /add:$credTarget /user:$user /pass:$newPwPlain | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "cmdkey add failed ($LASTEXITCODE)" }

    # 4) Update the scheduled task's stored password.
    schtasks /Change /TN $task /RU $user /RP $newPwPlain | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "schtasks /Change failed ($LASTEXITCODE)" }

    # --- Validation (prove the NEW credential works) ---
    # a) Start a process as the bot with the new password.
    $botCred = New-Object System.Management.Automation.PSCredential($user, $secureNew)
    $p = Start-Process -FilePath $venvPython -Credential $botCred `
        -ArgumentList '--version' -WindowStyle Hidden -Wait -PassThru `
        -RedirectStandardOutput (Join-Path $probeDir 'probe_rot_std.txt') `
        -RedirectStandardError (Join-Path $probeDir 'probe_rot_err.txt')
    if ($p.ExitCode -ne 0) { throw "validation probe exited $($p.ExitCode)" }

    # b) Force the scheduled task (idempotent launcher: no-op if already up).
    $runOut = schtasks /Run /TN $task 2>&1
    if ($LASTEXITCODE -ne 0) { throw "schtasks /Run failed: $runOut" }

    # 5) Status marker — status only, no secret.
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Set-Content -Path $mark -Value "ROTATION_OK $stamp len=$($newPwPlain.Length) task=$task"
    Write-Output 'ROTATION_OK'
}
catch {
    Set-Content -Path $mark -Value ("ROTATION_FAIL: " + $_.Exception.Message)
    Write-Output ("ROTATION_FAIL: " + $_.Exception.Message)
    exit 1
}
