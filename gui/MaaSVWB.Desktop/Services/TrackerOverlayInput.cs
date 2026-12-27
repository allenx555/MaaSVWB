using System.ComponentModel;
using System.Runtime.InteropServices;

namespace MaaSVWB.Desktop.Services;

/// <summary>Only changes styles on the tracker's own HWND. A managed hit-test flag
/// alone cannot pass a click to a game running in a different process.</summary>
internal sealed class TrackerOverlayInput(nint handle)
{
    private const int ExtendedStyle = -20;
    private const int Transparent = 0x20;
    private const int Layered = 0x80000;
    private const int PassThrough = Transparent | Layered;
    private int? _originalFlags;

    public void SetClickThrough(bool enabled)
    {
        if (!enabled && _originalFlags is null) return;
        var style = GetWindowLongW(handle, ExtendedStyle);
        if (style == 0 && Marshal.GetLastPInvokeError() != 0)
            throw new Win32Exception(Marshal.GetLastPInvokeError());

        _originalFlags ??= style & PassThrough;
        var desired = enabled ? style | PassThrough : (style & ~PassThrough) | _originalFlags.Value;
        if (desired != style)
        {
            if (SetWindowLongW(handle, ExtendedStyle, desired) == 0 && Marshal.GetLastPInvokeError() != 0)
                throw new Win32Exception(Marshal.GetLastPInvokeError());

            // Windows requires initializing a newly layered HWND before it is visible.
            // The Avalonia visual itself controls opacity.
            if (enabled && (style & Layered) == 0 && !SetLayeredWindowAttributes(handle, 0, 255, 2))
            {
                var error = Marshal.GetLastPInvokeError();
                SetWindowLongW(handle, ExtendedStyle, style);
                throw new Win32Exception(error);
            }
        }
        if (!enabled) _originalFlags = null;
    }

    // GWL_EXSTYLE is a 32-bit field on both x86 and x64.
    [DllImport("user32.dll", SetLastError = true)]
    private static extern int GetWindowLongW(nint hWnd, int index);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern int SetWindowLongW(nint hWnd, int index, int value);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetLayeredWindowAttributes(nint hWnd, uint key, byte alpha, uint flags);
}
