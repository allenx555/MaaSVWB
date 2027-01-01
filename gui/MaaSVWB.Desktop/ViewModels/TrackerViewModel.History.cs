using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class TrackerViewModel
{
    private static readonly TrackerRecord Live = new(Tr("tracker.currentMatch"), "", []);
    private TrackerRecord _selectedRecord = Live;
    public TrackerRecord[] Records { get; private set; }
    public TrackerRecord SelectedRecord
    {
        get => _selectedRecord;
        set
        {
            if (value == null || !SetProperty(ref _selectedRecord, value)) return;
            RefreshHistory();
            RefreshCommands();
        }
    }
    private TrackerEvent[] Events => SelectedRecord == Live ? _snapshot?.History ?? [] : SelectedRecord.History;
    public int LiveTurn => _snapshot?.Turn ?? 1;
    public int Turn => SelectedRecord == Live ? LiveTurn : Events.LastOrDefault()?.Turn ?? 1;
    public string[] Played => TrackerHistory.Group(Events, "played");
    public string[] Overdraw => TrackerHistory.Group(Events, "overdraw");
    public string[] Generated => TrackerHistory.Group(Events, "generated");
    public string[] Returned => TrackerHistory.Group(Events, "returned");
    public IReadOnlyList<string> Timeline => Events.Select(TrackerHistory.Describe).ToArray();

    private void RefreshHistory()
    {
        OnPropertyChanged(nameof(Turn));
        OnPropertyChanged(nameof(LiveTurn));
        OnPropertyChanged(nameof(Played));
        OnPropertyChanged(nameof(Overdraw));
        OnPropertyChanged(nameof(Generated));
        OnPropertyChanged(nameof(Returned));
        OnPropertyChanged(nameof(Timeline));
    }

    private void Archive(TrackerSnapshot snapshot)
    {
        if (snapshot.History.Length == 0 || string.IsNullOrEmpty(snapshot.SessionId)
            || Records.Any(r => r.SessionId == snapshot.SessionId)) return;
        var title = !_standalone ? Tr("diagnosticReport.dungeon") :
            SavedDecks.FirstOrDefault(d => d.Code == _preview.Code)?.Name ?? Tr("tracker.standaloneTracker");
        var label = $"{DateTime.Now:MM-dd HH:mm} · {title} · T{snapshot.Turn}";
        if (snapshot.State != "ended") label += Tr("tracker.resultUnconfirmed");
        var record = new TrackerRecord(label, snapshot.SessionId, snapshot.History);
        var selected = SelectedRecord;
        Records = [Live, record, .. Records.Skip(1).Take(29)];
        OnPropertyChanged(nameof(Records));
        SelectedRecord = Records.Contains(selected) ? selected : Live;
        Save("history", Records[1..]);
    }
}
