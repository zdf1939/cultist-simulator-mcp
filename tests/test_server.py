import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
import service


class Contracts(unittest.IsolatedAsyncioTestCase):
    def test_native_receipts_release_old_results_and_guard_recent_ids(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        source = ROOT / "mod/ReceiptCache.cs"
        with tempfile.TemporaryDirectory() as directory:
            check = Path(directory) / "Receipts.cs"
            check.write_text("""
using System;
class Check {
    static void Main() {
        var cache = new ReceiptCache<object>();
        var ids = new Guid[20000];
        object newest = null;
        for (int i = 0; i < ids.Length; i++) {
            ids[i] = Guid.NewGuid();
            newest = new object();
            cache.Add(ids[i], newest);
        }
        int first = ids.Length - ReceiptCache<object>.FullLimit;
        for (int i = 0; i < ids.Length; i++)
            if ((cache.Find(ids[i]) != null) != (i >= first))
                throw new Exception("Unexpected receipt retention");
        foreach (int i in new[] {first - 1, first - ReceiptCache<object>.ExpiredLimit, ids.Length - 1}) {
            try { cache.Add(ids[i], new object()); }
            catch (InvalidOperationException) { continue; }
            throw new Exception("Duplicate request accepted");
        }
        if (cache.Find(ids[ids.Length - 1]) != newest) throw new Exception("Receipt overwritten");
        cache.Add(ids[first - ReceiptCache<object>.ExpiredLimit - 1], new object());
        if (cache.Find(ids[first]) != null) throw new Exception("Eviction stopped");
    }
}
""", encoding="utf-8")
            exe = check.with_suffix(".exe")
            subprocess.run([str(compiler), "/nologo", "/out:" + str(exe), str(source), str(check)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_game_status_checks_the_bridge_independently_of_service_readiness(self):
        with patch.object(service, "game_call", side_effect=ValueError("offline")) as probe:
            self.assertFalse(service.game_status()["game_ready"])
            probe.assert_called_once_with({"op": "board"}, timeout=2)
        board = {"scene": "S3Menu", "bridge_version": "test", "_notice_feed": {"entries": []}}
        with patch.object(service, "game_call", return_value=board):
            self.assertEqual(service.game_status(), {
                "game_ready": True, "game_scene": "S3Menu", "bridge_version": "test"
            })
            board["scene"] = "S4Tabletop"
            board["overlay"] = "otherworld"
            self.assertTrue(service.game_status()["game_ready"])
            board["overlay"] = "restricted"
            self.assertFalse(service.game_status()["game_ready"])

    async def test_stdio_discovery_and_invalid_requests_without_game(self):
        with tempfile.TemporaryDirectory() as profile:
            params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")],
                                          env={"CULTIST_MCP_PROFILE": profile, "PYTHONUTF8": "1"})
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                self.assertEqual({t.name for t in tools}, {"get_board", "inspect", "act", "set_time", "advance_until", "view_screen", "interact", "get_achievements"})
                self.assertTrue(all(t.inputSchema["additionalProperties"] is False for t in tools))
                self.assertEqual({t.name for t in tools if t.outputSchema is None}, {"view_screen"})
                self.assertTrue(next(t for t in tools if t.name == "view_screen").annotations.readOnlyHint)
                self.assertTrue(next(t for t in tools if t.name == "inspect").annotations.readOnlyHint)
                invalid = await session.call_tool("get_board", {"hidden": True})
                self.assertTrue(invalid.isError)
                self.assertIn("未定义", invalid.content[0].text)
                for name, args in [
                    ("advance_until", {"seconds": 21, "revision": "A" * 24, "request_id": str(uuid4())}),
                    ("act", {"action": "force_recipe", "request_id": str(uuid4())}),
                    ("act", {"action": "place", "target": "c1", "revision": "A" * 24, "request_id": str(uuid4())}),
                    ("act", {"action": "play", "target": "a1", "cards": ["unknown"], "revision": "A" * 24}),
                    ("interact", {"frame": "0" * 32, "kind": "drag", "x": 10, "y": 20}),
                    ("interact", {"frame": "0" * 32, "kind": "click", "control":"u1", "x":1,"y":2}),
                    ("interact", {"frame": "0" * 32, "kind": "scroll", "control":"u1", "steps":0}),
                    ("interact", {"frame": "0" * 32, "kind": "name", "control":"u1", "text":"A\nB"}),
                    ("get_board", {}),
                ]:
                    self.assertTrue((await session.call_tool(name, args)).isError)

    async def test_board_details_opt_in_preserves_default_request(self):
        snapshot = {"revision": "A" * 24, "cards": [], "actions": []}
        with patch.object(server, "game_call", return_value=snapshot) as game:
            self.assertEqual(await server.get_board(), snapshot)
            game.assert_called_once_with({"op": "board"})
            self.assertEqual(await server.get_board(details=True), snapshot)
            game.assert_called_with({"op": "board", "details": True})

    async def test_receipt_never_dispatches_the_original_write(self):
        request = uuid4()
        with patch.object(server, "game_call", return_value={"phase": "unknown"}) as game:
            self.assertEqual(await server.act("receipt", request), {"phase": "unknown"})
            game.assert_called_once_with({"op": "receipt", "request_id": str(request)})

    async def test_play_slot_selection_preserves_card_order_and_checks_lengths(self):
        with patch.object(server, "game_call", return_value={"phase": "completed"}) as game:
            await server.act("play", revision="A"*24, target="a1", cards=["c2","c3"], slots=[None,"s5"])
            intent = game.call_args.args[0]
            self.assertEqual((intent["op"], intent["cards"], intent["slots"]), ("play_slots", ["c2","c3"], [None,"s5"]))
            for action, cards, slots in [("play", ["c2"], []), ("start", None, []), ("receipt", None, ["s5"])]:
                with self.assertRaises(ValueError):
                    await server.act(action, revision="A"*24, target="a1", cards=cards, slots=slots)
            self.assertEqual(game.call_count, 1)

    async def test_retry_uses_same_id_for_same_observed_intent(self):
        with patch.object(server, "game_call", return_value={"phase": "completed"}) as game:
            first = await server.act("play", revision="A"*24, target="a1", cards=["c2"])
            retry = await server.act("play", revision="A"*24, target="a1", cards=["c2"])
            next_turn = await server.act("play", revision="B"*24, target="a1", cards=["c2"])
            self.assertEqual(first["request_id"], retry["request_id"])
            self.assertNotEqual(first["request_id"], next_turn["request_id"])
            self.assertEqual(game.call_args_list[0], game.call_args_list[1])

    async def test_screen_returns_mcp_image_separate_from_metadata(self):
        with patch.object(server, "game_call", return_value={"jpeg": "/9j/", "controls": [], "width": 800}):
            result = await server.view_screen()
            self.assertEqual([item.type for item in result], ["text", "image"])
            self.assertNotIn("jpeg", result[0].text)
            self.assertEqual(result[1].mimeType, "image/jpeg")
            self.assertEqual(result[1].data, "/9j/")

    async def test_drag_by_visible_controls_or_coordinates(self):
        with patch.object(server, "game_call", return_value={"phase": "input_sent"}) as game:
            await server.interact("a"*32, "drag", control="u1", to_control="u2")
            self.assertEqual(game.call_args.args[0]["to_control"], "u2")
            await server.interact("a"*32, "drag", x=10, y=20, to_x=30, to_y=40)
            self.assertEqual(game.call_args.args[0]["to_y"], 40)
            for extras in ({"to_control": "u2", "to_x": 30, "to_y": 40}, {"to_x": 30}, {}):
                with self.assertRaises(ValueError):
                    await server.interact("a"*32, "drag", control="u1", **extras)
            self.assertEqual(game.call_count, 2)

    async def test_reject_extra_card_or_name_without_sending_input(self):
        with patch.object(server, "game_call") as game:
            with self.assertRaises(ValueError):
                await server.act("start", revision="A" * 24, target="a1", cards=["c2"])
            with self.assertRaises(ValueError):
                await server.interact("a" * 32, "click", control="u1", text="姓名")
            with self.assertRaises(ValueError):
                await server.set_time(True, "A" * 24, speed="fast")
            game.assert_not_called()

    async def test_failed_write_includes_the_id_for_receipt(self):
        with patch.object(server, "game_call", side_effect=ValueError("未收到回执")) as game:
            with self.assertRaises(ValueError) as error:
                await server.act("collect", target="a1", revision="A" * 24)
            self.assertIn(game.call_args.args[0]["request_id"], str(error.exception))
            self.assertEqual(game.call_count, 1)

    async def test_http_auth_origin_and_negotiation(self):
        app = server.mcp.streamable_http_app()
        wrapped = server.LocalBearer(app, "test-key")
        headers = {"Authorization": "Bearer test-key", "Accept": "application/json, text/event-stream"}
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
                "capabilities": {}, "clientInfo": {"name": "contract", "version": "1"}}}
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=wrapped), base_url=f"http://127.0.0.1:{server.PORT}") as client:
            self.assertEqual((await client.post("/mcp", json=init)).status_code, 401)
            self.assertEqual((await client.post("/mcp", json=init, headers=dict(headers, Origin="https://unrelated.invalid"))).status_code, 403)
            self.assertEqual((await client.post("/mcp", json=init, headers=dict(headers, Host="unrelated.invalid"))).status_code, 421)
            good = await client.post("/mcp", json=init, headers=headers)
            self.assertEqual(good.status_code, 200)
            self.assertIn("protocolVersion", good.json()["result"])
            bad_media = await client.post("/mcp", content="{}", headers=dict(headers, **{"Content-Type": "text/plain"}))
            self.assertEqual(bad_media.status_code, 400)
            notice = await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers)
            self.assertEqual(notice.status_code, 202)
            get = await client.get("/mcp", headers=dict(headers, Accept="application/json"))
            self.assertIn(get.status_code, (405, 406))
