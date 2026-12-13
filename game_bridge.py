"""Authenticated loopback calls shared by the MCP server and its local status check."""

import json
import os
from pathlib import Path
import urllib.error
import urllib.request

PROFILE = Path.home() / "AppData/LocalLow/Weather Factory/Cultist Simulator"
BRIDGE = f"http://127.0.0.1:{int(os.environ.get('CULTIST_MCP_BRIDGE_PORT', '18710'))}/game"


def game_call(payload: dict, *, timeout: float = 37) -> dict:
    profile = Path(os.environ.get("CULTIST_MCP_PROFILE", PROFILE))
    keyfile = profile / "mods/CultistMCP/bridge.key"
    if not keyfile.is_file():
        raise ValueError("找不到本机游戏桥接配置，请先运行 install.ps1。")
    request = urllib.request.Request(
        BRIDGE, data=json.dumps(payload, separators=(",", ":")).encode(),
        headers={"Authorization": "Bearer " + keyfile.read_text().strip(), "Content-Type": "application/json",
                 "X-Cultist-Notices": "1"},
    )
    # Loopback game traffic must never follow a redirect or pass through a system proxy.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"本机桥接返回 HTTP {exc.code}，请确认游戏配置。") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ConnectionRefusedError):
            raise ValueError("游戏桥接未监听，请启动密教模拟器并确认模组已加载。") from None
        raise ValueError("未收到游戏回执，请检查游戏连接。") from exc
    except (OSError, ValueError) as exc:
        raise ValueError("未收到游戏回执。请检查 Steam、游戏及模组状态，已提交的写操作用原 UUID 查询。") from exc
    if not isinstance(result, dict):
        raise ValueError("游戏桥接返回了无效的回执。")
    if result.get("ok") is False:
        raise ValueError(result.get("error", "游戏桥接拒绝了请求。"))
    return result
