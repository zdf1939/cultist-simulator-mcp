"""Player-facing MCP for the Windows edition of Cultist Simulator."""

import argparse
import asyncio
import hmac
import json
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID, NAMESPACE_URL, uuid5

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ImageContent, TextContent, ToolAnnotations
from pydantic import Field
from game_bridge import game_call
from notifications import present

ROOT = Path(__file__).resolve().parent
PORT = 18711
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
Revision = Annotated[str, Field(pattern=r"^[0-9A-F]{24}$")]
Target = Annotated[str, Field(pattern=r"^[ac]-?[0-9]+$")]
Slot = Annotated[str, Field(pattern=r"^s-?[0-9]+$")]


class GameMCP(FastMCP):
    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema["additionalProperties"] = False
        return tools

    async def call_tool(self, name, arguments):
        for tool in await self.list_tools():
            if tool.name == name and arguments.keys() - tool.inputSchema["properties"].keys():
                raise ValueError("包含此工具未定义的参数。")
        return await super().call_tool(name, arguments)


mcp = GameMCP(
    "密教模拟器",
    instructions="先 get_board。常规行动可用 act(play, target=行动编号, cards=[卡牌编号], revision=当前版本)；需要选择槽位时逐步放卡。"
    "get_board(details=true) 可一次查看卡面。收到 partial 时读 target_detail 的已放卡和空槽 eligible_cards，再决定下一步。"
    "留意新出现的限时行动和 timer_restarted，打开相应图标查看本阶段的提示。"
    "漫宿、翻页、传承、结局或弹窗用 view_screen 看游戏原画面，再用 interact 在这张画面上操作。"
    "写操作可省略 request_id，同一次重试保留原参数。推进时间会在可见变化或时限处暂停。"
    "get_achievements 查询成就和通知历史。牌桌及操作回执会携带尚未展示的原生解锁通知。",
    host="127.0.0.1", port=PORT, stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=[f"127.0.0.1:{PORT}"], allowed_origins=[]
    ),
)


async def call(op: str, **fields) -> dict:
    result = await asyncio.to_thread(game_call, {"op": op, **fields})
    if "_notice_feed" in result:
        return await asyncio.to_thread(present, result, ROOT / ".runtime" / "notifications.sqlite3",
                                      op == "achievements" and fields.get("view") == "history",
                                      fields.get("offset", 0), fields.get("limit", 20))
    return result


async def write(op: str, request_id: UUID | None, **fields) -> dict:
    intent = json.dumps([op, fields], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    rid = str(request_id or uuid5(NAMESPACE_URL, "cultist-mcp:" + intent))
    try:
        result = await call(op, request_id=rid, **fields)
    except ValueError as error:
        raise ValueError(f"{error} 请求编号 {rid}") from None
    return {**result, "request_id": rid}


@mcp.tool(annotations=READ)
async def get_board(details: bool = False) -> dict[str, Any]:
    """读场景、牌桌、行动种类 verb 和当前标题 name。details=true 同时读桌面卡牌说明、性相与已打开行动的槽位。倒计时单位为游戏秒。"""
    return await call("board", details=True) if details else await call("board")


@mcp.tool(annotations=READ)
async def inspect(target: Target) -> dict[str, Any]:
    """查看卡牌说明和性相，或已打开行动的可见槽位、性相图标 aspect_icons、可点开的小卡片 displayed_cards 与开始状态 can_start。拍卖品可在 displayed_cards 中查看。空输入槽的 eligible_cards 列出此刻能放入的桌面卡牌实例编号。"""
    return await call("inspect", target=target)


@mcp.tool(annotations=READ)
async def get_achievements(view: Literal["earned", "visible", "history"] = "earned",
                           offset: Annotated[int, Field(ge=0, le=1000000)] = 0,
                           limit: Annotated[int, Field(ge=1, le=100)] = 20) -> dict[str, Any]:
    """查看已获成就、可公开的成就，或按时间倒序查已观察到的原生解锁通知。历史查询不消耗待展示通知。"""
    return await call("achievements", view=view, offset=offset, limit=limit)


@mcp.tool(annotations=WRITE)
async def act(
    action: Literal["open", "close", "place", "withdraw", "start", "collect", "play", "new_game", "continue_game", "receipt"],
    request_id: UUID | None = None, revision: Revision | None = None,
    target: Target | None = None, slot: Slot | None = None,
    cards: Annotated[list[Target], Field(max_length=12)] | None = None,
    slots: Annotated[list[Slot | None], Field(max_length=12)] | None = None,
) -> dict[str, Any]:
    """open/close/start/collect 选择行动，place 选择卡牌和空槽，withdraw 取回槽内卡牌。主菜单空档可 new_game，有存档可 continue_game。
    play 选行动和要放的牌，依次放入唯一适配的空槽并启动。多个空槽可接同一张牌时，传和 cards 等长的 slots 指定槽编号，null 表示自动选择。也可给进行中的行动补牌。partial 会列出已完成步骤。collect 返回收取前的 result_page。
    漫宿选牌返场会出现 kind="return" 的窗口，可 collect 奖励。续局看到 Closed 时先 open，Empty 时可 close。
    receipt 只需要原请求 UUID。requested/in_transit 表示已受理，请读取牌桌核对结果。
    """
    if action == "receipt":
        if not request_id or any((revision, target, slot)) or cards is not None or slots is not None:
            raise ValueError("查询回执只需要原请求编号。")
        return await call("receipt", request_id=str(request_id))
    if not revision or (action in ("new_game", "continue_game")) != (target is None) or (action == "place") != (slot is not None):
        raise ValueError("请提供最新 revision 和此操作所需的目标或槽位。")
    if cards is not None and action != "play":
        raise ValueError("只有 play 使用 cards。")
    fields = {"revision": revision, "target": target, "slot": slot}
    if slots is not None:
        if action != "play" or not cards or len(slots) != len(cards):
            raise ValueError("slots 仅用于 play，并须与非空 cards 一一对应。")
        return await write("play_slots", request_id, cards=cards, slots=slots, **fields)
    if action == "play":
        fields["cards"] = cards or []
    return await write(action, request_id, **fields)


@mcp.tool(annotations=WRITE)
async def set_time(paused: bool, revision: Revision, request_id: UUID | None = None, speed: Literal["normal", "fast"] | None = None) -> dict[str, Any]:
    """按玩家的时间控制暂停或恢复当前牌桌。"""
    if paused and speed:
        raise ValueError("恢复游戏时可以选择速度。")
    return await write("time", request_id, paused=paused, revision=revision, speed=speed)


@mcp.tool(annotations=WRITE)
async def advance_until(seconds: Annotated[int, Field(ge=1, le=20)], revision: Revision, request_id: UUID | None = None,
                        speed: Literal["normal", "fast"] | None = None) -> dict[str, Any]:
    """恢复游戏，在可见牌桌变化、游戏自行停止或现实时间上限时交还控制。返回变化前后的可见对象及实际暂停状态。"""
    return await write("advance", request_id, seconds=seconds, revision=revision, speed=speed)


@mcp.tool(annotations=READ, structured_output=False)
async def view_screen() -> list[TextContent | ImageContent]:
    """查看游戏实际渲染的画面和可见控件。漫宿画面可用 map_card 和 map_gate 定位卡牌和门。坐标使用图像像素，左上角为原点。"""
    data = await call("screen")
    pixels = data.pop("jpeg")
    return [TextContent(type="text", text=json.dumps(data, ensure_ascii=False)),
            ImageContent(type="image", mimeType="image/jpeg", data=pixels)]


@mcp.tool(annotations=WRITE)
async def interact(
    frame: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], kind: Literal["click", "double_click", "hover", "drag", "scroll", "name"],
    control: Annotated[str, Field(pattern=r"^u[1-9][0-9]*$")] | None = None,
    x: int | None = None, y: int | None = None, to_x: int | None = None, to_y: int | None = None,
    steps: Annotated[int, Field(ge=-5, le=5)] | None = None, request_id: UUID | None = None,
    text: Annotated[str, Field(min_length=1, max_length=80)] | None = None,
    to_control: Annotated[str, Field(pattern=r"^u[1-9][0-9]*$")] | None = None,
) -> dict[str, Any]:
    """操作最近画面的控件编号或坐标，可点击、双击、悬停、滚动、拖放。拖放终点可用 to_control 或一对坐标。name 只在状态栏姓名框输入 text。"""
    if (x is None) != (y is None) or (control is None) == (x is None):
        raise ValueError("请选择一个控件编号或一对画面坐标。")
    destinations = int(to_control is not None) + int(to_x is not None)
    if (to_x is None) != (to_y is None) or destinations != int(kind == "drag"):
        raise ValueError("拖放需要一个目标控件编号或一对目标坐标。")
    if (kind == "scroll") != (steps is not None) or steps == 0:
        raise ValueError("滚动时需要非零步数。")
    if (kind == "name") != (text is not None) or text is not None and (not text.strip() or not text.isprintable()):
        raise ValueError("仅角色姓名框可输入单行姓名。")
    return await write("gesture", request_id, frame=frame, kind=kind, control=control, x=x, y=y, to_x=to_x, to_y=to_y, steps=steps, text=text, to_control=to_control)


class LocalBearer:
    def __init__(self, app, key: str):
        self.app = app
        self.header = ("Bearer " + key).encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            values = [v for k, v in scope["headers"] if k == b"authorization"]
            if len(values) != 1 or not hmac.compare_digest(values[0], self.header):
                await send({"type": "http.response.start", "status": 401, "headers": [(b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="serve authenticated Streamable HTTP on loopback")
    if parser.parse_args().http:
        key = (ROOT / ".runtime" / "mcp.key").read_text().strip()
        if len(key) != 64:
            raise SystemExit("Invalid local MCP configuration.")
        uvicorn.run(LocalBearer(mcp.streamable_http_app(), key), host="127.0.0.1", port=PORT, access_log=False)
    else:
        mcp.run(transport="stdio")
