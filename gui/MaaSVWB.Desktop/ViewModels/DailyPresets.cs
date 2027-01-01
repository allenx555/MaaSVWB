using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

// Presets change task choices only. Launch permissions and schedules remain independent.
public sealed record DailyPreset(string Name, DailyQueue Queue, string[] Order, string[] Inactive)
{
    public override string ToString() => Name;
}

public sealed partial class DailyViewModel
{
    private string PresetPath => Path.Combine(_folder, "daily-presets.json");
    private DailyPreset[]? _presets;
    private DailyPreset? _preset;
    private string _presetName = "", _presetStatus = "";
    private bool _presetsInvalid, _deletingPreset;

    public DailyPreset[] Presets => _presets ??= ReadPresets();
    public string PresetName { get => _presetName; set => SetProperty(ref _presetName, value ?? ""); }
    public string PresetStatus { get => _presetStatus; private set => SetProperty(ref _presetStatus, value); }
    public bool DeletingPreset { get => _deletingPreset; set => SetProperty(ref _deletingPreset, value); }
    public DailyPreset? SelectedPreset
    {
        get => _preset;
        set
        {
            if (!SetProperty(ref _preset, value)) return;
            DeletingPreset = false;
            PresetName = value?.Name ?? "";
        }
    }

    private DailyPreset[] ReadPresets()
    {
        try
        {
            if (!File.Exists(PresetPath)) return [];
            var list = JsonSerializer.Deserialize<DailyPreset[]>(File.ReadAllText(PresetPath), DailyEvent.Json);
            if (list is null || list.Any(p => p is not { Queue: not null, Order: not null, Inactive: not null } ||
                string.IsNullOrWhiteSpace(p.Name) || !p.Queue.Valid(!Android) || p.Queue.Tasks.Length == 0)
                || list.DistinctBy(p => p.Name, StringComparer.OrdinalIgnoreCase).Count() != list.Length)
                throw new JsonException();
            return list;
        }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException)
        {
            _presetsInvalid = true;
            PresetStatus = Tr("dailyPresets.couldNotReadPresetsOriginalFile");
            return [];
        }
    }

    public void SavePreset(bool copy)
    {
        if (!Idle) return;
        var name = PresetName.Trim();
        if (name.Length is < 1 or > 40) { PresetStatus = Tr("dailyPresets.enterPresetNameCharacters"); return; }
        var old = Presets.FirstOrDefault(p => p.Name.Equals(name, StringComparison.OrdinalIgnoreCase));
        if (old is not null)
        {
            PresetStatus = Tr("dailyPresets.thatNameTakenChooseAnother");
            return;
        }
        DailyPreset saved;
        if (copy)
        {
            if (SelectedPreset is null) { PresetStatus = Tr("dailyPresets.selectPresetDuplicate"); return; }
            saved = SelectedPreset with { Name = name };
        }
        else
        {
            if (!HasSelection) { PresetStatus = Tr("dailyPresets.selectDailyTasksSubtasksFirst"); return; }
            var queue = Snapshot();
            var tasks = new DailyQueue(queue.Tasks, queue.RefreshStrategy, queue.MaxMatches, queue.RunMinutes,
                RecoveryAttempts: queue.RecoveryAttempts, Finish: queue.Finish,
                DeckFormat: queue.DeckFormat, DeckName: queue.DeckName);
            var inactive = Items.Where(i => i.IsGroup && !i.Enabled).SelectMany(SelectedIds).ToArray();
            saved = new(name, tasks, _order.ToArray(), inactive);
        }
        PersistPresets([.. Presets, saved], saved);
    }

    public void LoadPreset()
    {
        if (!Idle) return;
        if (SelectedPreset is not { } preset) { PresetStatus = Tr("dailyPresets.selectPresetFirst"); return; }
        if (!LoadQueue(preset.Queue, preset.Order, preset.Inactive, tasksOnly: true))
        {
            PresetStatus = Tr("dailyPresets.presetContainsUnavailableTasksOptions");
            return;
        }
        PresetStatus = HasHint ? Hint : Tr("dailyPresets.loadedNoTasksStarted", preset.Name);
    }

    public void DeletePreset()
    {
        if (!Idle || SelectedPreset is null) return;
        if (!DeletingPreset) { DeletingPreset = true; return; }
        PersistPresets(Presets.Where(p => p != SelectedPreset).ToArray(), null);
    }

    private void PersistPresets(DailyPreset[] next, DailyPreset? selected)
    {
        if (_presetsInvalid) return;
        try
        {
            WriteResult(PresetPath, next, DailyEvent.Json);
            _presets = next;
            OnPropertyChanged(nameof(Presets));
            SelectedPreset = selected;
            PresetStatus = selected is null ? Tr("dailyPresets.presetDeletedCurrentListUnchanged") : Tr("dailyPresets.saved", selected.Name);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            PresetStatus = Tr("dailyPresets.couldNotSavePresetCheckSettings");
        }
    }
}
