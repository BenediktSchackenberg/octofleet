using System.Text.Json;
using OctofleetAgent.Service.Cluster;

/// <summary>Settings -> Failover clusters set to Off: the agent's detail switch from the live-data answer, and its marker
/// file that keeps "off" over an agent restart</summary>
static class DetailSwitchChecks
{
    public static void Run(Action<bool, string> Assert)
    {
        var marker = Path.Combine(Path.GetTempPath(), $"octo-cluster-detail-{Guid.NewGuid():N}", "cluster-detail-off");
        ClusterDetailSwitch.MarkerPath = marker;
        ClusterDetailSwitch.Reset();
        JsonElement Answer(string text) => JsonDocument.Parse(text).RootElement;
        Assert(ClusterDetailSwitch.Detail, "detail switch: on without an answer and without the marker");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"watched\":false,\"intervalSeconds\":300}")) == null && ClusterDetailSwitch.Detail,
               "detail switch: an answer without clusterDetail (an older server) changes nothing");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"clusterDetail\":true}")) == null, "detail switch: on -> on is no change (no log line)");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"clusterDetail\":false}")) == false && !ClusterDetailSwitch.Detail, "detail switch: off");
        Assert(File.Exists(marker), "detail switch: off writes the marker");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"clusterDetail\":false}")) == null, "detail switch: off -> off is no change");
        ClusterDetailSwitch.Reset();
        Assert(!ClusterDetailSwitch.Detail, "detail switch: after an agent restart the marker keeps it off until the next answer");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"clusterDetail\":\"no\"}")) == null && !ClusterDetailSwitch.Detail,
               "detail switch: a value that is not true/false changes nothing");
        Assert(ClusterDetailSwitch.Apply(Answer("{\"clusterDetail\":true}")) == true && ClusterDetailSwitch.Detail && !File.Exists(marker),
               "detail switch: on again deletes the marker");
        Assert(ClusterDetailSwitch.FromAnswer(Answer("[]")) == null, "detail switch: an answer that is not an object");
        Directory.Delete(Path.GetDirectoryName(marker)!, true);
    }
}
