using System;
using System.Collections.Concurrent;
using System.Collections;
using System.IO;
using System.Linq;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using UnityEngine;

public sealed class CultistMCP : MonoBehaviour
{
    private string address;
    private readonly PlayerScreen playerScreen = new PlayerScreen();
    private readonly Achievements achievements = new Achievements();
    private bool usingScreen;
    private HttpListener listener;
    private readonly ConcurrentQueue<Call> queue = new ConcurrentQueue<Call>();
    private readonly ReceiptCache<Call> receipts = new ReceiptCache<Call>();
    private string key;
    private Call advancing;
    private Board baseline;
    private Board previousPoll;
    private ClockStop clock;

    private sealed class Call
    {
        internal JObject Args;
        internal readonly System.Diagnostics.Stopwatch Age = System.Diagnostics.Stopwatch.StartNew();
        internal TaskCompletionSource<JObject> Reply = new TaskCompletionSource<JObject>();
    }

    public static void Initialise()
    {
        var host = new GameObject("Cultist MCP");
        UnityEngine.Object.DontDestroyOnLoad(host);
        host.AddComponent<CultistMCP>();
    }

    private void Start()
    {
        string path = Path.Combine(Application.persistentDataPath, "mods/CultistMCP/bridge.key");
        key = File.ReadAllText(path).Trim();
        if (key.Length != 64) throw new InvalidOperationException("Invalid local Cultist MCP configuration.");
        achievements.ProfileKey = key;
        int port = int.Parse(Environment.GetEnvironmentVariable("CULTIST_MCP_BRIDGE_PORT") ?? "18710");
        if (port < 1024 || port > 65535) throw new InvalidOperationException("Invalid local game port.");
        address = "127.0.0.1:" + port;
        listener = new HttpListener();
        listener.Prefixes.Add("http://" + address + "/");
        listener.Start();
        new Thread(Listen) {IsBackground = true, Name = "Cultist MCP"} .Start();
    }

    private void Listen()
    {
        try
        {
            while (listener.IsListening)
            {
                var context = listener.GetContext();
                ThreadPool.QueueUserWorkItem(delegate { Serve(context); });
            }
        }
        catch (HttpListenerException) { }
        catch (ObjectDisposedException) { }
    }

    private static JObject Error(string message) { return new JObject {{"ok", false}, {"error", message}}; }

    private void Serve(HttpListenerContext context)
    {
        var req = context.Request;
        var res = context.Response;
        try
        {
            if (req.Headers["Host"] != address || req.Headers["Origin"] != null ||
                req.Headers["Authorization"] != "Bearer " + key) { res.StatusCode = 403; return; }
            if (req.HttpMethod != "POST" || req.RawUrl != "/game") { res.StatusCode = 404; return; }
            if (req.ContentLength64 < 1 || req.ContentLength64 > 8192) { res.StatusCode = 413; return; }
            JObject args;
            using (var reader = new StreamReader(req.InputStream, Encoding.UTF8)) args = JObject.Parse(reader.ReadToEnd());
            var call = new Call {Args = args};
            queue.Enqueue(call);
            JObject result = call.Reply.Task.Wait(35000) ? call.Reply.Task.Result : Error("等待主线程超时，操作结果未知。写操作请使用原请求编号查询。");
            string op = (string)args["op"];
            if (req.Headers["X-Cultist-Notices"] == "1" && result["ok"] == null &&
                (op == "board" || op == "achievements" || result["board"] != null))
            {
                result = (JObject)result.DeepClone();
                result["_notice_feed"] = achievements.Feed();
            }
            byte[] body = Encoding.UTF8.GetBytes(result.ToString(Newtonsoft.Json.Formatting.None));
            res.ContentType = "application/json; charset=utf-8";
            res.ContentLength64 = body.Length;
            res.OutputStream.Write(body, 0, body.Length);
        }
        catch (Newtonsoft.Json.JsonException) { res.StatusCode = 400; }
        catch (IOException) { }
        catch (HttpListenerException) { }
        finally { try { res.Close(); } catch { } }
    }

    private void Update()
    {
        achievements.Poll();
        if (advancing != null && Time.realtimeSinceStartup >= clock.NextPoll)
            TickAdvance();
        Call call;
        if (queue.TryDequeue(out call))
        {
            try
            {
                if (call.Age.Elapsed.TotalSeconds > 5) throw new InvalidOperationException("游戏主线程未及时响应，已放弃此次请求。");
                Dispatch(call);
            }
            catch (Exception error) { call.Reply.TrySetResult(Error(error.Message)); }
        }
    }

    private void Dispatch(Call call)
    {
        var args = call.Args;
        string op = (string)args["op"];
        if (op == "achievements")
        {
            int offset = (int)args["offset"], limit = (int)args["limit"];
            if (offset < 0 || limit < 1 || limit > 100) throw new InvalidOperationException("无效的成就分页。");
            call.Reply.SetResult(achievements.List((string)args["view"], offset, limit));
            return;
        }
        if (op == "screen")
        {
            if (usingScreen) throw new InvalidOperationException("正在处理前一次画面操作。");
            StartCoroutine(ScreenRoutine(call, playerScreen.Look(r => call.Reply.TrySetResult(r))));
            return;
        }
        if (op == "board" || op == "inspect")
        {
            var board = new Board();
            if (op == "board") call.Reply.SetResult((bool?)args["details"] == true ? board.DetailedView() : board.View);
            else
            {
                string target = (string)args["target"] ?? "";
                if (!board.Details.ContainsKey(target))
                    throw new InvalidOperationException("目标当前不可见。");
                var item = board.PlayerDetail(target);
                item["revision"] = board.Revision;
                call.Reply.SetResult(item);
            }
            return;
        }
        Guid id;
        if (!Guid.TryParse((string)args["request_id"], out id)) throw new InvalidOperationException("需要 UUID 请求编号。");
        var prior = receipts.Find(id);
        if (prior != null)
        {
            if (op != "receipt" && !JToken.DeepEquals(args, prior.Args)) throw new InvalidOperationException("此编号已用于不同操作。");
            call.Reply.SetResult(prior.Reply.Task.IsCompleted ? prior.Reply.Task.Result : new JObject {{"phase", "pending"}});
            return;
        }
        if (op == "receipt") { call.Reply.SetResult(new JObject {{"phase", "unknown"}}); return; }
        if (advancing != null || usingScreen) throw new InvalidOperationException("正在处理前一次操作。");
        if (op == "gesture")
        {
            receipts.Add(id, call);
            StartCoroutine(ScreenRoutine(call, playerScreen.Gesture(args, r => call.Reply.TrySetResult(r))));
            return;
        }
        var before = new Board();
        bool pauseOnly = op == "time" && (bool?)args["paused"] == true;
        if (!before.AcceptsRevision((string)args["revision"], pauseOnly))
            throw new InvalidOperationException("牌桌已变化，请重新读取。");
        if ((op == "advance" || pauseOnly) && !before.TableId.HasValue)
            throw new InvalidOperationException("当前牌桌不可用，无法确认暂停。");
        receipts.Add(id, call);
        Board.BeginCommand();
        JObject result;
        if (op == "play" || op == "play_slots")
        {
            StartCoroutine(ScreenRoutine(call, before.Play((string)args["target"], (JArray)args["cards"],
                op == "play_slots" ? (JArray)args["slots"] : null, r => call.Reply.TrySetResult(r))));
            return;
        }
        if (op == "new_game" || op == "continue_game")
        {
            before.Act(op, "", "");
            StartCoroutine(ScreenRoutine(call, WaitForGame(call)));
            return;
        }
        if (op == "advance" || pauseOnly)
        {
            int seconds = pauseOnly ? 0 : (int)args["seconds"];
            if (!pauseOnly && (seconds < 1 || seconds > 20))
                throw new InvalidOperationException("单次推进限 1–20 秒。");
            if (!pauseOnly) before.SetTime(false, (string)args["speed"]);
            clock = new ClockStop(before.TableId.Value, Time.realtimeSinceStartup, seconds);
            baseline = previousPoll = before;
            advancing = call;
            if (pauseOnly) TickAdvance();
            return;
        }
        if (op == "time")
        {
            before.SetTime((bool)args["paused"], (string)args["speed"]);
            result = new JObject {{"phase", "completed"}};
        }
        else result = before.Act(op, (string)args["target"] ?? "", (string)args["slot"] ?? "");
        var after = new Board();
        result["revision"] = after.Revision;
        result["board"] = after.View;
        string selected = (string)args["target"] ?? "";
        if (after.Details.ContainsKey(selected)) result["target_detail"] = after.PlayerDetail(selected);
        call.Reply.SetResult(result);
    }

    private void TickAdvance()
    {
        try
        {
            var now = new Board();
            var restarted = now.View["actions"].Where(action => {
                JObject previous;
                return previousPoll.Details.TryGetValue((string)action["id"], out previous) &&
                    previous["remaining"] != null && action["remaining"] != null &&
                    (double)action["remaining"] > (double)previous["remaining"];
            }).Select(action => (string)action["id"]).ToArray();
            // An input lock hides the whole table. Keep the last visible timers
            // and never report a hidden snapshot as a mass removal of cards.
            bool visible = !now.Locked && clock.SameTable(now.TableId);
            var changes = !visible || clock.PauseOnly ? new string[0] :
                baseline.Events.Keys.Union(now.Events.Keys).Where(k =>
                    !now.Events.ContainsKey(k) || !baseline.Events.ContainsKey(k) || baseline.Events[k] != now.Events[k]).Union(restarted).ToArray();
            string reason = clock.Poll(Time.realtimeSinceStartup, now.Scene == "S4Tabletop",
                now.TableId, now.Paused, now.Locked, changes.Length > 0);
            if (reason == null) { if (visible) previousPoll = now; return; }
            var after = now;
            if (visible && !now.Paused)
            {
                now.SetTime(true);
                after = new Board();
            }
            bool confirmed = clock.SameTable(after.TableId) && after.Paused;
            bool sceneExit = reason == "scene_changed" && !clock.PauseOnly;
            string phase = confirmed || sceneExit ? "completed" : "pause_unconfirmed";
            var events = new JArray();
            foreach (string id in changes.Take(40))
            {
                var entry = new JObject {{"id", id}};
                if (restarted.Contains(id)) entry["timer_restarted"] = true;
                JObject oldItem, newItem;
                if (baseline.Details.TryGetValue(id, out oldItem)) entry["before"] = EventItem(oldItem);
                if (now.Details.TryGetValue(id, out newItem)) entry["after"] = EventItem(newItem);
                events.Add(entry);
            }
            advancing.Reply.TrySetResult(new JObject {
                {"phase", phase}, {"reason", reason}, {"changes", events}, {"change_count", changes.Length},
                {"paused", after.View["paused"]}, {"revision", after.Revision}, {"board", after.View}
            });
        }
        catch (Exception error)
        {
            // Make a best effort to hand the clock back paused, including after a failed read.
            bool confirmed = false;
            try
            {
                var current = new Board();
                if (clock.SameTable(current.TableId))
                {
                    if (!current.Paused) current.SetTime(true);
                    confirmed = true; // SetTime verifies the clock after applying the pause.
                }
            }
            catch { }
            advancing.Reply.TrySetResult(Error(error.Message + (confirmed ? "" : " 未能确认暂停，请检查当前画面。")));
        }
        finally
        {
            if (advancing.Reply.Task.IsCompleted) { advancing = null; baseline = null; previousPoll = null; clock = null; }
        }
    }

    private static JObject EventItem(JObject source)
    {
        var item = new JObject();
        foreach (string field in new[] {"name", "state", "count", "location", "collectable"})
            if (source[field] != null) item[field] = source[field];
        return item;
    }

    private IEnumerator WaitForGame(Call call)
    {
        float until = Time.realtimeSinceStartup + 6f;
        Board board;
        bool ready;
        do
        {
            yield return new WaitForSecondsRealtime(0.15f);
            board = new Board();
            ready = board.Scene == "S6NewGame" || (board.Scene == "S4Tabletop" && board.View["actions"].HasValues);
        } while (!ready && Time.realtimeSinceStartup < until);
        string phase = ready ? "completed" : board.Scene == "S3Menu" && board.View["menu_actions"].HasValues ? "not_started" : "requested";
        call.Reply.TrySetResult(new JObject {{"phase",phase},{"board",board.View},{"revision",board.Revision}});
    }

    private IEnumerator ScreenRoutine(Call call, IEnumerator operation)
    {
        usingScreen = true;
        try
        {
            while (true)
            {
                bool more;
                try { more = operation.MoveNext(); }
                catch (Exception error) { call.Reply.TrySetResult(Error(error.Message)); break; }
                if (!more) break;
                yield return operation.Current;
            }
        }
        finally { playerScreen.Release(); usingScreen = false; }
    }

    private void OnDestroy() { playerScreen.Dispose(); if (listener != null) listener.Close(); }
}
