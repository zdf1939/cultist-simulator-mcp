using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using Newtonsoft.Json.Linq;
using TMPro;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.UI;
using Object = UnityEngine.Object;

// Observe the final rendered game frame. Interactions go through the game's input module,
// including its raycasters, modal blockers, double-click handling and normal drag thresholds.
internal sealed class PlayerScreen
{
    private class Frame
    {
        internal string Id, Revision;
        internal int Width, Height, NativeWidth, NativeHeight;
        internal Texture2D Texture;
        internal readonly Dictionary<string, Vector2> Controls = new Dictionary<string, Vector2>();
    }

    private Frame frame;
    private Mouse mouse;
    private Vector2 position;
    private GameObject hoverTarget;
    private PointerEventData pointer;
    private static readonly WaitForEndOfFrame Rendered = new WaitForEndOfFrame();
    private const BindingFlags InstanceFields = BindingFlags.Instance | BindingFlags.NonPublic;
    private static readonly FieldInfo WindowPayload = typeof(SecretHistories.UI.SituationWindow).GetField("_payload", InstanceFields);
    private static readonly FieldInfo WindowAspects = typeof(SecretHistories.UI.SituationWindow).GetField("aspectsDisplay", InstanceFields);

    internal static void AddDisplayedInfo(SecretHistories.Entities.Situation situation, JObject detail)
    {
        var result = new JArray();
        var cards = new JArray();
        detail["aspect_icons"] = result;
        detail["displayed_cards"] = cards;
        if (WindowPayload == null) return;
        var window = Object.FindObjectsOfType<SecretHistories.UI.SituationWindow>()
            .FirstOrDefault(w => w.IsVisible && ReferenceEquals(WindowPayload.GetValue(w), situation));
        if (window == null) return;
        foreach (var icon in window.GetComponentsInChildren<SecretHistories.Manifestations.StoredManifestation>())
        {
            var token = icon.GetComponentInParent<SecretHistories.UI.Token>();
            if (token == null || token.Defunct || !ReferenceEquals(token.GetManifestation(), icon)) continue;
            var stack = token.Payload as SecretHistories.UI.ElementStack;
            if (stack == null || stack.IsShrouded || stack.Element == null || stack.Element.IsHidden) continue;
            var picture = icon.GetComponentsInChildren<Image>().FirstOrDefault(g => g.isActiveAndEnabled &&
                g.sprite != null && g.canvas != null && !g.canvasRenderer.cull && g.canvasRenderer.GetInheritedAlpha() >= 0.99f && g.color.a >= 0.99f);
            if (picture == null) continue;
            var point = Centre(picture);
            if (point.x < 0 || point.y < 0 || point.x >= Screen.width || point.y >= Screen.height) continue;
            var hit = Hit(point);
            if (hit == null || hit.GetComponentInParent<SecretHistories.UI.Token>() != token) continue;
            cards.Add(new JObject {{"name", stack.Label}, {"count", stack.Quantity}, {"description", stack.Description},
                {"aspects", Board.Aspects(stack.GetAspects(true).Where(p => p.Key != stack.Element.Id))}});
        }
        if (WindowAspects == null) return;
        var strip = WindowAspects.GetValue(window) as SecretHistories.UI.Aspects.AspectsDisplay;
        if (strip == null || !strip.isActiveAndEnabled) return;
        var compendium = SecretHistories.UI.Watchman.Get<Compendium>();
        foreach (var frame in strip.GetComponentsInChildren<SecretHistories.UI.Aspects.ElementFrame>())
        {
            if (!frame.isActiveAndEnabled || string.IsNullOrEmpty(frame.ElementId)) continue;
            var element = compendium.GetEntityById<SecretHistories.Entities.Element>(frame.ElementId);
            if (element == null || element.IsHidden || string.IsNullOrEmpty(element.Label)) continue;
            var quantity = frame.GetComponentInChildren<TextMeshProUGUI>();
            int count;
            if (quantity == null || !int.TryParse(quantity.text, out count)) count = 1;
            result.Add(new JObject {{"name", element.Label}, {"count", count}, {"description", element.Description}});
        }
    }
    // Menu buttons may be hittable during the entrance animation. Their native callbacks
    // ignore clicks until this gate opens; the installed game exposes no public accessor.
    private static readonly FieldInfo MenuInput = typeof(SecretHistories.Infrastructure.MenuScreenController)
        .GetField("canTakeInput", BindingFlags.Instance | BindingFlags.NonPublic);
    private static readonly FieldInfo SceneChanging = typeof(SecretHistories.Services.StageHand)
        .GetField("alreadyChangingScene", BindingFlags.Instance | BindingFlags.NonPublic);
    internal static bool MenuReady(SecretHistories.Infrastructure.MenuScreenController menu)
    {
        var stage = SecretHistories.UI.Watchman.Get<SecretHistories.Services.StageHand>();
        return menu != null && !menu.PlayerInputDisabled() && MenuInput != null && (bool)MenuInput.GetValue(menu) &&
            stage != null && SceneChanging != null && !(bool)SceneChanging.GetValue(stage);
    }

    private static RaycastResult Raycast(Vector2 at)
    {
        var events = EventSystem.current;
        if (events == null) return new RaycastResult();
        var hits = new List<RaycastResult>();
        events.RaycastAll(new PointerEventData(events) {position = at}, hits);
        return hits.Count == 0 ? new RaycastResult() : hits[0];
    }

    private static GameObject Hit(Vector2 at) { return Raycast(at).gameObject; }

    private static Vector2 Centre(Component control)
    {
        var rect = (RectTransform)control.transform;
        var canvas = control.GetComponentInParent<Canvas>();
        var camera = canvas == null || canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : canvas.worldCamera;
        return RectTransformUtility.WorldToScreenPoint(camera, rect.TransformPoint(rect.rect.center));
    }

    // Expose only on-screen pointer targets. A face-down card and a face-up card both
    // get the same generic label; their identity is determined from the rendered frame.
    private void AddMapTarget(Component visual, JArray controls, string kind)
    {
        if (!(visual.transform is RectTransform)) return;
        var point = Centre(visual);
        if (point.x < 0 || point.y < 0 || point.x >= Screen.width || point.y >= Screen.height) return;
        var hit = Hit(point);
        if (hit == null || !(hit.transform == visual.transform || hit.transform.IsChildOf(visual.transform))) return;
        if (!visual.GetComponentsInChildren<Graphic>().Any(g => g.isActiveAndEnabled && g.canvas != null &&
            !g.canvasRenderer.cull && g.canvasRenderer.GetInheritedAlpha() >= 0.99f && g.color.a > 0.01f)) return;
        string id = "u" + (controls.Count + 1);
        controls.Add(new JObject {{"id", id}, {"kind", kind}, {"x", (int)(point.x * frame.Width / Screen.width)},
            {"y", (int)((Screen.height - 1 - point.y) * frame.Height / Screen.height)}});
        frame.Controls[id] = point;
    }

    internal static bool Reachable(Selectable control)
    {
        if (control == null || !control.isActiveAndEnabled || !control.IsInteractable()) return false;
        if (control.GetComponentsInParent<CanvasGroup>().Any(g => g.alpha < 0.01f || !g.blocksRaycasts)) return false;
        var point = Centre(control);
        if (point.x < 0 || point.y < 0 || point.x >= Screen.width || point.y >= Screen.height) return false;
        var hit = Hit(point);
        return hit != null && hit.GetComponentInParent<Selectable>() == control;
    }

    private static bool Restricted(GameObject hit)
    {
        var menu = Object.FindObjectOfType<SecretHistories.Infrastructure.MenuScreenController>();
        if (menu != null && menu.isActiveAndEnabled)
        {
            if (hit == null) return true;
            var selected = hit.GetComponentInParent<Button>();
            if (selected != null && selected == menu.continueGameButton) return !MenuReady(menu);
            bool canStart = menu.continueGameButton == null || !menu.continueGameButton.isActiveAndEnabled || !menu.continueGameButton.IsInteractable();
            if (canStart && selected != null && (selected == menu.newGameButton || selected == menu.modsButton)) return !MenuReady(menu);
            var legacy = hit.GetComponentInParent<SecretHistories.Enums.UI.MenuLegacyStartEntry>();
            if (canStart && legacy != null && legacy.IsInstalled() &&
                (legacy.storeLink == null || !hit.transform.IsChildOf(legacy.storeLink.transform))) return false;
            if (canStart && menu.startDLCLegacyConfirmPanel != null && selected != null &&
                hit.transform.IsChildOf(menu.startDLCLegacyConfirmPanel.transform)) return false;
            if (selected == null || !Enumerable.Range(0, selected.onClick.GetPersistentEventCount()).Any(i =>
                selected.onClick.GetPersistentMethodName(i) == "HideCurrentOverlay")) return true;
        }
        if (hit == null) return false;
        foreach (var behaviour in hit.GetComponentsInParent<MonoBehaviour>())
        {
            if (behaviour == null) continue;
            var type = behaviour.GetType();
            if (type.Namespace == "SecretHistories.Meta" || type.Name == "SaveLoadPanel" || type.Name == "KeybindSettingControl") return true;
        }
        var button = hit.GetComponentInParent<Button>();
        if (button != null)
        {
            for (int i = 0; i < button.onClick.GetPersistentEventCount(); i++)
            {
                string method = button.onClick.GetPersistentMethodName(i);
                if (method.IndexOf("Purge", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    method.IndexOf("Malleary", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    method.IndexOf("Storepage", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    method.IndexOf("BrowseFiles", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    method.IndexOf("Restore", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    method.IndexOf("OpenURL", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            }
        }
        return false;
    }

    internal static bool DeveloperPanelVisible()
    {
        // These panels can be opened by a human with developer hotkeys. The connector never
        // provides those keys, and cannot observe an already-open panel.
        return Object.FindObjectsOfType<SecretHistories.Meta.ElementsMalleary>().Any(p => PanelShown(p)) ||
               Object.FindObjectsOfType<SecretHistories.Meta.SituationsMalleary>().Any(p => PanelShown(p)) ||
               Object.FindObjectsOfType<SecretHistories.Meta.MiscMalleary>().Any(p => PanelShown(p));
    }

    private static bool PanelShown(MonoBehaviour panel)
    {
        return panel.isActiveAndEnabled && panel.GetComponentsInChildren<Graphic>().Any(g =>
            g.isActiveAndEnabled && g.canvas != null && !g.canvasRenderer.cull && g.canvasRenderer.GetInheritedAlpha() > 0.01f);
    }

    private static Texture2D Capture()
    {
        var original = ScreenCapture.CaptureScreenshotAsTexture();
        if (original == null) throw new InvalidOperationException("游戏尚未渲染画面。");
        int width = Math.Min(1440, original.width);
        if (width == original.width) return original;
        int height = Math.Max(1, original.height * width / original.width);
        RenderTexture old = RenderTexture.active;
        var target = RenderTexture.GetTemporary(width, height, 0, RenderTextureFormat.ARGB32);
        try
        {
            Graphics.Blit(original, target);
            RenderTexture.active = target;
            var small = new Texture2D(width, height, TextureFormat.RGB24, false);
            small.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            small.Apply();
            return small;
        }
        finally { RenderTexture.active = old; RenderTexture.ReleaseTemporary(target); Object.Destroy(original); }
    }

    internal IEnumerator Look(Action<JObject> done)
    {
        yield return Rendered;
        if (DeveloperPanelVisible()) throw new InvalidOperationException("请先在游戏中关闭开发者面板。");
        var state = new Board();
        var pixels = Capture();
        if (!HasRenderedContent(pixels))
        {
            Object.Destroy(pixels);
            throw new InvalidOperationException("游戏画面仍为空白。请等待转场，或将游戏窗口恢复到桌面后重读。");
        }
        if (frame != null) Object.Destroy(frame.Texture);
        frame = new Frame {Id = Guid.NewGuid().ToString("N"), Revision = state.Revision, Width = pixels.width,
            Height = pixels.height, NativeWidth = Screen.width, NativeHeight = Screen.height, Texture = pixels};
        var controls = new JArray();
        foreach (var control in Selectable.allSelectablesArray)
        {
            var nameInput = control as TMP_InputField;
            bool characterName = nameInput != null && !nameInput.readOnly && nameInput.GetComponentInParent<StatusBar>() != null;
            if (!(control is Button || control is Toggle || characterName) || !Reachable(control) || Restricted(control.gameObject)) continue;
            var point = Centre(control);
            string id = "u" + (controls.Count + 1);
            var row = new JObject {{"id", id}, {"x", (int)(point.x * frame.Width / Screen.width)},
                {"y", (int)((Screen.height - 1 - point.y) * frame.Height / Screen.height)}};
            if (characterName) row["kind"] = "character_name";
            foreach (var label in control.GetComponentsInChildren<TMP_Text>())
            {
                if (!VisibleLabel(label, control)) continue;
                row["label"] = label.GetParsedText();
                break;
            }
            frame.Controls[id] = point;
            controls.Add(row);
        }
        if ((string)state.View["overlay"] == "otherworld")
        {
            foreach (var card in Object.FindObjectsOfType<SecretHistories.Manifestations.CardManifestation>())
                AddMapTarget(card, controls, "map_card");
            foreach (var gate in Object.FindObjectsOfType<SecretHistories.UI.EgressThreshold>())
                AddMapTarget(gate, controls, "map_gate");
        }
        done(new JObject {{"frame", frame.Id}, {"revision", state.Revision}, {"scene", state.Scene},
            {"width", frame.Width}, {"height", frame.Height}, {"controls", controls},
            {"jpeg", Convert.ToBase64String(ImageConversion.EncodeToJPG(pixels, 90))}});
    }

    private static bool HasRenderedContent(Texture2D pixels)
    {
        var first = pixels.GetPixel(0, 0);
        for (int y = 1; y < pixels.height; y += Math.Max(1, pixels.height / 40))
            for (int x = 1; x < pixels.width; x += Math.Max(1, pixels.width / 64))
            {
                var p = pixels.GetPixel(x,y);
                if (Math.Abs(p.r-first.r) + Math.Abs(p.g-first.g) + Math.Abs(p.b-first.b) > 0.05f) return true;
            }
        return false;
    }

    private static bool VisibleLabel(TMP_Text label, Selectable owner)
    {
        if (!label.isActiveAndEnabled || label.canvas == null || label.canvasRenderer.cull ||
            label.canvasRenderer.GetInheritedAlpha() < 0.99f || label.color.a < 0.99f ||
            label.textInfo.characterCount == 0 || label.maxVisibleCharacters < label.textInfo.characterCount ||
            label.isTextTruncated) return false;
        var camera = label.canvas.renderMode == RenderMode.ScreenSpaceOverlay ? null : label.canvas.worldCamera;
        bool ink = false;
        for (int i = 0; i < label.textInfo.characterCount; i++)
        {
            var c = label.textInfo.characterInfo[i];
            if (char.IsWhiteSpace(c.character)) continue;
            if (!c.isVisible || c.color.a < 252 || (c.topRight - c.bottomLeft).sqrMagnitude < 0.01f) return false;
            var pixel = RectTransformUtility.WorldToScreenPoint(camera, label.transform.TransformPoint((c.bottomLeft+c.topRight)/2));
            if (pixel.x < 0 || pixel.y < 0 || pixel.x >= Screen.width || pixel.y >= Screen.height) return false;
            var hit = Hit(pixel);
            if (hit == null || hit.GetComponentInParent<Selectable>() != owner) return false;
            ink = true;
        }
        return ink;
    }

    private Vector2 Point(int x, int y)
    {
        if (x < 0 || y < 0 || x >= frame.Width || y >= frame.Height) throw new InvalidOperationException("坐标超出画面。");
        return new Vector2((x + 0.5f) * Screen.width / frame.Width, Screen.height - (y + 0.5f) * Screen.height / frame.Height);
    }

    private bool SamePatch(Texture2D now, Vector2 point)
    {
        int x = (int)(point.x * frame.Width / Screen.width), y = (int)(point.y * frame.Height / Screen.height);
        float diff = 0;
        for (int dx = -8; dx <= 8; dx += 2)
            for (int dy = -8; dy <= 8; dy += 2)
            {
                int u = Mathf.Clamp(x + dx, 0, now.width - 1), v = Mathf.Clamp(y + dy, 0, now.height - 1);
                var a = frame.Texture.GetPixel(u,v); var b = now.GetPixel(u,v);
                diff += Math.Abs(a.r-b.r) + Math.Abs(a.g-b.g) + Math.Abs(a.b-b.b);
            }
        return diff / (81 * 3) < 0.085f;
    }

    private void MovePointer(Vector2 point, float wheel = 0)
    {
        if (mouse == null) mouse = InputSystem.AddDevice<Mouse>("CultistMCPPointer");
        var state = new MouseState {position = point, delta = point-position, scroll = new Vector2(0,wheel)};
        InputSystem.QueueStateEvent(mouse, state);
        position = point;
    }

    internal void Release()
    {
        if (pointer != null)
        {
            if (pointer.pointerPress != null) ExecuteEvents.Execute(pointer.pointerPress, pointer, ExecuteEvents.pointerUpHandler);
            if (pointer.dragging && pointer.pointerDrag != null) ExecuteEvents.Execute(pointer.pointerDrag, pointer, ExecuteEvents.endDragHandler);
            pointer = null;
        }
    }

    internal void Dispose()
    {
        Release();
        if (mouse != null) InputSystem.RemoveDevice(mouse);
        if (frame != null) Object.Destroy(frame.Texture);
    }

    internal IEnumerator Gesture(JObject args, Action<JObject> done)
    {
        if (frame == null || (string)args["frame"] != frame.Id) throw new InvalidOperationException("请使用最近一次 view_screen 返回的画面。");
        yield return Rendered;
        var before = new Board();
        if (DeveloperPanelVisible() || before.Revision != frame.Revision || Screen.width != frame.NativeWidth || Screen.height != frame.NativeHeight)
            throw new InvalidOperationException("画面已变化，请重新查看。");
        Vector2 from;
        string control = (string)args["control"];
        if (control == null) from = Point((int)args["x"], (int)args["y"]);
        else if (!frame.Controls.TryGetValue(control, out from)) throw new InvalidOperationException("当前画面没有该控件。");
        string kind = (string)args["kind"];
        var to = from;
        if (kind == "drag")
        {
            string destination = (string)args["to_control"];
            if (destination == null) to = Point((int)args["to_x"],(int)args["to_y"]);
            else if (!frame.Controls.TryGetValue(destination, out to)) throw new InvalidOperationException("当前画面没有该目标控件。");
        }
        if (Restricted(Hit(from)) || Restricted(Hit(to))) throw new InvalidOperationException("此控件不属于游玩操作。");
        var now = Capture();
        try { if (!HasRenderedContent(now) || !SamePatch(now,from) || !SamePatch(now,to)) throw new InvalidOperationException("目标位置的画面已变化，请重新查看。"); }
        finally { Object.Destroy(now); }
        Board.BeginCommand();
        MovePointer(from);
        pointer = new PointerEventData(EventSystem.current) {pointerId = -1, button = PointerEventData.InputButton.Left,
            position = from, pressPosition = from, pointerCurrentRaycast = Raycast(from)};
        var hit = pointer.pointerCurrentRaycast.gameObject;
        if (hoverTarget != hit)
        {
            if (hoverTarget != null) ExecuteEvents.ExecuteHierarchy(hoverTarget,pointer,ExecuteEvents.pointerExitHandler);
            if (hit != null) ExecuteEvents.ExecuteHierarchy(hit,pointer,ExecuteEvents.pointerEnterHandler);
            hoverTarget = hit;
        }
        pointer.pointerEnter = hit;
        if (kind == "name")
        {
            var field = hit == null ? null : hit.GetComponentInParent<TMP_InputField>();
            string value = (string)args["text"];
            if (field == null || field.readOnly || field.GetComponentInParent<StatusBar>() == null ||
                !Reachable(field) || string.IsNullOrWhiteSpace(value) || value.Length > 80 || value.Any(char.IsControl))
                throw new InvalidOperationException("请选择状态栏上可编辑的角色姓名。");
            field.Select();
            field.ActivateInputField();
            yield return Rendered;
            if (!field.isFocused) throw new InvalidOperationException("游戏未激活姓名输入框。");
            field.ProcessEvent(Event.KeyboardEvent("^a"));
            foreach (char c in value) field.ProcessEvent(new Event {type = EventType.KeyDown, character = c});
            if (field.text != value) { field.DeactivateInputField(); throw new InvalidOperationException("游戏对输入的姓名进行了限制。"); }
            field.onSubmit.Invoke(field.text);
            field.GetComponentInParent<StatusBar>().ChangeCharacterName(field.text);
            field.DeactivateInputField();
            EventSystem.current.SetSelectedGameObject(null);
            field.ForceLabelUpdate();
            yield return Rendered;
            if (field.text != value || SecretHistories.UI.Watchman.Get<SecretHistories.Entities.Stable>().Protag().Name != value)
                throw new InvalidOperationException("游戏尚未确认姓名，请查看当前画面。");
        }
        else if (kind == "hover") { yield return new WaitForSecondsRealtime(0.25f); }
        else if (kind == "scroll")
        {
            int steps = (int)args["steps"];
            if (steps == 0 || Math.Abs(steps) > 5) throw new InvalidOperationException("滚轮步数为正负 1 到 5。");
            pointer.scrollDelta = new Vector2(0,steps);
            if (ExecuteEvents.GetEventHandler<IScrollHandler>(hit) != null)
                ExecuteEvents.ExecuteHierarchy(hit,pointer,ExecuteEvents.scrollHandler);
            else
            {
                for (int i = 0; i < Math.Abs(steps); i++)
                {
                    MovePointer(from, Math.Sign(steps) * 120f); yield return Rendered;
                    MovePointer(from); yield return Rendered;
                }
            }
        }
        else if (kind == "click" || kind == "double_click" || kind == "drag")
        {
            int clicks = kind == "double_click" ? 2 : 1;
            for (int i = 0; i < clicks; i++)
            {
                if (hit == null || Hit(from) != hit || Restricted(hit)) throw new InvalidOperationException("目标已变化。");
                pointer.pointerPressRaycast = pointer.pointerCurrentRaycast;
                pointer.clickTime = Time.unscaledTime;
                pointer.clickCount = i + 1;
                pointer.eligibleForClick = true;
                pointer.rawPointerPress = hit;
                var press = ExecuteEvents.ExecuteHierarchy(hit,pointer,ExecuteEvents.pointerDownHandler);
                pointer.pointerPress = press ?? ExecuteEvents.GetEventHandler<IPointerClickHandler>(hit);
                pointer.pointerDrag = ExecuteEvents.GetEventHandler<IDragHandler>(hit);
                if (pointer.pointerDrag != null) ExecuteEvents.Execute(pointer.pointerDrag,pointer,ExecuteEvents.initializePotentialDrag);
                yield return Rendered;
                if (kind == "drag")
                {
                    if (pointer.pointerDrag == null || (to-from).magnitude < EventSystem.current.pixelDragThreshold)
                        throw new InvalidOperationException("此位置无法开始拖动。");
                    pointer.eligibleForClick = false;
                    ExecuteEvents.Execute(pointer.pointerDrag,pointer,ExecuteEvents.beginDragHandler);
                    pointer.dragging = true;
                    for (int j = 1; j <= 8; j++)
                    {
                        var at = Vector2.Lerp(from,to,j/8f);
                        pointer.delta = at - pointer.position;
                        pointer.position = at;
                        MovePointer(at);
                        pointer.pointerCurrentRaycast = Raycast(at);
                        ExecuteEvents.Execute(pointer.pointerDrag,pointer,ExecuteEvents.dragHandler);
                        yield return Rendered;
                    }
                }
                pointer.pointerCurrentRaycast = Raycast(to);
                var released = pointer.pointerCurrentRaycast.gameObject;
                if (pointer.pointerPress != null) ExecuteEvents.Execute(pointer.pointerPress,pointer,ExecuteEvents.pointerUpHandler);
                var click = ExecuteEvents.GetEventHandler<IPointerClickHandler>(released);
                if (!Restricted(released) && pointer.eligibleForClick && click != null && click == pointer.pointerPress)
                    ExecuteEvents.Execute(click,pointer,ExecuteEvents.pointerClickHandler);
                pointer.pointerPress = null;
                if (pointer.dragging)
                {
                    if (released != null && !Restricted(released)) ExecuteEvents.ExecuteHierarchy(released,pointer,ExecuteEvents.dropHandler);
                    ExecuteEvents.Execute(pointer.pointerDrag,pointer,ExecuteEvents.endDragHandler);
                    pointer.dragging = false;
                }
                yield return Rendered;
            }
        }
        else throw new InvalidOperationException("未知画面操作。");
        yield return Rendered;
        var after = new Board();
        done(new JObject {{"phase","input_sent"},{"board",after.View},{"revision",after.Revision}});
    }
}
