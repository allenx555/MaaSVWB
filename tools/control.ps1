<#
.SYNOPSIS
Controls an open MaaSVWB desktop in this Windows session at the same elevation.
.EXAMPLE
.\control.ps1 instances
.EXAMPLE
.\control.ps1 logs -InstanceId 1234 -Tail 50 -Follow
.EXAMPLE
.\control.ps1 start daily
.DESCRIPTION
Use status, devices, history or logs to inspect the GUI. Use refresh to discover
devices, probe to test the connection, start to run the GUI selection, or stop
to request cancellation. Responses are JSON lines. Ctrl+C ends a subscription.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [Parameter(Position = 0)]
    [ValidateSet('instances', 'status', 'devices', 'history', 'logs', 'refresh', 'probe', 'start', 'stop')]
    [string]$Command,
    [Parameter(Position = 1)]
    [ValidateSet('daily', 'puzzle', 'tutorial', 'dungeon', 'tracker', 'liquefy')]
    [string]$Task,
    [ValidateRange(1, 2147483647)] [int]$InstanceId,
    [ValidateRange(0, 10000)] [int]$Tail = 100,
    [switch]$Follow
)

$ErrorActionPreference = 'Stop'

function Invoke-MaaDesktopCommand([int]$Id, [string]$Payload, [int]$TimeoutMs = 5000) {
    # A matching name alone is not proof of the selected server's PID.
    if (!('MaaSVWB.PipeOwner' -as [type])) {
        Add-Type -Namespace MaaSVWB -Name PipeOwner -MemberDefinition @'
        [System.Runtime.InteropServices.DllImport("kernel32.dll")]
        public static extern bool GetNamedPipeServerProcessId(
            Microsoft.Win32.SafeHandles.SafePipeHandle pipe, out int pid);
'@
    }
    $pipe = [IO.Pipes.NamedPipeClientStream]::new('.', "$prefix$Id",
        [IO.Pipes.PipeDirection]::InOut, [IO.Pipes.PipeOptions]::Asynchronous,
        [Security.Principal.TokenImpersonationLevel]::Identification)
    try {
        $pipe.Connect([Math]::Min(1500, $TimeoutMs))
        $owner = 0
        if (![MaaSVWB.PipeOwner]::GetNamedPipeServerProcessId($pipe.SafePipeHandle, [ref]$owner) -or $owner -ne $Id) {
            throw 'The selected GUI process could not be verified. Check instances again.'
        }
        $utf8 = [Text.UTF8Encoding]::new($false, $true)
        $bytes = $utf8.GetBytes("$Payload`n")
        if (!$pipe.WriteAsync($bytes, 0, $bytes.Length).Wait($TimeoutMs)) {
            throw 'Request timed out. Check status before retrying.'
        }
        $reader = [IO.StreamReader]::new($pipe, $utf8, $false)
        $first = $true
        do {
            $read = $reader.ReadLineAsync()
            if ($first -and !$read.Wait($TimeoutMs)) {
                throw 'No response from the GUI. Check status before retrying.'
            }
            # Idle log streams can stay silent indefinitely. Let PowerShell handle Ctrl+C.
            while (!$read.Wait(200)) {}
            $line = $read.GetAwaiter().GetResult()
            if (!$line) { throw 'The GUI disconnected.' }
            $reply = $line | ConvertFrom-Json
            if ($reply.ok -isnot [bool]) { throw 'Invalid GUI response.' }
            if ($Command -eq 'instances') { return $reply }
            $line
            if (!$reply.ok) { exit 1 }
            $first = $false
        } while ($Follow)
    } finally {
        $pipe.Dispose()
    }
}

$originalEncoding = $null
try {
    if ([Console]::IsOutputRedirected) {
        $originalEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    }
    if (!$Command) { throw 'Specify a command. See Get-Help .\control.ps1.' }
    if (($Command -eq 'start') -ne $PSBoundParameters.ContainsKey('Task')) {
        throw 'Only start takes a task. Choose daily, puzzle, tutorial, dungeon, tracker or liquefy (preview only).'
    }
    if ($Command -ne 'logs' -and ($PSBoundParameters.ContainsKey('Tail') -or $PSBoundParameters.ContainsKey('Follow'))) {
        throw '-Tail and -Follow require logs.'
    }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        $level = if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { 'admin' } else { 'user' }
        $session = [Diagnostics.Process]::GetCurrentProcess().SessionId
        $prefix = "MaaSVWB.Control.v1.$($identity.User.Value).$session.$level."
    } finally {
        $identity.Dispose()
    }
    # Windows can prepend a session-specific directory to a sandboxed pipe.
    $ids = @(foreach ($path in [IO.Directory]::GetFiles('\\.\pipe\', "*$prefix*")) {
        $name = [IO.Path]::GetFileName($path)
        if (!$name.StartsWith($prefix, [StringComparison]::Ordinal)) { continue }
        $suffix = $name.Substring($prefix.Length)
        $number = 0
        if ($suffix -match '^[1-9][0-9]*$' -and [int]::TryParse($suffix, [ref]$number) -and
            (!$InstanceId -or $number -eq $InstanceId)) { $number }
    })
    if ($Command -eq 'instances') {
        $instances = @(foreach ($number in $ids) {
            try {
                $status = Invoke-MaaDesktopCommand $number '{"command":"status"}' 750
                @{ pid = $number; status = $status }
            } catch {
                @{ pid = $number; error = $_.Exception.Message }
            }
        })
        @{ ok = $true; instances = $instances } | ConvertTo-Json -Compress -Depth 10
    } else {
        if (!$ids.Count) { throw 'No matching MaaSVWB GUI. Check the session, elevation and instance ID.' }
        if ($ids.Count -gt 1) { throw "Multiple GUIs. Select -InstanceId from $($ids -join ', ')." }
        $request = @{ command = $Command.ToLowerInvariant() }
        if ($Task) { $request.task = $Task.ToLowerInvariant() }
        if ($Command -eq 'logs') {
            $request.tail = $Tail
            $request.follow = [bool]$Follow
        }
        Invoke-MaaDesktopCommand $ids[0] ($request | ConvertTo-Json -Compress)
    }
} catch {
    @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
    exit 1
} finally {
    if ($originalEncoding) { [Console]::OutputEncoding = $originalEncoding }
}
exit 0
