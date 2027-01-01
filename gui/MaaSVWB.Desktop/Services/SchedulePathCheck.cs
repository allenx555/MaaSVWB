using System.Xml.Linq;

namespace MaaSVWB.Desktop.Services;

public static class SchedulePathCheck
{
    public static bool Matches(string registeredXml, DailySchedule plan, ScheduleTarget target)
    {
        static XElement? Execution(string xml)
        {
            var task = XElement.Parse(xml);
            var ns = task.Name.Namespace;
            var actions = task.Element(ns + "Actions")?.Elements().ToArray();
            return actions is [var action] && action.Name == ns + "Exec" ? action : null;
        }
        var actual = Execution(registeredXml);
        var expected = Execution(DailyScheduler.TaskXml(plan, target))!;
        if (actual is null) return false;
        return new[] { "Command", "Arguments", "WorkingDirectory" }.All(name =>
            string.Equals(actual.Element(actual.Name.Namespace + name)?.Value,
                expected.Element(expected.Name.Namespace + name)?.Value, StringComparison.OrdinalIgnoreCase));
    }

    public static string Inspect(DailySchedule[] plans, ScheduleTarget target)
    {
        if (!OperatingSystem.IsWindows() || plans.Length == 0) return "";
        var type = Type.GetTypeFromProgID("Schedule.Service", throwOnError: true)!;
        dynamic service = Activator.CreateInstance(type)!;
        service.Connect();
        dynamic folder = service.GetFolder(@"\");
        var changed = new List<string>();
        foreach (var plan in plans.Where(p => p.Valid() && p.Enabled))
        {
            try
            {
                dynamic task = folder.GetTask($"MaaSVWB-{plan.Id}");
                if ((bool)task.Enabled && Matches((string)task.Xml, plan, target)) continue;
            }
            catch (Exception e) when (e.HResult == unchecked((int)0x80070002)) { }
            changed.Add(string.IsNullOrWhiteSpace(plan.Name) ? $"{plan.Hour:00}:{plan.Minute:00}" : plan.Name);
        }
        return changed.Count == 0 ? "" :
            Tr("schedulePathCheck.windowsTasksMissingDisabledPointingElsewhere", string.Join("、", changed));
    }
}
