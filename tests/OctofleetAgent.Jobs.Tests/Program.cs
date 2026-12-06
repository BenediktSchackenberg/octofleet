using OctofleetAgent.Service;

// The answer to POST /jobs/instances/{id}/start (JobPoller): a run cancelled after the agent fetched it is
// skipped - the server answers {"status": "cancelled"}. Anything else, including older servers that always
// answer "running" and answers that cannot be read, runs the job as before.

var failures = 0;
void Check(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

Check(JobStartAnswer.IsCancelled("{\"status\": \"cancelled\", \"instanceId\": \"i-1\"}"), "cancelled: skipped");
Check(JobStartAnswer.IsCancelled("{\"instanceId\":\"i-1\",\"status\":\"cancelled\"}"), "cancelled, other field order: skipped");

foreach (var (body, why) in new (string?, string)[]
{
    ("{\"status\": \"running\", \"instanceId\": \"i-1\"}", "running (every server before the cancel fix)"),
    ("{\"status\": \"failed\"}", "another stored state"),
    ("{\"status\": \"success\"}", "a run that already has a result"),
    ("{\"status\": \"Cancelled\"}", "another spelling"),
    ("{\"status\": [\"cancelled\"]}", "status that is not a string"),
    ("{\"detail\": \"Job instance not found\"}", "no status"),
    ("\"cancelled\"", "a JSON string, not an object"),
    ("[{\"status\": \"cancelled\"}]", "an array"),
    ("not json", "not JSON"),
    ("{\"status\": \"cancelled\"", "cut off"),
    ("", "empty"),
    ("   ", "blank"),
    (null, "no answer"),
})
{
    Check(!JobStartAnswer.IsCancelled(body), $"runs the job: {why}");
}

Console.WriteLine();
if (failures > 0)
{
    Console.WriteLine($"{failures} job start test(s) failed");
    return 1;
}
Console.WriteLine("All job start tests passed");
return 0;
