// Built-in Windows UI Automation. No key injection, message entry or send API.
// Selectors are strict accessibility labels, not coordinates or CSS guesses.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Automation;

public static class MeoMeoChatNative
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr GetLastActivePopup(IntPtr hwnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder value, int count);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 65536 };
    static readonly HashSet<string> Platforms = new HashSet<string> { "zalo", "facebook", "messenger" };
    static readonly string[] AddressNames = { "Address and search bar", "Address and search", "Thanh địa chỉ và tìm kiếm", "Thanh địa chỉ" };
    static readonly string[] AddressIds = { "address and search bar", "addressEditBox", "omnibox" };
    static readonly string[] SearchNames = {
        "Search Messenger", "Search chats", "Search conversations", "Search contacts and groups",
        "Tìm kiếm trên Messenger", "Tìm kiếm cuộc trò chuyện", "Tìm kiếm đoạn chat",
        "Tìm bạn bè, nhóm, tin nhắn", "Tìm bạn bè, nhóm", "Tìm kiếm bạn bè và nhóm"
    };
    static readonly string[] ConversationContainers = {
        "Chats", "Conversations", "Recent chats", "Recent conversations", "Search conversations",
        "Cuộc trò chuyện", "Các cuộc trò chuyện", "Đoạn chat", "Các đoạn chat", "Trò chuyện", "Trò chuyện gần đây"
    };
    static readonly string[] HeaderNames = {
        "Conversation header", "Chat header", "Conversation information", "Chat information",
        "Thông tin cuộc trò chuyện", "Thông tin đoạn chat", "Tiêu đề cuộc trò chuyện"
    };
    static readonly string[] PersonNameLabels = {
        "Contact name", "Conversation name", "Chat name", "Display name",
        "Tên liên hệ", "Tên cuộc trò chuyện", "Tên đoạn chat", "Tên hiển thị"
    };
    static readonly string[] ComposerNames = {
        "Message", "Message...", "Message…", "Tin nhắn", "Nhập tin nhắn", "Nhập tin nhắn...", "Nhập tin nhắn…", "Nhắn tin"
    };
    static readonly string[] LoginNames = { "Log in", "Log In", "Login", "Sign in", "Đăng nhập", "Quét mã QR để đăng nhập" };

    sealed class Session
    {
        public AutomationElement Window;
        public AutomationElement Content;
        public int Hwnd;
        public int Pid;
        public long ProcessStarted;
        public string Origin;
    }

    sealed class Expired : Exception { }
    static Stopwatch Clock;
    static int Budget;
    static List<string> LaunchKinds;
    static void Check() { if (Clock.ElapsedMilliseconds >= Budget) throw new Expired(); }
    static string Fold(string value)
    {
        if (value == null) return "";
        string[] parts = value.Normalize(NormalizationForm.FormC).Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
        return String.Join(" ", parts).ToLowerInvariant();
    }
    static bool Named(string value, string[] names)
    {
        string folded = Fold(value);
        foreach (string name in names) if (folded == Fold(name)) return true;
        return false;
    }
    static bool SafeName(string value)
    {
        if (String.IsNullOrWhiteSpace(value) || value.Length > 100) return false;
        foreach (char ch in value) if (Char.IsControl(ch) || Char.GetUnicodeCategory(ch) == UnicodeCategory.Format) return false;
        return true;
    }
    static Dictionary<string, object> Result(string status) { return new Dictionary<string, object> { { "status", status } }; }
    static string Text(Dictionary<string, object> obj, string key)
    {
        object value;
        return obj.TryGetValue(key, out value) && value is string ? (string)value : "";
    }
    static int Number(Dictionary<string, object> obj, string key)
    {
        object value;
        return obj.TryGetValue(key, out value) ? Convert.ToInt32(value, CultureInfo.InvariantCulture) : 0;
    }
    static long LongNumber(Dictionary<string, object> obj, string key)
    {
        object value;
        return obj.TryGetValue(key, out value) ? Convert.ToInt64(value, CultureInfo.InvariantCulture) : 0;
    }
    static bool SameRuntime(AutomationElement element, object value)
    {
        ArrayList list = value as ArrayList;
        if (element == null || list == null || list.Count > 32) return false;
        int[] current = element.GetRuntimeId();
        if (list.Count != current.Length) return false;
        for (int i = 0; i < current.Length; i++) if (Convert.ToInt32(list[i], CultureInfo.InvariantCulture) != current[i]) return false;
        return true;
    }
    static object Field(Dictionary<string, object> obj, string key) { object value; return obj.TryGetValue(key, out value) ? value : null; }
    static bool Flag(Dictionary<string, object> obj, string key) { return Field(obj, key) is bool && (bool)Field(obj, key); }
    static string OfficialUrl(string platform)
    {
        if (platform == "zalo") return "https://chat.zalo.me/";
        if (platform == "messenger") return "https://www.facebook.com/messages/";
        if (platform == "facebook") return "https://www.facebook.com/";
        return "";
    }
    static string VerifiedOrigin(string value, string platform)
    {
        Uri uri;
        if (!Uri.TryCreate(value, UriKind.Absolute, out uri) || uri.Scheme != "https" ||
            !String.IsNullOrEmpty(uri.UserInfo) || !uri.IsDefaultPort) return "";
        string host = uri.IdnHost.ToLowerInvariant();
        if (platform == "zalo" && host == "chat.zalo.me") return "https://chat.zalo.me";
        if (platform == "messenger" && (host == "www.messenger.com" || host == "messenger.com")) return "https://" + host;
        if (platform == "messenger" && (host == "www.facebook.com" || host == "facebook.com") &&
            (uri.AbsolutePath == "/messages" || uri.AbsolutePath.StartsWith("/messages/", StringComparison.Ordinal))) return "https://" + host + "/messages";
        if (platform == "facebook" && (host == "www.facebook.com" || host == "facebook.com")) return "https://" + host;
        return "";
    }
    static bool PathEquals(string left, string right)
    {
        return !String.IsNullOrEmpty(left) && !String.IsNullOrEmpty(right) &&
            String.Equals(Path.GetFullPath(left), Path.GetFullPath(right), StringComparison.OrdinalIgnoreCase);
    }
    static string ZaloPath() { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Zalo\Zalo.exe"); }
    static string ProcessKind(int pid, out long started)
    {
        started = 0;
        using (Process process = Process.GetProcessById(pid))
        {
            string executable = process.MainModule.FileName;
            started = process.StartTime.ToUniversalTime().Ticks;
            if (PathEquals(executable, ZaloPath())) return "zalo";
            foreach (string basePath in new string[] {
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData) })
            {
                if (String.IsNullOrEmpty(basePath)) continue;
                if (PathEquals(executable, Path.Combine(basePath, @"Google\Chrome\Application\chrome.exe")) ||
                    PathEquals(executable, Path.Combine(basePath, @"Microsoft\Edge\Application\msedge.exe"))) return "browser";
            }
        }
        return "";
    }
    // Bounded breadth-first control-tree walk. Never read text/message bodies.
    static List<AutomationElement> Elements(AutomationElement root, int maximum, bool stopAtDocuments)
    {
        List<AutomationElement> result = new List<AutomationElement>();
        Queue<AutomationElement> pending = new Queue<AutomationElement>();
        pending.Enqueue(root);
        TreeWalker walker = TreeWalker.ControlViewWalker;
        int visited = 0;
        while (pending.Count > 0 && visited < maximum)
        {
            Check();
            AutomationElement current = pending.Dequeue();
            if (current != root)
            {
                visited++;
                result.Add(current);
                if (stopAtDocuments && current.Current.ControlType == ControlType.Document) continue;
            }
            AutomationElement child = walker.GetFirstChild(current);
            while (child != null && visited + pending.Count < maximum)
            {
                Check();
                pending.Enqueue(child);
                child = walker.GetNextSibling(child);
            }
        }
        return result;
    }
    static bool Usable(AutomationElement element)
    {
        return element.Current.IsEnabled && !element.Current.IsOffscreen && !element.Current.IsPassword;
    }
    static string Value(AutomationElement element)
    {
        object pattern;
        if (element.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)) return ((ValuePattern)pattern).Current.Value ?? "";
        return "";
    }
    static Session VerifyWindow(AutomationElement window, string platform)
    {
        Check();
        int hwnd = window.Current.NativeWindowHandle;
        int pid = window.Current.ProcessId;
        long started;
        string kind = ProcessKind(pid, out started);
        if (hwnd == 0 || !IsWindowVisible(new IntPtr(hwnd)) || !window.Current.IsEnabled || window.Current.IsPassword) return null;
        if (kind == "zalo" && platform == "zalo")
            return new Session { Window = window, Content = window, Hwnd = hwnd, Pid = pid, ProcessStarted = started, Origin = "desktop:zalo" };
        if (kind != "browser") return null;
        List<AutomationElement> outer = Elements(window, 250, true);
        AutomationElement address = null;
        List<AutomationElement> documents = new List<AutomationElement>();
        foreach (AutomationElement element in outer)
        {
            Check();
            if (element.Current.ControlType == ControlType.Edit && Usable(element) &&
                (Named(element.Current.Name, AddressNames) || Named(element.Current.AutomationId, AddressIds)))
            {
                if (address != null) return null;
                address = element;
            }
            if (element.Current.ControlType == ControlType.Document && Usable(element)) documents.Add(element);
        }
        if (address == null || documents.Count != 1) return null;
        string origin = VerifiedOrigin(Value(address), platform);
        // Never trust a window title, an inactive tab title, or an embedded iframe.
        if (origin == "" || VerifiedOrigin(Value(documents[0]), platform) != origin) return null;
        return new Session { Window = window, Content = documents[0], Hwnd = hwnd, Pid = pid, ProcessStarted = started, Origin = origin };
    }
    static List<Session> Sessions(string platform)
    {
        List<Session> found = new List<Session>();
        AutomationElementCollection windows = AutomationElement.RootElement.FindAll(TreeScope.Children, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Window));
        for (int i = 0; i < windows.Count && i < 80; i++)
        {
            Check();
            try { Session session = VerifyWindow(windows[i], platform); if (session != null) found.Add(session); }
            catch (Expired) { throw; }
            catch (Exception) { /* Unreadable/elevated/closing window is not trusted. */ }
        }
        return found;
    }
    static bool SafeForeground()
    {
        AutomationElement focused = AutomationElement.FocusedElement;
        if (focused != null && focused.Current.IsPassword) return false;
        IntPtr foreground = GetForegroundWindow();
        if (foreground == IntPtr.Zero) return false;
        StringBuilder className = new StringBuilder(256);
        GetClassName(foreground, className, className.Capacity);
        return className.ToString() != "#32770";
    }
    static bool Focus(Session session)
    {
        if (!SafeForeground()) return false;
        IntPtr hwnd = new IntPtr(session.Hwnd);
        IntPtr popup = GetLastActivePopup(hwnd);
        if (popup != hwnd && IsWindowVisible(popup)) return false;
        object pattern;
        if (session.Window.TryGetCurrentPattern(WindowPattern.Pattern, out pattern) && ((WindowPattern)pattern).Current.IsModal) return false;
        ShowWindowAsync(hwnd, 9); // Restore only this verified window.
        SetForegroundWindow(hwnd);
        for (int i = 0; i < 5; i++)
        {
            Check();
            if (GetForegroundWindow() == hwnd) return SafeForeground();
            Thread.Sleep(40);
        }
        return false;
    }
    static bool LoginRequired(Session session)
    {
        foreach (AutomationElement element in Elements(session.Content, 250, true))
        {
            if (element.Current.IsPassword && element.Current.IsEnabled && !element.Current.IsOffscreen) return true;
            if (!Usable(element)) continue;
            ControlType role = element.Current.ControlType;
            if ((role == ControlType.Button || role == ControlType.Hyperlink) && Named(element.Current.Name, LoginNames)) return true;
        }
        return false;
    }
    static AutomationElement SearchBox(Session session)
    {
        AutomationElement found = null;
        foreach (AutomationElement element in Elements(session.Content, 650, true))
        {
            if (element.Current.ControlType != ControlType.Edit || !Usable(element) ||
                !Named(element.Current.Name, SearchNames)) continue;
            object pattern;
            if (!element.TryGetCurrentPattern(ValuePattern.Pattern, out pattern) || ((ValuePattern)pattern).Current.IsReadOnly) continue;
            if (found != null) return null;
            found = element;
        }
        return found;
    }
    static bool StillVerified(Session session, string platform)
    {
        if (GetForegroundWindow() != new IntPtr(session.Hwnd) || !SafeForeground()) return false;
        Session current = VerifyWindow(session.Window, platform);
        return current != null && current.Pid == session.Pid && current.ProcessStarted == session.ProcessStarted && current.Origin == session.Origin;
    }
    static List<Dictionary<string, object>> Candidates(Session session, string query)
    {
        List<Dictionary<string, object>> result = new List<Dictionary<string, object>>();
        HashSet<string> seen = new HashSet<string>();
        foreach (AutomationElement container in Elements(session.Content, 650, true))
        {
            ControlType role = container.Current.ControlType;
            if ((role != ControlType.List && role != ControlType.Group) || !Usable(container) ||
                !Named(container.Current.Name, ConversationContainers)) continue;
            foreach (AutomationElement item in Elements(container, 120, true))
            {
                if (result.Count >= 20) return result;
                // A label on a generic button/text node does not prove a contact.
                if (item.Current.ControlType != ControlType.ListItem || !Usable(item)) continue;
                string name = CandidateName(item);
                if (!SafeName(name) || Fold(name).IndexOf(Fold(query), StringComparison.Ordinal) < 0) continue;
                object pattern;
                if (!item.TryGetCurrentPattern(InvokePattern.Pattern, out pattern) && !item.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pattern)) continue;
                string runtime = String.Join(",", item.GetRuntimeId());
                if (!seen.Add(runtime)) continue;
                result.Add(new Dictionary<string, object> {
                    { "name", name.Normalize(NormalizationForm.FormC) }, { "existing_conversation", true },
                    { "identity", new Dictionary<string, object> {
                        { "hwnd", session.Hwnd }, { "pid", session.Pid }, { "started", session.ProcessStarted },
                        { "origin", session.Origin }, { "runtime", item.GetRuntimeId() },
                        { "container_runtime", container.GetRuntimeId() }, { "content_runtime", session.Content.GetRuntimeId() }
                    } }
                });
            }
        }
        return result;
    }
    static string CandidateName(AutomationElement item)
    {
        // Do not return an aggregated ListItem.Name: providers commonly combine
        // a contact with the latest private message. Require an explicit name
        // label; if the provider omits it, identity is unsupported, not guessed.
        AutomationElement label = item.Current.LabeledBy;
        if (label != null && Named(label.Current.Name, PersonNameLabels)) return item.Current.Name;
        string found = "";
        foreach (AutomationElement child in Elements(item, 24, true))
        {
            if (child.Current.ControlType != ControlType.Text || !Usable(child)) continue;
            label = child.Current.LabeledBy;
            if (label == null || !Named(label.Current.Name, PersonNameLabels)) continue;
            string value = child.Current.Name;
            if (!SafeName(value) || found != "") return "";
            found = value;
        }
        return found;
    }
    static bool ConversationConfirmed(Session session, string name)
    {
        bool header = false, composer = false;
        foreach (AutomationElement element in Elements(session.Content, 700, true))
        {
            if (!Usable(element)) continue;
            ControlType role = element.Current.ControlType;
            if ((role == ControlType.Edit || role == ControlType.Document) && Named(element.Current.Name, ComposerNames)) composer = true;
            if ((role == ControlType.Header || role == ControlType.Group) &&
                (Named(element.Current.Name, HeaderNames) || (role == ControlType.Header && Fold(element.Current.Name) == Fold(name))))
            {
                if (Fold(element.Current.Name) == Fold(name)) header = true;
                foreach (AutomationElement child in Elements(element, 30, true))
                    if (child.Current.ControlType == ControlType.Text && Usable(child) && Fold(child.Current.Name) == Fold(name)) header = true;
            }
        }
        return header && composer;
    }
    static bool Launch(Dictionary<string, object> request, string platform, bool desktop)
    {
        string kind = desktop ? "desktop" : "web";
        if (!Flag(request, "allow_" + kind + "_launch") || LaunchKinds.Contains(kind)) return false;
        Check();
        string target = desktop ? ZaloPath() : OfficialUrl(platform);
        if ((desktop && (platform != "zalo" || !File.Exists(target))) || target == "") return false;
        // Mark before dispatch: a subsequent error never justifies another launch.
        LaunchKinds.Add(kind);
        Process launched = Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
        if (launched != null) launched.Dispose();
        return true;
    }
    static Session WebSession(List<Session> sessions)
    {
        Session single = null;
        foreach (Session session in sessions)
        {
            if (session.Origin == "desktop:zalo") continue;
            if (single != null) return null; // More than one logged-in origin/account.
            single = session;
        }
        return single;
    }
    static Dictionary<string, object> Run(Dictionary<string, object> request)
    {
        string platform = Text(request, "platform"), op = Text(request, "op");
        if (!Platforms.Contains(platform) || (op != "open" && op != "search" && op != "select")) return Result("unsupported");
        string contact = Text(request, "contact");
        if (op != "open" && !SafeName(contact)) return Result("unsupported");
        if (!SafeForeground()) return Result("unsafe_focus");
        List<Session> sessions = Sessions(platform);
        Session selected = null;
        if (op == "select")
        {
            Dictionary<string, object> identity = Field(request, "identity") as Dictionary<string, object>;
            if (identity == null) return Result("identity_uncertain");
            foreach (Session session in sessions)
                if (session.Hwnd == Number(identity, "hwnd") && session.Pid == Number(identity, "pid") &&
                    session.ProcessStarted == LongNumber(identity, "started") && session.Origin == Text(identity, "origin") &&
                    SameRuntime(session.Content, Field(identity, "content_runtime"))) selected = session;
            if (selected == null || !Focus(selected) || !StillVerified(selected, platform)) return Result("identity_uncertain");
            if (LoginRequired(selected)) return Result("login_required");
            AutomationElement chosen = null;
            foreach (AutomationElement container in Elements(selected.Content, 650, true))
            {
                if (!SameRuntime(container, Field(identity, "container_runtime")) || !Named(container.Current.Name, ConversationContainers)) continue;
                foreach (AutomationElement item in Elements(container, 120, true))
                    if (item.Current.ControlType == ControlType.ListItem && Usable(item) &&
                        SameRuntime(item, Field(identity, "runtime")) && Fold(CandidateName(item)) == Fold(contact)) chosen = item;
            }
            if (chosen == null || !StillVerified(selected, platform)) return Result("identity_uncertain");
            object pattern;
            // Exactly one action. Never repeat a possibly successful click.
            if (chosen.TryGetCurrentPattern(InvokePattern.Pattern, out pattern)) ((InvokePattern)pattern).Invoke();
            else if (chosen.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pattern)) ((SelectionItemPattern)pattern).Select();
            else return Result("unsupported");
            for (int i = 0; i < 10; i++)
            {
                Check();
                Thread.Sleep(150);
                if (!StillVerified(selected, platform)) return Result("identity_uncertain");
                if (ConversationConfirmed(selected, contact)) return Result("chat_opened");
            }
            return Result("identity_uncertain");
        }
        // Prefer the foreground verified session. Never guess between accounts.
        foreach (Session session in sessions) if (session.Hwnd == GetForegroundWindow().ToInt32()) selected = session;
        if (selected == null && sessions.Count == 1) selected = sessions[0];
        if (selected == null && sessions.Count > 1) return Result("identity_uncertain");
        if (selected == null && op == "search" && sessions.Count == 0)
        {
            // A preceding open may still be creating its normal interactive UI.
            for (int i = 0; i < 6 && selected == null; i++)
            {
                Check(); Thread.Sleep(180);
                sessions = Sessions(platform);
                if (sessions.Count == 1) selected = sessions[0];
                else if (sessions.Count > 1) return Result("identity_uncertain");
            }
        }
        if (selected == null && sessions.Count == 0 && op == "search" && platform == "zalo" &&
            !Flag(request, "allow_desktop_launch") && Flag(request, "allow_web_launch"))
        {
            // A newly launched desktop app did not expose a trusted controllable
            // window. Try the official web UI once, without touching that app.
            if (Launch(request, platform, false))
            {
                for (int i = 0; i < 8 && selected == null; i++)
                {
                    Check(); Thread.Sleep(180);
                    List<Session> current = Sessions(platform);
                    selected = WebSession(current);
                    int count = 0;
                    foreach (Session session in current) if (session.Origin != "desktop:zalo") count++;
                    if (count > 1) return Result("identity_uncertain");
                }
            }
        }
        if (selected == null)
        {
            if (op != "open") return Result("unsupported");
            if (platform == "zalo" && File.Exists(ZaloPath()) && Launch(request, platform, true)) return Result("opened");
            return Result(Launch(request, platform, false) ? "opened" : "unsupported");
        }
        if (!Focus(selected) || !StillVerified(selected, platform)) return Result("unsafe_focus");
        if (LoginRequired(selected)) return Result("login_required");
        AutomationElement search = SearchBox(selected);
        if (search == null && selected.Origin == "desktop:zalo")
        {
            // A verified desktop app without a controllable search field may use
            // its official web fallback. Never do this for login/dialog failures.
            Session web = WebSession(sessions);
            if (web == null)
            {
                int webCount = 0;
                foreach (Session session in sessions) if (session.Origin != "desktop:zalo") webCount++;
                if (webCount > 1) return Result("identity_uncertain");
                if (!Launch(request, platform, false)) return Result("unsupported");
                for (int i = 0; i < 8 && web == null; i++)
                {
                    Check(); Thread.Sleep(180);
                    List<Session> current = Sessions(platform);
                    web = WebSession(current);
                    int count = 0;
                    foreach (Session session in current) if (session.Origin != "desktop:zalo") count++;
                    if (count > 1) return Result("identity_uncertain");
                }
                if (web == null) return Result(op == "open" ? "opened" : "unsupported");
            }
            selected = web;
            if (!Focus(selected) || !StillVerified(selected, platform)) return Result("unsafe_focus");
            if (LoginRequired(selected)) return Result("login_required");
            search = SearchBox(selected);
        }
        // Opening an official Facebook page does not require a Messenger search.
        if (op == "open") return Result("ready");
        if (search == null) return Result("unsupported");
        if (!StillVerified(selected, platform) || !Usable(search)) return Result("identity_uncertain");
        object searchPattern;
        if (!search.TryGetCurrentPattern(ValuePattern.Pattern, out searchPattern)) return Result("unsupported");
        ((ValuePattern)searchPattern).SetValue(contact);
        // Wait for the verified search input to accept the exact Unicode query.
        // A stale pre-search list is never treated as a search result.
        Thread.Sleep(350);
        if (Fold(Value(search)) != Fold(contact) || !StillVerified(selected, platform)) return Result("identity_uncertain");
        List<Dictionary<string, object>> last = null;
        string stable = "";
        for (int i = 0; i < 8; i++)
        {
            Check();
            List<Dictionary<string, object>> current = Candidates(selected, contact);
            string fingerprint = Json.Serialize(current);
            if (last != null && fingerprint == stable && current.Count > 0)
            {
                // Visible UIA rows do not establish uniqueness across virtualized
                // or offscreen results. Require an owner's numbered selection,
                // even for one visible exact name, until completeness is proven.
                Dictionary<string, object> result = Result("identity_uncertain"); result["candidates"] = current; return result;
            }
            stable = fingerprint; last = current;
            Thread.Sleep(180);
            if (!StillVerified(selected, platform) || Fold(Value(search)) != Fold(contact)) return Result("identity_uncertain");
        }
        // No accessible, explicitly labelled existing-conversation results.
        // Do not claim the person's account does not exist.
        return Result("unsupported");
    }
    static string EncodeResult(Dictionary<string, object> result)
    {
        if (LaunchKinds != null && LaunchKinds.Count > 0) result["launch_kinds"] = LaunchKinds;
        return Json.Serialize(result);
    }
    public static string Execute(string input)
    {
        try
        {
            Dictionary<string, object> request = Json.Deserialize<Dictionary<string, object>>(input);
            Budget = Math.Max(1, Math.Min(10000, Number(request, "budget_ms")));
            Clock = Stopwatch.StartNew();
            LaunchKinds = new List<string>();
            return EncodeResult(Run(request));
        }
        catch (Expired) { return EncodeResult(Result("timeout")); }
        catch (Exception) { return EncodeResult(Result("error")); }
    }
    public static string SelfTest()
    {
        // Pure syntax/protocol self-test. No UI tree access, process launch or input.
        int checks = 0;
        if (VerifiedOrigin("https://chat.zalo.me/", "zalo") != "https://chat.zalo.me") throw new Exception(); checks++;
        foreach (string bad in new string[] { "http://chat.zalo.me/", "https://chat.zalo.me.evil.test/", "https://evil.test/chat.zalo.me", "https://user@chat.zalo.me/", "https://chat.zalo.me:444/", "file:///C:/x" })
        { if (VerifiedOrigin(bad, "zalo") != "") throw new Exception(); checks++; }
        if (VerifiedOrigin("https://www.messenger.com/", "messenger") == "") throw new Exception(); checks++;
        if (VerifiedOrigin("https://www.facebook.com/", "facebook") == "") throw new Exception(); checks++;
        if (VerifiedOrigin("https://www.facebook.com/messages/t/123", "messenger") == "") throw new Exception(); checks++;
        if (VerifiedOrigin("https://www.facebook.com/messages.fake/", "messenger") != "") throw new Exception(); checks++;
        if (VerifiedOrigin("https://www.facebook.com/", "messenger") != "") throw new Exception(); checks++;
        if (Fold("  Nguyễn   AN ") != Fold("Nguyễn an")) throw new Exception(); checks++;
        if (SafeName("An\nSecret") || SafeName("\u200bAn") || !SafeName("Nguyễn An")) throw new Exception(); checks++;
        if (OfficialUrl("invalid") != "") throw new Exception(); checks++;
        if (OfficialUrl("messenger") != "https://www.facebook.com/messages/") throw new Exception(); checks++;
        return Json.Serialize(new Dictionary<string, object> { { "status", "selftest_pass" }, { "checks", checks }, { "ui_actions", 0 } });
    }
}
