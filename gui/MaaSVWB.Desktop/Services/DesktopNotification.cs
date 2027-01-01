using System.Diagnostics;

namespace MaaSVWB.Desktop.Services;

public static class DesktopNotification
{
    // Like scheduled notifications, use only a fixed script and a non-sensitive summary.
    // A short-lived separate process lets the notification outlive "自动关闭 MaaSVWB".
    public static void Show(string summary)
    {
        const string script = """
            $ErrorActionPreference = 'Stop'
            Add-Type -AssemblyName System.Windows.Forms
            $icon = New-Object System.Windows.Forms.NotifyIcon
            try {
                $icon.Icon = [System.Drawing.SystemIcons]::Information
                $icon.Visible = $true
                $icon.ShowBalloonTip(5000, 'MaaSVWB', $env:MAASVWB_NOTICE, [System.Windows.Forms.ToolTipIcon]::Info)
                Start-Sleep -Seconds 6
            } finally { $icon.Dispose() }
            """;
        var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"))
        {
            UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
            ArgumentList = { "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script }
        };
        info.Environment["MAASVWB_NOTICE"] = summary;
        using var process = Process.Start(info) ?? throw new InvalidOperationException(Tr("desktopNotification.notificationsUnavailable"));
    }
}
