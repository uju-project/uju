# ujucluster

ujucluster spreads uju runs over Windows compute nodes. It does what a uju run needs from a cluster
manager, and nothing else: a job queue, assignment of pieces to nodes, completion and failure detection,
cancel and rerun, and an overview of the nodes. The nodes run the same `uju` commands you would run by
hand; splitting, merging and checking are done by uju.

```text
User PC                         Coordinator (1)                          Compute nodes (N)
  web page / ujucluster CLI ──▶ nginx + Windows login ──▶ ujucluster ◀── agent on each node
                                                          (queue, API,     ├ logs on as the user
                                                           web page)       └ runs uju on the share
```

- The **coordinator** keeps jobs and nodes in a local database and serves the web page and the API.
  nginx in front of it handles the Windows domain login.
- An **agent** on each node asks the coordinator for work every few seconds. No connection is made into
  a node.
- A node runs uju **as the user who submitted the job**, so it reads and writes the shared folder with
  that user's own permissions.

## Submitting a job

```console
uv tool install ujucluster --with uju==<uju version of the nodes>
ujucluster creds set                                  # once: the password nodes log on with
ujucluster submit \\server\work\2026-12 --node-count 4 --wait
```

`submit` takes a work folder on a share that every node can read, the folder with `uju.toml`. The job
runs in three steps.

1. **plan**: one node reads `uju.toml` and the policy files and splits the run into pieces, with the same
   rule as `uju run --jobs`. It also builds the engine once for the job and puts it in the output folder.
2. **run**: each node runs `uju run --policies a:b --build-dir ... -j` for one piece at a time, using all
   its cores.
3. **merge**: when all pieces have ended, `uju merge` combines them in the output folder.

The output folder is `--out`, or `<work folder>\out`. A job does not write into a folder that holds the
results of another job unless you pass `--force`.

## Following and fixing jobs

| Command | Web page | What it does |
| --- | --- | --- |
| `ujucluster jobs [--all]` | Jobs | list jobs |
| `ujucluster show JOB [--log]` | the panel of a job | pieces, state, messages, log tails |
| `ujucluster cancel JOB` | Cancel | cancel; running pieces are stopped with all their workers |
| `ujucluster requeue JOB` | Rerun failed pieces | run only the pieces that did not finish |
| `ujucluster retry JOB` | Recalculate failed policies | `uju retry` on the result, after you fixed the cause |
| `ujucluster resubmit JOB [--force]` | Resubmit | submit again with the same settings |
| `ujucluster modify JOB --priority NAME` | Priority | change the priority |
| `ujucluster nodes` | Nodes | the nodes and what they run |

The web page shows the jobs as a list with a detail panel, one cell per piece, and a notice when one of
your jobs ends. `submit --notify` also sends a mail at the end.

## What happens when something fails

- **A policy fails.** The job ends as *Finished (some policies failed)*. Fix the cause and run
  `ujucluster retry`.
- **A piece fails.** The job fails with the last error line of that piece as its message. `requeue`
  runs only the unfinished pieces.
- **A node disappears.** After 60 seconds without a heartbeat it is shown as disconnected; after 5
  minutes its piece runs once more on another node.
- **The coordinator restarts.** Pieces on the nodes keep running, and the state is reconciled when the
  agents reconnect.
- **A node needs maintenance.** `ujucluster node drain NODE01 --wait` lets its running piece finish and
  takes no new one.

## Versions

All pieces of a job run with the same uju version: the job is pinned to the version of the node that
planned it. Nodes that report another version get no piece of that job. The coordinator and the agents
must run the same ujucluster version. Upgrade nodes by draining them, installing, and bringing them
online again.

## Passwords

A node logs on with the user's password. The password is encrypted separately for each approved node
with a key that never leaves that node (in its TPM where there is one); the coordinator stores only the
encrypted copies, and every decryption is recorded. After changing your Windows password, run
`ujucluster creds set` again.

Registering a credential sends the password to the coordinator. Serve the coordinator over HTTPS;
over plain `http://` the password crosses the network unencrypted.

## Sharing nodes with HPC Pack

During a move from Microsoft HPC Pack, both can use the same nodes. With `[hpcpack] enabled = true`, the
coordinator borrows idle nodes from HPC Pack when its queue needs them, and returns them after a few idle
minutes. Jobs waiting in HPC Pack get the nodes first.

## Setting it up

The coordinator, the nodes and the user PCs install the same `ujucluster` package; only the sections of
`ujucluster.toml` differ (`[coordinator]`, `[agent]`, `[client]`). The package README describes the
setup of each, and how to try everything on one PC without a domain.

ujucluster is at an early stage.

- A production setup needs nginx with a Kerberos authentication service in front of the coordinator.
  The README says what nginx has to pass on, but it has no step-by-step guide for that part yet.
- Parts of the node's Windows-only code have not been verified on real nodes. The README lists them
  under "Not yet verified on real nodes".
