namespace OctofleetAgent.Service;

/// <summary>Why the agent restarts the machine: the reason code Windows records with it (event 1074)</summary>
public enum RestartCause
{
    /// <summary>After an update installation: Operating System: Security fix (Planned)</summary>
    Updates,
    /// <summary>A console reboot job or a job that asked for a restart: Application: Maintenance (Planned)</summary>
    Admin,
}

/// <summary>The reason codes of InitiateShutdownW (reason.h). Pure, tested off Windows (OctofleetAgent.Reboot.Tests).</summary>
public static class RestartReason
{
    public const uint SHTDN_REASON_MAJOR_OPERATINGSYSTEM = 0x00020000;
    public const uint SHTDN_REASON_MAJOR_APPLICATION = 0x00040000;
    public const uint SHTDN_REASON_MINOR_MAINTENANCE = 0x00000001;
    public const uint SHTDN_REASON_MINOR_SECURITYFIX = 0x00000012;
    public const uint SHTDN_REASON_FLAG_PLANNED = 0x80000000;

    /// <summary>Updates: Operating System: Security fix (Planned); an admin's restart: Application: Maintenance (Planned)</summary>
    public static uint Code(RestartCause cause) => cause == RestartCause.Updates
        ? SHTDN_REASON_MAJOR_OPERATINGSYSTEM | SHTDN_REASON_MINOR_SECURITYFIX | SHTDN_REASON_FLAG_PLANNED
        : SHTDN_REASON_MAJOR_APPLICATION | SHTDN_REASON_MINOR_MAINTENANCE | SHTDN_REASON_FLAG_PLANNED;
}
