# Cultist Simulator MCP

[简体中文](README.zh-CN.md) · [MIT](LICENSE) · Windows · Steam · v0.4.6

Connect an MCP client to a running game of **Cultist Simulator**. Read the visible tabletop, place cards into slots, run the clock to the next change and inspect the outcome. For scenes such as the Mansus, the client can work from a fresh frame and the controls under the pointer.

Try asking your agent:

> Read the visible cards and timers. Tell me which action will finish first. Wait for my approval before advancing time.

The bridge supports **eight tools**. It runs inside the game using a local C# mod. The Python server supports stdio and authenticated loopback HTTP. A hosted service is optional.

## Install

You need the Windows Steam game, Python 3.13 or 3.14 on PATH, Windows PowerShell and the .NET Framework C# compiler. Launch the game once, quit and wait for Steam Cloud to finish. Back up your saves before installing mods.

**Read the [developer's GHIRBI notice](https://weatherfactory.biz/ghirbi-the-gatekeeper/) first.** The installer enables DLL mods, which can run native code on your computer. Review existing mods before continuing. This connector can affect your real game, saves and achievements.

1. Download or clone the repository and open PowerShell in its root.
2. Review [install.ps1](install.ps1), then run the command below. The installer compiles against your installed game, creates a local Python environment, enables GHIRBI and CultistMCP in the player's mod list, and creates separate local credentials. It checks for GHIRBI in the Workshop and local mods before downloading a pinned archive if needed.
3. Sign in to Steam and run **[start-cultist-mcp.cmd](start-cultist-mcp.cmd)**. Use this launcher each time you change Steam accounts.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

If detection fails, append `-GameDir "D:\SteamLibrary\steamapps\common\Cultist Simulator"` using your actual game directory.

## Connect a client

For an MCP client that launches a stdio process, replace both paths in this example with absolute paths to your checkout. Keep the game running.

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

The default launcher runs the local services and game. It only starts a remote tunnel if you explicitly configure one. The game bridge uses loopback port 18710 and HTTP MCP uses 18711. Use `service.py status` to distinguish service readiness from a live game.

## A first session

| Tool | When to use it |
| --- | --- |
| `get_board` | Start here. Use `details=true` for visible cards, actions and the current revision. |
| `inspect` | Inspect a card or the visible slots of an open action. |
| `act` | Play cards, move them between slots, collect results or check an earlier request. |
| `set_time` | Control the clock. Check the returned pause state. |
| `advance_until` | Advance for a bounded interval and stop on a visible change. |
| `view_screen` | Get a fresh frame and controls for a popup, legacy choice, ending or the Mansus. |
| `interact` | Click, scroll or drag using that frame. |
| `get_achievements` | Read earned achievements and delivery history. |

Use identifiers from the latest board. A partial play can leave cards in slots. Check the reported placements and eligible cards before acting again. If a reply is lost, query the original request ID. Avoid repeating a move with a new ID.

The clock can keep running during input locks. The bridge retries pausing the same table for up to two seconds. If the reply says `pause_unconfirmed`, inspect the game immediately. A new scene may need your attention.

## Steam accounts and local data

Close the game and finish cloud sync before switching accounts. The launcher checks the signed-in account and Steam's local sync records before Unity starts. It can move local achievements and backup files between account folders. The main save remains under Steam's control. If verification fails, inspect Steam Cloud and retry after syncing. Launching directly from Steam skips these checks.

Keep the **Cultist MCP Profiles** folder beside the game's save directory. It may hold the only copy of another account's local data. Do not share it, your saves, `.runtime`, screenshots or `bridge.key`. Use a trusted MCP client and consider what game content its model provider will receive.

## Maintenance

```powershell
.\.runtime\venv\Scripts\python.exe .\service.py status
.\.runtime\venv\Scripts\python.exe .\service.py stop
.\.runtime\venv\Scripts\python.exe -m unittest discover -s tests -v
```

Stopping the service leaves the game open. To remove the mod, disable CultistMCP in the game's mod manager, exit the game and remove only its own mod folder. Keep shared GHIRBI if other mods need it. Preserve profile backups. For optional remote access, see [connection notes](CONNECTION.md).

## Credits

An independent community connector. You supply the game. The [MIT license](LICENSE) covers the connector code. See [NOTICE](NOTICE.md) for references and third-party components.
