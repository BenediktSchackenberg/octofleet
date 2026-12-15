using System.Drawing;
using System.IO;
using System.Windows.Forms;

namespace OctofleetScreenHelper;

/// <summary>
/// The Octofleet octopus (Assets/octofleet.ico: 16, 20, 24, 32, 48 and 256 px - the small sizes drawn from
/// toast-mascot-small.svg, the larger from toast-mascot.svg, the mascot the card shows). The tray takes the size
/// Windows draws there (16 px at 100 %, 20 at 125 %, 24 at 150 %), so Windows does not shrink the 32 px one.
/// </summary>
internal static class AppIcon
{
    private const string Resource = "OctofleetScreenHelper.Assets.octofleet.ico";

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
