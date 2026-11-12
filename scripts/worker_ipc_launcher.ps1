[CmdletBinding()]
param(
    [ValidateSet('worker-positive', 'worker-negative')]
    [string]$Role = 'worker-positive',
    [string]$Python = 'E:\HedgeFund_Binod_v2\.venv\Scripts\python.exe',
    [switch]$ValidateOnly
)

$ErrorActionPreference = 'Stop'
$source = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Principal;
using System.Text;

public static class WorkerIpcLauncher {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo {
        public int cb;
        public string reserved, desktop, title;
        public int x, y, xSize, ySize, xChars, yChars, fill, flags;
        public short show, reserved2;
        public IntPtr reservedPtr, stdin, stdout, stderr;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo {
        public IntPtr process, thread;
        public uint pid, tid;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcessWithLogonW(
        string user, string domain, IntPtr password, uint logonFlags,
        string application, StringBuilder command, uint flags, IntPtr environment,
        string directory, ref StartupInfo startup, out ProcessInfo info);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr tokenHandle);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ProcessIdToSessionId(uint pid, out uint session);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool TerminateProcess(IntPtr process, uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr handle);

    static void Check(bool success, string operation) {
        if (!success) throw new Win32Exception(Marshal.GetLastWin32Error(), operation);
    }

    public static int Run(SecureString credential, string python, string root, string role, string report) {
        string test = role == "worker-positive"
            ? "test_worker_accepts_real_engine_peer"
            : "test_worker_rejects_worker_identity_as_client";
        string target = "tests\\test_engine\\test_worker_ipc_peer_auth.py::" + test;
        var command = new StringBuilder("\"" + python + "\" -m pytest \"" + target +
            "\" -q -o junit_logging=all --junitxml=\"" + report + "\"");
        string systemRoot = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        string environment = "HF_IPC_TEST_ROLE=" + role + "\0" +
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1\0PYTHONNOUSERSITE=1\0" +
            "SystemRoot=" + systemRoot + "\0WINDIR=" + systemRoot + "\0\0";
        IntPtr env = IntPtr.Zero;
        IntPtr unmanagedBuffer = IntPtr.Zero;
        ProcessInfo child = new ProcessInfo();
        bool created = false;
        bool finished = false;
        try {
            env = Marshal.StringToHGlobalUni(environment);
            unmanagedBuffer = Marshal.SecureStringToGlobalAllocUnicode(credential);
            var startup = new StartupInfo();
            startup.cb = Marshal.SizeOf(typeof(StartupInfo));
            bool launched = CreateProcessWithLogonW("HFResearchWorker", ".", unmanagedBuffer, 0,
                python, command, 0x00000004 | 0x00000400, env, root,
                ref startup, out child);
            int launchError = Marshal.GetLastWin32Error();
            created = launched;
            Marshal.ZeroFreeGlobalAllocUnicode(unmanagedBuffer);
            unmanagedBuffer = IntPtr.Zero;
            credential.Dispose();
            if (!launched) throw new Win32Exception(launchError, "CreateProcessWithLogonW");
            uint callerSession, childSession;
            Check(ProcessIdToSessionId((uint)System.Diagnostics.Process.GetCurrentProcess().Id,
                out callerSession), "caller session");
            Check(ProcessIdToSessionId(child.pid, out childSession), "worker session");
            if (callerSession != childSession)
                throw new InvalidOperationException("Worker is not in the caller's session");
            IntPtr tokenHandle;
            Check(OpenProcessToken(child.process, 0x0008, out tokenHandle), "worker token");
            try {
                using (var identity = new WindowsIdentity(tokenHandle)) {
                    if (identity.User.Value != "S-1-5-21-3271772529-2386803782-413032149-1006")
                        throw new InvalidOperationException("Worker SID mismatch");
                }
            } finally { CloseHandle(tokenHandle); }
            Console.WriteLine("Worker PID={0}, session={1}, SID verified; starting {2}",
                              child.pid, childSession, role);
            if (ResumeThread(child.thread) == 0xFFFFFFFF)
                throw new Win32Exception(Marshal.GetLastWin32Error(), "ResumeThread");
            uint wait = WaitForSingleObject(child.process, 30000);
            if (wait != 0) {
                if (wait == 258) throw new TimeoutException("Worker test timed out");
                throw new Win32Exception(Marshal.GetLastWin32Error(), "WaitForSingleObject");
            }
            finished = true;
            uint exitCode;
            Check(GetExitCodeProcess(child.process, out exitCode), "GetExitCodeProcess");
            Console.WriteLine("Worker test exit code: {0}", exitCode);
            return (int)exitCode;
        } finally {
            if (created) {
                if (!finished && !TerminateProcess(child.process, 1))
                    Console.Error.WriteLine("Failed to terminate worker PID {0}: Windows error {1}",
                                            child.pid, Marshal.GetLastWin32Error());
                CloseHandle(child.thread);
                CloseHandle(child.process);
            }
            if (unmanagedBuffer != IntPtr.Zero) Marshal.ZeroFreeGlobalAllocUnicode(unmanagedBuffer);
            if (env != IntPtr.Zero) Marshal.FreeHGlobal(env);
        }
    }
}
'@
Add-Type -TypeDefinition $source
if ($ValidateOnly) { return }

$currentSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
if ($currentSid -ne 'S-1-5-21-3271772529-2386803782-413032149-1001') {
    throw 'Launcher must run as the Binod engine identity.'
}
if (-not [Environment]::UserInteractive) {
    throw 'Launcher requires an interactive session.'
}
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$pythonPath = (Resolve-Path $Python).Path
$report = Join-Path $env:PUBLIC ("hf-worker-ipc-" + [guid]::NewGuid().ToString('N') + '.xml')
if (Test-Path -LiteralPath $report) { throw 'Worker report path already exists.' }
$credential = Read-Host 'HFResearchWorker password' -AsSecureString
try {
    $result = [WorkerIpcLauncher]::Run($credential, $pythonPath, $root, $Role, $report)
    if ($result -ne 0) { exit $result }
} finally {
    $credential.Dispose()
    if (Test-Path -LiteralPath $report) {
        Write-Host "Worker test report:"
        Get-Content -LiteralPath $report -Raw
        Remove-Item -LiteralPath $report
    } else {
        Write-Warning 'Worker test report was not created.'
    }
}
