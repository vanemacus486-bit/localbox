// C# 5 / .NET Framework 4.7+. Build as a WinForms executable in the project root.
// References: System.Windows.Forms, System.Drawing, System.Net.Http,
// System.Web.Extensions, Microsoft.Web.WebView2.Core, Microsoft.Web.WebView2.WinForms.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Http;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class BridgeApp
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    internal static bool Smoke;
    internal static bool SmokeHold;
    internal static bool AccountTest;
    internal static int DebugPort;
    internal static int ExitCode;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string path);

    [STAThread]
    private static int Main(string[] args)
    {
        Smoke = Array.Exists(args, delegate(string a) { return a == "--smoke-test"; });
        AccountTest = Smoke && Array.Exists(args, delegate(string a) { return a == "--account-test"; });
        if (AccountTest && !File.Exists(Path.Combine(Root, ".bridge-isolated-test"))) return 2;
        try
        {
            SmokeHold = Smoke && Array.Exists(args, delegate(string a) { return a == "--smoke-hold"; });
            if (Smoke)
            {
                foreach (string arg in args)
                {
                    if (!arg.StartsWith("--debug-port=", StringComparison.Ordinal)) continue;
                    int port;
                    if (!int.TryParse(arg.Substring("--debug-port=".Length), out port) || port < 1 || port > 65535)
                        throw new ArgumentException("--debug-port must be between 1 and 65535.");
                    DebugPort = port;
                }
            }
            if (!SetDllDirectory(Path.Combine(Root, "desktop", "runtime")))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            return Run();
        }
        catch (Exception ex)
        {
            ExitCode = 1;
            if (Smoke)
            {
                try
                {
                    Dictionary<string, object> result = EmptyResult();
                    result["errors"] = new string[] { ex.ToString() };
                    SaveResult(result);
                }
                catch { }
            }
            else MessageBox.Show(ex.Message, "Local Box", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return ExitCode;
        }
    }

    // Keep WebView2 type loading inside the startup exception boundary.
    [MethodImpl(MethodImplOptions.NoInlining)]
    private static int Run()
    {
        string identity;
        using (SHA256 hash = SHA256.Create())
            identity = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(
                Path.GetFullPath(Root).TrimEnd('\\').ToUpperInvariant()))).Replace("-", "");
        string name = @"Local\Bridge_" + identity + (Smoke ? "_Smoke" : "");
        bool created;
        using (Mutex mutex = new Mutex(true, name + "_Mutex", out created))
        using (EventWaitHandle activate = new EventWaitHandle(false, EventResetMode.AutoReset, name + "_Activate"))
        {
            if (!created)
            {
                activate.Set();
                return Smoke ? 2 : 0;
            }
            try
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (BridgeForm form = new BridgeForm(activate)) Application.Run(form);
                return ExitCode;
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    internal static Dictionary<string, object> EmptyResult()
    {
        return new Dictionary<string, object> {
            { "ok", false }, { "title", "" }, { "url", "" }, { "cards", 0 },
            { "ready", "" }, { "localStorage", false }, { "ping", null },
            { "errors", new List<object>() }, { "resolverOwned", false }, { "pid", 0 }
        };
    }

    internal static void SaveResult(Dictionary<string, object> result)
    {
        string desktop = Path.Combine(Root, "desktop");
        Directory.CreateDirectory(desktop);
        File.WriteAllText(Path.Combine(desktop, "smoke-result.json"), Json.Serialize(result), new UTF8Encoding(false));
    }
}

internal sealed class BridgeForm : Form
{
    private const string PingUrl = "http://127.0.0.1:9021/ping";
    private readonly EventWaitHandle activate;
    private readonly System.Windows.Forms.Timer activationTimer = new System.Windows.Forms.Timer();
    private readonly System.Windows.Forms.Timer smokeTimer = new System.Windows.Forms.Timer();
    private NotifyIcon libraryNotification;
    private readonly SemaphoreSlim resolverGate = new SemaphoreSlim(1, 1);
    private readonly CancellationTokenSource closingToken = new CancellationTokenSource();
    private readonly HttpClient http;
    private readonly Label startupStatus = new Label();
    private readonly Panel splash = new Panel();
    private string htmlPath = Path.Combine(BridgeApp.Root, "douyin_data", "Bridge.html");
    private Process accountProcess;
    private ResolverJob accountJob;
    private readonly string python = Path.Combine(BridgeApp.Root, "venv", "Scripts", "pythonw.exe");
    private readonly string profile;
    private readonly Dictionary<string, object> smokeResult = BridgeApp.EmptyResult();
    private WebView2 web;
    private Process resolverProcess;
    private ResolverJob resolverJob;
    private bool resolverOwned;
    private int resolverPid;
    private bool closing;
    private bool allowClose;
    private bool smokeRunning;
    private bool fullScreen;
    private Rectangle captionRestoreBounds;
    private Padding savedPadding;
    private FormBorderStyle savedBorder;
    private FormWindowState savedState;
    private Rectangle savedBounds;
    private Task initialization;
    private Task servicesInitialization;
    private Exception servicesError;
    private bool servicesReady;
    private readonly SemaphoreSlim pageGate = new SemaphoreSlim(1, 1);
    private CoreWebView2Environment environment;

    internal BridgeForm(EventWaitHandle activation)
    {
        activate = activation;
        SuspendLayout();
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        Text = "Local Box";
        BackColor = Color.FromArgb(11, 11, 12);
        Padding = new Padding(3, 0, 3, 3);
        ClientSize = new Size(1200, 760);
        MinimumSize = new Size(900, 640);
        StartPosition = FormStartPosition.CenterScreen;
        // Plain dark backdrop with one status line: no opening animation or fade.
        splash.Dock = DockStyle.Fill;
        splash.BackColor = Color.FromArgb(11, 11, 12);
        startupStatus.Dock = DockStyle.Fill;
        startupStatus.BackColor = Color.FromArgb(11, 11, 12);
        startupStatus.TextAlign = ContentAlignment.MiddleCenter;
        startupStatus.ForeColor = Color.FromArgb(148, 148, 152);
        startupStatus.Font = new Font("Microsoft YaHei UI", 10.5F);
        startupStatus.Text = "正在启动…";
        splash.Controls.Add(startupStatus);
        Controls.Add(splash);
        ResumeLayout(false);
        string iconPath = Path.Combine(BridgeApp.Root, "assets", "LocalBox.ico");
        if (File.Exists(iconPath))
        {
            using (Icon icon = new Icon(iconPath)) Icon = (Icon)icon.Clone();
        }
        profile = BridgeApp.Smoke
            ? Path.Combine(Path.GetTempPath(), "Bridge-smoke-" + Guid.NewGuid().ToString("N"))
            : Path.Combine(BridgeApp.Root, "desktop", "profile");
        http = new HttpClient(new HttpClientHandler { UseProxy = false });
        http.Timeout = TimeSpan.FromMilliseconds(900);
        activationTimer.Interval = 250;
        activationTimer.Tick += delegate
        {
            try
            {
                if (!closing && activate.WaitOne(0))
                {
                    if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                    Show();
                    Activate();
                    NativeMethods.SetForegroundWindow(Handle);
                    if (web != null && !web.ContainsFocus) web.Focus();
                }
            }
            catch (Exception ex) { Report(ex, false); }
        };
        activationTimer.Start();
        smokeTimer.Interval = BridgeApp.SmokeHold ? 180000 : 90000;
        smokeTimer.Tick += delegate
        {
            smokeTimer.Stop();
            Report(new TimeoutException("Smoke test startup exceeded its time limit."), true);
        };
        Shown += delegate
        {
            // Designer-style DPI scaling happens before Shown. Clamp the resulting
            // physical window to the actual monitor, including small laptops.
            Rectangle work = Screen.FromControl(this).WorkingArea;
            MinimumSize = new Size(Math.Min(MinimumSize.Width, work.Width), Math.Min(MinimumSize.Height, work.Height));
            Size = new Size(Math.Min(Width, work.Width), Math.Min(Height, work.Height));
            Location = new Point(work.Left + (work.Width - Width) / 2, work.Top + (work.Height - Height) / 2);
            if (BridgeApp.Smoke) smokeTimer.Start();
            initialization = InitializeAsync();
        };
        FormClosing += OnClosing;
    }

    // Keep the native resizable frame and snapping; remove only the separate caption.
    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x0112 && !fullScreen)
        {
            long command = m.WParam.ToInt64() & 0xFFF0;
            if ((command == 0xF030 || command == 0xF020) && WindowState == FormWindowState.Normal)
                captionRestoreBounds = Bounds;
            if (command == 0xF120 && WindowState != FormWindowState.Normal && !captionRestoreBounds.IsEmpty)
            {
                Rectangle restore = captionRestoreBounds;
                base.WndProc(ref m);
                Bounds = restore;
                return;
            }
        }
        if (m.Msg == 0x0084 && !fullScreen && WindowState == FormWindowState.Normal)
        {
            Point point = PointToClient(new Point(unchecked((short)(m.LParam.ToInt64() & 0xFFFF)),
                unchecked((short)((m.LParam.ToInt64() >> 16) & 0xFFFF))));
            int edge = Math.Max(Padding.Left, 4);
            bool left = point.X < edge, right = point.X >= ClientSize.Width - edge;
            bool top = point.Y < 3, bottom = point.Y >= ClientSize.Height - edge;
            if (left || right || top || bottom)
            {
                m.Result = new IntPtr(top ? (left ? 13 : right ? 14 : 12) :
                    bottom ? (left ? 16 : right ? 17 : 15) : left ? 10 : 11);
                return;
            }
        }
        if (m.Msg == 0x0083 && m.WParam != IntPtr.Zero && !fullScreen)
        {
            if (WindowState == FormWindowState.Maximized)
            {
                Rectangle area = Screen.FromHandle(Handle).WorkingArea;
                NativeMethods.Rect client = new NativeMethods.Rect { Left = area.Left, Top = area.Top, Right = area.Right, Bottom = area.Bottom };
                Marshal.StructureToPtr(client, m.LParam, false);
            }
            m.Result = IntPtr.Zero;
            return;
        }
        base.WndProc(ref m);
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        try { int dark = 1; NativeMethods.DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int)); }
        catch (DllNotFoundException) { }
        catch (EntryPointNotFoundException) { }
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        if (WindowState != FormWindowState.Minimized && web != null && web.IsHandleCreated)
        {
            NativeMethods.SetWindowPos(web.Handle, IntPtr.Zero, Padding.Left, Padding.Top,
                Math.Max(0, ClientSize.Width - Padding.Horizontal), Math.Max(0, ClientSize.Height - Padding.Vertical), 0x0014);
        }
        PublishWindowState();
    }

    private void PublishWindowState()
    {
        if (closing || web == null || web.CoreWebView2 == null) return;
        web.CoreWebView2.PostWebMessageAsJson(BridgeApp.Json.Serialize(new Dictionary<string, object> {
            { "bridgeWindowState", true }, { "maximized", WindowState == FormWindowState.Maximized }
        }));
    }

    private async Task InitializeAsync()
    {
        try
        {
            RequireFile(python);
            if (!BridgeApp.Smoke || BridgeApp.AccountTest)
            {
                startupStatus.Text = "正在准备本地资料…";
                await PrepareAccountPageAsync();
            }
            else
            {
                // Managed preparation already prepares home AND selected-account secrets.
                // Read-only smoke still needs the historical local capability step.
                await RunSetupAsync("bridge_private.py", "", 10000);
            }
            RequireFile(htmlPath);
            closingToken.Token.ThrowIfCancellationRequested();
            // Account recovery, page migration and local capabilities are mandatory
            // before navigation. Listening services are not: prepare them alongside WebView.
            StartServices();
            startupStatus.Text = "正在加载本地视频库…";
            Directory.CreateDirectory(profile);
            // Retain the file:// origin. A debug port is opt-in for smoke only.
            CoreWebView2EnvironmentOptions options = new CoreWebView2EnvironmentOptions();
            if (BridgeApp.Smoke && BridgeApp.DebugPort != 0)
                options.AdditionalBrowserArguments = "--remote-debugging-port=" + BridgeApp.DebugPort;
            environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            closingToken.Token.ThrowIfCancellationRequested();
            web = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(web);
            splash.BringToFront();
            await web.EnsureCoreWebView2Async(environment);
            // Match the dark page backdrop before the first paint to avoid a white frame.
            web.DefaultBackgroundColor = Color.FromArgb(11, 11, 12);
            closingToken.Token.ThrowIfCancellationRequested();
            web.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = true;
            web.CoreWebView2.NavigationStarting += OnNavigationStarting;
            web.CoreWebView2.FrameNavigationStarting += OnFrameNavigationStarting;
            web.CoreWebView2.NewWindowRequested += OnNewWindowRequested;
            web.CoreWebView2.ContainsFullScreenElementChanged += OnFullScreenChanged;
            web.CoreWebView2.NavigationCompleted += OnNavigationCompleted;
            web.CoreWebView2.WebMessageReceived += OnWebMessageReceived;
            await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(DesktopBridgeScript());
            if (BridgeApp.Smoke)
                await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(
                    "window.__bridgeErrors=[];" +
                    "window.addEventListener('error',function(e){if(e.message)window.__bridgeErrors.push(String(e.message));});" +
                    "window.addEventListener('unhandledrejection',function(e){window.__bridgeErrors.push(String(e.reason));});");
            closingToken.Token.ThrowIfCancellationRequested();
            web.CoreWebView2.Navigate(new Uri(htmlPath).AbsoluteUri);
        }
        catch (OperationCanceledException ex)
        {
            if (!closingToken.IsCancellationRequested) ReportStartupFailure(ex);
        }
        catch (Exception ex) { ReportStartupFailure(ex); }
    }

    private string DesktopBridgeScript()
    {
        string mainUri = BridgeApp.Json.Serialize(new Uri(htmlPath).AbsoluteUri);
        return (BridgeApp.Smoke && !BridgeApp.AccountTest ? "window.__bridgeReadOnlySmoke=true;" : "") +
                "(function(){if(window!==window.top)return;" +
                "if(decodeURI(location.href.split(/[?#]/)[0]).toLowerCase()!==decodeURI(" + mainUri + ").toLowerCase())return;" +
                "var ready;window.bridgeServicesReady=function(){if(ready)return ready;ready=new Promise(function(resolve,reject){" +
                "var id=Date.now()+'-'+Math.random(),timer=setTimeout(function(){done(false);},45000);" +
                "function receive(e){if(e.data&&e.data.bridgeServices===id)done(e.data.ok);}" +
                "function done(ok){clearTimeout(timer);chrome.webview.removeEventListener('message',receive);" +
                "if(ok)resolve();else{ready=null;reject(new Error('本地服务尚未就绪，请稍后重试。'));}}" +
                "chrome.webview.addEventListener('message',receive);chrome.webview.postMessage({bridgeServices:id});});return ready;};" +
                "window.bridgeDesktop=function(uri){if(typeof uri==='string')chrome.webview.postMessage({bridgeCommand:uri});};" +
                "window.bridgeWindow=function(action){if(typeof action==='string')chrome.webview.postMessage({bridgeWindow:action});};})();";
    }

    private void ReportStartupFailure(Exception ex)
    {
        if (closing || closingToken.IsCancellationRequested) return;
        if (BridgeApp.Smoke) { Report(ex, true); return; }
        splash.Visible = true;
        startupStatus.Visible = true;
        startupStatus.Text = "启动未完成。\n本地资料仍然保留，请重试。";
        splash.BringToFront();
        DialogResult choice = MessageBox.Show(this,
            "启动未完成，本地资料已保留。\n请检查本地服务或稍后重试。\n\n" + ex.Message,
            "启动", MessageBoxButtons.RetryCancel, MessageBoxIcon.Error);
        if (choice == DialogResult.Retry)
            BeginInvoke((MethodInvoker)delegate {
                if (closing) return;
                if (web != null) { web.Dispose(); web = null; }
                initialization = InitializeAsync();
            });
        else Close();
    }

    private void StartServices()
    {
        if (servicesInitialization == null || servicesInitialization.IsCompleted && !servicesReady)
            servicesInitialization = InitializeServicesAsync();
    }

    private async Task InitializeServicesAsync()
    {
        // This task always observes its exceptions, even when nobody clicks a button.
        servicesReady = false;
        servicesError = null;
        try
        {
            closingToken.Token.ThrowIfCancellationRequested();
            if (!BridgeApp.Smoke || BridgeApp.AccountTest) await EnsureAccountsAsync();
            await EnsureResolverAsync();
            servicesReady = true;
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { servicesError = ex; }
    }

    private async Task RequireServicesAsync()
    {
        closingToken.Token.ThrowIfCancellationRequested();
        StartServices();
        await servicesInitialization;
        closingToken.Token.ThrowIfCancellationRequested();
        if (!servicesReady) throw new InvalidOperationException(
            "本地服务尚未就绪，请稍后重试。", servicesError);
    }

    private async Task RunSetupAsync(string script, string arguments, int timeout)
    {
        string path = Path.Combine(BridgeApp.Root, script);
        RequireFile(path);
        // Include launcher descendants: cancellation/timeout must not leave a writer alive.
        using (ResolverJob job = new ResolverJob())
        using (Process setup = job.Start(python, Quote(path) + " " + arguments))
        {
            Stopwatch elapsed = Stopwatch.StartNew();
            while (!setup.HasExited)
            {
                closingToken.Token.ThrowIfCancellationRequested();
                if (elapsed.ElapsedMilliseconds > timeout) throw new TimeoutException("Local preparation timed out: " + script);
                await Task.Delay(50, closingToken.Token);
            }
            if (setup.ExitCode != 0) throw new InvalidOperationException("Local preparation failed: " + script);
        }
    }

    private async Task PrepareAccountPageAsync()
    {
        await pageGate.WaitAsync(closingToken.Token);
        try { await PrepareAccountPageCoreAsync(); }
        finally { pageGate.Release(); }
    }

    private async Task PrepareAccountPageCoreAsync()
    {
        await RunSetupAsync("bridge_accounts.py", "prepare", 30000);
        closingToken.Token.ThrowIfCancellationRequested();
        string registryPath = Path.Combine(BridgeApp.Root, ".bridge-accounts.json");
        htmlPath = Path.Combine(BridgeApp.Root, "douyin_data", "Bridge.html");
        if (File.Exists(registryPath))
        {
            Dictionary<string, object> registry = BridgeApp.Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(registryPath));
            object active;
            if (registry.TryGetValue("active", out active) && active is string && (string)active != "legacy")
            {
                Guid id;
                if (!Guid.TryParseExact((string)active, "N", out id)) throw new InvalidOperationException("Invalid account selection.");
                htmlPath = Path.Combine(BridgeApp.Root, "accounts", id.ToString("N"), "douyin_data", "Bridge.html");
            }
        }
    }

    private async Task EnsureAccountsAsync()
    {
        for (int attempt = 0; attempt < 80; attempt++)
        {
            closingToken.Token.ThrowIfCancellationRequested();
            try
            {
                bool isolated = File.Exists(Path.Combine(BridgeApp.Root, ".bridge-isolated-test"));
                string managerPort = isolated ? Environment.GetEnvironmentVariable("BRIDGE_MANAGER_PORT") : "9022";
                int parsedPort;
                if (!int.TryParse(managerPort, out parsedPort) || parsedPort < 1 || parsedPort > 65535) parsedPort = 9022;
                string text = await http.GetStringAsync("http://127.0.0.1:" + parsedPort + "/ping");
                Dictionary<string, object> ping = BridgeApp.Json.Deserialize<Dictionary<string, object>>(text);
                if (Convert.ToBoolean(ping["ok"]) && Path.GetFullPath((string)ping["home"]).TrimEnd('\\').Equals(Path.GetFullPath(BridgeApp.Root).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)) return;
                throw new InvalidOperationException("Account service belongs to another Local Box folder.");
            }
            catch (HttpRequestException) { }
            catch (OperationCanceledException)
            {
                // HttpClient timeout is not a user cancellation. A filtered/closed
                // loopback port must still lead to starting our local service.
                closingToken.Token.ThrowIfCancellationRequested();
            }
            closingToken.Token.ThrowIfCancellationRequested();
            if (attempt == 0 && (accountProcess == null || accountProcess.HasExited))
            {
                if (accountJob != null) accountJob.Dispose();
                if (accountProcess != null) accountProcess.Dispose();
                accountJob = new ResolverJob();
                accountProcess = accountJob.Start(python, Quote(Path.Combine(BridgeApp.Root, "bridge_account_server.py")));
            }
            await Task.Delay(150, closingToken.Token);
        }
        throw new TimeoutException("账号服务未能连接，请确认没有其他软件占用本地端口 9022 后重试。");
    }

    private static void RequireFile(string path)
    {
        if (!File.Exists(path)) throw new FileNotFoundException("Required file is missing: " + path, path);
    }

    private static Process StartHidden(string file, string arguments)
    {
        ProcessStartInfo info = new ProcessStartInfo(file, arguments);
        info.WorkingDirectory = BridgeApp.Root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.WindowStyle = ProcessWindowStyle.Hidden;
        Process process = Process.Start(info);
        if (process == null) throw new InvalidOperationException("Process did not start: " + file);
        return process;
    }

    private static string Quote(string value) { return "\"" + value + "\""; }

    private async Task<Dictionary<string, object>> PingAsync()
    {
        try
        {
            using (HttpResponseMessage response = await http.GetAsync(PingUrl))
            {
                if (!response.IsSuccessStatusCode) return null;
                bool bridge = false;
                foreach (System.Net.Http.Headers.ProductInfoHeaderValue item in response.Headers.Server)
                    if (item.Product != null && string.Equals(item.Product.Name, "BridgePlay", StringComparison.OrdinalIgnoreCase))
                        bridge = true;
                if (!bridge) return null;
                Dictionary<string, object> body = BridgeApp.Json.Deserialize<Dictionary<string, object>>(
                    await response.Content.ReadAsStringAsync());
                object ok;
                object pid;
                if (body != null && body.TryGetValue("ok", out ok) && ok is bool && (bool)ok &&
                    body.TryGetValue("pid", out pid) && Convert.ToInt32(pid) > 0) return body;
            }
        }
        catch { }
        return null;
    }

    private async Task EnsureResolverAsync()
    {
        await resolverGate.WaitAsync(closingToken.Token);
        try
        {
            closingToken.Token.ThrowIfCancellationRequested();
            Dictionary<string, object> ping = await PingAsync();
            if (ping != null)
            {
                resolverPid = Convert.ToInt32(ping["pid"]);
                resolverOwned = IsStartedProcess(resolverPid);
                return;
            }
            closingToken.Token.ThrowIfCancellationRequested();
            // A previous launch still starting must not be duplicated.
            if (resolverProcess == null || resolverProcess.HasExited)
            {
                if (resolverProcess != null) resolverProcess.Dispose();
                if (resolverJob != null) { resolverJob.Dispose(); resolverJob = null; }
                string script = Path.Combine(BridgeApp.Root, "play_resolve.py");
                RequireFile(script);
                resolverJob = new ResolverJob();
                resolverProcess = resolverJob.Start(python, Quote(script) + " --serve");
            }
            for (int i = 0; i < 60; i++)
            {
                closingToken.Token.ThrowIfCancellationRequested();
                ping = await PingAsync();
                if (ping != null)
                {
                    resolverPid = Convert.ToInt32(ping["pid"]);
                    resolverOwned = IsStartedProcess(resolverPid);
                    return;
                }
                // The venv launcher may exit while its real pythonw child is alive.
                await Task.Delay(150, closingToken.Token);
            }
            throw new TimeoutException("BridgePlay resolver did not become ready on 127.0.0.1:9021.");
        }
        finally { resolverGate.Release(); }
    }

    private bool IsStartedProcess(int pid)
    {
        return resolverJob != null && resolverJob.Contains(pid);
    }

    private bool IsMainHtml(string address)
    {
        Uri uri;
        if (!Uri.TryCreate(address, UriKind.Absolute, out uri) || !uri.IsFile ||
            !string.IsNullOrEmpty(uri.Host) && !uri.IsLoopback) return false;
        try { return string.Equals(Path.GetFullPath(uri.LocalPath), Path.GetFullPath(htmlPath), StringComparison.OrdinalIgnoreCase); }
        catch { return false; }
    }

    private static bool IsProtocol(string address)
    {
        return address != null && address.StartsWith("tiktokbridge:", StringComparison.OrdinalIgnoreCase);
    }

    private static void OpenExternal(string address)
    {
        Uri uri;
        if (Uri.TryCreate(address, UriKind.Absolute, out uri) &&
            (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps))
            using (Process process = Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true })) { }
    }

    private void OnNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e)
    {
        // Protocol navigations are cancel-only. Only the validated message bridge runs commands.
        bool protocol = IsProtocol(e.Uri);
        if (protocol || !IsMainHtml(e.Uri)) e.Cancel = true;
        try { if (!protocol && e.Cancel) OpenExternal(e.Uri); }
        catch (Exception ex) { Report(ex, false); }
    }

    private void OnFrameNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e)
    {
        // Remote video iframes remain supported, but never gain native command access.
        if (IsProtocol(e.Uri)) e.Cancel = true;
    }

    private void OnNewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs e)
    {
        e.Handled = true;
        try
        {
            if (IsProtocol(e.Uri)) return;
            if (IsMainHtml(e.Uri)) web.CoreWebView2.Navigate(e.Uri);
            else OpenExternal(e.Uri);
        }
        catch (Exception ex) { Report(ex, false); }
    }

    private async void OnWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        try
        {
            if (closing || !IsMainHtml(e.Source)) return;
            Dictionary<string, object> message = BridgeApp.Json.Deserialize<Dictionary<string, object>>(e.WebMessageAsJson);
            object value;
            if (message == null) return;
            if (message.TryGetValue("bridgeNotification", out value) && value is string)
            {
                string text = (string)value;
                if (text.Length == 0 || text.Length > 240 || BridgeApp.Smoke) return;
                if (libraryNotification == null)
                {
                    libraryNotification = new NotifyIcon();
                    libraryNotification.Icon = Icon ?? SystemIcons.Application;
                    libraryNotification.Text = "Local Box";
                    libraryNotification.Visible = true;
                    libraryNotification.BalloonTipClosed += delegate { if (libraryNotification != null) libraryNotification.Visible = false; };
                    libraryNotification.BalloonTipClicked += delegate { Show(); Activate(); };
                }
                libraryNotification.Visible = true;
                libraryNotification.ShowBalloonTip(6000, "Local Box", text, ToolTipIcon.Info);
                return;
            }
            if (message.TryGetValue("bridgeWindow", out value) && value is string)
            {
                switch ((string)value)
                {
                    case "minimize": if (!fullScreen) NativeMethods.SendMessage(Handle, 0x0112, new IntPtr(0xF020), IntPtr.Zero); break;
                    case "maximize":
                        if (!fullScreen) NativeMethods.SendMessage(Handle, 0x0112, new IntPtr(WindowState == FormWindowState.Maximized ? 0xF120 : 0xF030), IntPtr.Zero);
                        break;
                    case "close": Close(); break;
                }
                return;
            }
            if (message.TryGetValue("bridgeServices", out value) && value is string && ((string)value).Length < 100)
            {
                string requestId = (string)value;
                bool ready = false;
                try { await RequireServicesAsync(); ready = true; }
                catch (OperationCanceledException) { return; }
                catch (Exception) { } // Reply is the actionable page error; never an unobserved task.
                if (!closing && web != null && web.CoreWebView2 != null && IsMainHtml(e.Source))
                    web.CoreWebView2.PostWebMessageAsJson(BridgeApp.Json.Serialize(new Dictionary<string, object> {
                        { "bridgeServices", requestId }, { "ok", ready }
                    }));
                return;
            }
            if ((!BridgeApp.Smoke || BridgeApp.AccountTest) && message.TryGetValue("bridgeAccounts", out value) && value as string == "reload")
            {
                await RequireServicesAsync();
                await PrepareAccountPageAsync();
                closingToken.Token.ThrowIfCancellationRequested();
                await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(DesktopBridgeScript());
                web.CoreWebView2.Navigate(new Uri(htmlPath).AbsoluteUri);
                return;
            }
            if (!message.TryGetValue("bridgeCommand", out value) || !(value is string)) return;
            string command = (string)value;
            // No URI suffix, arguments, escaping or arbitrary executable input is accepted.
            if (command != "tiktokbridge:play" && command != "tiktokbridge:update" &&
                command != "tiktokbridge:full" && command != "tiktokbridge:rebuild") return;
            await HandleProtocolAsync(command);
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { Report(ex, false); }
    }

    private async Task HandleProtocolAsync(string address)
    {
        if (closing) return;
        if (address == null) return;
        string exact = address.ToLowerInvariant();
        if (exact != "tiktokbridge:play" && exact != "tiktokbridge:update" &&
            exact != "tiktokbridge:full" && exact != "tiktokbridge:rebuild") return;
        await RequireServicesAsync();
        string command = exact.Substring("tiktokbridge:".Length);
        switch (command.ToLowerInvariant())
        {
            case "play":
                if ((!BridgeApp.Smoke || BridgeApp.AccountTest) && web != null && web.CoreWebView2 != null)
                    await web.CoreWebView2.ExecuteScriptAsync("bridgeAccountCommand('ensure').catch(function(e){console.error(e.message);})");
                else await EnsureResolverAsync();
                break;
            case "update":
            case "full":
                string update = Path.Combine(BridgeApp.Root, "update.ps1");
                string updateArgs = "-NoProfile -ExecutionPolicy Bypass -File " + Quote(update) +
                    (command.Equals("full", StringComparison.OrdinalIgnoreCase) ? " -Full" : "");
                if (BridgeApp.Smoke) RecordSmokeAction(command.ToLowerInvariant(), "powershell.exe", updateArgs);
                else if (web != null && web.CoreWebView2 != null)
                    await web.CoreWebView2.ExecuteScriptAsync("bridgeAccountCommand('sync').catch(function(e){console.error(e.message);})");
                break;
            case "rebuild":
                if (BridgeApp.Smoke && !BridgeApp.AccountTest)
                    RecordSmokeAction("rebuild", python, Quote(Path.Combine(BridgeApp.Root, "bridge_accounts.py")) + " rebuild");
                else if (web != null && web.CoreWebView2 != null)
                    await web.CoreWebView2.ExecuteScriptAsync("bridgeAccountCommand('rebuild').catch(function(e){console.error(e.message);})");
                break;
        }
    }

    private static void RecordSmokeAction(string action, string executable, string arguments)
    {
        Dictionary<string, object> record = new Dictionary<string, object> {
            { "action", action }, { "executable", executable }, { "arguments", arguments },
            { "utc", DateTime.UtcNow.ToString("o") }
        };
        File.AppendAllText(Path.Combine(BridgeApp.Root, "desktop", "smoke-actions.jsonl"),
            BridgeApp.Json.Serialize(record) + Environment.NewLine, new UTF8Encoding(false));
    }

    private void OnFullScreenChanged(object sender, object e)
    {
        try
        {
            bool requested = web.CoreWebView2.ContainsFullScreenElement;
            if (requested == fullScreen) return;
            fullScreen = requested;
            if (requested)
            {
                savedPadding = Padding;
                Padding = Padding.Empty;
                savedBorder = FormBorderStyle;
                savedState = WindowState;
                savedBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                WindowState = FormWindowState.Normal;
                FormBorderStyle = FormBorderStyle.None;
                Bounds = Screen.FromControl(this).Bounds;
                WindowState = FormWindowState.Maximized;
            }
            else
            {
                WindowState = FormWindowState.Normal;
                Padding = savedPadding;
                FormBorderStyle = savedBorder;
                Bounds = savedBounds;
                WindowState = savedState;
            }
        }
        catch (Exception ex) { Report(ex, false); }
    }

    private async void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
    {
        if (e.IsSuccess)
        {
            splash.Visible = false;
            if (web != null) web.BringToFront();
            PublishWindowState();
        }
        else if (!closing)
        {
            ReportStartupFailure(new InvalidOperationException("本地页面未能载入：" + e.WebErrorStatus));
            return;
        }
        if (e.IsSuccess && !closing && web != null && !web.ContainsFocus) web.Focus();
        if (!BridgeApp.Smoke || smokeRunning || closing) return;
        smokeRunning = true;
        try
        {
            if (!e.IsSuccess) throw new InvalidOperationException("Navigation failed: " + e.WebErrorStatus);
            await RequireServicesAsync();
            await Task.Delay(750, closingToken.Token);
            // ExecuteScriptAsync serializes a Promise rather than awaiting it. Poll a result
            // published by an async IIFE so fetch is genuinely exercised inside the page.
            await web.CoreWebView2.ExecuteScriptAsync(@"
window.__bridgeSmokeResult = null;
(async function(){
  var r = {title:document.title,url:location.href,cards:document.querySelectorAll('.card').length,
    ready:document.readyState,localStorage:false,ping:null,errors:[]};
  try { var k='__bridge_smoke_'+Date.now(),v='ok'; localStorage.setItem(k,v);
    r.localStorage=localStorage.getItem(k)===v; localStorage.removeItem(k);
    r.localStorage=r.localStorage && localStorage.getItem(k)===null;
  } catch(e) { window.__bridgeErrors.push('localStorage: '+String(e)); }
  try { var response=await Promise.race([fetch('http://127.0.0.1:9021/ping',{cache:'no-store'}),
    new Promise(function(_,reject){setTimeout(function(){reject(new Error('ping fetch timeout'));},6000);})]);
    r.ping=await response.json(); r.ping.httpStatus=response.status;
  } catch(e) { window.__bridgeErrors.push('fetch: '+String(e)); }
  r.errors=(window.__bridgeErrors||[]).slice(); window.__bridgeSmokeResult=r;
})();
");
            Dictionary<string, object> page = null;
            for (int i = 0; i < 100 && page == null; i++)
            {
                closingToken.Token.ThrowIfCancellationRequested();
                string value = await web.CoreWebView2.ExecuteScriptAsync("window.__bridgeSmokeResult || null");
                if (value != "null") page = BridgeApp.Json.Deserialize<Dictionary<string, object>>(value);
                if (page == null) await Task.Delay(100, closingToken.Token);
            }
            if (page == null) throw new TimeoutException("Page smoke script did not finish.");
            foreach (KeyValuePair<string, object> pair in page) smokeResult[pair.Key] = pair.Value;
            Dictionary<string, object> ping = page["ping"] as Dictionary<string, object>;
            Dictionary<string, object> verified = await PingAsync();
            bool ok = Convert.ToString(page["title"]) == "Local Box" && IsMainHtml(Convert.ToString(page["url"])) &&
                (BridgeApp.AccountTest || Convert.ToInt32(page["cards"]) > 0) && Convert.ToString(page["ready"]) == "complete" &&
                Convert.ToBoolean(page["localStorage"]) && ErrorCount() == 0 && ping != null &&
                ping.ContainsKey("ok") && ping["ok"] is bool && (bool)ping["ok"] &&
                ping.ContainsKey("pid") && verified != null &&
                Convert.ToInt32(ping["pid"]) == Convert.ToInt32(verified["pid"]) &&
                Convert.ToInt32(ping["httpStatus"]) == 200;
            smokeResult["ok"] = ok;
            smokeResult["nativePing"] = verified;
            using (FileStream output = File.Create(Path.Combine(BridgeApp.Root, "desktop", "smoke.png")))
                await web.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, output);
            BridgeApp.ExitCode = ok ? 0 : 1;
            smokeTimer.Stop();
            smokeResult["resolverOwned"] = resolverOwned;
            smokeResult["pid"] = resolverPid;
            smokeResult["exitCode"] = BridgeApp.ExitCode;
            BridgeApp.SaveResult(smokeResult);
        }
        catch (OperationCanceledException) { BridgeApp.ExitCode = 1; }
        catch (Exception ex) { Report(ex, false); }
        finally
        {
            if (!closing && (!BridgeApp.SmokeHold || BridgeApp.ExitCode != 0)) Close();
        }
    }

    private int ErrorCount()
    {
        ICollection errors = smokeResult["errors"] as ICollection;
        return errors == null ? 0 : errors.Count;
    }

    private void Report(Exception ex, bool fatal)
    {
        if (BridgeApp.Smoke)
        {
            BridgeApp.ExitCode = 1;
            smokeResult["ok"] = false;
            List<object> errors = new List<object>();
            IEnumerable old = smokeResult["errors"] as IEnumerable;
            if (old != null) foreach (object item in old) errors.Add(item);
            errors.Add(ex.ToString());
            smokeResult["errors"] = errors;
        }
        else if (!closing) MessageBox.Show(this, ex.Message, "Local Box", MessageBoxButtons.OK, MessageBoxIcon.Error);
        if (fatal && !closing) Close();
    }

    private async void OnClosing(object sender, FormClosingEventArgs e)
    {
        if (allowClose) return;
        e.Cancel = true;
        if (closing) return;
        closing = true;
        activationTimer.Stop();
        smokeTimer.Stop();
        closingToken.Cancel();
        try
        {
            // Finish an in-flight startup before releasing controls/process handles.
            if (initialization != null && !initialization.IsCompleted) await initialization;
            if (servicesInitialization != null) await servicesInitialization;
            // A reload may also own a cancellable preparation subprocess.
            await pageGate.WaitAsync();
            pageGate.Release();
            await resolverGate.WaitAsync();
            try
            {
                smokeResult["resolverOwned"] = resolverOwned;
                smokeResult["pid"] = resolverPid;
                smokeResult["resolverStartedPid"] = resolverProcess == null ? 0 : resolverProcess.Id;
                bool stopped = false;
                if (resolverJob != null)
                {
                    Dictionary<string, object> ping = await PingAsync();
                    if (ping != null && IsStartedProcess(Convert.ToInt32(ping["pid"])))
                    {
                        // Membership includes the venv launcher and inherited pythonw child.
                        resolverPid = Convert.ToInt32(ping["pid"]);
                        resolverOwned = true;
                        smokeResult["resolverOwned"] = true;
                        smokeResult["pid"] = resolverPid;
                        resolverJob.Terminate();
                        stopped = true;
                    }
                    // KILL_ON_JOB_CLOSE also cleans up a failed/unfinished own launch.
                    resolverJob.Dispose();
                    resolverJob = null;
                }
                smokeResult["resolverStopped"] = stopped;
            }
            finally { resolverGate.Release(); }
        }
        catch (Exception ex) { Report(ex, false); }
        // C# 5 does not permit await inside a catch/finally block.
        try
        {
            if (web != null) { web.Dispose(); web = null; }
            http.Dispose();
            if (resolverJob != null) { resolverJob.Dispose(); resolverJob = null; }
            if (resolverProcess != null) resolverProcess.Dispose();
            if (BridgeApp.Smoke)
            {
                smokeResult["profile"] = profile;
                if (!smokeRunning || !Convert.ToBoolean(smokeResult["ok"]))
                {
                    smokeResult["ok"] = false;
                    BridgeApp.ExitCode = 1;
                }
                // Browser process may retain a lock briefly; keep only this temporary
                // directory if locks remain rather than touching the user profile.
                bool deleted = false;
                for (int i = 0; i < 5 && !deleted; i++)
                {
                    try { if (Directory.Exists(profile)) Directory.Delete(profile, true); deleted = true; }
                    catch { }
                    if (!deleted) await Task.Delay(200);
                }
                smokeResult["profileDeleted"] = deleted;
                smokeResult["exitCode"] = BridgeApp.ExitCode;
                BridgeApp.SaveResult(smokeResult);
            }
        }
        catch (Exception ex)
        {
            BridgeApp.ExitCode = 1;
            if (!BridgeApp.Smoke) MessageBox.Show(ex.Message, "Local Box", MessageBoxButtons.OK, MessageBoxIcon.Error);
            else
            {
                try { Report(ex, false); smokeResult["exitCode"] = 1; BridgeApp.SaveResult(smokeResult); }
                catch { }
            }
        }
        allowClose = true;
        Close();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            activationTimer.Dispose();
            smokeTimer.Dispose();
            if (libraryNotification != null) { libraryNotification.Visible = false; libraryNotification.Dispose(); libraryNotification = null; }
            if (accountJob != null) { accountJob.Dispose(); accountJob = null; }
            if (accountProcess != null) { accountProcess.Dispose(); accountProcess = null; }
        }
        base.Dispose(disposing);
    }

    // Only the resolver enters this private, unnamed job. Suspend creation prevents
    // the venv redirector from spawning its child before assignment.
    private sealed class ResolverJob : IDisposable
    {
        private IntPtr handle;

        internal ResolverJob()
        {
            handle = CreateJobObject(IntPtr.Zero, null);
            if (handle == IntPtr.Zero) ThrowWin32();
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = 0x00002000; // KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(handle, 9, ref info, (uint)Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION))))
            {
                int error = Marshal.GetLastWin32Error();
                Dispose();
                throw new System.ComponentModel.Win32Exception(error);
            }
        }

        internal Process Start(string file, string arguments)
        {
            STARTUPINFO startup = new STARTUPINFO();
            startup.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            PROCESS_INFORMATION process;
            if (!CreateProcess(file, new StringBuilder(Quote(file) + " " + arguments), IntPtr.Zero,
                IntPtr.Zero, false, 0x08000004, IntPtr.Zero, BridgeApp.Root, ref startup, out process))
            {
                int error = Marshal.GetLastWin32Error();
                Dispose();
                throw new System.ComponentModel.Win32Exception(error);
            }
            try
            {
                if (!AssignProcessToJobObject(handle, process.hProcess)) ThrowWin32();
                Process managed = Process.GetProcessById((int)process.dwProcessId);
                // Retain a managed process handle while suspended. GetProcessById
                // alone cannot read ExitCode once a short-lived process has exited.
                IntPtr managedHandle = managed.Handle;
                if (ResumeThread(process.hThread) == uint.MaxValue)
                {
                    managed.Dispose();
                    ThrowWin32();
                }
                return managed;
            }
            catch
            {
                // Still our exact suspended/assigned handle, never a PID lookup.
                TerminateProcess(process.hProcess, 1);
                Dispose();
                throw;
            }
            finally
            {
                CloseHandle(process.hThread);
                CloseHandle(process.hProcess);
            }
        }

        internal bool Contains(int pid)
        {
            if (handle == IntPtr.Zero || pid <= 0) return false;
            IntPtr process = OpenProcess(0x1000, false, (uint)pid); // QUERY_LIMITED_INFORMATION
            if (process == IntPtr.Zero) return false;
            try
            {
                bool member;
                return IsProcessInJob(process, handle, out member) && member;
            }
            finally { CloseHandle(process); }
        }

        internal void Terminate()
        {
            if (handle != IntPtr.Zero && !TerminateJobObject(handle, 0)) ThrowWin32();
        }

        public void Dispose()
        {
            if (handle == IntPtr.Zero) return;
            CloseHandle(handle);
            handle = IntPtr.Zero;
        }

        private static void ThrowWin32()
        {
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            internal long PerProcessUserTimeLimit;
            internal long PerJobUserTimeLimit;
            internal uint LimitFlags;
            internal UIntPtr MinimumWorkingSetSize;
            internal UIntPtr MaximumWorkingSetSize;
            internal uint ActiveProcessLimit;
            internal UIntPtr Affinity;
            internal uint PriorityClass;
            internal uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            internal ulong ReadOperationCount;
            internal ulong WriteOperationCount;
            internal ulong OtherOperationCount;
            internal ulong ReadTransferCount;
            internal ulong WriteTransferCount;
            internal ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            internal JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            internal IO_COUNTERS IoInfo;
            internal UIntPtr ProcessMemoryLimit;
            internal UIntPtr JobMemoryLimit;
            internal UIntPtr PeakProcessMemoryUsed;
            internal UIntPtr PeakJobMemoryUsed;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct STARTUPINFO
        {
            internal int cb;
            internal string lpReserved;
            internal string lpDesktop;
            internal string lpTitle;
            internal uint dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars;
            internal uint dwFillAttribute, dwFlags;
            internal ushort wShowWindow, cbReserved2;
            internal IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROCESS_INFORMATION
        {
            internal IntPtr hProcess, hThread;
            internal uint dwProcessId, dwThreadId;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr job, int infoClass,
            ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION info, uint length);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CreateProcess(string application, StringBuilder command,
            IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint flags,
            IntPtr environment, string directory, ref STARTUPINFO startup, out PROCESS_INFORMATION process);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint ResumeThread(IntPtr thread);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateProcess(IntPtr process, uint exitCode);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateJobObject(IntPtr job, uint exitCode);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint access, bool inheritHandle, uint processId);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);
        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr handle);
    }

    private static class NativeMethods
    {
        [StructLayout(LayoutKind.Sequential)]
        internal struct Rect { internal int Left, Top, Right, Bottom; }
        [DllImport("dwmapi.dll")]
        internal static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
        [DllImport("user32.dll")]
        internal static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")]
        internal static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
        [DllImport("user32.dll")]
        internal static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    }
}
