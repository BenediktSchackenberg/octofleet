using System.Drawing;
using Microsoft.Win32;

namespace OctofleetScreenHelper;

/// <summary>
/// The card's colors in Windows' app theme (Settings -> Personalization -> Colors -> "Choose your app mode"), like
/// Windows' own notifications: HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize\AppsUseLightTheme,
/// read in the helper - the signed-on user's session, so HKCU is that user's. Missing (older Windows, no access):
/// dark, the card's look before. The card follows a change at once (SystemEvents.UserPreferenceChanged, see ToastForm).
/// Text contrast is WCAG AA (4.5:1) or better in both: light body 16.4:1, muted 6.4:1, link 7.3:1, white on the
/// purple button 5.0:1 (hover 6.0:1); dark body 13.1:1, muted 7.9:1, link 7.7:1.
/// </summary>
internal sealed record CardTheme
{
    public required bool Light { get; init; }
    public required Color Back { get; init; }
    public required Color Edge { get; init; }
    /// <summary>"Octofleet", the postpone line, the close X</summary>
    public required Color Muted { get; init; }
    public required Color Body { get; init; }
    /// <summary>The heading and the planned time</summary>
    public required Color Strong { get; init; }
    public required Color Link { get; init; }
    /// <summary>The restart icon (non-text: 3:1 or better)</summary>
    public required Color Green { get; init; }
    /// <summary>A quiet hover (the X, the outline button, the link)</summary>
    public required Color Hover { get; init; }
    public required Color Pressed { get; init; }
    public required Color OutlineBorder { get; init; }
    public required Color MenuBack { get; init; }
    public required Color MenuHover { get; init; }

    /// <summary>The filled button (both themes; white text)</summary>
    public static readonly Color Purple = Color.FromArgb(0x8B, 0x3D, 0xFF);
    public static readonly Color PurpleHover = Color.FromArgb(0x7B, 0x2F, 0xF0);

    public static readonly CardTheme Dark = new()
    {
        Light = false,
        Back = Color.FromArgb(0x20, 0x20, 0x20),
        Edge = Color.FromArgb(0x3D, 0x3D, 0x3D),
        Muted = Color.FromArgb(0xB4, 0xB4, 0xB4),
        Body = Color.FromArgb(0xE6, 0xE6, 0xE6),
        Strong = Color.White,
        Link = Color.FromArgb(0xC4, 0xA2, 0xFF),
        Green = Color.FromArgb(0x3F, 0xB9, 0x50),
        Hover = Color.FromArgb(0x33, 0x33, 0x33),
        Pressed = Color.FromArgb(0x2A, 0x2A, 0x2A),
        OutlineBorder = Color.FromArgb(0x8A, 0x8A, 0x8A),
        MenuBack = Color.FromArgb(0x2B, 0x2B, 0x2B),
        MenuHover = Color.FromArgb(0x3A, 0x3A, 0x3A),
    };

    public static readonly CardTheme LightTheme = new()
    {
        Light = true,
        Back = Color.FromArgb(0xF9, 0xF9, 0xF9),
        Edge = Color.FromArgb(0xD6, 0xD6, 0xD6),
        Muted = Color.FromArgb(0x5C, 0x5C, 0x5C),
        Body = Color.FromArgb(0x1B, 0x1B, 0x1B),
        Strong = Color.Black,
        Link = Color.FromArgb(0x6A, 0x1F, 0xD0),
        Green = Color.FromArgb(0x1A, 0x7F, 0x37),
        Hover = Color.FromArgb(0xEB, 0xEB, 0xEB),
        Pressed = Color.FromArgb(0xE0, 0xE0, 0xE0),
        OutlineBorder = Color.FromArgb(0x8A, 0x8A, 0x8A),
        MenuBack = Color.White,
        MenuHover = Color.FromArgb(0xED, 0xED, 0xED),
    };

    /// <summary>The theme the user's apps use now</summary>
    public static CardTheme Current() => AppsUseLightTheme() ? LightTheme : Dark;

    private static bool AppsUseLightTheme()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
            return key?.GetValue("AppsUseLightTheme") is int value && value != 0;
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            return false;
        }
    }
}
