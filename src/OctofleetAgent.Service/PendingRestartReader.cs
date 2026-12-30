using Microsoft.Win32;

namespace OctofleetAgent.Service;

/// <summary>Reads what <see cref="PendingRestart"/> decides by: the Windows Update Agent, two registry keys and the
/// cumulative update packages of Component Based Servicing. A part that throws is null (not known), never "no".</summary>
public static class PendingRestartReader
{
    private const string PackagesKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\Packages";

    public static PendingRestartRead Read(ILogger logger)
    {
        bool? Exists(string path)
        {
            try
            {
                using var key = Registry.LocalMachine.OpenSubKey(path);
                return key != null;
            }
            catch (Exception ex)
            {
                logger.LogWarning("Pending restart: {Key} not readable: {Error}", path, ex.Message);
                return null;
            }
        }
        var packages = Rollups(out var error);
        if (error != null)
            logger.LogWarning("Pending restart: the servicing packages are not readable: {Error}", error);
        return new PendingRestartRead(PatchScanner.RebootPending(), Exists(Inventory.UpdateClientConfig.RebootKeys[0]),
            Exists(Inventory.UpdateClientConfig.RebootKeys[1]), packages);
    }

    /// <summary>The cumulative update packages that wait for a restart; null: not readable (the error says why)</summary>
    public static List<string>? Rollups(out string? error)
    {
        error = null;
        try
        {
            using var root = Registry.LocalMachine.OpenSubKey(PackagesKey);
            if (root == null)
            {
                error = "the key does not exist";
                return null;
            }
            return PendingRestart.PendingRollups(root.GetSubKeyNames()
                .Where(n => n.StartsWith("Package_for_RollupFix", StringComparison.OrdinalIgnoreCase))
                .Select(n =>
                {
                    using var key = root.OpenSubKey(n);
                    return (n, key?.GetValue("CurrentState") as int?);
                }));
        }
        catch (Exception ex) when (ex is System.Security.SecurityException or UnauthorizedAccessException or IOException or ObjectDisposedException)
        {
            error = ex.Message;
            return null;
        }
    }
}
