using System.Text.Json;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class TrackerViewModel
{
    private readonly string _root, _cache;
    private readonly CardResourceFeed _feed;
    private readonly CancellationTokenSource _resourceLifetime = new();
    private CardResourcePack? _pendingPack;
    private CardResourceRelease? _available;
    private bool _resourceBusy, _checkCardUpdates, _autoDownloadCards;
    private string _resourceStatus = "";
    private long InstalledVersion => (_pendingPack ?? ActivePack)?.Version ?? 0;
    public CardResourcePack? ActivePack { get; private set; }
    public AsyncCommand CheckResources { get; }
    public AsyncCommand DownloadResources { get; }
    public bool HasResourceUpdate => _available != null && _available.Version > InstalledVersion;
    public string CardSnapshot => _library.Snapshot;
    public string ResourceInfo => ActivePack is { } pack
        ? $"{pack.ArtVersion} · {pack.ImageCount:N0} 张图 · 覆盖 {pack.CoveredImageCount:N0} 个图片 ID · 包 {pack.Version}"
        : "未安装资源包，可使用本地卡图";
    public bool ResourceBusy { get => _resourceBusy; private set => SetProperty(ref _resourceBusy, value); }
    public string ResourceStatus { get => _resourceStatus; private set => SetProperty(ref _resourceStatus, value); }
    public bool CheckCardUpdates
    {
        get => _checkCardUpdates;
        set { if (SetProperty(ref _checkCardUpdates, value)) _settingsChanged = true; }
    }
    public bool AutoDownloadCards
    {
        get => _autoDownloadCards;
        set { if (SetProperty(ref _autoDownloadCards, value)) _settingsChanged = true; }
    }

    public async Task StartResourcesAsync()
    {
        await ResourceOperationAsync(async token =>
        {
            ResourceStatus = "正在载入卡牌资源…";
            var index = TrackerLibrary.IndexPath(_root);
            var bundled = Path.Combine(Path.GetDirectoryName(index)!, "cards.zip");
            if (!File.Exists(bundled) && index == Path.Combine(_root, "assets", "cards", "index.json"))
                bundled = Path.Combine(_root, "artifacts", "card-resources", "cards.zip");
            var pack = await Task.Run(() => CardResourcePack.Latest(_cache, bundled, File.ReadAllBytes(index)), token);
            token.ThrowIfCancellationRequested();
            if (pack != null) ActivatePack(pack);
            else ResourceStatus = File.Exists(bundled) ? "内置包不可用，已保留原卡牌索引。" : "可导入 cards.zip 或检查更新。";
        });
        if (CheckCardUpdates) await CheckResourcesAsync(AutoDownloadCards);
    }

    public Task CheckResourcesAsync(bool autoDownload) => ResourceOperationAsync(async token =>
    {
        ResourceStatus = "正在检查卡牌资源…";
        _available = null;
        OnPropertyChanged(nameof(HasResourceUpdate));
        var release = await _feed.CheckAsync(token);
        _available = release;
        OnPropertyChanged(nameof(HasResourceUpdate));
        if (!HasResourceUpdate)
            ResourceStatus = "已安装的卡牌资源无需更新。";
        else if (autoDownload && CheckCardUpdates && AutoDownloadCards)
            await FetchAndInstallAsync(release, token);
        else
            ResourceStatus = $"发现资源包 {release.Version}，含 {release.ImageCount:N0} 张卡图，{release.Bytes / 1048576.0:F1} MiB。";
    });

    public Task DownloadResourcesAsync() => ResourceOperationAsync(token =>
        HasResourceUpdate ? FetchAndInstallAsync(_available!, token) : Task.CompletedTask);

    private async Task FetchAndInstallAsync(CardResourceRelease release, CancellationToken token)
    {
        ResourceStatus = "正在下载卡牌资源…";
        var data = await _feed.DownloadAsync(release, token);
        await InstallAsync(data, release, token);
    }

    public Task ImportResourcesAsync(string path) => ResourceOperationAsync(async token =>
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
            throw new InvalidDataException("请选择本机的 ZIP 文件。");
        using var stream = File.OpenRead(path);
        if (stream.Length is <= 0 or > CardResourcePack.MaxBytes)
            throw new InvalidDataException("请选择不超过 32 MiB 的卡牌资源包。");
        var bytes = new byte[stream.Length];
        await stream.ReadExactlyAsync(bytes, token);
        await InstallAsync(bytes, null, token);
    });

    private async Task InstallAsync(byte[] bytes, CardResourceRelease? release, CancellationToken token)
    {
        ResourceStatus = "正在校验索引和卡图…";
        var current = InstalledVersion;
        var pack = await Task.Run(() => CardResourcePack.Install(bytes, _cache,
            File.ReadAllBytes(TrackerLibrary.IndexPath(_root)), current, release: release), token);
        token.ThrowIfCancellationRequested();
        ActivatePack(pack);
    }

    private void ActivatePack(CardResourcePack pack)
    {
        // The Python process and the two tracker windows must stay on the same index for the whole match.
        if (_active)
        {
            _pendingPack = pack;
            ResourceStatus = $"资源包 {pack.Version} 已就绪，本次监听结束后切换。";
        }
        else
        {
            _pendingPack = null;
            ActivePack = pack;
            _library = new TrackerLibrary(_root, pack.Index);
            _preview = _library.Parse(DeckCode);
            OnPropertyChanged(nameof(ParseStatus));
            OnPropertyChanged(nameof(CardSnapshot));
            OnPropertyChanged(nameof(ResourceInfo));
            RefreshSnapshot();
            if (CardQuery.Length > 0) RefreshChoices();
            ResourceStatus = "已载入卡牌资源。手选目录中的图片优先显示。";
        }
        OnPropertyChanged(nameof(HasResourceUpdate));
    }

    private async Task ResourceOperationAsync(Func<CancellationToken, Task> action)
    {
        if (ResourceBusy || _resourceLifetime.IsCancellationRequested) return;
        ResourceBusy = true;
        try { await action(_resourceLifetime.Token); }
        catch (OperationCanceledException) { ResourceStatus = "卡牌资源请求超时或已取消。"; }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
            or HttpRequestException or JsonException or NotSupportedException or ArgumentException)
        {
            ResourceStatus = $"卡牌资源未更新，{error.Message}";
        }
        finally { ResourceBusy = false; }
    }

    public void StopResourceUpdates() => _resourceLifetime.Cancel();
}
