# Security Center

The agents report what happens on the nodes: sign-ins, processes, services, network connections and file changes. The Security Center stores these events, searches them and checks nodes against your rules. All pages are in the menu **Secure**.

## Start

1. [Create a monitoring profile](monitoring.md#create-a-profile) and assign it to a group.
2. Look at the incoming [events](events.md).
3. [Create behavior rules](findings.md#create-a-rule) for what should become a finding.
4. [Import a baseline](baselines.md#create-a-baseline) to check settings.
5. Set [how long the data is kept](retention.md).

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/activity.svg" width="16" alt=""> | [Events](events.md) | Search, filter and export the events of all nodes |
| <img src="../images/icons/radar.svg" width="16" alt=""> | [Monitoring](monitoring.md) | Which sensors run on which nodes, file audit |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Rules&nbsp;and&nbsp;findings](findings.md) | Turn events into findings and work on them |
| <img src="../images/icons/list-checks.svg" width="16" alt=""> | [Baselines&nbsp;and&nbsp;posture](baselines.md) | Check settings against a standard, see what changed on a node |
| <img src="../images/icons/calendar-clock.svg" width="16" alt=""> | [Retention&nbsp;and&nbsp;legal&nbsp;hold](retention.md) | How long data is kept |
| <img src="../images/icons/book-open.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](how-it-works.md) | Tables and counters, for developers |

Related: [Vulnerabilities](../vulnerabilities/README.md), [Auto-Fix](../vulnerabilities/auto-fix.md), [Patch management](../patch-management/README.md), [API](../api/security.md).

## Overview

**Secure → Overview** shows the findings by severity and state, the events of the last 24 hours, the most frequent event types and the number of active assignments. A number opens its list.

**Activity** (`/security/activity`) shows file activity (operations, users, paths) and user activity (events per user, activity outside working hours, access to sensitive paths) of all nodes or one node, from the last hour to several days. **Export CSV** saves it.

## Records for an audit

| Page | Content |
|---|---|
| **Secure → Access Audit** | Who viewed or exported which data |
| **Secure → Evidence & Export** | A record of each evidence export: when, what and by whom |
| **Settings → Audit**, for auditors **Admin → Audit** | Who changed what. Filter by user, action and time. |

**New export** only creates the record. Get the data itself with [`GET /security/evidence/export`](../api/security.md#retention-and-evidence): events, file events and findings of the last hours as JSON, for all nodes or one.

## Security policies

**Secure → Security Policies** stores policies with a name, severity and definition. They are not applied to nodes and create no findings. Use [behavior rules](findings.md) and [baselines](baselines.md) for that.

## Permissions

| Action | Permission |
|---|---|
| Events | `eventlog:read` |
| See findings, change them | `alerts:read`, `alerts:write` |
| Baselines, posture, evidence | `compliance:read` |
| Acknowledge or waive a deviation | `alerts:write` |
| Fix a deviation | `jobs:create` |
| Change profiles, rules, baselines, policies, retention | `settings:write` |
