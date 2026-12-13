# 密教模拟器 MCP

[English](README.md) · Windows Steam · 0.4.6 · [MIT](LICENSE)

让 MCP 客户端观察玩家可见的牌桌、选择卡牌、推进行动，在局面变化时尝试暂停。遇到漫宿、传承选择和弹窗时，模型可以从当前画面识别可操作目标。

你可以先试一句：

> 读一下现在的牌桌和倒计时，告诉我哪项行动会最先结束，先不要操作。

## 安装和启动

准备 Windows、Python 3.13 或 3.14、.NET Framework C# 编译器和 Steam 版游戏。先运行一次游戏，退出并等待云同步，备份存档。安装会启用 DLL 模组，模组可在本机执行代码，请先检查其他模组，并阅读 [Weather Factory 的 GHIRBI 说明](https://weatherfactory.biz/ghirbi-the-gatekeeper/)。

在本仓库根目录打开 PowerShell，运行以下命令。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

安装器使用本机游戏程序集编译模组，安装 Python 依赖，在玩家模组目录启用官方 GHIRBI 和 CultistMCP，同时保留已有模组顺序。支持用 `-GameDir` 指定 Steam 游戏目录。游戏重启后加载模组。

登录 Steam，双击 [start-cultist-mcp.cmd](start-cultist-mcp.cmd)。默认只启用本机连接。桥接和 HTTP 服务分别使用回环端口 18710、18711。操作会影响当前账号的真实存档和成就。画面与文本可能会发送给你选择的模型服务。


## 客户端连接

下面是支持 stdio 的 MCP 客户端配置示例。把路径换成你的实际安装目录，并保留 JSON 中的双反斜杠。远程接入是可选功能，详见[连接说明](CONNECTION.md)。

```json
{
  "mcpServers": {
    "cultist-simulator": {
      "command": "C:\\Games\\cultist-simulator-mcp\\.runtime\\venv\\Scripts\\python.exe",
      "args": ["C:\\Games\\cultist-simulator-mcp\\server.py"]
    }
  }
}
```

### 共享电脑切换 Steam 账号

先退出游戏，等 Steam 云同步结束，切到目标账号后双击 [start-cultist-mcp.cmd](start-cultist-mcp.cmd) 或运行 `service.py play`。启动器会确认 Steam 进程和登录账号，在打开游戏前按账号切换本地的 `achievements.json` 和 `Backups/*.json`，然后交给 Steam 启动游戏。主存档、重开记录和配置仍由 Steam 管理。登录未完成、切换途中换号或档案有冲突时会停止启动。

首次运行会按相对路径和文件摘要核对本机 Steam 同步记录。若多个账号已经同步过同一文件，各自保留一份，以后的改动分开保存。无法确认归属的旧文件会存放在游戏存档目录旁的 `Cultist MCP Profiles/unassigned`。请保留整个 `Cultist MCP Profiles` 目录，其中可能有其他账号在本机唯一的备份。切换中断后，确认游戏已关闭、同步已结束，再从同一入口重试。

Steam 换号后可能先替换主档和备份，却留下另一个账号的成就文件。启动检查会核对主档、重开记录、配置、备份与成就的同步记录。标记不一致时会尝试打开 Steam 游戏详情等待同步。能确认归属的残留文件会分开放置，已重复的原件保留在 `duplicate-*` 目录。必要时只从当前账号已核验的 Steam 本地缓存复制成就文件。检查不改动 Steam 的 userdata 目录。遇到同步未完成或不同版本冲突时，请先检查云状态，勿手动合并成就文件。

游戏可能在模组加载前把本地成就提交给 Steam。直接从 Steam 库或游戏程序启动会绕过保护。游戏已经运行时，一键入口只连接现有进程。`start`、`status` 和成就查询均不会切换文件。启动器不会撤销已获得的成就，也不会清理已同步的云端备份。

## 游玩

| 工具 | 用法 |
| --- | --- |
| `get_board` | 读取场景、暂停状态、可见卡牌、行动、倒计时和当前 `revision`。行动的 `verb` 表示种类，`name` 对应当前标题。传入 `details=true` 可一次读到桌面卡牌的说明和性相，以及已打开行动的说明和槽位。 |
| `get_achievements` | 默认查看已获得的成就。`view="visible"` 查看可公开的条目，`view="history"` 查看近期观察到的成就弹窗。三个视图均支持 `offset` 和 `limit`。 |
| `inspect` | 按实例编号读取卡牌说明和性相，或查看已打开行动的槽位、要求及其中的牌。`aspect_icons` 对应窗口中已显示的性相图标，包括名称、数量及点击说明。`can_start` 表示此刻能否开始。空输入槽的 `eligible_cards` 列出当前可放入的桌面卡牌编号。 |
| `act` | 常用 `play` 接受一个行动和按顺序选择的桌面卡牌，自动打开、放入唯一适配的槽位并尝试开始。对进行中的行动也可用 `play` 给新出现的槽位补牌。也可以逐步 `open`、`close`、`place`、`withdraw`、`start`。对已完成的行动可直接 `collect`。主菜单按 `menu_actions` 选择新局或续局。 |
| `set_time` | 暂停或恢复牌桌。恢复时可选游戏自带的普通或快进速度。 |
| `advance_until` | 在可见变化、场景切换或 1–20 秒的现实时间上限交还控制。返回变化、实际暂停状态和新牌桌。可指定原生快进。 |
| `view_screen` | 读取游戏实际渲染的画面、尺寸和当前可点击的控件编号。适用于漫宿、行动笔记、传承选择、结局及弹窗。 |
| `interact` | 使用刚观察的画面编号，按控件编号或图像坐标点击、双击、悬停、滚动、拖放。坐标以图片左上角为原点。在状态栏的姓名框可用 `name` 输入角色名字。 |

通常只需读一次牌桌，选择行动编号及卡牌编号，调用 `act(action="play", target=行动编号, cards=[卡牌编号], revision=牌桌版本)`。出现 `partial` 时，先看回执中已放的牌和当前空槽。若多个空槽都可接受同一张牌，可以在下一次 `play` 中传入与 `cards` 等长的 `slots`，按顺序指定各牌的槽位编号。`null` 表示为该牌选择唯一适配的空槽。推进时间后可从回执直接选下一步。行动结束时调用 `collect`。推进期间约每 0.15 秒检查一次可见变化，正常倒计时递减不会反复打断游玩。

从 0.4.6 起，`advance_until` 和 `set_time(paused=true)` 遇到牌桌暂时锁定输入、时钟仍在运行时，会在原牌桌上额外等待最多 2 秒，解锁后立即尝试暂停。等待期间不会把暂时隐藏的牌当作已移除。以回执的 `paused` 为准，只有 `true` 表示已确认暂停。若收到 `phase="pause_unconfirmed"`，时间可能仍在推进，请重读牌桌或按 `next_input` 查看画面。切换场景或牌桌后不会代为暂停新场景。

只有请求暂停时，才允许使用同一牌桌、上次写操作之后最近记录的 32 个不同版本之一。恢复、推进时间和出牌仍须提供最新版本。

同名牌可能分属几个桌面实例，翻译后的书也可能沿用原书名。组合行动时请查看当前卡面，按各实例的 `count` 选择编号。卡堆的 `aspects` 是整堆合计。`unit_aspects` 给出从该堆放入一张牌时的性相数值。一次行动也可能在桌面产生新的限时图标。推进回执中出现新行动，或已有行动的 `timer_restarted` 为真时，可对该编号调用 `open` 查看当前阶段的说明和可补的牌。直接收取时，回执的 `result_page` 保留收取前游戏窗口展示的文字和卡牌。

写操作使用最近一次的 `revision` 或画面编号。客户端可省略 UUID，相同参数的同一次重试使用相同回执编号。也可以指定 UUID，并通过 `act(action="receipt", request_id=原编号)` 查询。`requested` 和 `in_transit` 表示动作已受理，`input_sent` 表示游戏已收到指针操作。切换场景有动画，以后续牌桌或画面为准。

模组保留最近 128 个写请求的完整回执，再往前的 4096 个请求仅保留编号以拒绝重复执行。回执过期或游戏进程重启后，查询会返回 `unknown`。此时先重新读取牌桌或画面，核对实际结果后再决定下一步。

打开行动后，结构化说明对应玩家当前翻到的笔记。游戏盖住的卡、未翻开的选择和未出现的剧情通过游戏原生界面处理。漫宿打开时会锁住底层桌面；先看画面，决定点击哪一张，再看结果。游戏画面只取自游戏进程，指针操作限制在该画面内。

从漫宿带回的牌在单独的归来窗口。找到 `kind="return"` 的行动，对 `collectable=true` 的窗口调用 `collect`，即可将牌放回桌面。如果是续局，先对状态为 `Closed` 的归来窗口调用 `open`。读到 `Empty` 时可用 `close` 收起窗口。

在漫宿画面中，`map_card` 和 `map_gate` 标出当前能用指针碰到的卡牌和门。对照图像选牌后，重新看一帧，用 `interact(kind="drag", control=卡牌控件, to_control=门控件, frame=当前帧)` 即可拖回。卡背仅显示位置。

行动窗口底部的小卡片可在 `displayed_cards` 中查看。拍卖时从这里读取正在竞拍的书名、说明和性相，再决定是否跟价。这些卡片对应可点开查看的图标。没有原文名称的输入位置显示为“输入槽”。

看图时让游戏窗口保持展开。最小化、启动或转场可能产生纯色帧，连接器会提示重读。画面变化后，重新观察再操作。0.4 共八个工具，刷新客户端后可在 `get_board` 的参数中看到 `details`。

### 成就和解锁通知

`get_achievements()` 返回已获成就的本地化名称与说明。接入 Steam 后，平台确认的条目标为 `steam_confirmed`。本地条目标为 `game_cache`。平台查询失败时单独计数，已在游戏中取得的记录注明缓存来源。隐藏且未获得的成就只参与计数；默认查询不会列出未来成就的目标。成就查询不会触发解锁、校准平台记录或改写游戏进度。

游戏显示成就弹窗后，后续的牌桌、成就查询或含牌桌的操作回执每次带回最多三条未展示通知。`native_notification` 对应实际弹窗；若游玩中已观察到获得状态发生变化、九秒内仍无对应弹窗，则以 `observed_unlock` 提示一次。启动时已有的成就不产生新通知。`notification_delivery.pending` 给出剩余条数。

通知历史储存在组件私有 SQLite 数据库，以本机游戏档案、Steam 登录身份和游戏进程区分重复事件。查询历史按新到旧分页，也可找回上次响应丢失时已记录的提示。查看卡牌、查看游戏画面及内部轮询均不消耗提示。客户端离线期间，本次游戏进程最多暂存最近 64 条观察到的提示；游戏结束前尚未归档的提示可能丢失。通知随工具响应返回。

若 `notification_delivery.status` 为 `storage_unavailable`，历史查询会对游戏进程当前暂存的通知按新到旧分页，`total_matching` 是这部分通知的总数。数据库恢复前，随牌桌返回的提示可能重复。

## 停止和验证

```powershell
.\.runtime\venv\Scripts\python.exe .\service.py status
.\.runtime\venv\Scripts\python.exe .\service.py stop
.\.runtime\venv\Scripts\python.exe -m unittest discover -s tests -v
```

停止服务后游戏仍会运行。卸载时先在游戏内停用 CultistMCP，退出游戏，移除该模组目录。保留其他模组依赖的 GHIRBI 和账号隔离目录。不要上传存档、档案备份、密钥或本机运行目录。

本项目是独立的社区连接器，第三方组件和参考项目见 [NOTICE](NOTICE.md)。
