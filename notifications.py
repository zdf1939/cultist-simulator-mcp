"""Archive observed game popups and share delivery across HTTP and stdio clients."""

import json
from pathlib import Path
import sqlite3


def present(result: dict, database: Path, history: bool = False, offset: int = 0, limit: int = 20) -> dict:
    result = dict(result)
    feed = result.pop("_notice_feed", None)
    if not feed or not feed.get("scope"):
        if history:
            result.update(items=[], notification_delivery={"persisted": False, "status": "scope_unavailable"})
        return result
    scope, instance = feed["scope"], feed["instance"]
    entries = feed["entries"]
    connection = None
    try:
        connection = sqlite3.connect(database, timeout=4)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS notices (
                id INTEGER PRIMARY KEY, scope TEXT NOT NULL, instance TEXT NOT NULL, seq INTEGER NOT NULL,
                payload TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, UNIQUE(scope,instance,seq))""")
            connection.executemany("INSERT OR IGNORE INTO notices(scope,instance,seq,payload) VALUES(?,?,?,?)",
                [(scope, instance, n["sequence"], json.dumps(n, ensure_ascii=False)) for n in entries])
            if history:
                count = connection.execute("SELECT COUNT(*) FROM notices WHERE scope=?", (scope,)).fetchone()[0]
                rows = connection.execute("SELECT id,payload FROM notices WHERE scope=? ORDER BY id DESC LIMIT ? OFFSET ?",
                                          (scope, limit, offset)).fetchall()
                result.update(items=[dict(json.loads(p), history_id=i) for i, p in rows], total_matching=count)
            else:
                rows = connection.execute("SELECT id,payload FROM notices WHERE scope=? AND delivered=0 ORDER BY id LIMIT 3",
                                          (scope,)).fetchall()
                connection.executemany("UPDATE notices SET delivered=1 WHERE id=?", [(i,) for i, _ in rows])
                result["notifications"] = [dict(json.loads(p), history_id=i) for i, p in rows]
            pending = connection.execute("SELECT COUNT(*) FROM notices WHERE scope=? AND delivered=0", (scope,)).fetchone()[0]
            result["notification_delivery"] = {"persisted": True, "pending": pending}
            if feed.get("available") is False:
                result["notification_delivery"]["status"] = "game_capture_unavailable"
    except (OSError, sqlite3.Error):
        # A storage failure must not turn a completed game action into an error or lose its notice.
        if history:
            # The native queue contains only this process's retained notices, oldest first.
            result.update(items=entries[::-1][offset:offset + limit], total_matching=len(entries))
        else:
            result["notifications"] = entries[:3]
        result["notification_delivery"] = {"persisted": False, "status": "storage_unavailable", "may_repeat": True}
    finally:
        if connection is not None:
            connection.close()
    return result
