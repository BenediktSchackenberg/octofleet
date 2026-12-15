using Microsoft.Win32;

namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// Windows Update's active hours on this PC (the hours Windows itself does not restart in), for the deadline mode
/// "outside the PC's active hours" (DeadlinePlanner). In this order: the policy (HKLM\SOFTWARE\Policies\Microsoft\Windows\
/// WindowsUpdate SetActiveHours = 1 with ActiveHoursStart / ActiveHoursEnd), smart active hours when Windows adjusts
/// them by itself (HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings SmartActiveHoursState = 1 with SmartActiveHoursStart /
/// SmartActiveHoursEnd), the user's setting (same key, ActiveHoursStart / ActiveHoursEnd); none: Windows' default 8 to 17.
/// </summary>
public static class ActiveHoursReader
{
    public static ActiveHours Read()
    {
        if (!OperatingSystem.IsWindows())
            return ActiveHours.WindowsDefault;
        try
        {
            using var policy = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate");
            if (policy?.GetValue("SetActiveHours") is int set && set == 1 && Hours(policy, "ActiveHoursStart", "ActiveHoursEnd") is { } fromPolicy)
                return fromPolicy;
            using var ux = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings");
            if (ux == null)
                return ActiveHours.WindowsDefault;
            if (ux.GetValue("SmartActiveHoursState") is int smart && smart == 1
                && Hours(ux, "SmartActiveHoursStart", "SmartActiveHoursEnd") is { } fromSmart)
                return fromSmart;
            return Hours(ux, "ActiveHoursStart", "ActiveHoursEnd") ?? ActiveHours.WindowsDefault;
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            return ActiveHours.WindowsDefault;
        }
    }

    private static ActiveHours? Hours(RegistryKey key, string start, string end) =>
        key.GetValue(start) is int s && key.GetValue(end) is int e && s is >= 0 and <= 23 && e is >= 0 and <= 23
            ? new ActiveHours(s, e) : null;
}
