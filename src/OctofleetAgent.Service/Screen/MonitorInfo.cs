namespace OctofleetAgent.Service.Screen;

/// <summary>A monitor of the signed-in user's desktop, as the screen helper reports it (ScreenIpcClient.GetMonitorsAsync).</summary>
public class MonitorInfo
{
    public int Index { get; set; }
    public string Name { get; set; } = "";
    public int Width { get; set; }
    public int Height { get; set; }
    public bool IsPrimary { get; set; }
}
