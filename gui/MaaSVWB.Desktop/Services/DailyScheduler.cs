using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using System.Xml.Linq;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record ScheduleTarget(string Root, string Runner, string Adb, string Serial);

public sealed record DailySchedule(string Id, string Preset, string Serial, string Adb,
    int Hour, int Minute, int[] Weekdays, int UtcOffsetMinutes, int CatchUpMinutes,
    bool Enabled = true, int SchemaVersion = 1, DailyQueue? Queue = null,
    bool NotifyResult = false, int RetryCount = 0, int RetryDelayMinutes = 3,
    string Name = "", [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] int[]? ExtraTimes = null)
{
    public const int MaxTimes = 12;
    public IEnumerable<int> Times() => (ExtraTimes ?? []).Prepend(Hour * 60 + Minute);
    public override string ToString() =>
        $"{Hour:00}:{Minute:00}  {(Queue is null ? Tr("dailyScheduler.legacySchedule") : Tr("dailyScheduler.tasks", Queue.Tasks.Length))}  {Serial}  {(Enabled ? "" : Tr("schedule.disabled"))}";
    public static bool ValidId(string id) => id != null && Regex.IsMatch(id, @"^schedule_[0-9a-f]{32}\z");
    public bool Valid() => SchemaVersion == 1 && ValidId(Id)
        && !string.IsNullOrWhiteSpace(Serial) && !string.IsNullOrEmpty(Preset)
        && (Preset == "queue" ? Queue is { Tasks.Length: > 0 } && Queue.Valid() : Queue is null)
        && (Queue?.Resolution is null || Queue.AutoStart)
        && (Queue?.Emulator is null || AndroidEmulator.ValidSerial(Serial))
        && Hour is >= 0 and < 24 && Minute is >= 0 and < 60
        && Name is { Length: <= 40 } && (ExtraTimes is null || (ExtraTimes.Length < MaxTimes
            && ExtraTimes.All(t => t is >= 0 and < 1440) && Times().Distinct().Count() == ExtraTimes.Length + 1))
        && UtcOffsetMinutes is >= -720 and <= 840 && CatchUpMinutes is >= 0 and < 1440
        && RetryCount is >= 0 and <= 2 && RetryDelayMinutes is >= 1 and <= 10
        && Weekdays is { Length: > 0 } && Weekdays.All(d => d is >= 1 and <= 7)
        && Weekdays.Distinct().Count() == Weekdays.Length;
}

public static class DailyScheduler
{
    public sealed record DisableResult(DailySchedule? Plan, bool LocalDisabled, bool TaskDisabled, string Message);

    // Use the registered task by name. A missing task is already inactive.
    // The localized error text from schtasks.exe cannot distinguish that case.
    private static bool ChangeTask(string name, bool delete)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
        var type = Type.GetTypeFromProgID("Schedule.Service", throwOnError: true)!;
        dynamic service = Activator.CreateInstance(type)!;
        service.Connect();
        dynamic folder = service.GetFolder(@"\");
        dynamic task;
        try { task = folder.GetTask(name); }
        catch (Exception e) when (e.HResult == unchecked((int)0x80070002)) { return false; }
        if (delete)
        {
            if (task.Enabled) throw new IOException(Tr("dailyScheduler.windowsTaskWasEnabledAgain"));
            folder.DeleteTask(name, 0);
            return true;
        }
        if (task.Enabled) task.Enabled = false;
        if (folder.GetTask(name).Enabled) throw new IOException(Tr("dailyScheduler.windowsTaskStillEnabled"));
        return true;
    }

    public static async Task<DisableResult> DisableAsync(string folder, string id,
        Func<string, bool>? disableTask = null)
    {
        if (!DailySchedule.ValidId(id)) throw new ArgumentException(Tr("dailyScheduler.invalidScheduleId"));
        var file = Path.Combine(folder, $"{id}.json");
        DailySchedule? plan = null;
        var localDisabled = false;
        string local;
        try
        {
            // Read the current file, not the UI snapshot. Keep newer fields and
            // make the disabled state visible to waiting runners in one rename.
            JsonObject? current;
            try { current = JsonNode.Parse(File.ReadAllText(file))?.AsObject(); }
            catch (FileNotFoundException) { current = null; }
            catch (DirectoryNotFoundException) { current = null; }
            if (current is null)
            {
                if (File.Exists(file)) throw new InvalidDataException(Tr("dailyScheduler.emptySchedule"));
                local = Tr("dailyScheduler.localScheduleAlreadyRemoved");
            }
            else
            {
                if (current["id"]?.GetValue<string>() != id)
                    throw new InvalidDataException(Tr("dailyScheduler.scheduleIdFilenameDiffer"));
                current["enabled"] = false;
                var temp = Path.Combine(folder, $"{Guid.NewGuid():N}.tmp");
                try
                {
                    File.WriteAllText(temp, current.ToJsonString());
                    File.Move(temp, file, true);
                }
                finally { File.Delete(temp); }
                local = Tr("dailyScheduler.localScheduleDisabled");
                plan = current.Deserialize<DailySchedule>(DailyEvent.Json);
            }
            localDisabled = true;
        }
        catch (Exception error) { local = Tr("dailyScheduler.localDisableUnconfirmed", error.Message); }

        var taskDisabled = false;
        string system;
        try
        {
            var found = await Task.Run(() => (disableTask ?? (name => ChangeTask(name, false)))($"MaaSVWB-{id}"));
            system = found ? Tr("dailyScheduler.windowsTaskDisabled") : Tr("dailyScheduler.windowsTaskAlreadyRemoved");
            taskDisabled = true;
        }
        catch (Exception error) { system = Tr("dailyScheduler.windowsTaskDisableUnconfirmed", error.Message); }
        var retry = localDisabled && taskDisabled ? "" : Tr("dailyScheduler.tryDisablingAgain");
        return new(plan, localDisabled, taskDisabled, $"{local}，{system}{retry}");
    }

    public sealed record DeleteResult(bool Deleted, DailySchedule? Plan, string Message);

    public static async Task<DeleteResult> DeleteAsync(string folder, string id,
        Func<string, bool>? disableTask = null, Func<string, bool>? deleteTask = null)
    {
        var stopped = await DisableAsync(folder, id, disableTask);
        if (!stopped.LocalDisabled || !stopped.TaskDisabled)
            return new(false, stopped.Plan, Tr("schedule.deleteFailed", stopped.Message));
        try
        {
            // Keep the disabled file available for retries if Windows denies deletion.
            await Task.Run(() => (deleteTask ?? (name => ChangeTask(name, true)))($"MaaSVWB-{id}"));
            var file = Path.Combine(folder, $"{id}.json");
            if (File.Exists(file))
            {
                var current = JsonNode.Parse(File.ReadAllText(file));
                if (current?["id"]?.GetValue<string>() != id || current?["enabled"]?.GetValue<bool>() != false)
                    throw new IOException(Tr("dailyScheduler.scheduleChangedCheckAgain"));
                File.Delete(file);
            }
            return new(true, null, Tr("dailyScheduler.scheduleDeletedPastResultsKept"));
        }
        catch (Exception error) { return new(false, stopped.Plan, Tr("dailyScheduler.couldNotDeleteTryAgain", error.Message)); }
    }

    public static string TaskXml(DailySchedule plan, ScheduleTarget target)
    {
        if (!plan.Valid()) throw new ArgumentException(Tr("dailyScheduler.checkScheduleDeviceTime"));
        var root = Path.GetFullPath(target.Root);
        var runner = Path.GetFullPath(target.Runner);
        var bundled = Path.GetFileNameWithoutExtension(runner).Equals("MaaSVWB.Runner", StringComparison.OrdinalIgnoreCase);
        var args = bundled ? "" : $"\"{Path.Combine(root, "tools", "run_android.py")}\" ";
        args += $"--task daily --schedule {plan.Id} --execute";
        var offset = TimeSpan.FromMinutes(plan.UtcOffsetMinutes);
        var today = DateTimeOffset.UtcNow.ToOffset(offset).Date;
        XNamespace ns = "http://schemas.microsoft.com/windows/2004/02/mit/task";
        XElement Node(string name, params object[] values) => new(ns + name, values);
        XElement Trigger(int minutes)
        {
            var start = new DateTimeOffset(today.AddMinutes(minutes), offset);
            var days = plan.Weekdays.Select(day => Node(((DayOfWeek)(day % 7)).ToString())).ToArray();
            return Node("CalendarTrigger",
                Node("StartBoundary", start.ToString("yyyy-MM-dd'T'HH:mm:sszzz", CultureInfo.InvariantCulture)),
                Node("Enabled", true),
                Node("ScheduleByWeek", Node("WeeksInterval", 1), Node("DaysOfWeek", days)));
        }
        var limitMinutes = 40 + plan.RetryCount * (40 + plan.RetryDelayMinutes);
        return Node("Task", new XAttribute("version", "1.2"),
            Node("Triggers", plan.Times().Order().Select(Trigger).ToArray()),
            Node("Principals", Node("Principal", new XAttribute("id", "Owner"),
                Node("UserId", Environment.UserDomainName + "\\" + Environment.UserName),
                Node("LogonType", "InteractiveToken"), Node("RunLevel", "LeastPrivilege"))),
            Node("Settings", Node("MultipleInstancesPolicy", "IgnoreNew"),
                Node("DisallowStartIfOnBatteries", false), Node("StopIfGoingOnBatteries", false),
                Node("StartWhenAvailable", plan.CatchUpMinutes > 0),
                Node("Enabled", plan.Enabled), Node("ExecutionTimeLimit", $"PT{limitMinutes}M")),
            Node("Actions", new XAttribute("Context", "Owner"),
                Node("Exec", Node("Command", runner), Node("Arguments", args), Node("WorkingDirectory", root)))
        ).ToString();
    }

    public static async Task SaveAsync(string folder, DailySchedule plan, ScheduleTarget target)
    {
        if (!OperatingSystem.IsWindows() || !plan.Valid()) throw new InvalidOperationException(Tr("dailyScheduler.invalidScheduleParameters"));
        var file = Path.Combine(folder, $"{plan.Id}.json");
        var temp = Path.Combine(folder, $"{Guid.NewGuid():N}.tmp");
        void Write(DailySchedule value)
        {
            File.WriteAllText(temp, JsonSerializer.Serialize(value, DailyEvent.Json));
            File.Move(temp, file, true);
        }
        if (!plan.Enabled)
        {
            var result = await DisableAsync(folder, plan.Id);
            if (!result.LocalDisabled || !result.TaskDisabled) throw new IOException(result.Message);
            try { Write(plan); }
            finally { File.Delete(temp); }
            return;
        }
        if (!Path.IsPathFullyQualified(target.Runner) || !File.Exists(target.Runner))
            throw new InvalidOperationException(Tr("dailyScheduler.setFullPathPythonRunnerSettings"));
        if (!string.IsNullOrEmpty(plan.Adb) && (!Path.IsPathFullyQualified(plan.Adb) || !File.Exists(plan.Adb)))
            throw new InvalidOperationException(Tr("dailyScheduler.checkAdbPath"));
        if (plan.Queue?.Emulator is { AutoDetect: false } emulator && !File.Exists(emulator.Cli))
            throw new InvalidOperationException(Tr("dailyScheduler.checkFullPathMumuCliExe"));
        var xml = TaskXml(plan, target);
        Directory.CreateDirectory(folder);
        var taskFile = temp + ".xml";
        var previous = File.Exists(file) ? File.ReadAllBytes(file) : null;

        try
        {
            File.WriteAllText(taskFile, xml, Encoding.Unicode);
            // A trigger firing during registration must not use stale settings.
            Write(plan with { Enabled = false });
            var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "schtasks.exe"))
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true
            };
            foreach (var arg in new[] { "/Create", "/TN", $"MaaSVWB-{plan.Id}", "/XML", taskFile, "/F" })
                info.ArgumentList.Add(arg);
            try
            {
                using var process = Process.Start(info) ?? throw new IOException(Tr("dailyScheduler.couldNotStartTaskScheduler"));
                var error = await process.StandardError.ReadToEndAsync();
                await process.WaitForExitAsync();
                if (process.ExitCode != 0) throw new IOException(Tr("dailyScheduler.couldNotRegisterSchedule", error.Trim()));
            }
            catch
            {
                if (previous is null) File.Delete(file);
                else
                {
                    File.WriteAllBytes(temp, previous);
                    File.Move(temp, file, true);
                }
                throw;
            }
            Write(plan);
        }
        finally
        {
            File.Delete(taskFile);
            File.Delete(temp);
        }
    }
}
