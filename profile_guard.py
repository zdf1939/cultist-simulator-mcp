"""Keep the game's shared achievement cache and rolling backups apart before Unity starts."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile


class ProfileError(RuntimeError):
    """Safe to display in the launcher. Never include Steam IDs or userdata paths."""


def account_key(account: int) -> str:
    if not 0 < account < 0xffffffff:
        raise ProfileError("请先完成 Steam 登录，再重新启动。")
    return hashlib.sha256(f"cultist:718670:{account}".encode("ascii")).hexdigest()


def _check(path: Path, *, directory=False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and info.st_nlink != 1)):
        raise ProfileError("档案路径包含链接或异常文件，已停止启动。")
    return True


def _files(folder: Path) -> dict[str, Path]:
    if not _check(folder, directory=True):
        return {}
    files = {}
    achievements = folder / "achievements.json"
    if _check(achievements):
        files[achievements.name] = achievements
    backups = folder / "Backups"
    if _check(backups, directory=True):
        for path in backups.iterdir():
            if path.suffix.casefold() == ".json" and _check(path):
                files[f"Backups/{path.name}"] = path
    return files


def _steam_owner(profile: Path):
    path = profile / "steam_autocloud.vdf"
    if not _check(path):
        return None
    ids = re.findall(r'"accountid"\s+"([0-9]+)"', path.read_text(encoding="utf-8-sig"), re.I)
    if len(ids) != 1:
        raise ProfileError("无法确认 Steam 云存档的账号标记，已停止启动。")
    return account_key(int(ids[0]))


def _signature(files):
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}


def _write_state(vault, owner, marker, files):
    state = {"owner": owner, "marker": marker, "files": _signature(files)}
    temp = vault / "owner.tmp"
    _check(temp)
    temp.write_text(json.dumps(state), encoding="ascii")
    temp.replace(vault / "owner.json")
    return state


def _cached_files(cache, hashes):
    # Steam records SHA-1 per relative path. An account marker alone says nothing
    # about leftovers from an earlier login, especially on first installation.
    blocks = re.findall(r'"([^"]+)"\s*\{([^{}]*)\}', cache.read_text(encoding="utf-8-sig"))
    for name, block in blocks:
        if name != "achievements.json":
            prefix = "Weather Factory/Cultist Simulator/Backups/"
            if not name.startswith(prefix):
                continue
            name = "Backups/" + name[len(prefix):]
        fields = dict(re.findall(r'"(\w+)"\s*"([^"]*)"', block))
        if (name in hashes and fields.get("sha") == hashes[name]
                and fields.get("syncstate") == "1" and fields.get("persiststate") == "0"):
            yield name


def _seed_accounts(stage, steam, marker, files):
    hashes = {name: hashlib.sha1(path.read_bytes()).hexdigest() for name, path in files.items()}
    owner = "unassigned"
    if not files:
        return owner
    for user in (steam / "userdata").iterdir():
        if not user.name.isdecimal() or not 0 < int(user.name) < 0xffffffff:
            continue
        cache = user / "718670/remotecache.vdf"
        if not _check(cache):
            continue
        key = account_key(int(user.name))
        matches = set(_cached_files(cache, hashes))
        if key == marker and matches == files.keys():
            owner = key
            continue
        for name in matches:
            copy = stage / key / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(files[name], copy)
            if hashlib.sha1(copy.read_bytes()).hexdigest() != hashes[name]:
                raise ProfileError("初次核对期间档案内容发生变化，请在同步结束后重试。")
    return owner


def _initialize(vault, steam, marker, files):
    # Publish only a complete initial set. Unknown originals remain recoverable
    # outside the game and are never adopted just because someone logged in.
    with tempfile.TemporaryDirectory(prefix=".cultist-init-", dir=vault.parent) as temp:
        stage = Path(temp) / "profiles"
        stage.mkdir()
        owner = _seed_accounts(stage, steam, marker, files)
        state = _write_state(stage, owner, marker, files)
        stage.rename(vault)
        return state


def _move(files, destination):
    # The vault is a sibling on the same volume. Windows rename never replaces
    # an existing destination. Only the two explicitly enumerated types move.
    for name, source in files.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if _check(target):
            raise ProfileError("发现同名档案，已停止启动并保留两个版本。")
        source.rename(target)


def _cloud_index(user):
    app = user / "718670"
    cache = app / "remotecache.vdf"
    if not _check(user, directory=True) or not _check(app, directory=True) or not _check(cache):
        return {}
    entries = {}
    prefix = "weather factory/cultist simulator/"
    for name, block in re.findall(r'"([^"]+)"\s*\{([^{}]*)\}', cache.read_text(encoding="utf-8-sig")):
        name = name.replace("\\", "/").casefold()
        if name.startswith(prefix):
            name = name[len(prefix):]
        elif name != "achievements.json":
            continue
        if name not in ("achievements.json", "config.ini", "restart.json", "save.json", "save.txt") and not re.fullmatch(
                r"backups/[^/:]+\.json", name):
            continue
        fields = dict(re.findall(r'"(\w+)"\s*"([^"]*)"', block))
        if fields.get("persiststate") == "1":
            continue
        if (fields.get("syncstate") != "1" or fields.get("persiststate") != "0"
                or not re.fullmatch("[0-9a-f]{40}", fields.get("sha", "")) or name in entries):
            raise ProfileError("Steam 云同步尚未完成，未启动游戏。")
        entries[name] = fields["sha"]
    return entries


MAIN = ("save.json", "save.txt", "restart.json", "config.ini")


def needs_sync(profile, account):
    target = account_key(account)
    return (_steam_owner(profile) != target or
            (_check(profile / "Backups", directory=True) and
             _steam_owner(profile / "Backups") not in (None, target)))


def has_cloud_data(profile, steam, account):
    records = _cloud_index(steam / "userdata" / str(account))
    return (any(name in records or _check(profile / name) for name in MAIN)
            or (_check(profile / "Backups", directory=True) and _steam_owner(profile / "Backups") is not None))


def verify_cloud(profile, steam, account):
    if needs_sync(profile, account):
        raise ProfileError("Steam 尚未切换到当前账号的存档，未启动游戏。")
    _main_status(profile, _cloud_index(steam / "userdata" / str(account)))


def _sha(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _main_status(profile, expected):
    live = {name: _sha(profile / name) for name in MAIN if _check(profile / name)}
    if live != {name: expected[name] for name in MAIN if name in expected}:
        raise ProfileError("主存档与当前账号的 Steam 同步记录不符，已停止启动。")


def _synced_profile(profile, steam, account, vault, live):
    # Steam can restore the next user's Auto-Cloud backups over the old
    # ones on a library visit. The account marker does not cover the loose
    # achievements file, which Unity merges before the mod starts.
    target = account_key(account)
    user = steam / "userdata" / str(account)
    current = _cloud_index(user)
    _main_status(profile, current)
    if needs_sync(profile, account):
        raise ProfileError("请等待主存档和备份均已同步。")
    records = {target: current}
    for directory in (steam / "userdata").iterdir():
        if directory != user and directory.name.isdecimal() and 0 < int(directory.name) < 0xffffffff:
            records[account_key(int(directory.name))] = _cloud_index(directory)
    wanted = {k: h for k, h in current.items() if k not in MAIN}
    incoming = _files(vault / target)
    keep, outgoing, restore = {}, {}, {}
    for name, path in live.items():
        sha = _sha(path)
        if wanted.get(name.casefold()) == sha:
            keep[name] = path
            continue
        owners = [key for key, rows in records.items() if rows.get(name.casefold()) == sha]
        if not owners:
            raise ProfileError("检测到未同步或归属不明的本地记录，已保留原件并停止启动。")
        owner = owners[0] if len(owners) == 1 else "unassigned"
        parked = _files(vault / owner).get(name)
        if parked and _sha(parked) != sha:
            raise ProfileError("存在同名的不同版本，已停止启动并保留两份。")
        outgoing[name] = (path, owner if not parked else None)
    for name, path in incoming.items():
        if wanted.get(name.casefold()) != _sha(path):
            raise ProfileError("隔离目录与当前账号的 Steam 同步记录不符，已保留原件。")
        if name not in keep:
            restore[name] = path
    # Steam's direct cloud API keeps a separate local copy of achievements.
    remote = user / "718670/remote"
    achievement = remote / "achievements.json"
    copy_remote = ("achievements.json" in wanted and "achievements.json" not in keep
                   and "achievements.json" not in restore)
    if copy_remote and (not _check(remote, directory=True) or not _check(achievement)
                        or _sha(achievement) != wanted["achievements.json"]):
        raise ProfileError("当前账号的成就文件尚未同步，未启动游戏。")
    expected = {name.casefold(): _sha(path) for name, path in (keep | restore).items()}
    if copy_remote:
        expected["achievements.json"] = wanted["achievements.json"]
    if expected != wanted:
        raise ProfileError("当前账号的备份尚未完整恢复，请等待 Steam 同步结束。")
    # Never discard a duplicate restored by Steam. Keep it out of every
    # playable slot, including the next user's, even after an interruption.
    extras = None
    for name, (path, owner) in outgoing.items():
        if owner is None and extras is None:
            extras = Path(tempfile.mkdtemp(prefix="duplicate-", dir=vault))
        _move({name: path}, vault / owner if owner else extras)
    for name in keep.keys() & incoming.keys():
        if extras is None:
            extras = Path(tempfile.mkdtemp(prefix="duplicate-", dir=vault))
        _move({name: incoming[name]}, extras)
    _move(restore, profile)
    if copy_remote:
        with tempfile.TemporaryDirectory(dir=vault) as directory:
            temp = Path(directory) / achievement.name
            shutil.copy2(achievement, temp)
            if _sha(temp) != wanted["achievements.json"]:
                raise ProfileError("成就文件在切换时发生变化。")
            _move({temp.name: temp}, profile)
    result = _files(profile)
    if (needs_sync(profile, account) or _cloud_index(user) != current
            or {name.casefold(): _sha(path) for name, path in result.items()} != wanted):
        raise ProfileError("切换期间 Steam 文件发生变化，已停止启动。")
    _main_status(profile, current)
    _write_state(vault, target, target, result)


def prepare_profile(profile: Path, steam: Path, account: int):
    """Called under service.lock, only while the game is closed."""
    target = account_key(account)
    vault = profile.parent / "Cultist MCP Profiles"
    if not _check(profile.parent, directory=True) or not _check(profile, directory=True):
        raise ProfileError("找不到游戏档案目录，请检查安装。")
    live = _files(profile)
    marker = _steam_owner(profile)
    if _check(vault, directory=True):
        record = vault / "owner.json"
        if not _check(record):
            raise ProfileError("缺少档案归属记录，已停止启动。")
        state = json.loads(record.read_text(encoding="ascii"))
    else:
        state = _initialize(vault, steam, marker, live)

    owner = state["owner"]
    if not re.fullmatch(r"unassigned|[a-f0-9]{64}", owner):
        raise ProfileError("档案归属记录无效，已停止启动。")
    records = _cloud_index(steam / "userdata" / str(account))
    if (any(name in records for name in MAIN) or
            (_check(profile / "Backups", directory=True) and _steam_owner(profile / "Backups") is not None)):
        return _synced_profile(profile, steam, account, vault, live)
    parked = _files(vault / owner)
    if live.keys() & parked.keys():
        raise ProfileError("档案切换时发现同名文件，已保留两份并停止启动。")
    # Steam may still show the previous login until it processes -applaunch.
    # If launch failed or a move was interrupted, the two halves still match.
    if marker != owner and (marker != state["marker"] or
                            (marker is not None and _signature(live | parked) != state["files"])):
        raise ProfileError("Steam 云存档标记与上次启动记录不符，请检查是否绕过启动器换号或云同步未完成。")

    if owner != target:
        incoming = _files(vault / target)
        _move(live, vault / owner)
        if _files(profile) or _steam_owner(profile) != marker:
            raise ProfileError("切换期间游戏目录发生变化，请等待 Steam 同步完成后重试。")
        # Until this atomic commit all live files belong to the old account.
        # Afterwards any incomplete restore belongs entirely to the new one.
        state = _write_state(vault, target, marker, incoming)
        _move(incoming, profile)
        if _signature(_files(profile)) != state["files"]:
            raise ProfileError("恢复的档案与目标账号记录不符，已停止启动。")
    elif parked:
        _move(parked, profile)
    if _files(vault / "unassigned"):
        print("有归属不明的旧记录保留在 Cultist MCP Profiles/unassigned，未导入游戏。")
