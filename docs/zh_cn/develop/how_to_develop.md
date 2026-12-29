# 开发指南

本文面向 MaaSVWB 的贡献者。MaaFramework Pipeline、识别算法和 Agent 接口以
[MaaFramework 官方文档](https://maafw.com/docs/1.1-QuickStarted)及项目当前 Schema 为准。

## 准备仓库

```powershell
git clone git@github.com:allenx555/MaaSVWB.git
cd MaaSVWB
powershell -ExecutionPolicy Bypass -File .\tools\setup_dev.ps1 -SkipTests
powershell -ExecutionPolicy Bypass -File .\tools\setup_gui.ps1
```

`setup_dev.ps1` 会创建 `.venv/`、安装 Python 依赖并下载 OCR 模型；
`setup_gui.ps1` 会将 .NET 10 SDK 安装到 `.dotnet/`。这些目录都不会提交到仓库。

## 代码与资源边界

- `assets/catalog/`：前端目录、分组、顺序和依赖；
- `assets/resource/pipeline/`：MaaFramework Pipeline 与 OCR 识别节点；
- `assets/resource/layouts/`：1280×720 统一布局；
- `assets/resource/solutions/`：人工录入的语义解法；
- `agent/`：Custom Action、选关导航和解法执行器；
- `gui/MaaSVWB.Desktop/`：Avalonia 桌面前端；
- `tools/`：环境、验证、调试和发布脚本。

不要提交 `.venv/`、`.dotnet/`、OCR 模型、`debug/`、`install/` 或其他构建产物。

## 开发流程

1. 从 `main` 创建范围明确的分支；
2. 修改目录、解法或 Pipeline；
3. 若目录或解法发生变化，运行：

    ```powershell
    .\.venv\Scripts\python tools\generate_interface.py
    ```

4. 按[本地验证范围](./testing.md#本地运行)运行最小回归用例和必要检查，大版本更新才跑全套；
5. 涉及模拟器行为时，在明确授权的设备上验证，并保留必要日志或识别截图；
6. 按 [PR 规范](./pull_request_guidelines.md)提交变更。

语义解法格式见[人工解法格式](../solution-format.md)。AI 辅助工具见
[AI 辅助开发说明](./ai-development.md)。
从录制的解谜视频制作解法，见[视频转解法流程与工具](./video-to-solution.md)。
制作候选稿、进行授权实机验收或恢复进度，可直接使用[单关提示词](./video-solution-start.md)。

## 本机控制接口

在 Windows 上启动开发版 GUI 后，可从项目根目录用 [control.ps1](../../../tools/control.ps1) 连接同一用户、登录会话和权限级别的窗口。接口默认开启，在“设置 → 通用”中可查看进程号或关闭接口。找不到实例时，先检查这项设置和 PowerShell 的管理员权限是否与 GUI 一致。

```powershell
.\tools\control.ps1 instances
# 将 1234 换成目标窗口的进程号
.\tools\control.ps1 status -InstanceId 1234 | ConvertFrom-Json
.\tools\control.ps1 logs -InstanceId 1234 -Tail 50 -Follow
```

用 `status` 核对平台、设备、`busy` 和 `selection`。保持日志订阅，在另一个终端执行 `.\tools\control.ps1 start daily -InstanceId 1234` 可复现该窗口的日常任务。需要中止时执行 `.\tools\control.ps1 stop -InstanceId 1234`，也能停止从界面启动的任务。按 Ctrl+C 只结束订阅。

`accepted` 和 `stopping` 分别表示已受理启动和停止请求。等 `status` 返回 `busy=false` 后，结合日志和 `history` 中的日常结果判断是否成功。请求超时先查状态，避免重复启动。解谜、教程、地城和记牌器的命令见[完整命令表](../../release/README.md#本机控制)。

### 接入其他客户端

[LocalControlServer](../../../gui/MaaSVWB.Desktop/Services/LocalControlServer.cs) 使用 Windows 命名管道。[LocalControl](../../../gui/MaaSVWB.Desktop/ViewModels/LocalControl.cs) 在 GUI 线程上读取状态，调用与界面按钮相同的命令。`instances` 由脚本在本机枚举，管道命名和进程号校验见脚本。

每个连接发送一条以换行结束的 UTF-8 JSON 请求，含换行最多 1024 字节。以下各行分别使用独立连接。

```jsonl
{"command":"status"}
{"command":"logs","tail":50,"follow":true}
{"command":"start","task":"daily"}
{"command":"stop"}
```

服务端每行返回一个 JSON 对象，命令失败时包含 `ok=false` 和 `error`。订阅日志时首行是快照，后续响应的 `lines` 包含新增日志。`reset=true` 表示窗口已清空日志或切换平台，客户端应清空旧记录。每个窗口最多允许 8 个并发订阅。

仅回归本机控制时，在仓库根目录运行以下命令。测试使用临时配置和测试子进程，无需连接游戏。

```powershell
.\.dotnet\dotnet.exe run --project gui\MaaSVWB.Desktop.IntegrationTests -- . .\.venv\Scripts\python.exe --control
```

## 本地发布

```powershell
.\tools\package.ps1 -Version v0.1.0 -RuntimeIdentifier win-x64
```

脚本会清理并重新生成 `install/`，其中包含单文件 GUI、资源、目录、Runner、Agent 和
第三方许可。推送 `v*` 标签后，GitHub Actions 会生成各平台 ZIP 并创建 Release。

## 更新 MaaFramework

版本号需要同时更新：

- `tools/project_versions.json`；
- `requirements.txt`；
- `maatools.config.mts`；
- `.github/workflows/sync_schema_files.yml`。

完成后运行 `.\.venv\Scripts\python.exe tools/validate_versions.py`，并按
[本地验证范围](./testing.md#本地运行)检查受影响的功能。Schema 同步工作流会从 MaaFramework 获取固定版本的
Schema。仅在内容变化时向 `main` 提交 PR，同一版本有进行中的同步 PR 时会跳过。
在 PR 页面批准工作流运行，确认校验通过并审阅差异后再压缩合并。不要手工修改
`deps/tools/*.schema.json`。
