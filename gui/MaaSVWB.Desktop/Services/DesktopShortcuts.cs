using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public enum ShortcutAction { Start, Stop, Overlay, Through }

public sealed class DesktopShortcuts : IDisposable
{
    private readonly Window? _window;
    private readonly Action<ShortcutAction> _execute;
    private readonly Func<int, uint, uint, bool> _register;
    private readonly Action<int> _unregister;
    private readonly HashSet<int> _registered = [];
    private Dictionary<ShortcutAction, KeyGesture> _bindings = [];
    private readonly HashSet<Key> _held = [];
    private const int BaseId = 0x4D10;
    private const int StopId = BaseId + (int)ShortcutAction.Stop;
    private static readonly KeyGesture BackupStop = new(Key.F11, KeyModifiers.Control | KeyModifiers.Shift);
    private bool _temporaryStop;
    private const int WmHotkey = 0x312;
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(nint hwnd, int id, uint modifiers, uint key);
    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(nint hwnd, int id);

    public static Dictionary<ShortcutAction, KeyGesture> Parse(DesktopPreferences settings)
    {
        var result = new Dictionary<ShortcutAction, KeyGesture>();
        string[] texts = [settings.StartKey, settings.StopKey, settings.OverlayKey, settings.ThroughKey];
        foreach (var action in Enum.GetValues<ShortcutAction>())
        {
            var text = texts[(int)action]?.Trim();
            if (string.IsNullOrEmpty(text)) continue;
            var parts = text.ToLowerInvariant().Split('+', StringSplitOptions.TrimEntries);
            var modifiers = parts[..^1].Select(m => m == "control" ? "ctrl" : m).ToArray();
            if (modifiers.Any(m => m is not ("ctrl" or "alt" or "shift")) ||
                modifiers.Distinct().Count() != modifiers.Length ||
                !Regex.IsMatch(parts[^1], @"^(?:[a-z]|d?[0-9]|f(?:[1-9]|1[0-9]|2[0-4]))\z"))
                throw new FormatException(Tr("desktopShortcuts.unrecognizedShortcut", text));
            if (parts[^1].Length == 1 && char.IsAsciiDigit(parts[^1][0])) parts[^1] = "d" + parts[^1];
            var gesture = KeyGesture.Parse(string.Join('+', parts));
            var function = gesture.Key is >= Key.F1 and <= Key.F24;
            if (!function && (gesture.Key is not (>= Key.A and <= Key.Z or >= Key.D0 and <= Key.D9)
                || (gesture.KeyModifiers & (KeyModifiers.Control | KeyModifiers.Alt)) == 0))
                throw new FormatException(Tr("desktopShortcuts.useFFCtrlAltWith"));
            if (gesture.KeyModifiers.HasFlag(KeyModifiers.Meta) ||
                gesture is { Key: Key.F4, KeyModifiers: KeyModifiers.Alt })
                throw new FormatException(Tr("desktopShortcuts.avoidWindowsKeyAltF"));
            if (result.Values.Any(g => g.Key == gesture.Key && g.KeyModifiers == gesture.KeyModifiers))
                throw new FormatException(Tr("desktopShortcuts.shortcutAlreadyAssignedChooseAnother", text));
            result.Add(action, gesture);
        }
        return result;
    }

    public DesktopShortcuts(Window window, Action<ShortcutAction> execute)
    {
        _window = window;
        _execute = execute;
        var handle = window.TryGetPlatformHandle()?.Handle ?? 0;
        _register = (id, modifiers, key) => handle != 0 && RegisterHotKey(handle, id, modifiers, key);
        _unregister = id => UnregisterHotKey(handle, id);
        Win32Properties.AddWndProcHookCallback(window, WndProc);
        window.AddHandler(InputElement.KeyDownEvent, OnKeyDown, RoutingStrategies.Tunnel);
        window.AddHandler(InputElement.KeyUpEvent, OnKeyUp, RoutingStrategies.Tunnel);
        window.Deactivated += OnDeactivated;
    }

    internal DesktopShortcuts(Action<ShortcutAction> execute, Func<int, uint, uint, bool> register, Action<int> unregister)
    {
        _execute = execute;
        _register = register;
        _unregister = unregister;
    }

    private bool TryRegister(int id, KeyGesture g)
    {
        uint modifiers = 0x4000; // MOD_NOREPEAT
        if (g.KeyModifiers.HasFlag(KeyModifiers.Alt)) modifiers |= 1;
        if (g.KeyModifiers.HasFlag(KeyModifiers.Control)) modifiers |= 2;
        if (g.KeyModifiers.HasFlag(KeyModifiers.Shift)) modifiers |= 4;
        var key = g.Key switch
        {
            >= Key.F1 and <= Key.F24 => 0x70 + g.Key - Key.F1,
            >= Key.A and <= Key.Z => 0x41 + g.Key - Key.A,
            _ => 0x30 + g.Key - Key.D0,
        };
        if (!_register(id, modifiers, (uint)key)) return false;
        _registered.Add(id);
        return true;
    }

    public string Apply(DesktopPreferences settings)
    {
        var bindings = Parse(settings);
        Clear();
        _bindings = bindings;
        if (!settings.GlobalHotkeys) return Tr("desktopShortcuts.shortcutsWorkAppWindowOnly");
        var conflicts = new List<string>();
        foreach (var (action, g) in _bindings)
        {
            if (!TryRegister(BaseId + (int)action, g)) conflicts.Add(g.ToString());
        }
        return conflicts.Count == 0 ? Tr("desktopShortcuts.registeredGlobalShortcuts", _registered.Count)
            : Tr("desktopShortcuts.shortcutsMayBeUseMayAlso", string.Join("、", conflicts));
    }

    internal (string? Key, string Message) SetForegroundStop(bool active)
    {
        // A shortcut enabled permanently in settings belongs to the window, not this run.
        if (_temporaryStop)
        {
            _unregister(StopId);
            _registered.Remove(StopId);
            _temporaryStop = false;
        }
        if (!active) return (null, "");
        if (!_bindings.TryGetValue(ShortcutAction.Stop, out var stop))
            return (null, Tr("desktopShortcuts.stopDisabled"));
        if (!_registered.Contains(StopId))
        {
            if (!TryRegister(StopId, stop))
            {
                if (_bindings.Values.Contains(BackupStop) || !TryRegister(StopId, BackupStop))
                    return (null, Tr("desktopShortcuts.stopUnavailable", stop));
                _temporaryStop = true;
                return (BackupStop.ToString(), Tr("desktopShortcuts.stopFallback", stop, BackupStop));
            }
            _temporaryStop = true;
        }
        return (stop.ToString(), Tr("desktopShortcuts.stopActive", stop));
    }

    private nint WndProc(nint hwnd, uint msg, nint wParam, nint lParam, ref bool handled)
    {
        if (msg == WmHotkey && DispatchHotkey((int)wParam)) handled = true;
        return 0;
    }

    internal bool DispatchHotkey(int id)
    {
        if (!_registered.Contains(id)) return false;
        Dispatcher.UIThread.Post(() => _execute((ShortcutAction)(id - BaseId)));
        return true;
    }

    private void OnKeyDown(object? sender, KeyEventArgs e)
    {
        if (e.Source is TextBox && e.Key is not (>= Key.F1 and <= Key.F24)) return;
        foreach (var (action, gesture) in _bindings)
        {
            if (_registered.Contains(BaseId + (int)action) || !gesture.Matches(e)) continue;
            e.Handled = true;
            if (_held.Add(e.Key)) _execute(action);
            break;
        }
    }

    private void OnKeyUp(object? sender, KeyEventArgs e) => _held.Remove(e.Key);
    private void OnDeactivated(object? sender, EventArgs e) => _held.Clear();

    private void Clear()
    {
        foreach (var id in _registered) _unregister(id);
        _registered.Clear();
        _temporaryStop = false;
        _held.Clear();
    }

    public void Dispose()
    {
        Clear();
        if (_window is null) return;
        Win32Properties.RemoveWndProcHookCallback(_window, WndProc);
        _window.RemoveHandler(InputElement.KeyDownEvent, OnKeyDown);
        _window.RemoveHandler(InputElement.KeyUpEvent, OnKeyUp);
        _window.Deactivated -= OnDeactivated;
    }
}
