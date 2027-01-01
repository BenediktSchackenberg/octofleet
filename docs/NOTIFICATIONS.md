# Notifications

The bell in the top bar shows what needs you and what is new. *Show all notifications* opens the page with everything,
also older entries.

## What the bell shows

| Entry | Who sees it | Permission |
|---|---|---|
| A cluster run you started: it waits for you, is on hold, or ended ([Bell and popup](cluster-runs/automatic-runs.md#bell-and-popup)) | only you | `inventory:read` |
| A sent alert (rules and channels: page *Alerts*) | everyone | `alerts:read` |
| Installations that wait for a host key approval | everyone who may approve | `discovery:push` |

The number counts unread entries and what waits for you. Up to 9 it is exact, then it says *9+*.

## Read and remove

| You do | Result |
|---|---|
| Click an entry | It opens, is dimmed and no longer counts |
| Open a cluster run in another way (popup, run page) | Its end and the alerts about it are read |
| Click the **x** | The entry is gone for you. Others still see it |
| *Mark all as read* | Everything on your screen and older is read. An alert that came in meanwhile stays unread |

- What waits for you has no **x** and stays until it is done.
- When a run has something new to say, its entry is unread again.
- It is the same in every browser you sign in with. Another open browser follows within a minute.

## The page Notifications

- Search by text, node or cluster, or show only unread entries or one kind.
- What waits for you is on top.
- *Mark all as read* is there when no search or kind is set.
- Channels, rules and whether an alert was sent are on the page *Alerts*.

## What is stored

| Data | Kept until |
|---|---|
| For each entry you read or removed: your user ID, the entry, the time | the alert, the run or your account is deleted |
| The time of your last *Mark all as read* | your account is deleted |

*Mark all as read* also deletes the single "read" marks it covers. None of this is written to the log.

After the upgrade, the last 10 alerts and the cluster runs of the last 7 days can be unread, older entries are read. What a
browser had marked as read before is taken over when you open Octofleet in it.

API: [Notifications](api/notifications.md).
