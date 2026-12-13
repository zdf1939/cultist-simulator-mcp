"""Start, stop or check this component's local HTTP service and Secure MCP Tunnel."""

import argparse
import getpass
import hashlib
import io
import json
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request
import winreg
import zipfile

import psutil

from game_bridge import PROFILE, game_call
from profile_guard import ProfileError, has_cloud_data, needs_sync, prepare_profile, verify_cloud

BASE = Path(__file__).resolve().parent
PRIVATE = BASE / ".runtime"
EXE = PRIVATE / "tunnel-client.exe"
IDENTITY = PRIVATE / "tunnel-identity"
URL = "http://127.0.0.1:18711/mcp"
ASSET = "tunnel-client-v0.0.10-windows-amd64.zip"
SHA = "5e64a056f1d96786da0a6f8db1da5f5f4a03fd19a90d951a25cf2ca8d9093d00"
EXE_SHA = "d893d8127eee35070d265c1be29bfe008f8d9fcb476e7febf56c8fdc6c0615c8"
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def install_client():
    if not EXE.exists():
        url = f"https://github.com/openai/tunnel-client/releases/download/v0.0.10/{ASSET}"
        with urllib.request.urlopen(url, timeout=45) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SHA:
            raise ValueError("Official Tunnel archive checksum differs.")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member, = [p for p in archive.namelist() if Path(p).name == EXE.name]
            binary = archive.read(member)
        if hashlib.sha256(binary).hexdigest() != EXE_SHA:
            raise ValueError("Tunnel binary checksum differs.")
        temp = EXE.with_suffix(".tmp")
        temp.write_bytes(binary)
        temp.replace(EXE)
    if hashlib.sha256(EXE.read_bytes()).hexdigest() != EXE_SHA:
        raise ValueError("Unexpected existing Tunnel binary.")


def process_for(name):
    record = PRIVATE / f"{name}.json"
    try:
        info = json.loads(record.read_text())
        p = psutil.Process(info["pid"])
        expected = EXE if name == "tunnel" else Path(sys.executable)
        marker = str(PRIVATE / "health.url") if name == "tunnel" else str(BASE / "server.py")
        if p.create_time() == info["created"] and Path(p.exe()) == expected and marker in p.cmdline():
            return p
    except (FileNotFoundError, psutil.NoSuchProcess):
        pass
    return None


def spawn(name, command, env):
    # No bearer credentials or control-plane output are captured in logs.
    process = subprocess.Popen(command, cwd=BASE, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    info = {"pid": process.pid, "created": psutil.Process(process.pid).create_time()}
    record = PRIVATE / f"{name}.json"
    temp = record.with_suffix(".tmp")
    temp.write_text(json.dumps(info))
    temp.replace(record)


def ready(name):
    try:
        if name == "tunnel":
            url = (PRIVATE / "health.url").read_text().strip().rstrip("/")
            if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", url):
                return False
            with LOCAL.open(url + "/readyz", timeout=1) as response:
                text = response.read(2048).decode().strip()
            return text.lower() == "ready" or json.loads(text).get("ready") is True
        key = (PRIVATE / "mcp.key").read_text().strip()
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
        req = urllib.request.Request(URL, data=body, headers={"Authorization": "Bearer " + key,
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        with LOCAL.open(req, timeout=2) as response:
            return {t["name"] for t in json.load(response)["result"]["tools"]} == {
                "get_board", "inspect", "act", "set_time", "advance_until", "view_screen", "interact", "get_achievements"}
    except (OSError, ValueError, KeyError):
        return False


def start(name):
    if not process_for(name):
        env = os.environ.copy()
        if name == "server":
            env.pop("CONTROL_PLANE_API_KEY", None)
            command = [sys.executable, str(BASE / "server.py"), "--http"]
        else:
            install_client()
            identity = IDENTITY.read_text().strip()
            if not re.fullmatch("tunnel_[A-Za-z0-9]{32}", identity):
                raise ValueError("Invalid private Tunnel configuration.")
            if not env.get("CONTROL_PLANE_API_KEY"):
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as registry:
                    env["CONTROL_PLANE_API_KEY"] = winreg.QueryValueEx(registry, "CONTROL_PLANE_API_KEY")[0]
            env["CONTROL_PLANE_TUNNEL_ID"] = identity
            header = PRIVATE / "local-auth.header"
            header.write_text("Bearer " + (PRIVATE / "mcp.key").read_text().strip(), encoding="ascii")
            auth = "Authorization:file:" + header.as_posix()
            (PRIVATE / "health.url").write_text("")
            command = [str(EXE), "run", "--mcp.server-url", URL, "--mcp.extra-headers", auth,
                       "--mcp.discovery-extra-headers", auth, "--health.listen-addr", "127.0.0.1:0",
                       "--health.url-file", str(PRIVATE / "health.url"), "--log.level", "error"]
            proxy = urllib.request.getproxies().get("https")
            if proxy:
                env["CULTIST_TUNNEL_PROXY"] = proxy
                command += ["--control-plane.http-proxy", "env:CULTIST_TUNNEL_PROXY"]
        spawn(name, command, env)
    for _ in range(60):
        if process_for(name) is None:
            raise RuntimeError(f"{name} exited before readiness.")
        if ready(name):
            return
        time.sleep(0.5)
    raise RuntimeError(f"{name} is running but has not reported ready.")


def game_status():
    # Check the Unity thread without delivering pending achievement notifications.
    try:
        board = game_call({"op": "board"}, timeout=2)
    except (OSError, ValueError):
        board = {}
    scene = board.get("scene")
    usable = scene in ("S3Menu", "S4Tabletop", "S5GameOver", "S6NewGame")
    return {"game_ready": usable and board.get("overlay") != "restricted",
            "game_scene": scene, "bridge_version": board.get("bridge_version")}


def game_processes(exe):
    return [p.info for p in psutil.process_iter(["name", "exe"]) if p.info["name"] and
            p.info["name"].casefold() == exe.name]


def steam_session(steam):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as registry:
            pid = winreg.QueryValueEx(registry, "pid")[0]
            account = winreg.QueryValueEx(registry, "ActiveUser")[0]
        if 0 < account < 0xffffffff and pid and Path(psutil.Process(pid).exe()) == steam:
            return pid, account
    except (OSError, psutil.Error):
        pass
    return None


def wait_for_login(steam):
    if not any((p.info["name"] or "").casefold() == "steam.exe" for p in psutil.process_iter(["name"])):
        # Launching the game at this point could import the last user's unlocks
        # before the mod or even the main menu is loaded.
        subprocess.Popen([str(steam)], creationflags=subprocess.CREATE_NO_WINDOW)
    previous = None
    for _ in range(90):
        session = steam_session(steam)
        if session and session == previous:
            return session
        previous = session
        time.sleep(0.5)
    raise ProfileError("未确认 Steam 登录账号，请先登录并等待同步完成，再重新启动。")


def check_idle(exe, steam, session):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\Apps\718670") as registry:
        busy = any(winreg.QueryValueEx(registry, name)[0] for name in ("Running", "Updating"))
    if busy or game_processes(exe) or steam_session(steam) != session:
        raise ProfileError("正在切换账号、启动或更新游戏，请等待游戏退出并完成 Steam 同步后重试。")


def start_steam_game(exe):
    # Steam's app launch always uses the official profile. A bridge override
    # selects an independent test instance and must never start the real game.
    if Path(os.environ.get("CULTIST_MCP_PROFILE", PROFILE)) != PROFILE:
        raise ProfileError("当前连接指向独立档案，请先启动对应的游戏副本。已取消正式 Steam 游戏启动。")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as registry:
            steam = Path(winreg.QueryValueEx(registry, "SteamPath")[0]) / "steam.exe"
        session = wait_for_login(steam)
        check_idle(exe, steam, session)
        cloud = has_cloud_data(PROFILE, steam.parent, session[1])
        if cloud:
            if needs_sync(PROFILE, session[1]):
                subprocess.Popen([str(steam), "steam://nav/games/details/718670"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
                for _ in range(30):
                    time.sleep(1)
                    if not needs_sync(PROFILE, session[1]):
                        break
                check_idle(exe, steam, session)
            verify_cloud(PROFILE, steam.parent, session[1])
        prepare_profile(PROFILE, steam.parent, session[1])
        if cloud:
            verify_cloud(PROFILE, steam.parent, session[1])
        check_idle(exe, steam, session)
        subprocess.Popen([str(steam), "-applaunch", "718670"], creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError, KeyError, TypeError, psutil.Error):
        raise ProfileError("无法安全切换游戏档案，已停止启动。请检查 Steam 登录、文件占用和目录权限后重试。") from None


def launch_game():
    exe = Path((PRIVATE / "game-dir").read_text(encoding="utf-8")) / "cultistsimulator.exe"
    if not exe.is_file():
        raise ValueError("Run install.ps1 to locate the Steam installation.")
    running = game_processes(exe)
    if any(Path(p["exe"] or "") != exe for p in running):
        raise ValueError("A different Cultist Simulator installation is already running.")
    if not running:
        start_steam_game(exe)
    # Steam may prepare cloud files before Unity even opens its logo scene.
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = game_status()
        if status["game_ready"]:
            print("Game bridge ready:", status["game_scene"])
            return status
        time.sleep(0.5)
    raise RuntimeError("The game bridge did not reach a playable scene.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["configure", "start", "play", "stop", "status"])
    args = parser.parse_args()
    with (PRIVATE / "service.lock").open("a+b") as lock:
        if not lock.tell():
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        if args.action == "configure":
            identity = getpass.getpass("Dedicated Tunnel ID: ").strip()
            if not re.fullmatch("tunnel_[A-Za-z0-9]{32}", identity):
                raise ValueError("Invalid Tunnel ID.")
            if IDENTITY.exists() and IDENTITY.read_text().strip() != identity:
                raise ValueError("A different dedicated Tunnel is already configured.")
            IDENTITY.write_text(identity, encoding="ascii")
            print("Dedicated Tunnel configured.")
            return
        game = None
        if args.action in ("start", "play"):
            start("server")
            if IDENTITY.exists():
                start("tunnel")
            if args.action == "play":
                game = launch_game()
        elif args.action == "stop":
            for name in ("tunnel", "server"):
                process = process_for(name)
                if process:
                    if name == "server":
                        for child in process.children():
                            if Path(child.exe()) == Path(sys._base_executable) and str(BASE / "server.py") in child.cmdline():
                                child.terminate()
                                child.wait(5)
                    if process.is_running():
                        process.terminate()
                        process.wait(5)
        status = {name + "_ready": bool(process_for(name)) and ready(name) for name in ("server", "tunnel")}
        status.update(game or game_status())
        print(json.dumps(status))


if __name__ == "__main__":
    try:
        main()
    except ProfileError as exc:
        sys.exit(str(exc))
