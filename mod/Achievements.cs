using System;
using System.Collections.Generic;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json.Linq;
using SecretHistories.Entities;
using SecretHistories.Enums;
using SecretHistories.Services;
using SecretHistories.UI;
using Steamworks;
using TMPro;
using UnityEngine;

internal sealed class Achievements
{
    private readonly string instance = Guid.NewGuid().ToString("N");
    private readonly object gate = new object();
    private readonly Queue<JObject> notices = new Queue<JObject>();
    private HashSet<int> visible = new HashSet<int>();
    private UnlockTracker tracker = new UnlockTracker();
    private string scope;
    private ulong account;
    private long sequence;
    private float nextPoll;
    private volatile bool captureAvailable = true;
    internal string ProfileKey;

    private static ulong CurrentAccount()
    {
        var store = Watchman.Get<StorefrontServicesProvider>();
        if (store == null || !store.IsAvailable(Storefront.Steam)) return 0;
        try { return SteamUser.BLoggedOn() ? SteamUser.GetSteamID().m_SteamID : 0; }
        catch (DllNotFoundException) { return 0; }
        catch (InvalidOperationException) { return 0; }
    }

    private void Bind()
    {
        ulong current = CurrentAccount();
        if (scope != null && current == account) return;
        string raw = Application.persistentDataPath + "|" + ProfileKey + "|" + current.ToString(System.Globalization.CultureInfo.InvariantCulture);
        using (var hash = SHA256.Create())
        lock (gate)
        {
            scope = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(raw))).Replace("-","");
            account = current;
            visible.Clear();
            notices.Clear();
            tracker = new UnlockTracker();
        }
    }

    internal JObject List(string view, int offset, int limit)
    {
        Bind();
        var log = Watchman.Get<AchievementsChronicler>();
        var book = Watchman.Get<Compendium>();
        var data = new JObject {{"source",account == 0 ? "game_cache" : "steam_and_game_cache"}};
        if (log == null || book == null)
        {
            data["status"] = "not_initialized";
            return data;
        }
        if (view == "history") return data;
        if (view != "earned" && view != "visible") throw new InvalidOperationException("未知成就视图。");
        int earnedCount = 0, concealed = 0, unknown = 0;
        var rows = new List<JObject>();
        foreach (var a in book.GetEntitiesAsList<Achievement>().Where(x => !x.IsCategory))
        {
            bool cached = log.IsUnlocked(a), earned = cached, hidden = a.IsHidden;
            uint time = 0;
            string source = "game_cache";
            if (account != 0 && a.IsOfficialAchievement && a.ValidateOnStorefront)
            {
                // These are read-only queries against the currently logged-in Steam client.
                bool platform;
                if (!SteamUserStats.GetAchievementAndUnlockTime(a.Id, out platform, out time))
                {
                    unknown++;
                    if (!cached) continue;
                    source = "game_cache_platform_unknown";
                }
                else
                {
                    earned = platform;
                    hidden |= SteamUserStats.GetAchievementDisplayAttribute(a.Id,"hidden") == "1";
                    source = "steam_confirmed";
                }
            }
            if (!earned && hidden) { concealed++; continue; }
            if (earned) earnedCount++;
            if (!earned && view == "earned") continue;
            var row = new JObject {{"name",a.Label},{"description",earned ? a.DescriptionUnlocked : a.DescriptionLocked},
                {"earned",earned},{"source",source}};
            if (source != "game_cache") row["cached_earned"] = cached;
            if (earned && time > 0) row["unlocked_unix"] = time;
            else if (earned && cached)
            {
                var date = log.GetUnlockTime(a);
                if (date > DateTime.MinValue) row["unlocked_game_time"] = date.ToString("s",System.Globalization.CultureInfo.InvariantCulture);
            }
            rows.Add(row);
        }
        data["status"] = "ready";
        data["earned_count"] = earnedCount;
        data["hidden_locked_count"] = concealed;
        data["platform_unknown_count"] = unknown;
        data["total_matching"] = rows.Count;
        data["items"] = new JArray(rows.OrderByDescending(x => (bool)x["earned"]).ThenBy(x => (string)x["name"],StringComparer.Ordinal).Skip(offset).Take(limit));
        return data;
    }

    internal void Poll()
    {
        if (Time.realtimeSinceStartup < nextPoll) return;
        nextPoll = Time.realtimeSinceStartup + 0.25f;
        try { Observe(); captureAvailable = true; }
        catch (Exception) { captureAvailable = false; nextPoll = Time.realtimeSinceStartup + 1f; }
    }

    private void Observe()
    {
        var log = Watchman.Get<AchievementsChronicler>();
        var book = Watchman.Get<Compendium>();
        if (log == null || book == null) return;
        var stage = Watchman.Get<StageHand>();
        if (stage == null) return;
        string scene = stage.GetForemostScene().name;
        if (scene != "S3Menu" && scene != "S4Tabletop" && scene != "S5GameOver" && scene != "S6NewGame") return;
        Bind();
        var earned = book.GetEntitiesAsList<Achievement>().Where(a => !a.IsCategory && log.IsUnlocked(a)).ToList();
        var ids = new HashSet<string>(earned.Select(a => a.Id));
        tracker.Observe(ids, scene == "S4Tabletop" || scene == "S5GameOver", Time.realtimeSinceStartup);
        var found = new HashSet<int>();
        foreach (var window in UnityEngine.Object.FindObjectsOfType<NotificationWindow>())
        {
            if (!window.isActiveAndEnabled || !window.GetComponentsInChildren<TMP_Text>().Any(t =>
                t.isActiveAndEnabled && t.canvas != null && !t.canvasRenderer.cull && t.canvasRenderer.GetInheritedAlpha() > 0.05f)) continue;
            int id = window.GetInstanceID();
            if (visible.Contains(id)) { found.Add(id); continue; }
            string title = window.Title, body = window.Description;
            var achievement = earned.FirstOrDefault(a => a.Label == title && a.Message == body);
            if (string.IsNullOrEmpty(title) || achievement == null) continue;
            found.Add(id);
            Record(achievement, body, "native_notification");
        }
        visible = found;
        // Some transitions close the scene before the game's queued eight-second toast can appear.
        foreach (var achievement in earned)
        {
            if (tracker.MissingPopup(achievement.Id, Time.realtimeSinceStartup))
                Record(achievement, achievement.DescriptionUnlocked, "observed_unlock");
        }
    }

    private void Record(Achievement achievement, string body, string source)
    {
        if (!tracker.Record(achievement.Id)) return;
        lock (gate)
        {
            notices.Enqueue(new JObject {{"sequence", ++sequence},{"name",achievement.Label},{"text",body},
                {"source",source},{"observed_utc",DateTime.UtcNow.ToString("o")}});
            if (notices.Count > 64) notices.Dequeue();
        }
    }

    internal JObject Feed()
    {
        lock (gate)
            return new JObject {{"scope",scope},{"instance",instance},{"available",captureAvailable},
                {"entries",new JArray(notices.Select(n => n.DeepClone()))}};
    }
}
