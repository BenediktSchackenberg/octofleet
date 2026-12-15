using System;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Windows.Forms;
using OctofleetAgent.Service.Notifications;

namespace OctofleetScreenHelper;

internal static class Program
{
    private static Mutex? _mutex;
    private const string MutexName = "Global\\OctofleetScreenHelper";

    [STAThread]
    static void Main(string[] args)
    {
        // --notify: the restart toast and consent popups (NotifyHelperApp); one per session, its own mutex, and
        // a marker event so the agent tells it from the screen helper (the same EXE)
        var notify = args.Contains(ToastMessages.NotifySwitch, StringComparer.OrdinalIgnoreCase);

        // Single instance check
        bool createdNew;
        _mutex = new Mutex(true, notify ? ToastMessages.MutexName(Process.GetCurrentProcess().SessionId) : MutexName, out createdNew);

        if (!createdNew)
        {
            // Already running - just exit silently
            return;
        }

        using var marker = notify
            ? new EventWaitHandle(false, EventResetMode.ManualReset, ToastMessages.MarkerName(Environment.ProcessId))
            : null;

        try
        {
            // Unpacked folders of older helper versions in %LOCALAPPDATA%\Octofleet\extract (see HelperEnvironment)
            OctofleetAgent.Service.BundleExtract.PruneOldVersions(appName: "OctofleetScreenHelper");

            // the toast is drawn sharp on every monitor; screen capture keeps the system-wide scaling it used before
            Application.SetHighDpiMode(notify ? HighDpiMode.PerMonitorV2 : HighDpiMode.SystemAware);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            if (notify)
            {
                // no tray icon: only the toast, while the agent has something to show
                using var app = new NotifyHelperApp();
                Application.Run(app);
                return;
            }

            // Run in tray mode
            using var helper = new ScreenHelperApp();
            Application.Run(helper);
        }
        finally
        {
            _mutex?.ReleaseMutex();
            _mutex?.Dispose();
        }
    }
}
