using System.Diagnostics;
using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Xml.Linq;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record ScheduleTarget(string Root, string Runner, string Adb, string Serial);

public sealed record DailySchedule(string Id, string Preset, string Serial, string Adb,
    int Hour, int Minute, int[] Weekdays, int UtcOffsetMinutes, int CatchUpMinutes,
    bool Enabled = true, int SchemaVersion = 1, DailyQueue? Queue = null,
    bool NotifyResult = false, int RetryCount = 0, int RetryDelayMinutes = 3)
{
    public override string ToString() =>
        $"{Hour:00}:{Minute:00}  {(Queue is null ? "旧计划" : $"{Queue.Tasks.Length} 项")}  {Serial}  {(Enabled ? "" : "已停用")}";
    public static bool ValidId(string id) => id != null && Regex.IsMatch(id, @"^schedule_[0-9a-f]{32}\z");
    public bool Valid() => SchemaVersion == 1 && ValidId(Id)
        && !string.IsNullOrWhiteSpace(Serial) && !string.IsNullOrEmpty(Preset)
        && (Preset == "queue" ? Queue is { Tasks.Length: > 0 } && Queue.Valid() : Queue is null)
        && Hour is >= 0 and < 24 && Minute is >= 0 and < 60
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
    private static bool DisableTask(string name)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
        var type = Type.GetTypeFromProgID("Schedule.Service", throwOnError: true)!;
        dynamic service = Activator.CreateInstance(type)!;
        service.Connect();
        dynamic folder = service.GetFolder(@"\");
        dynamic task;
        try { task = folder.GetTask(name); }
        catch (Exception e) when (e.HResult == unchecked((int)0x80070002)) { return false; }
        if (task.Enabled) task.Enabled = false;
        if (folder.GetTask(name).Enabled) throw new IOException("系统任务仍处于启用状态。");
        return true;
    }

    public static async Task<DisableResult> DisableAsync(string folder, string id,
        Func<string, bool>? disableTask = null)
    {
        if (!DailySchedule.ValidId(id)) throw new ArgumentException("计划 ID 无效。");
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
                if (File.Exists(file)) throw new InvalidDataException("计划内容为空。");
                local = "本地计划已不存在";
            }
            else
            {
                if (current["id"]?.GetValue<string>() != id)
                    throw new InvalidDataException("计划 ID 与文件名不符。");
                current["enabled"] = false;
                var temp = Path.Combine(folder, $"{Guid.NewGuid():N}.tmp");
                try
                {
                    File.WriteAllText(temp, current.ToJsonString());
                    File.Move(temp, file, true);
                }
                finally { File.Delete(temp); }
                local = "本地计划已停用";
                plan = current.Deserialize<DailySchedule>(DailyEvent.Json);
            }
            localDisabled = true;
        }
        catch (Exception error) { local = $"本地停用未确认（{error.Message}）"; }

        var taskDisabled = false;
        string system;
        try
        {
            var found = await Task.Run(() => (disableTask ?? DisableTask)($"MaaSVWB-{id}"));
            system = found ? "系统任务已停用" : "系统任务已不存在";
            taskDisabled = true;
        }
        catch (Exception error) { system = $"系统停用未确认（{error.Message}）"; }
        var retry = localDisabled && taskDisabled ? "" : "，请重试停用。";
        return new(plan, localDisabled, taskDisabled, $"{local}，{system}{retry}");
    }

    public static string TaskXml(DailySchedule plan, ScheduleTarget target)
    {
        if (!plan.Valid()) throw new ArgumentException("请检查计划、设备和时间。");
        var root = Path.GetFullPath(target.Root);
        var runner = Path.GetFullPath(target.Runner);
        var bundled = Path.GetFileNameWithoutExtension(runner).Equals("MaaSVWB.Runner", StringComparison.OrdinalIgnoreCase);
        var args = bundled ? "" : $"\"{Path.Combine(root, "tools", "run_android.py")}\" ";
        args += $"--task daily --schedule {plan.Id} --execute";
        var offset = TimeSpan.FromMinutes(plan.UtcOffsetMinutes);
        var today = DateTimeOffset.UtcNow.ToOffset(offset).Date;
        var start = new DateTimeOffset(today.AddHours(plan.Hour).AddMinutes(plan.Minute), offset);
        XNamespace ns = "http://schemas.microsoft.com/windows/2004/02/mit/task";
        XElement Node(string name, params object[] values) => new(ns + name, values);
        var days = plan.Weekdays.Select(day => Node(((DayOfWeek)(day % 7)).ToString())).ToArray();
        var limitMinutes = 40 + plan.RetryCount * (40 + plan.RetryDelayMinutes);
        return Node("Task", new XAttribute("version", "1.2"),
            Node("Triggers", Node("CalendarTrigger",
                Node("StartBoundary", start.ToString("yyyy-MM-dd'T'HH:mm:sszzz", CultureInfo.InvariantCulture)),
                Node("Enabled", true),
                Node("ScheduleByWeek", Node("WeeksInterval", 1), Node("DaysOfWeek", days)))),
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
        if (!plan.Enabled)
        {
            var result = await DisableAsync(folder, plan.Id);
            if (!result.LocalDisabled || !result.TaskDisabled) throw new IOException(result.Message);
            return;
        }
        if (!OperatingSystem.IsWindows() || !plan.Valid()) throw new InvalidOperationException("计划参数无效。");
        if (!Path.IsPathFullyQualified(target.Runner) || !File.Exists(target.Runner))
            throw new InvalidOperationException("请在设置中选择 Python 或 Runner 的完整路径。");
        if (plan.Adb.Length > 0 && (!Path.IsPathFullyQualified(plan.Adb) || !File.Exists(plan.Adb)))
            throw new InvalidOperationException("请检查 ADB 路径。");
        var xml = TaskXml(plan, target);
        Directory.CreateDirectory(folder);
        var file = Path.Combine(folder, $"{plan.Id}.json");
        var temp = Path.Combine(folder, $"{Guid.NewGuid():N}.tmp");
        var taskFile = temp + ".xml";
        var previous = File.Exists(file) ? File.ReadAllBytes(file) : null;
        void Write(DailySchedule value)
        {
            File.WriteAllText(temp, JsonSerializer.Serialize(value, DailyEvent.Json));
            File.Move(temp, file, true);
        }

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
                using var process = Process.Start(info) ?? throw new IOException("无法启动任务计划程序。");
                var error = await process.StandardError.ReadToEndAsync();
                await process.WaitForExitAsync();
                if (process.ExitCode != 0) throw new IOException($"计划注册失败。{error.Trim()}");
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
