using System;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using Microsoft.Web.WebView2.Wpf;

internal sealed class AvatarWindow : Window
{
    private readonly WebView2CompositionControl view;
    private readonly Uri scene;

    public AvatarWindow(Uri url, double? x, double? y)
    {
        scene = url;
        Title = "Лила — аватар";
        Width = 360; Height = 520;
        WindowStyle = WindowStyle.None; ResizeMode = ResizeMode.NoResize;
        AllowsTransparency = true; Background = Brushes.Transparent;
        Topmost = true; ShowInTaskbar = false; ShowActivated = false;
        var area = SystemParameters.WorkArea;
        Left = x.HasValue ? Math.Max(SystemParameters.VirtualScreenLeft, Math.Min(x.Value, SystemParameters.VirtualScreenLeft + SystemParameters.VirtualScreenWidth - Width)) : area.Right - Width - 20;
        Top = y.HasValue ? Math.Max(SystemParameters.VirtualScreenTop, Math.Min(y.Value, SystemParameters.VirtualScreenTop + SystemParameters.VirtualScreenHeight - Height)) : area.Bottom - Height - 20;
        var grid = new Grid { Background = Brushes.Transparent };
        view = new WebView2CompositionControl { DefaultBackgroundColor = System.Drawing.Color.Transparent };
        grid.Children.Add(view);
        var drag = new Border { Background = Brushes.Transparent };
        grid.Children.Add(drag);
        Content = grid;
        drag.MouseLeftButtonDown += (s, e) => {
            if (e.ClickCount == 1) {
                try { DragMove(); } catch (InvalidOperationException) {}
                Console.WriteLine("POSITION " + Left.ToString(System.Globalization.CultureInfo.InvariantCulture) + " " + Top.ToString(System.Globalization.CultureInfo.InvariantCulture));
                Console.Out.Flush();
            }
        };
        var menu = new ContextMenu();
        var hide = new MenuItem { Header = "Скрыть аватар" };
        hide.Click += (s, e) => Close();
        menu.Items.Add(hide);
        drag.ContextMenu = menu;
        Loaded += async (s, e) => {
            try {
                await view.EnsureCoreWebView2Async();
                var core = view.CoreWebView2;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.IsWebMessageEnabled = false;
                core.Settings.AreHostObjectsAllowed = false;
                core.NavigationStarting += (sender, args) => {
                    Uri next;
                    if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out next) ||
                        next.Scheme != "http" || next.Host != "127.0.0.1" ||
                        next.Port != scene.Port || !next.AbsolutePath.StartsWith(scene.AbsolutePath, StringComparison.Ordinal))
                        args.Cancel = true;
                };
                core.NewWindowRequested += (sender, args) => { args.Handled = true; };
                core.NavigationCompleted += async (sender, args) => {
                    if (!args.IsSuccess) {
                        Console.WriteLine("ERROR navigation"); Console.Out.Flush(); Close(); return;
                    }
                    try {
                        for (int attempt = 0; attempt < 100; attempt++) {
                            string state = await core.ExecuteScriptAsync("window.lilaSceneStatus || 'loading'");
                            if (state == "\"ready\"") {
                                Console.WriteLine("READY"); Console.Out.Flush(); return;
                            }
                            if (state == "\"error\"") break;
                            await System.Threading.Tasks.Task.Delay(200);
                        }
                    } catch (Exception) {}
                    Console.WriteLine("ERROR render"); Console.Out.Flush(); Close();
                };
                core.Navigate(scene.AbsoluteUri);
            } catch (Exception error) {
                Console.WriteLine("ERROR " + error.GetType().Name); Console.Out.Flush();
                Close();
            }
        };
        Closed += (s, e) => { view.Dispose(); };
        var reader = new Thread(() => {
            try { while (Console.ReadLine() != null) {} } catch (IOException) {}
            try { Dispatcher.BeginInvoke(new Action(() => Close())); } catch {}
        });
        reader.IsBackground = true; reader.Start();
    }

    [STAThread]
    public static void Main(string[] args)
    {
        Uri url;
        if (args.Length != 1 && args.Length != 3) return;
        if (!Uri.TryCreate(args[0], UriKind.Absolute, out url) || url.Scheme != "http" ||
            url.Host != "127.0.0.1" || url.IsDefaultPort ||
            !Regex.IsMatch(url.AbsolutePath, "^/[A-Za-z0-9_-]{32}/$") ||
            !String.IsNullOrEmpty(url.Query) || !String.IsNullOrEmpty(url.Fragment) || !String.IsNullOrEmpty(url.UserInfo)) return;
        double? x = null, y = null;
        if (args.Length == 3) {
            double a, b;
            if (Double.TryParse(args[1], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out a) &&
                Double.TryParse(args[2], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out b) &&
                !Double.IsNaN(a) && !Double.IsInfinity(a) && !Double.IsNaN(b) && !Double.IsInfinity(b)) { x = a; y = b; }
        }
        var app = new Application();
        app.Run(new AvatarWindow(url, x, y));
    }
}
