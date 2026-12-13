using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using SecretHistories.Entities;
using SecretHistories.Infrastructure;
using SecretHistories.Spheres;
using SecretHistories.Manifestations;
using SecretHistories.Tokens.Payloads;
using SecretHistories.UI;
using UnityEngine;
using UnityEngine.SceneManagement;

// Build the same player-visible view for reads and for validating every write.
internal sealed class Board
{
    internal readonly JObject View = new JObject();
    internal readonly Dictionary<string, Token> Tokens = new Dictionary<string, Token>();
    internal readonly Dictionary<string, ThresholdSphere> Slots = new Dictionary<string, ThresholdSphere>();
    internal readonly Dictionary<string, JObject> Details = new Dictionary<string, JObject>();
    internal readonly SortedDictionary<string, string> Events = new SortedDictionary<string, string>(StringComparer.Ordinal);
    internal readonly string Scene;
    internal readonly string Revision;
    internal readonly bool Locked;
    internal readonly bool Paused;
    internal readonly LocalNexus Controls;
    private readonly TabletopSphere table;
    private static readonly string Session = Guid.NewGuid().ToString("N");
    private static long commandNumber;
    internal readonly int? TableId;
    private static readonly PauseRevisions revisions = new PauseRevisions();

    internal static void BeginCommand() { commandNumber++; revisions.Clear(); }
    internal bool AcceptsRevision(string requested, bool pauseOnly)
    {
        return revisions.Accepts(requested, Revision, pauseOnly);
    }

    internal Board()
    {
        var stage = Watchman.Get<SecretHistories.Services.StageHand>();
        Scene = stage == null ? SceneManager.GetActiveScene().name : stage.GetForemostScene().name;
        View["scene"] = Scene;
        View["bridge_version"] = "0.4.6";
        var actions = new JArray();
        var cards = new JArray();
        View["actions"] = actions;
        View["cards"] = cards;
        bool restricted = PlayerScreen.DeveloperPanelVisible();
        if (restricted) { Locked = true; View["input_locked"] = true; View["overlay"] = "restricted"; }
        if (!restricted && Scene == "S4Tabletop")
        {
            Controls = Watchman.Get<LocalNexus>();
            var heart = Watchman.Get<Heart>();
            var ui = Controls as UIController;
            Locked = ui == null || heart == null || Controls.PlayerInputDisabled() || ui.HotkeysDisabled() || heart.IsForcePaused() || heart.Metapaused;
            Paused = heart != null && heart.IsPaused();
            View["input_locked"] = Locked;
            View["paused"] = Paused;
            if (heart != null) View["speed"] = heart.GetEffectiveGameSpeed().ToString();
            var numa = Watchman.Get<Numa>();
            bool otherworld = numa != null && numa.IsOtherworldActive();
            if (otherworld) { Locked = true; View["input_locked"] = true; View["overlay"] = "otherworld"; }
            var spheres = Watchman.Get<HornedAxe>();
            table = spheres == null ? null : spheres.GetSpheres().OfType<TabletopSphere>().FirstOrDefault(s => !s.Defunct);
            if (table != null) TableId = table.GetInstanceID();
            if (!Locked && table != null && !table.Shrouded && !table.ContentsHidden)
            {
                foreach (var token in table.Tokens.OrderBy(t => t.GetInstanceID()))
                {
                    var situation = token.Payload as Situation;
                    if (token.Defunct) continue;
                    if (situation != null && !situation.IsShrouded) actions.Add(Action(token, situation));
                    else if (token.Payload is ElementStack) AddCard(token, "table", cards);
                }
                foreach (var panel in UnityEngine.Object.FindObjectsOfType<PortalManifestation>())
                    AddReturnPanel(panel, actions);
            }
        }
        if (!restricted && Scene == "S3Menu")
        {
            var menu = UnityEngine.Object.FindObjectOfType<MenuScreenController>();
            var options = new JArray();
            if (PlayerScreen.MenuReady(menu) && PlayerScreen.Reachable(menu.continueGameButton)) options.Add("continue_game");
            if (PlayerScreen.MenuReady(menu) && !options.Any() && PlayerScreen.Reachable(menu.newGameButton)) options.Add("new_game");
            View["menu_actions"] = options;
        }
        if (!restricted && (Locked || (Scene != "S4Tabletop" && Scene != "S3Menu")))
            View["next_input"] = "view_screen";
        using (var hash = SHA256.Create())
        {
            var shape = JsonConvert.SerializeObject(new object[] {Session, commandNumber, Scene, TableId, Paused, Locked, View["menu_actions"], Events});
            Revision = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(shape)), 0, 12).Replace("-", "");
        }
        View["revision"] = Revision;
        revisions.Observe(TableId, Revision);
    }

    private static string Id(string prefix, UnityEngine.Object item)
    {
        return prefix + item.GetInstanceID().ToString(CultureInfo.InvariantCulture);
    }

    internal static JObject Aspects(IEnumerable<KeyValuePair<string, int>> values)
    {
        var result = new JObject();
        if (values == null) return result;
        var compendium = Watchman.Get<Compendium>();
        foreach (var pair in values)
        {
            var element = compendium.GetEntityById<Element>(pair.Key);
            if (element != null && !element.IsHidden && !string.IsNullOrEmpty(element.Label))
                result[element.Label] = pair.Value;
        }
        return result;
    }

    private void AddCard(Token token, string location, JArray cards)
    {
        var stack = token.Payload as ElementStack;
        if (token.Defunct || stack == null || stack.IsShrouded || stack.Element == null || stack.Element.IsHidden) return;
        string id = Id("c", token);
        var row = new JObject {{"id", id}, {"name", stack.Label}, {"count", stack.Quantity}};
        if (stack.Decays) row["expires_in"] = Math.Round(stack.LifetimeRemaining, 1);
        cards.Add(row);
        Tokens[id] = token;
        var details = (JObject)row.DeepClone();
        details["description"] = stack.Description;
        var aspects = Aspects(stack.GetAspects(true).Where(p => p.Key != stack.Element.Id));
        details["aspects"] = aspects;
        if (stack.Quantity > 1 && aspects.Properties().All(p => (int)p.Value % stack.Quantity == 0))
        {
            var unit = new JObject();
            foreach (var aspect in aspects.Properties()) unit[aspect.Name] = (int)aspect.Value / stack.Quantity;
            details["unit_aspects"] = unit;
        }
        details["location"] = location;
        Details[id] = details;
        Events[id] = JsonConvert.SerializeObject(new object[] {stack.Label, location, stack.Quantity, details["aspects"]});
    }

    private JObject Action(Token token, Situation situation)
    {
        string id = Id("a", token);
        Tokens[id] = token;
        // Label/Description read GetLastToken, which can be a different page from the one on screen.
        string verb = situation.Verb.Label == situation.Verb.Id ? "行动" : situation.Verb.Label;
        string name = situation.IsOpen ? situation.MetafictionalLabel : verb;
        var row = new JObject {
            {"id", id}, {"name", name}, {"verb", verb}, {"state", situation.StateIdentifier.ToString()},
            {"open", situation.IsOpen}, {"collectable", situation.State.IsConcludable()}
        };
        if (situation.TimeRemaining > 0) row["remaining"] = Math.Round(situation.TimeRemaining, 1);
        var detail = (JObject)row.DeepClone();
        if (situation.IsOpen)
        {
            detail["description"] = situation.MetafictionalDescription;
            detail["can_start"] = CanStart(situation);
        }
        Details[id] = detail;
        var slots = new JArray();
        detail["slots"] = slots;
        var signature = new JArray();
        if (situation.IsOpen)
        {
            foreach (var sphere in situation.GetSpheresActiveForCurrentState().OrderBy(s => s.GetInstanceID()))
            {
                if (sphere.Defunct || sphere.Shrouded || sphere.ContentsHidden) continue;
                var input = sphere as ThresholdSphere;
                if (input == null && !(sphere is OutputSphere)) continue;
                var spec = sphere.GoverningSphereSpec;
                string slot = Id("s", sphere);
                var contents = new JArray();
                string slotName = string.IsNullOrWhiteSpace(spec.Label) ? (input == null ? "收取区" : "输入槽") : spec.Label;
                var data = new JObject {{"id", slot}, {"name", slotName}, {"input", input != null}, {"cards", contents}};
                if (input != null)
                {
                    Slots[slot] = input;
                    data["required"] = Aspects(spec.Required);
                    data["essential"] = Aspects(spec.Essential);
                    data["forbidden"] = Aspects(spec.Forbidden);
                    data["description"] = spec.Description;
                }
                foreach (var card in sphere.Tokens) AddCard(card, slot, contents);
                slots.Add(data);
                signature.Add(slot);
            }
        }
        Events[id] = JsonConvert.SerializeObject(new object[] {name, detail["description"], situation.StateIdentifier.ToString(), situation.IsOpen, detail["can_start"], row["collectable"], signature});
        return row;
    }

    private void AddReturnPanel(PortalManifestation panel, JArray actions)
    {
        if (!panel.isActiveAndEnabled) return;
        var output = panel.EgressOutput;
        if (output == null || output.Defunct || output.Shrouded) return;
        var ingress = output.GetContainer() as Ingress;
        if (ingress == null || !ingress.IsExhausted || ingress.IsShrouded) return;
        var token = ingress.GetToken();
        if (token == null || token.Defunct) return;
        string id = Id("a", token);
        string slot = Id("s", output);
        var cards = new JArray();
        if (!output.ContentsHidden)
            foreach (var card in output.Tokens) AddCard(card, slot, cards);
        var row = new JObject {
            {"id", id}, {"kind", "return"}, {"name", ingress.Label}, {"verb", "漫宿归来"},
            {"state", output.ContentsHidden ? "Closed" : cards.Count == 0 ? "Empty" : "Complete"},
            {"open", !output.ContentsHidden}, {"collectable", cards.Count != 0}
        };
        actions.Add(row);
        var detail = (JObject)row.DeepClone();
        detail["description"] = ingress.Description;
        detail["slots"] = new JArray(new JObject {{"id", slot}, {"name", "已带回的牌"}, {"input", false}, {"cards", cards}});
        Tokens[id] = token;
        Details[id] = detail;
        Events[id] = JsonConvert.SerializeObject(new object[] {ingress.Label, ingress.Description, row["state"], cards.Select(c => (string)c["id"]).ToArray()});
    }

    internal void RequirePlay()
    {
        if (Scene != "S4Tabletop") throw new InvalidOperationException("请先进入牌桌。");
        if (Locked) throw new InvalidOperationException("游戏暂时锁定了玩家输入。");
    }

    private static bool CanStart(Situation situation)
    {
        return situation.IsOpen && situation.StateIdentifier.ToString() == "Unstarted" && situation.TimeRemaining <= 0 &&
            situation.CurrentRecipe != null && situation.CurrentRecipe.Craftable;
    }

    internal JObject DetailedView()
    {
        var result = (JObject)View.DeepClone();
        foreach (string group in new[] {"actions", "cards"})
            result[group] = new JArray(View[group].Select(row => PlayerDetail((string)row["id"])));
        return result;
    }

    internal JObject PlayerDetail(string id)
    {
        var detail = (JObject)Details[id].DeepClone();
        var slots = detail["slots"] as JArray;
        if (slots == null) return detail;
        var situation = Tokens[id].Payload as Situation;
        if (situation != null && (bool)detail["open"]) PlayerScreen.AddDisplayedInfo(situation, detail);
        foreach (var slot in slots)
        {
            ThresholdSphere input;
            if (!Slots.TryGetValue((string)slot["id"], out input) || input.Tokens.Count != 0) continue;
            var eligible = new JArray();
            foreach (var card in View["cards"])
            {
                string key = (string)card["id"];
                var token = Tokens[key];
                if (token.CanBeDragged() && token.CanBeDraggedInThisState() &&
                    input.CanDropInteractWithToken(token) && input.CanAcceptToken(token)) eligible.Add(key);
            }
            slot["eligible_cards"] = eligible;
        }
        return detail;
    }

    internal void SetTime(bool pause, string speed = null)
    {
        RequirePlay();
        if (speed != null && !pause)
        {
            var ui = (UIController)Controls;
            if (speed == "fast") ui.Input_FastSpeed(default(UnityEngine.InputSystem.InputAction.CallbackContext));
            else if (speed == "normal") ui.Input_NormalSpeed(default(UnityEngine.InputSystem.InputAction.CallbackContext));
            else throw new InvalidOperationException("未知速度。");
        }
        else if (pause != Paused)
        {
            if (pause) Controls.PauseGame(true); else Controls.UnPauseGame(true);
        }
        if (Watchman.Get<Heart>().IsPaused() != pause) throw new InvalidOperationException("游戏未切换到请求的暂停状态。");
    }

    internal JObject Act(string op, string target, string slot)
    {
        if (op == "new_game" || op == "continue_game")
        {
            if (Scene != "S3Menu") throw new InvalidOperationException("请先进入主菜单。");
            var menu = UnityEngine.Object.FindObjectOfType<MenuScreenController>();
            if (Locked || menu == null || menu.PlayerInputDisabled()) throw new InvalidOperationException("主菜单暂时不可操作。");
            var button = op == "continue_game" ? menu.continueGameButton : menu.newGameButton;
            if (!((JArray)View["menu_actions"]).Values<string>().Contains(op) || !PlayerScreen.Reachable(button))
                throw new InvalidOperationException("此按钮当前不可用。");
            if (op == "continue_game") menu.ContinueGame();
            else menu.BeginGameWithDefaultLegacy();
            return new JObject {{"phase", "requested"}};
        }
        RequirePlay();
        Token token;
        if (!Tokens.TryGetValue(target, out token)) throw new InvalidOperationException("目标已离开可见牌桌。");
        if (op == "place")
        {
            ThresholdSphere dest;
            if (!(token.Payload is ElementStack) || !Slots.TryGetValue(slot, out dest) || !token.CanBeDragged() || !token.CanBeDraggedInThisState()
                || dest.Tokens.Count != 0 || !dest.CanDropInteractWithToken(token) || !dest.CanAcceptToken(token))
                throw new InvalidOperationException("卡槽拒绝这张牌，或卡牌当前不可拖动。");
            int quantity = token.Quantity;
            bool accepted = dest.TryAcceptToken(token, new Context(Context.ActionSource.PlayerDrag));
            // The native threshold can split a stack, accept one card, then return false for the original stack.
            var placed = dest.Tokens.FirstOrDefault(t => !t.Defunct);
            if (placed != null && (placed == token || (quantity == token.Quantity + 1 &&
                placed.Quantity == 1 && placed.PayloadEntityId == token.PayloadEntityId)))
                return new JObject {{"phase", "completed"}, {"placed_id", Id("c", placed)}};
            if (!accepted)
                throw new InvalidOperationException("游戏未接受放卡。");
            return new JObject {{"phase", "in_transit"}};
        }
        if (op == "withdraw")
        {
            if (!(token.Sphere is ThresholdSphere) || !Slots.ContainsValue((ThresholdSphere)token.Sphere)
                || !token.CanBeDragged() || !token.CanBeDraggedInThisState())
                throw new InvalidOperationException("只能取回当前可拖动的槽内卡牌。");
            if (!table.TryAcceptToken(token, new Context(Context.ActionSource.PlayerDrag)))
                throw new InvalidOperationException("游戏未接受取回卡牌。");
            return new JObject {{"phase", token.Sphere == table ? "completed" : "in_transit"}};
        }
        if (token.Payload is Ingress && op == "open")
        {
            var ingress = (Ingress)token.Payload;
            if (!ingress.IsExhausted) throw new InvalidOperationException("仅可打开已归来的窗口。");
            if (!ingress.IsOpen) ingress.OpenAt(token.Location);
            return new JObject {{"phase", "requested"}};
        }
        if (token.Payload is Ingress && op == "close")
        {
            var panel = token.GetManifestation() as PortalManifestation;
            if (panel == null || (string)Details[target]["state"] != "Empty") throw new InvalidOperationException("请先打开归来窗口并收取其中的牌。");
            panel.CloseButtonClicked();
            return new JObject {{"phase", "requested"}};
        }
        if (token.Payload is Ingress && op == "collect")
        {
            var page = PlayerDetail(target);
            var cards = (JArray)page["slots"][0]["cards"];
            var panel = token.GetManifestation() as PortalManifestation;
            if (panel == null || cards.Count == 0) throw new InvalidOperationException("归来窗口没有可收取的牌。");
            var steps = new JArray();
            foreach (var item in cards)
            {
                var card = Tokens[(string)item["id"]];
                if (card.Sphere != panel.EgressOutput || !card.CanBeDragged() || !card.CanBeDraggedInThisState() ||
                    !table.TryAcceptToken(card, new Context(Context.ActionSource.PlayerDrag)))
                    return new JObject {{"phase", "partial"}, {"steps", steps}, {"reason", "归来窗口中的牌当前不能移回桌面。"}, {"result_page", page}};
                steps.Add(item["id"]);
            }
            return new JObject {{"phase", "requested"}, {"steps", steps}, {"result_page", page}};
        }
        var situation = token.Payload as Situation;
        if (situation == null) throw new InvalidOperationException("请选择行动图标。");
        switch (op)
        {
            case "open": if (!situation.IsOpen) situation.OpenAt(token.Location); break;
            case "close": if (situation.IsOpen) situation.Close(); break;
            case "start":
                if (!CanStart(situation))
                    throw new InvalidOperationException("游戏的开始按钮当前不可用，请检查卡槽。");
                situation.TryStart();
                if (situation.StateIdentifier.ToString() == "Unstarted") throw new InvalidOperationException("游戏未启动此行动，请检查卡槽和开始条件。");
                break;
            case "collect":
                if (!situation.State.IsConcludable()) throw new InvalidOperationException("只能收取已完成的行动。");
                if (!situation.IsOpen) situation.OpenAt(token.Location);
                if (!situation.IsOpen || !situation.State.IsConcludable()) throw new InvalidOperationException("游戏尚未打开收取窗口。");
                var opened = new Board();
                if (!opened.Details.ContainsKey(target)) throw new InvalidOperationException("行动窗口当前不可见。");
                var page = opened.PlayerDetail(target);
                situation.Conclude();
                return new JObject {{"phase", "requested"}, {"result_page", page}};
            default: throw new InvalidOperationException("未知操作。");
        }
        return new JObject {{"phase", "completed"}};
    }

    internal IEnumerator Play(string target, JArray cards, JArray slots, Action<JObject> done)
    {
        RequirePlay();
        Token action;
        if (!Tokens.TryGetValue(target, out action) || !(action.Payload is Situation))
            throw new InvalidOperationException("请选择可见行动。");
        var state = ((Situation)action.Payload).StateIdentifier.ToString();
        bool running = state == "Ongoing";
        if (slots != null && slots.Count != cards.Count) throw new InvalidOperationException("每张牌需要对应一个槽位选择。");
        if (state != "Unstarted" && !(running && cards.Count > 0))
            throw new InvalidOperationException("请选择未开始的行动，或为进行中的行动指定要补入的牌。");
        foreach (var group in cards.Values<string>().GroupBy(id => id))
        {
            Token token;
            if (!Tokens.TryGetValue(group.Key, out token) || !(token.Payload is ElementStack) || token.Sphere != table)
                throw new InvalidOperationException("请选择牌桌上的可见卡牌。");
            if (group.Count() > token.Quantity)
                throw new InvalidOperationException("所选实例的张数不足，请选择另一张同名牌。");
        }
        var steps = new JArray();
        Act("open", target, "");
        steps.Add("open");
        yield return null;
        string message = null;
        for (int i = 0; i < cards.Count; i++)
        {
            string id = (string)cards[i];
            string selected = slots == null ? null : (string)slots[i];
            var current = new Board();
            JObject detail;
            Token card;
            if (current.Locked || !current.Details.TryGetValue(target, out detail) || !current.Tokens.TryGetValue(id, out card) ||
                card.Sphere != current.table) { message = "目标或卡牌已变化。"; break; }
            var options = detail["slots"].Select(s => (string)s["id"]).Where(s =>
                (selected == null || selected == s) && current.Slots.ContainsKey(s) && current.Slots[s].Tokens.Count == 0 &&
                current.Slots[s].CanDropInteractWithToken(card) && current.Slots[s].CanAcceptToken(card)).ToList();
            if (options.Count != 1) { message = options.Count == 0 ? "没有适配的可见空槽。" : "有多个适配的空槽，请用 slots 或 place 指定。"; break; }
            try
            {
                var placed = current.Act("place", id, options[0]);
                steps.Add(new JObject {{"place",id},{"slot",options[0]},{"result",placed}});
                if ((string)placed["phase"] != "completed") message = "卡牌正在移动，请查看行动窗口。";
            }
            catch (InvalidOperationException error) { message = error.Message; }
            if (message != null) break;
            yield return new WaitForSecondsRealtime(0.3f);
        }
        if (message == null && !running)
        {
            try { new Board().Act("start", target, ""); steps.Add("start"); }
            catch (InvalidOperationException error) { message = error.Message; }
        }
        var after = new Board();
        var result = new JObject {{"phase",message == null ? "completed" : "partial"},
            {"steps",steps},{"revision",after.Revision},{"board",after.View}};
        if (message != null) result["reason"] = message;
        if (after.Details.ContainsKey(target)) result["target_detail"] = after.PlayerDetail(target);
        done(result);
    }
}
