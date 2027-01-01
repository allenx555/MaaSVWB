using System.Collections.Concurrent;
using System.Collections.ObjectModel;
using System.Collections.Specialized;
using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading.Channels;
using MaaSVWB.Desktop.ViewModels;
using Microsoft.Win32.SafeHandles;

namespace MaaSVWB.Desktop.Services;

internal sealed record ControlRequest(string Command, string? Task = null, int? Tail = null, bool? Follow = null)
{
    internal static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    internal static ControlRequest Parse(ReadOnlySpan<byte> bytes)
    {
        var request = JsonSerializer.Deserialize<ControlRequest>(bytes, Json);
        return request switch
        {
            { Command: "logs", Task: null, Tail: null or >= 0 and <= 10000 } => request,
            { Command: "start", Task: "daily" or "puzzle" or "tutorial" or "dungeon" or "tracker",
                Tail: null, Follow: null } => request,
            { Command: "status" or "devices" or "history" or "refresh" or "probe" or "stop",
                Task: null, Tail: null, Follow: null } => request,
            _ => throw new JsonException()
        };
    }
}

// One UTF-8 JSON request per connection. Only the snapshot and command dispatch run on the UI thread.
internal sealed class LocalControlServer : IDisposable
{
    private const int MaxFollowers = 8;
    private readonly ObservableCollection<ActivityLine> _lines;
    private readonly Func<ControlRequest, object> _execute;
    private readonly Func<Func<object>, CancellationToken, Task<object>> _dispatch;
    private readonly ConcurrentDictionary<Channel<ActivityLine?>, byte> _followers = new();
    private readonly SemaphoreSlim _slots = new(MaxFollowers, MaxFollowers);
    private readonly CancellationTokenSource _lifetime = new();
    private readonly PipeSecurity _security = new();
    private readonly SecurityIdentifier _user;
    private readonly bool _admin = WindowsHdAdmin.IsElevated();
    private readonly int _session;
    internal string PipeName { get; }

    [DllImport("kernel32.dll")]
    private static extern bool GetNamedPipeClientSessionId(SafePipeHandle pipe, out int session);

    internal LocalControlServer(ObservableCollection<ActivityLine> lines, Func<ControlRequest, object> execute,
        Func<Func<object>, CancellationToken, Task<object>> dispatch)
    {
        _lines = lines;
        _execute = execute;
        _dispatch = dispatch;
        using var process = Process.GetCurrentProcess();
        using var identity = WindowsIdentity.GetCurrent();
        _user = identity.User ?? throw new UnauthorizedAccessException();
        _session = process.SessionId;
        PipeName = $"MaaSVWB.Control.v1.{_user}.{_session}.{(_admin ? "admin" : "user")}.{process.Id}";
        _security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
            PipeAccessRights.FullControl, AccessControlType.Deny));
        _security.AddAccessRule(new PipeAccessRule(_user, PipeAccessRights.FullControl, AccessControlType.Allow));
        var first = Open(PipeOptions.FirstPipeInstance);
        _lines.CollectionChanged += OnLog;
        var token = _lifetime.Token;
        // Keep two slots free for commands even with the maximum number of log subscriptions.
        for (var i = 0; i < MaxFollowers + 2; i++)
        {
            var initial = i == 0 ? first : null;
            _ = Task.Run(() => ListenAsync(initial, token));
        }
    }

    private NamedPipeServerStream Open(PipeOptions options = PipeOptions.None) =>
        NamedPipeServerStreamAcl.Create(PipeName, PipeDirection.InOut, MaxFollowers + 2,
            PipeTransmissionMode.Byte, options | PipeOptions.Asynchronous, 2048, 8192, _security);

    private bool SameDesktop(NamedPipeServerStream pipe)
    {
        if (!GetNamedPipeClientSessionId(pipe.SafePipeHandle, out var session) || session != _session) return false;
        var allowed = false;
        // Read the client's actual token after its first write. A pipe name alone cannot separate UAC levels.
        pipe.RunAsClient(() =>
        {
            using var client = WindowsIdentity.GetCurrent(ifImpersonating: true);
            allowed = client?.User == _user &&
                new WindowsPrincipal(client).IsInRole(WindowsBuiltInRole.Administrator) == _admin;
        });
        return allowed;
    }

    private async Task ListenAsync(NamedPipeServerStream? first, CancellationToken token)
    {
        do
        {
            try
            {
                using var pipe = first ?? Open();
                first = null;
                await pipe.WaitForConnectionAsync(token);
                await ServeAsync(pipe, token);
            }
            catch (OperationCanceledException) { }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Security.SecurityException)
            {
                // Broken or inaccessible clients must not bring down the remaining listeners.
                if (!token.IsCancellationRequested) await Task.Delay(50);
            }
        } while (!token.IsCancellationRequested);
    }

    private static async Task<ControlRequest> ReadAsync(NamedPipeServerStream pipe, CancellationToken token)
    {
        var buffer = new byte[1024];
        var offset = 0;
        while (offset < buffer.Length)
        {
            var count = await pipe.ReadAsync(buffer.AsMemory(offset), token);
            if (count == 0) throw new EndOfStreamException();
            var end = Array.IndexOf(buffer, (byte)'\n', offset, count);
            if (end >= 0) return ControlRequest.Parse(buffer.AsSpan(0, end));
            offset += count;
        }
        throw new JsonException();
    }

    private static ValueTask SendAsync(NamedPipeServerStream pipe, object response, CancellationToken token) =>
        pipe.WriteAsync(Encoding.UTF8.GetBytes(JsonSerializer.Serialize(response, ControlRequest.Json) + "\n"), token);

    private async Task ServeAsync(NamedPipeServerStream pipe, CancellationToken token)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(5));
        Channel<ActivityLine?>? updates = null;
        try
        {
            object reply;
            try
            {
                var request = await ReadAsync(pipe, deadline.Token);
                if (!SameDesktop(pipe)) return;
                if (request.Follow == true)
                {
                    // A reconnect can arrive just before Windows delivers EOF for its previous pipe.
                    if (!await _slots.WaitAsync(250, deadline.Token))
                    {
                        await SendAsync(pipe, new { ok = false, error = Tr("localControlServer.logSubscriberLimitReached") }, deadline.Token);
                        return;
                    }
                    updates = Channel.CreateBounded<ActivityLine?>(512);
                }
                reply = await _dispatch(() =>
                {
                    deadline.Token.ThrowIfCancellationRequested();
                    if (request.Command != "logs") return _execute(request);
                    // Subscribe in the same UI turn as the snapshot. No line can fall between them.
                    if (updates is not null) _followers.TryAdd(updates, 0);
                    return new { ok = true, lines = _lines.TakeLast(request.Tail ?? 100).ToArray() };
                }, deadline.Token);
            }
            catch (JsonException) { reply = new { ok = false, error = Tr("localControlServer.invalidRequestFormatCommandArguments") }; }
            catch (Exception e) when (e is not OperationCanceledException and not IOException)
            {
                reply = new { ok = false, error = e.Message };
            }
            await SendAsync(pipe, reply, deadline.Token);
            if (updates is null) return;
            deadline.CancelAfter(Timeout.Infinite);
            // Also notice a client closing while the desktop is idle and has no logs to send.
            var closed = pipe.ReadAsync(new byte[1], deadline.Token).AsTask();
            while (true)
            {
                var available = updates.Reader.WaitToReadAsync(deadline.Token).AsTask();
                if (await Task.WhenAny(closed, available) == closed) { await closed; return; }
                if (!await available)
                {
                    deadline.CancelAfter(TimeSpan.FromSeconds(5));
                    await SendAsync(pipe, new { ok = false, error = Tr("localControlServer.subscriberTooSlowReconnectContinue") }, deadline.Token);
                    return;
                }
                while (updates.Reader.TryRead(out var line))
                {
                    deadline.CancelAfter(TimeSpan.FromSeconds(5));
                    await SendAsync(pipe, new { ok = true, reset = line is null,
                        lines = line is null ? Array.Empty<ActivityLine>() : [line] }, deadline.Token);
                    deadline.CancelAfter(Timeout.Infinite);
                }
            }
        }
        finally
        {
            if (updates is not null)
            {
                _followers.TryRemove(updates, out _);
                _slots.Release();
            }
            deadline.Cancel();
        }
    }

    private void OnLog(object? sender, NotifyCollectionChangedEventArgs e)
    {
        if (_followers.IsEmpty || e.Action is not (NotifyCollectionChangedAction.Add or NotifyCollectionChangedAction.Reset)) return;
        var line = e.NewItems?[0] as ActivityLine;
        foreach (var (channel, _) in _followers)
            if (!channel.Writer.TryWrite(line)) channel.Writer.TryComplete();
    }

    public void Dispose()
    {
        if (_lifetime.IsCancellationRequested) return;
        _lines.CollectionChanged -= OnLog;
        _lifetime.Cancel();
        _lifetime.Dispose();
    }
}
