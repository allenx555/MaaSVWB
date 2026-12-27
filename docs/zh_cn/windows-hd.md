# Windows 高清版连接与日常启动

当前目标是网易官方 Windows 高清版。MaaSVWB 识别独立的 Unity 游戏窗口，核对窗口标题、类名、进程号、句柄和程序文件名。这个版本的游戏标题带有“MuMu模拟器”字样。连接时不查找 MuMu 安装目录，也不查询 ADB。其他渠道、国际服和窗口名称不同的客户端尚未验证。

## 先测连接

开发环境执行以下命令。第一个命令打开独立桌面配置。后两个命令可在命令行单独检查启动器或游戏。

~~~powershell
.\tools\run_gui.ps1 -WindowsHd
.\.venv\Scripts\python.exe tools\start_windows_hd.py
.\.venv\Scripts\python.exe tools\run_android.py --platform windows --list-windows
~~~

在桌面端选择“刷新窗口”，再点“测试连接”。没有游戏窗口时，会只读检查已打开的官方启动器，并明确显示检查对象。测试不会启动游戏、切换模拟器、点击标题页或提交任务。游戏客户区应保持 16:9 且不要最小化。程序将画面缩放到 1280×720，检查截图和 OCR。画面为纯色时会尝试另一种后台截图方法。

如果同时存在多个游戏窗口，请在界面选择目标。命令行可用下列形式，句柄和 PID 均来自当前查询结果。

~~~powershell
.\.venv\Scripts\python.exe tools\run_android.py --platform windows --hwnd <句柄> --window-pid <PID>
~~~

测试图保存在 `debug/windows/smoke.png`。截图和框架调试日志可能包含账号信息，分享前请检查。游戏权限高于 Runner 或权限未知时，程序只允许只读连接与只读监听。程序不会自动提权。

## 打开高清版管理员窗口

如果“测试连接”显示“仅可读取”，例如 Runner 完整性级别为 8192、目标为 12288，可以在“设置”中选择“以管理员身份打开高清版助手”。也可从命令行启动。

~~~powershell
# 发行包
.\MaaSVWB.exe --windows-admin
# 开发环境
.\tools\run_gui.ps1 -WindowsHd -Admin
~~~

Windows 可能要求确认 UAC。取消后停止请求，原窗口不受影响。管理员窗口标题包含“高清版（管理员）”，只使用本地项目的虚拟环境或程序自带的 Runner，不能切换到安卓模式。请只从可信目录启动。运行期间可在该窗口中多次执行任务，子进程继承权限。再次使用管理员入口会查找本次桌面会话中的已有窗口，不会向它转发任务。关闭管理员窗口后，下一次启动可能需要重新确认。程序不修改系统 UAC 设置，也不创建高权限计划任务。

## 只启动到标题页

在“设置 → 高清版启动方式”的第一排选择“官方启动器”“MuMu”或“SEVO”，再点右侧“只启动到标题页”区域的按钮。已有游戏时只读取当前画面。选中第二排的日常选项时，此按钮只接管已有游戏或已打开的官方启动器，不执行自定义快捷方式。

选中“MuMu”时，填写本机 `mumu-cli.exe` 完整路径和实例编号。点击“通过 MuMu 启动到标题页”时，助手优先复用游戏或官方启动器，两者都未打开才会调用指定实例的 `com.netease.yzs.hd` 入口。**这可能切换该实例的安卓前台。若其他会话正在使用它，请勿点击。** 仅切换选项、保存设置或测试连接都不会触发该入口。

使用官方启动器时，先通过官方入口打开它。可勾选“启动器使用前台鼠标”，这个选项也影响日常使用的官方启动器。使用前台模式时请暂停鼠标操作。如果 Windows 拒绝激活窗口，程序会尝试通过 UI Automation 请求焦点。仍被遮挡时，可以把启动器切到前台，等待助手自行点击。未核对到正确窗口和按钮时不会发送点击。

以下命令会打开独立的管理员窗口，在前台点击已打开的官方启动器并等待标题页。省略最后一个选项可改用后台方式。如果管理员窗口已经打开，请直接在窗口中使用按钮。重复传入启动请求时，程序只尝试显示已有窗口，返回 183。

~~~powershell
.\MaaSVWB.exe --windows-admin --start-game --launcher-foreground
.\tools\run_gui.ps1 -WindowsHd -Admin -StartGame -LauncherForeground
~~~

桌面程序的 `--start-game` 命令行入口固定使用已打开的官方启动器，忽略保存的 MuMu、SEVO 和日常启动配置。标题页检查需要连续两帧匹配才报告成功。登录、下载、需要重启或已在其他页面时会显示状态并停止。桌面端启动结果可在 `debug/windows/startup-*.log` 中查看。命令行需要等待完成并根据退出码判断结果时，可直接运行 `.\.venv\Scripts\python.exe tools\start_windows_hd.py --start-game --launcher-foreground`，它使用当前终端权限。

### SEVO 独立启动

1. 自行安装可信来源的 [SEVO](https://github.com/Ezer015/sevo/releases)。在 SEVO 中单独安装并更新高清版，确认它能启动游戏。官方启动器管理的安装目录可能只保留 `.o` 文件，SEVO 1.3.1 需要可运行的游戏 `.exe`，建议使用不同目录。
2. 退出 SEVO。在 MaaSVWB 的“设置 → 高清版启动方式”中选择“SEVO”，填写本机 `sevo.exe` 完整路径并保存。只填程序路径，无需附加参数、游戏路径或 MuMu 实例编号。
3. 点“通过 SEVO 启动到标题页”，或在“日常”中执行任务。没有可复用游戏时，助手调用一次 `sevo.exe --skip`，最多等待 90 秒查找受支持的 Unity 窗口。不会点击 SEVO、接管官方启动器或切换 MuMu。

开发环境也可单独启动到标题页。将示例路径换成本机实际路径。

~~~powershell
.\.venv\Scripts\python.exe tools\start_windows_hd.py --start-game --sevo "D:\Apps\SEVO\sevo.exe"
~~~

`--skip` 让 SEVO 直接请求启动游戏。若 SEVO 已在后台运行，再次打开可能只显示已有窗口。超时后请检查 SEVO 是否需要安装或更新游戏，完全退出 SEVO 后再试。MaaSVWB 不附带 SEVO，未接管其账号或更新流程。当前已离线核对 [1.3.1 发行包](https://github.com/Ezer015/sevo/releases/tag/1.3.1) 的启动参数，尚未实机验证窗口连接。

### 单独验证 UI Automation Invoke

游戏已关闭、官方启动器已打开时，可运行以下命令。它只允许调用一次与 OCR 位置匹配的“开始游戏”控件，禁止回退到窗口消息和前台鼠标。已运行的游戏也不会被算作启动成功。

~~~powershell
.\.venv\Scripts\python.exe tools\start_windows_hd.py --start-game --invoke-only
~~~

实测的网易 WPF 启动器把按钮绘制成图片 `imgBtnMain` 和文字 `lblBtnText`，两者都不提供 Invoke 接口。遇到这种情况，命令会报告控件数量并返回 3。其他版本可使用同一命令复查。

## 在设置里选择启动方式

下面是执行日常时各选项的行为。选定“已打开的游戏”或其他自动方式后，程序可能点击标题页进入已有会话。同一账号仍在其他客户端使用时请只测试连接。

| 启动方式 | 行为 |
| --- | --- |
| 官方启动器 | `launcher`。复用游戏或已经打开的官方启动器。 |
| MuMu | `mumu`。须明确提供 `mumu-cli.exe` 完整路径和实例号。只调用高清版入口，可能切换该实例的安卓前台。 |
| SEVO | `sevo`。指定 `sevo.exe` 完整路径，优先复用已运行的游戏，忽略官方启动器和前台鼠标设置。 |
| 只连接当前画面 | 默认。手动进入日常起点后执行，程序不处理启动器及标题页。 |
| 已打开的游戏 | `running`。允许处理标题页，不会打开外部程序。 |
| 本机入口 | `entry`。没有可复用的窗口时，打开用户指定且已验证可信的本机 `.lnk` 或 `.exe`。 |

请只使用能通过正常流程启动游戏的本机入口。已知的网易联运启动器不能直接双击启动时，指定其 exe 路径也无法补足授权。程序不会生成启动凭据、修改游戏文件或将失败的入口改为 MuMu。没有可用入口的电脑仍可连接已经打开的受支持游戏。

自动方式优先复用已有客户端。目前可接管的启动器为 `%ProgramFiles(x86)%\MuMuGamePartnership\Shadowverse\launcher.exe`。用户指定的其他入口也可以直接打开受支持的游戏窗口。程序只会操作已核对身份的启动器和游戏。

程序用 OCR 核对“开始游戏”，默认尝试 UI Automation 控件。没有可用控件时可用窗口消息。前台鼠标模式需单独勾选，窗口被遮挡时会停止。等待按钮期间如果启动器自行更新并更换窗口，程序会重新识别。若已发送操作但没有观察到游戏窗口，程序不会重复点击。

## 命令行运行日常

手动执行时，若未指定日常队列或预设，Windows 只执行 `login_rewards`，不会打开登录卡包或进入对局。离线回放采用同一默认范围。

下面的示例会进入游戏并执行“只查任务”。检查任务时也会进行页面导航。只需要截图请使用上方只读连接命令。

~~~powershell
.\.venv\Scripts\python.exe tools\run_android.py --platform windows --task daily --daily-tasks scan_missions --execute --windows-start launcher
~~~

也可将示例中的 `--windows-start launcher` 换成下列任一组参数。路径和实例号请替换为本机的值。

| 入口 | 参数 |
| --- | --- |
| SEVO | `--windows-start sevo --windows-entry "D:\Apps\SEVO\sevo.exe"` |
| MuMu | `--windows-start mumu --windows-entry "<mumu-cli.exe 完整路径>" --mumu-index <实例号>` |
| 本机快捷方式 | `--windows-start entry --windows-entry "D:\Games\高清版.lnk"` |

可选参数默认全部关闭。

- `--launcher-foreground` 仅为官方启动器启用前台鼠标，不适用于 SEVO。游戏内仍使用后台窗口消息。
- `--windows-restart` 允许在确认标题、更新重启正文和唯一的“好的”按钮连续两帧匹配时，确认一次重启。此操作也可能退出接管的已有游戏。程序先等旧窗口消失，再找新游戏。SEVO 方式仅在没有新游戏窗口时重新请求 SEVO 启动。其他方式可接管重新出现的官方启动器。不会为重启再切换 MuMu。
- `--windows-close` 仅在本次启动了游戏且所有日常任务都成功时请求游戏正常退出。复用已有游戏、结果不完整或用户停止时会保留游戏。不会强制结束进程。

下载或资源优化时只等待。执行日常遇到网络中断提示时，程序连续两帧核对标题、正文和唯一重连按钮，再尝试重连。启动阶段最多尝试两次。若出现登录、验证码、安全验证或未知弹窗，程序会停止或等待超时。请手动处理后重新连接。无人值守日常、断线弹窗、游戏内点击拖动和更新重启仍需实机验证。请先在有人值守时验证。

## 配置隔离

独立桌面配置 `MaaSVWB.exe --windows` 使用 `%APPDATA%\MaaSVWB\settings.windows.json`，启动时不刷新安卓设备。Windows 日常列表、运行记录与设备锁保存在 `%APPDATA%\MaaSVWB\windows`，与安卓端分开。两端共用任务定义和同一账号的领取、限次操作及对局记录。升级前请阅读[账号记录迁移与恢复](daily.md#账号记录迁移与恢复)。此功能不会创建计划任务，安卓日程不会自动迁移。
