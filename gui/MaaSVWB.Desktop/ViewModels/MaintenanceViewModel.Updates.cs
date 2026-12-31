using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class MaintenanceViewModel
{
    // An advanced configuration can point at an entirely different project.
    // Updates always belong to the desktop that is actually running.
    internal string InstallRoot { get; init; } = AppContext.BaseDirectory;
    internal bool WindowsProfile { get; init; }
    internal Func<Action, bool>? RestartForUpdate { get; set; }
    private string? _currentVersion;
    private CancellationTokenSource? _transfer;
    private UpdateDownload? _download;
    private int _percent;

    public string CurrentVersion => _currentVersion ??= ReleaseCatalog.CurrentVersion(InstallRoot);
    public AsyncCommand DownloadUpdate { get; }
    public AsyncCommand InstallUpdate { get; }
    public RelayCommand CancelUpdate { get; }
    public bool CanCheck => !Checking && _download == null;
    public bool CanDownload => CanCheck && HasUpdate && _latest?.Package != null;
    public bool Downloading => _transfer != null;
    public bool ReadyToInstall => _download != null && !Checking;
    public int Percent { get => _percent; private set => SetProperty(ref _percent, value); }

    internal static void OpenAnnouncement(UpdateNotice notice, Action<string> error) =>
        Open(PublishedRelease.PageFor(notice.Tag), error);

    private void UpdateButtons()
    {
        OnPropertyChanged(nameof(CanCheck));
        OnPropertyChanged(nameof(CanDownload));
        OnPropertyChanged(nameof(Downloading));
        OnPropertyChanged(nameof(ReadyToInstall));
    }

    private async Task DownloadUpdateAsync()
    {
        if (!CanDownload || _latest?.Package is not { } package || _lifetime.IsCancellationRequested) return;
        using var transfer = CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
        _transfer = transfer;
        Percent = 0;
        Checking = true;
        UpdateStatus = $"正在下载 {package.Name}…";
        try
        {
            var progress = new Progress<int>(value => { if (_transfer == transfer) Percent = value; });
            var result = await package.DownloadAsync(InstallRoot, progress, transfer.Token, _http);
            if (transfer.IsCancellationRequested)
            {
                result.Dispose();
                transfer.Token.ThrowIfCancellationRequested();
            }
            _download = result;
            Percent = 100;
            UpdateStatus = $"{package.Tag} 下载完成，SHA-256 校验通过。";
        }
        catch (OperationCanceledException)
        {
            UpdateStatus = transfer.IsCancellationRequested ? "已取消下载。" : "下载超时，请重试。";
        }
        catch (HttpRequestException) { UpdateStatus = "下载失败，请检查网络或打开发布页。"; }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidDataException)
        {
            UpdateStatus = $"未能下载更新。{e.Message}";
        }
        finally
        {
            _transfer = null;
            Checking = false;
        }
    }

    private void CancelUpdateCore()
    {
        if (Downloading) _transfer!.Cancel();
        else if (ReadyToInstall)
        {
            _download!.Dispose();
            _download = null;
            UpdateStatus = "已放弃本次安装，仍使用当前版本。";
            UpdateButtons();
        }
    }

    private async Task InstallUpdateAsync()
    {
        if (!ReadyToInstall || _download is not { } download || _lifetime.IsCancellationRequested) return;
        if (_busy() || Working || RestartForUpdate == null)
        {
            UpdateStatus = "请等待任务、导出或维护结束后再安装。";
            return;
        }
        Checking = true;
        UpdateStatus = $"正在解压并检查 {LatestVersion}，通过后将退出助手并安装…";
        try
        {
            await DesktopUpdater.InstallAsync(download, CurrentVersion, Notes, WindowsProfile,
                apply => !Working && !_busy() && RestartForUpdate(apply), _lifetime.Token);
        }
        catch (OperationCanceledException) { UpdateStatus = "准备安装已取消或超时，当前版本未更改。"; }
        catch (Exception e) { UpdateStatus = $"未能安装更新。{e.Message}"; }
        finally { Checking = false; }
    }
}
