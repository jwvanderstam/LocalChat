# The cost kill switch

**Scaleway has no spend cap.** Not on the account, not on a project, not on a resource.
A budget alert is an estimate, it lags the invoice, and it stops nothing — it emails you.
This page is the thing that actually stops the burn, and you should read it *before* you
need it.

---

## The brake

Two commands. The first shows you what would go; the second does it.

```bash
P=<project-id>   # scw account project list

# 1. What is billable in the project?
PROJECT_ID="$P" \
  bash scripts/scaleway/panic_teardown.sh

# 2. Stop it.
PROJECT_ID="$P" CONFIRM=DESTROY \
  bash scripts/scaleway/panic_teardown.sh
```

Without `CONFIRM=DESTROY` it only lists. The panic path is therefore: run it, read it,
run it again with the word. One token to remember, and no way to fire it by accident.

If a delete fails the sweep continues, and the survivors are named at the end with a
non-zero exit. Those you finish by hand in the console — a partial teardown that hides
what it missed is worse than none.

---

## If something is left over

**Run it again.** That is safe, and on an empty project it says so and exits 0.

The usual survivor is the private network. A delete returns before the resource's network
attachments are released, so the network can still be in use when its turn comes. The script
retries it a bounded number of times (`PN_RETRIES`, `PN_RETRY_DELAY`). A private network is
free, so nothing bills while it lingers.

---

## Why it deletes instead of stopping

A stopped Instance is not a free Instance. Its block volumes bill at full price, and a
reserved flexible IP bills whether or not anything is attached to it. "Stop the server"
feels like the safe, reversible choice and is the reason people find a surprise on the
invoice a week later.

So the script deletes, and it deletes *with* the things that hide behind a server:

```bash
scw instance server delete server-id=<id> zone=<zone> \
  with-volumes=all with-ip=true force-shutdown=true
```

Drop `with-volumes` or `with-ip` and you have deleted the cheap part and kept the rest.

**This is only acceptable because nothing here is worth keeping.** The image redeploys
from a version tag, and the data is test data.
The moment that stops being true, this page needs rewriting — not ignoring.

---

## What bills, worst first

| What | Rate | Notes |
|---|---|---|
| **GPU Instance** `L4-1-24G` | **€0.787/h ≈ €575/month** | The only thing here that can produce a frightening number. At a €50 budget it burns the ceiling in about 3 days. |
| Serverless Container, min scale 1 | per-second while an instance is up | One is kept warm on purpose. |
| Managed PostgreSQL | hourly | Never scales to zero. |
| Serverless SQL Database | per CPU-second, `cpu_min = 0` | Scales to zero. Idle costs storage only. |
| Block volumes | per GB-hour, **attached or not** | Survives a naive server delete. |
| Flexible IP | per minute, **attached or not** | Same. |
| Private Network, budget, project, IAM | free | Deleted last, or not at all. |

---

## What the brake deliberately does not cover

**The organisation's default project is refused outright.** `PROJECT_ID` equal to the
organisation id is rejected with no way to override it, because that project holds work
that is not LocalChat's. Emptying it is a different act from emptying a
scoped project, and it is not one a script should make easy.

That refusal is the reason the LocalChat stack lives in its own project. Scoping is not
tidiness; it is what makes a blunt instrument safe to swing.

**Object Storage is not swept.** `scw object bucket` exists and buckets bill for what
they store, but the script does not delete them — a bucket is the one thing in this stack
that might hold something you cannot regenerate. Check with
`scw object bucket list`, and delete them deliberately.

**Revoking an API key does not stop billing.** It stops new resources being created; it
does nothing about the ones already running. If your reflex under a runaway bill is to
kill the credentials, that reflex is wrong — and worse, it removes your own ability to
run the teardown.

---

## By hand, if the script is not available

Same order, most expensive first. `zone=all` and `region=all` work on every list.

```bash
P=<project-id>   # scw account project list

scw instance server list  zone=all   project-id=$P -o json   # then: server delete …
scw container namespace list region=all project-id=$P -o json # deleting the namespace
                                                              # removes its containers
scw sdb-sql database list region=all project-id=$P -o json
scw rdb instance list     region=all project-id=$P -o json    # managed PostgreSQL; bills
                                                              # hourly, never scales to zero
scw block volume list     zone=all   project-id=$P -o json
scw instance ip list      zone=all   project-id=$P -o json
scw vpc private-network list region=all project-id=$P -o json
```

The delete verbs take a single zone or region — the one the resource reported, not `all`.

---

## Verifying it stopped

```bash
scw billing consumption list -o json
```

**Consumption lags.** A zero here five minutes after a teardown means nothing; re-check
after an hour. What settles it immediately is the resource lists above coming back empty —
if nothing exists, nothing is billing, whatever the consumption endpoint says yet.

---

## Rebuilding afterwards

Teardown is cheap to reverse, which is the other half of why it is the right reflex. Follow
[the deployment steps](DEPLOYMENT_SCALEWAY.md#10-deploy-step-by-step) again; the app recreates
its schema on first boot.

---

*The budget alert (§8 of the deployment guide) is the smoke detector: €50 ceiling, warning
at 40% of it — €20, because the threshold is a percentage. This page is the fire extinguisher. Neither replaces the other, and only one of
them puts anything out.*
