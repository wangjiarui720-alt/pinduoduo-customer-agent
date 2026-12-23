using System;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

// Resident native WebView2 host (WinForms), mirroring how OneDesk (WPF) hosts
// WebView2. Driven by Python over a JSON-lines stdio control channel; also
// exposes a Chrome DevTools Protocol (CDP) port via --remote-debugging-port so
// the existing Python CDP layer can attach unchanged.
//
//   args: [url] [profileDir] [cdpPort]
//
// Protocol (one JSON object per line, UTF-8):
//   host -> python (events):  {"type":"ready",...} {"type":"event","evt":"navigation",...}
//   python -> host (commands): {"id":N,"cmd":"...", ...}
//   host -> python (replies): {"id":N,"ok":bool,"result":...|"error":...}
//
// Commands: navigate{url} eval{js} screenshot{path?} target{} health{} shutdown{}
static class Program
{
    static WebView2 wv;
    static Form form;
    static StreamWriter stdout;
    static readonly object outLock = new object();
    static string cdpPort = "9223";
    static string profileDir = "";
    static readonly HttpClient http = MakeHttp();

    [STAThread]
    static void Main(string[] args)
    {
        string url = args.Length > 0 ? args[0] : "https://fxg.jinritemai.com/login/common";
        profileDir = args.Length > 1 ? args[1] : Path.Combine(AppContext.BaseDirectory, "wv2_profile");
        cdpPort = args.Length > 2 ? args[2] : "9223";
        // Window title carries the shop display name so the user can tell the
        // independent top-level windows apart when logging in each store.
        string title = args.Length > 3 && args[3].Length > 0 ? args[3] : "WebView2 Host";

        stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        form = new Form { Width = 900, Height = 820, Text = title };
        wv = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(wv);

        // Align with OneDesk: NO --disable-gpu (WebGL must stay enabled for the
        // login QR SDK). --remote-allow-origins=* lets a non-browser websocket
        // client (Python) attach to the CDP endpoint.
        var options = new CoreWebView2EnvironmentOptions(
            $"--remote-debugging-port={cdpPort} --remote-allow-origins=* --no-proxy-server");

        form.Load += async (s, e) =>
        {
            try
            {
                var env = await CoreWebView2Environment.CreateAsync(null, profileDir, options);
                await wv.EnsureCoreWebView2Async(env);
                wv.CoreWebView2.NavigationStarting += OnNavStarting;
                wv.CoreWebView2.SourceChanged += OnSourceChanged;
                wv.CoreWebView2.DocumentTitleChanged += OnTitleChanged;
                wv.CoreWebView2.NavigationCompleted += OnNavCompleted;
                wv.CoreWebView2.Navigate(url);
                Out(new { type = "ready", browserVersion = env.BrowserVersionString,
                    cdpPort = cdpPort, profileDir = profileDir, url = url });
            }
            catch (Exception ex)
            {
                Out(new { type = "fatal", error = ex.ToString() });
                try { form.Close(); } catch { }
            }
        };

        _ = Task.Run(ReadStdinLoop);

        Application.Run(form);
    }

    static HttpClient MakeHttp()
    {
        var handler = new HttpClientHandler { UseProxy = false };
        return new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(5) };
    }

    static void Out(object o)
    {
        string line;
        try { line = JsonSerializer.Serialize(o); }
        catch { line = "{}"; }
        lock (outLock) { try { stdout.WriteLine(line); } catch { } }
    }

    static void OnNavStarting(object s, CoreWebView2NavigationStartingEventArgs e)
    {
        Out(new { type = "event", evt = "navigation_starting",
            url = e.Uri, isUserInitiated = e.IsUserInitiated });
    }

    static void OnSourceChanged(object s, CoreWebView2SourceChangedEventArgs e)
    {
        Out(new { type = "event", evt = "source_changed",
            url = wv.CoreWebView2.Source });
    }

    static void OnTitleChanged(object s, object e)
    {
        Out(new { type = "event", evt = "title_changed",
            title = wv.CoreWebView2.DocumentTitle });
    }

    static void OnNavCompleted(object s, CoreWebView2NavigationCompletedEventArgs e)
    {
        Out(new { type = "event", evt = "navigation",
            url = wv.CoreWebView2.Source,
            success = e.IsSuccess, status = e.WebErrorStatus.ToString() });
    }

    static async Task ReadStdinLoop()
    {
        using var reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        while (true)
        {
            string line;
            try { line = await reader.ReadLineAsync(); }
            catch { break; }
            if (line == null) break;            // stdin EOF -> graceful shutdown
            line = line.Trim();
            if (line.Length == 0) continue;
            HandleCommand(line);
        }
        Shutdown();
    }

    static void HandleCommand(string line)
    {
        long id = 0;
        string cmd = "";
        JsonElement root = default;
        try
        {
            root = JsonDocument.Parse(line).RootElement;
            id = root.TryGetProperty("id", out var i) ? i.GetInt64() : 0;
            cmd = root.TryGetProperty("cmd", out var c) ? c.GetString() : "";
        }
        catch (Exception ex)
        {
            Out(new { id = id, ok = false, error = "bad_json: " + ex.Message });
            return;
        }
        // WebView2 objects are thread-affine: marshal to the UI thread.
        form.BeginInvoke(new Action(() => RunCommandAsync(id, cmd, root)));
    }

    static async void RunCommandAsync(long id, string cmd, JsonElement root)
    {
        try
        {
            switch (cmd)
            {
                case "navigate":
                    wv.CoreWebView2.Navigate(root.GetProperty("url").GetString());
                    Out(new { id = id, ok = true });
                    break;

                case "eval":
                    string js = root.GetProperty("js").GetString();
                    string r = await wv.CoreWebView2.ExecuteScriptAsync(js);
                    Out(new { id = id, ok = true, result = r });
                    break;

                case "screenshot":
                    string p = root.TryGetProperty("path", out var pe) && pe.ValueKind == JsonValueKind.String
                        ? pe.GetString() : Path.Combine(AppContext.BaseDirectory, "shot.png");
                    using (var fs = File.Create(p))
                        await wv.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, fs);
                    Out(new { id = id, ok = true, path = p });
                    break;

                case "target":
                    var t = await FetchTarget();
                    Out(new { id = id, ok = t != null, target = t });
                    break;

                case "health":
                    // Return the object directly; ExecuteScriptAsync JSON-encodes
                    // the value, so the Python side does a single json.loads.
                    string hjs = "({url:location.href,title:document.title,"
                        + "webgl:!!(document.createElement('canvas').getContext('webgl')"
                        + "||document.createElement('canvas').getContext('webgl2'))})";
                    string hr = await wv.CoreWebView2.ExecuteScriptAsync(hjs);
                    Out(new { id = id, ok = true, result = hr });
                    break;

                case "get_cookies":
                    string uri = root.GetProperty("uri").GetString();
                    var list = await wv.CoreWebView2.CookieManager.GetCookiesAsync(uri);
                    var cookies = new List<object>();
                    foreach (var c in list)
                    {
                        cookies.Add(new
                        {
                            name = c.Name, value = c.Value, domain = c.Domain, path = c.Path,
                            expires = c.IsSession ? 0.0 : ToUnix(c.Expires), isSecure = c.IsSecure,
                            isHttpOnly = c.IsHttpOnly, isSession = c.IsSession,
                            sameSite = c.SameSite.ToString()
                        });
                    }
                    Out(new { id = id, ok = true, result = cookies });
                    break;

                case "set_cookies":
                    var arr = root.GetProperty("cookies").EnumerateArray();
                    foreach (var c in arr)
                    {
                        var cookie = wv.CoreWebView2.CookieManager.CreateCookie(
                            c.GetProperty("name").GetString(),
                            c.GetProperty("value").GetString(),
                            c.GetProperty("domain").GetString(),
                            c.TryGetProperty("path", out var pth) ? pth.GetString() : "/");
                        if (c.TryGetProperty("isSecure", out var sec) && sec.ValueKind == JsonValueKind.True) cookie.IsSecure = true;
                        if (c.TryGetProperty("isHttpOnly", out var ho) && ho.ValueKind == JsonValueKind.True) cookie.IsHttpOnly = true;
                        if (c.TryGetProperty("expires", out var exp) && exp.ValueKind == JsonValueKind.Number && exp.GetDouble() > 0)
                            cookie.Expires = DateTimeOffset.FromUnixTimeSeconds((long)exp.GetDouble()).UtcDateTime;
                        if (c.TryGetProperty("sameSite", out var ss) && ss.ValueKind == JsonValueKind.String)
                            cookie.SameSite = (CoreWebView2CookieSameSiteKind)Enum.Parse(typeof(CoreWebView2CookieSameSiteKind), ss.GetString());
                        wv.CoreWebView2.CookieManager.AddOrUpdateCookie(cookie);
                    }
                    Out(new { id = id, ok = true });
                    break;

                case "get_hwnd":
                    Out(new { id = id, ok = true, hwnd = form.Handle.ToInt64() });
                    break;

                case "shutdown":
                    Out(new { id = id, ok = true });
                    Shutdown();
                    break;

                default:
                    Out(new { id = id, ok = false, error = "unknown_cmd" });
                    break;
            }
        }
        catch (Exception ex)
        {
            Out(new { id = id, ok = false, error = ex.Message });
        }
    }

    static double ToUnix(DateTime dt)
    {
        if (dt.Kind == DateTimeKind.Local) dt = dt.ToUniversalTime();
        else if (dt.Kind == DateTimeKind.Unspecified) dt = DateTime.SpecifyKind(dt, DateTimeKind.Utc);
        return new DateTimeOffset(dt).ToUnixTimeSeconds();
    }

    static async Task<object> FetchTarget()
    {
        try
        {
            string resp = await http.GetStringAsync($"http://127.0.0.1:{cdpPort}/json");
            var arr = JsonDocument.Parse(resp).RootElement;
            foreach (var el in arr.EnumerateArray())
            {
                string type = el.TryGetProperty("type", out var t) ? t.GetString() : "";
                if (type == "page")
                {
                    return new
                    {
                        id = el.GetProperty("id").GetString(),
                        title = el.TryGetProperty("title", out var ti) ? ti.GetString() : "",
                        url = el.TryGetProperty("url", out var u) ? u.GetString() : "",
                        webSocketDebuggerUrl = el.GetProperty("webSocketDebuggerUrl").GetString()
                    };
                }
            }
            return null;
        }
        catch (Exception ex)
        {
            return new { error = ex.Message };
        }
    }

    static void Shutdown()
    {
        // WebView2 objects are thread-affine: dispose on the UI thread only.
        try
        {
            if (form.InvokeRequired) { form.BeginInvoke(new Action(Shutdown)); return; }
        }
        catch { }
        // Graceful: dispose WebView2 (closes the msedgewebview2.exe browser
        // process), then close the form so Application.Run returns and Main
        // exits naturally. Hard Environment.Exit orphans the browser tree.
        try { wv.Dispose(); } catch { }
        try { form.Close(); } catch { }
    }
}
