using System.Text.RegularExpressions;
using Avalonia.Controls.Documents;
using Avalonia.Data.Converters;

namespace MaaSVWB.Desktop.Views;

public static partial class LogInlines
{
    public static FuncValueConverter<string, InlineCollection> FromText { get; } = new(text => Format(text ?? ""));

    // Match the exception line, leaving traceback frames and ordinary stderr messages intact.
    [GeneratedRegex(@"^(?<prefix>\[[^\]\r\n]+\]) (?:\w+\.)*\w*(?:Error|Exception)(?<separator>[:：][ \t]*)(?<reason>\S[^\r\n]*)", RegexOptions.Multiline)]
    private static partial Regex ExceptionLine();

    internal static InlineCollection Format(string text)
    {
        var runs = new InlineCollection();
        var start = 0;
        foreach (Match match in ExceptionLine().Matches(text))
        {
            if (!I18n.Matches("log.errorPrefix", match.Groups["prefix"].Value)) continue;
            runs.Add(new Run(text[start..match.Groups["separator"].Index] + Environment.NewLine));
            runs.Add(new Run(Tr("log.failureReason", match.Groups["reason"].Value)) { Classes = { "failureReason" } });
            start = match.Index + match.Length;
        }
        if (start < text.Length) runs.Add(new Run(text[start..]));
        return runs;
    }
}
