using System.Runtime.InteropServices;

namespace MaaSVWB.Desktop.Services;

internal enum RuntimeCheck { NotRun, Passed, MissingOcr, Failed, Incomplete, Interrupted, Unavailable }
public enum HdrCheck { Unknown, DisplayOff, AutoOff, Enabled }

// Only fixed descriptions and typed values cross into the shareable file. Never
// format log lines, runner events, exception messages, or history objects here.
internal static class DiagnosticReport
{
    public static string Format(DateTimeOffset collected, string version, bool android,
        string category, string? state, RuntimeCheck check, DateTimeOffset? checkedAt,
        bool steam = false, HdrCheck hdr = HdrCheck.Unknown)
    {
        var build = ReleaseTag.Parse(version) is { } tag
            ? $"v{tag.Number}" + (tag.Suffix.Length > 0 ? "（预发布）" : "")
            : version == "开发版" ? "开发版" : "未知";
        var stage = category switch
        {
            "probe" => "连接测试", "launch" => "启动检查", "daily" => "日常执行",
            "scheduled" => "定时日常", "tracker" => "记牌", "dungeon" => "地城",
            "tutorial" => "教程", "puzzle" => "解谜", _ => "未知"
        };
        var (error, summary) = state switch
        {
            null => ("未知", "无运行记录"),
            "succeeded" => ("无", "任务正常结束"),
            "failed" => ("执行失败", "任务未正常完成"),
            "blocked" => ("前置条件", "任务受阻，需检查运行条件"),
            "partial" => ("部分完成", "仍有项目未核实"),
            "cancelled" => ("取消", "任务已停止"),
            _ => ("未知", "缺少可确认的结果")
        };
        var result = check switch
        {
            RuntimeCheck.Passed => "通过，运行依赖、资源加载和动作注册已确认",
            RuntimeCheck.MissingOcr => "失败，OCR 模型缺失或为空，其余检查未确认",
            RuntimeCheck.Failed => "失败，依赖与资源未全部确认",
            RuntimeCheck.Incomplete => "未确认，未收到当前项目的完整结果",
            RuntimeCheck.Interrupted => "未完成，自检超时或已取消",
            RuntimeCheck.Unavailable => "未完成，自检无法运行",
            _ => "未执行，依赖与资源状态未知"
        };
        var display = android ? "不适用" : hdr switch
        {
            HdrCheck.DisplayOff => "游戏所在屏幕 HDR 已关闭",
            HdrCheck.AutoOff => "屏幕 HDR 已开启，游戏自动 HDR 已关闭",
            HdrCheck.Enabled => "屏幕 HDR 和游戏自动 HDR 均已开启，请关闭自动 HDR 后重启游戏",
            _ => "未检测或无法确认"
        };
        return $"""
            MaaSVWB 可分享诊断报告
            采集时间（UTC）  {collected.UtcDateTime:O}
            程序版本  {build}
            系统架构  Windows {RuntimeInformation.OSArchitecture}
            进程架构  {RuntimeInformation.ProcessArchitecture}
            运行模式  {(android ? "国服-安卓（后台）" : steam ? "国际服-Steam（前台）" : "国服-高清客户端（前台）")}
            HDR 检查  {display}
            自检时间（UTC）  {checkedAt?.UtcDateTime.ToString("O") ?? "无"}
            Runner 离线自检  {result}
            任务阶段  {(state is null ? "无记录" : stage)}
            错误类型  {error}
            摘要  {summary}
            """;
    }
}
