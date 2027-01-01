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
        ? Tr("tracker.imagesImageIdsPack", pack.ArtVersion, pack.ImageCount, pack.CoveredImageCount, pack.Version)
        : Tr("tracker.noPackInstalledLocalCardArt");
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
            ResourceStatus = Tr("tracker.loadingCardResources");
            var index = TrackerLibrary.IndexPath(_root);
            var bundled = Path.Combine(Path.GetDirectoryName(index)!, "cards.zip");
            if (!File.Exists(bundled) && index == Path.Combine(_root, "assets", "cards", "index.json"))
                bundled = Path.Combine(_root, "artifacts", "card-resources", "cards.zip");
            var pack = await Task.Run(() => CardResourcePack.Latest(_cache, bundled, File.ReadAllBytes(index)), token);
            token.ThrowIfCancellationRequested();
            if (pack != null) ActivatePack(pack);
            else ResourceStatus = File.Exists(bundled) ? Tr("tracker.bundledPackUnavailablePreviousIndexKept") : Tr("tracker.importCardsZipCheckUpdates");
        });
        if (CheckCardUpdates) await CheckResourcesAsync(AutoDownloadCards);
    }

    public Task CheckResourcesAsync(bool autoDownload) => ResourceOperationAsync(async token =>
    {
        ResourceStatus = Tr("tracker.checkingCardResources");
        _available = null;
        OnPropertyChanged(nameof(HasResourceUpdate));
        var release = await _feed.CheckAsync(token);
        _available = release;
        OnPropertyChanged(nameof(HasResourceUpdate));
        if (!HasResourceUpdate)
            ResourceStatus = Tr("tracker.cardResourcesUpDate");
        else if (autoDownload && CheckCardUpdates && AutoDownloadCards)
            await FetchAndInstallAsync(release, token);
        else
            ResourceStatus = Tr("tracker.packAvailableWithImagesMib", release.Version, release.ImageCount, release.Bytes / 1048576.0);
    });

    public Task DownloadResourcesAsync() => ResourceOperationAsync(token =>
        HasResourceUpdate ? FetchAndInstallAsync(_available!, token) : Task.CompletedTask);

    private async Task FetchAndInstallAsync(CardResourceRelease release, CancellationToken token)
    {
        ResourceStatus = Tr("tracker.downloadingCardResources");
        var data = await _feed.DownloadAsync(release, token);
        await InstallAsync(data, release, token);
    }

    public Task ImportResourcesAsync(string path) => ResourceOperationAsync(async token =>
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
            throw new InvalidDataException(Tr("tracker.selectLocalZipFile"));
        using var stream = File.OpenRead(path);
        if (stream.Length is <= 0 or > CardResourcePack.MaxBytes)
            throw new InvalidDataException(Tr("tracker.chooseCardPackUpMib"));
        var bytes = new byte[stream.Length];
        await stream.ReadExactlyAsync(bytes, token);
        await InstallAsync(bytes, null, token);
    });

    private async Task InstallAsync(byte[] bytes, CardResourceRelease? release, CancellationToken token)
    {
        ResourceStatus = Tr("tracker.verifyingIndexCardArt");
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
            ResourceStatus = Tr("tracker.packReadyWillSwitchWhenTracking", pack.Version);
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
            ResourceStatus = Tr("tracker.cardResourcesLoadedImagesSelectedFolder");
        }
        OnPropertyChanged(nameof(HasResourceUpdate));
    }

    private async Task ResourceOperationAsync(Func<CancellationToken, Task> action)
    {
        if (ResourceBusy || _resourceLifetime.IsCancellationRequested) return;
        ResourceBusy = true;
        try { await action(_resourceLifetime.Token); }
        catch (OperationCanceledException) { ResourceStatus = Tr("tracker.cardResourceRequestTimedOutCancelled"); }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
            or HttpRequestException or JsonException or NotSupportedException or ArgumentException)
        {
            ResourceStatus = Tr("tracker.cardResourcesUnchanged", error.Message);
        }
        finally { ResourceBusy = false; }
    }

    public void StopResourceUpdates() => _resourceLifetime.Cancel();
}
