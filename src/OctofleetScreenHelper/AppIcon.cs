using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace OctofleetScreenHelper;

/// <summary>
/// The compact Octofleet mark in tray.ico. Windows selects its 16/20/24 px frame for the display scale.
/// </summary>
internal static class AppIcon
{
    private const string Resource = "OctofleetScreenHelper.Assets.tray.ico";

    /// <summary>The icon for the notification area (falls back to Windows' application icon)</summary>
    public static Icon ForTray()
    {
        try
        {
            using var stream = typeof(AppIcon).Assembly.GetManifestResourceStream(Resource);
            if (stream != null)
                return new Icon(stream, SystemInformation.SmallIconSize);
        }
        catch (Exception ex) when (ex is ArgumentException or IOException) { }
        return SystemIcons.Application;
    }
}
