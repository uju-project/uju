# ujucluster

`ujucluster` is a job scheduler that spreads uju model runs over several Windows compute nodes. Of what
Microsoft HPC Pack does, it covers only what a uju run needs: a job queue, node assignment, completion
detection, cancel and rerun, and a node overview. It is not a general-purpose cluster that runs arbitrary
commands.

```text
User PC                         Coordinator machine (1)                     Compute nodes (N)
  web screen / ujucluster CLI ─▶ nginx ─ auth service (Kerberos)   ◀──────  ujucluster agent (LocalSystem)
  (Windows integrated auth)      └ /ujucluster/ → ujucluster serve heartbeat └ logs on as the user, runs uju
                                    (127.0.0.1, FastAPI + SQLite)            └ reads and writes \\<alias>\<share>\
                                                                               with the user's permissions
```

- **nginx handles login.** nginx on the same server verifies the Windows domain account (Kerberos) through
  an authentication service and passes it to the coordinator in `X-Remote-User`. The coordinator trusts
  that value, so it binds to 127.0.0.1 only, and other PCs come in through nginx at
  `http://<coordinator>/ujucluster/`. The addresses in this README are written as `http://`, but serve
  it over HTTPS where you can: nginx handles it with a certificate. Over plain `http://` the Windows
  password crosses the network unencrypted when a credential is registered.
  Because the browser attaches the Windows account by itself, the coordinator treats a change request
  (submit, cancel, and so on) without the `X-Ujucluster-Request` header as sent by a page of another site
  and refuses it. The web screen and the CLI always add this header.

- The **coordinator** keeps job and node state in a local SQLite database and serves the web screen and
  the HTTP API. It does not read the users' shared folders.
- There is one **agent** per node. It sends a heartbeat to the coordinator every 5 seconds. No connection
  is made into a node.
- What a node runs are the same `uju` commands that you would run by hand. Splitting, merging, and
  verification are done by `uju`.

## Correspondence with HPC Pack commands

| HPC Pack | ujucluster CLI | Web screen |
| :--- | :--- | :--- |
| `job submit` | `ujucluster submit WORK_DIR --node-count N` | **New job** in the sidebar |
| `job list` | `ujucluster jobs [--all]` | Jobs |
| `job view <id>` | `ujucluster show JOB_ID [--log]` | the right panel that opens when you click a row of the job list |
| `job cancel <id>` | `ujucluster cancel JOB_ID` | Cancel |
| `job modify <id> /priority:` | `ujucluster modify JOB_ID --priority NAME` | Priority |
| `job requeue <id>` | `ujucluster requeue JOB_ID` | Rerun failed pieces |
| (copy the job and submit) | `ujucluster resubmit JOB_ID [--out OUT_DIR] [--force]` | Resubmit |
| (none) | `ujucluster retry JOB_ID` | Recalculate failed policies |
| `node list` | `ujucluster nodes` | Nodes |
| `node offline/online` | `ujucluster node offline\|drain\|online NAME` (administrator) | the buttons on a node card |
| `hpccred setcreds` | `ujucluster creds set` | **Credential** in the settings |
| `job submit /notifyoncompletion:true` | `ujucluster submit ... --notify` | **Mail at the end** in New job |

Each state is shown together with its HPC Pack name.

| Job state | HPC Pack | Meaning |
| :--- | :--- | :--- |
| Queued | Queued | Waiting for assignment. |
| Running / Merging | Running | Pieces are running or being merged. |
| Finished | Finished | The job has ended. |
| Finished (some policies failed) | Finished | The output exists, but some policies failed. Fix the cause, then recalculate only those policies with `ujucluster retry`. |
| Failed / Canceled | Failed / Canceled | `requeue` runs only the tasks that did not finish. |
| Credential required | Queued | The credential is missing or invalid. Assignment continues after you register it again. |

## The order in which a job runs

`ujucluster submit \\server\work\202602 --node-count 3` creates one job, and its tasks run in this order.

1. **plan**: one node reads `uju.toml` and the policy files of the work folder under the user's identity
   and splits the run into pieces. The splitting rule is the same function as `uju run --jobs`. If the
   output folder is not empty, plan stops unless `--force` is given. Before it copies the build, plan
   writes the job id to `build\ujucluster-job.txt`, and only the `build\` of a job with the same id is
   left out of the empty-folder check. A job that failed while copying the build (disk full, cancel
   during the copy, lost node) therefore continues with `requeue` after the cause is fixed, while an
   output folder in which another job left results (the same work folder submitted again without `--out`)
   stops the plan. The build that the pieces run with is also decided here (see "The build a node uses"
   below). The coordinator accepts neither a submit nor a rerun (`requeue`, `retry`) for an output folder
   that an unfinished job is using, even with `--force`. Try again after that job has ended or was
   canceled. Once a later job has split its pieces in the same output folder, a rerun of the earlier job
   is refused as well. Continuing would mix the results of two jobs, so recalculate from the start with
   `resubmit --force`.
2. **run**: for each piece the node runs `uju -C <work folder> run --policies a:b --out <out>\parts\<i> -j`.
   A node takes one task at a time, and `-j` handles the parallelism inside the node.
3. **merge**: when all pieces have ended, `uju merge` merges them into the output root (`--no-merge` turns
   this off). plan passes the run range that `[run]` `policies` and `scenarios` set as `--policies` and
   `--scenarios`, so a job that computes only some of the policies is merged too.

The output root (`<out>`) is `--out`, and its default is `<work folder>\out`. `[run]` `out_dir` of
`uju.toml` is not used: the coordinator does not read the work folder, and a job submitted from the web
screen must have the same default. To write to the same place as `uju -C <work folder> run`, pass that
folder as `--out`. If a job is submitted without `--out` and the `out_dir` of its work folder differs
from `<work folder>\out`, `submit` reports it with `[warning]`. `submit`, `submit --wait`, and `resubmit`
print the output root under their `[done]` line.

### The build a node uses

There is no step that warms up the nodes. plan compiles once per job.

- The node that receives the plan looks in its local cache for the build of this job (an entry with the
  same model source, uju, platform, products, run axes, and number of scenarios). If there is none, it
  builds one there once (1 to 2 minutes). It copies that entry to `<out>\build\`, and run uses that folder
  through `--build-dir`. When the same node receives the plan of the next job with the same combination,
  it only copies. Jobs that differ only in the scenario range (`scenarios`) share a build.
- If the model lists its outputs (`ModelSpec.outputs`), the whole list is built at once, so changing the
  recorded variables within the list does not trigger another build.
- plan builds with the uju of the agent's virtual environment (`C:\ujucluster\.venv`), and run reads the
  build with the uju of the node (`[agent] uju_exe`). `uju run --build-dir` refuses a build made by
  another uju version, so **the uju in both environments must be the same version**. If they differ, plan
  prints both versions and stops before building. When you set up a node, install the same uju version
  into the agent's environment as the node's uju.
- The model is located in the same order as `uju run` (`[model] path`, or else the model package directly
  under the work folder).
- The compiler (ziglang) is a dependency of uju, so it is part of the uju installation on the node. Check
  it on the node with `uju doctor`. The **Build** line of `ujucluster show` and of the job detail screen
  is that folder.

A node writes its logs here.

```text
<out>\plan.out.log              splitting and the build decision
<out>\build\<fingerprint>\      the build that plan chose for this job
<out>\build\ujucluster-job.txt  the id of the job that uses the build folder
<out>\parts\<i>\task.out.log    the run of piece i
<out>\merge.out.log             the merge
```

When a task ends with a non-zero exit code, the last `[failed]` line of its output and the hint lines
under it become the task message. If there is no such line, the message is `exit code N`. The job
message and the reason in the completion mail are this message too.

Progress is the number of finished pieces plus the `progress: N/M shards done` lines that `uju run -j`
prints for the running pieces. The CLI commands `jobs` and `show` and the web screen show it.

### Recalculating failed policies

- **`ujucluster retry JOB_ID`** recalculates only the failed policies of a job that ended as
  `Finished (some policies failed)`. A node runs `uju -C <work folder> retry <output>` under the user's
  identity. A merged job is fixed in place in its one merged output root (`retry.0.out.log`). A job that
  was not merged is fixed in each piece folder that has failed policies. `uju retry` does not accept
  `--build-dir`, so it does not use the build folder that plan chose. The node that receives the retry
  looks for the same build in its own cache and builds it once if it is missing.

All pieces of a job run with the same uju version. When plan ends, the job is pinned to the version of
the node that ran the plan, and the job is not assigned to nodes with another version. A job whose plan
failed is not pinned, so run it again with `requeue` after fixing the cause. Like `uju run`, plan fails
before building if `uju.toml` has an entry that is not defined. If you edit `uju.toml` after plan has
ended, `requeue` still uses the build and the pieces that plan decided, so recalculate from the start
with `ujucluster resubmit JOB_ID --force`. If no approved node reports that version, the remaining tasks
are not assigned, and the job message gives the reason. `requeue` and `retry` are refused in that state.
Deploy that version to the nodes again, or cancel the job and recalculate from the start on the current
version with `ujucluster resubmit JOB_ID --force`. Continuing on another version would compute the
pieces of one job with different code.

### Failures and outages

- **Cancel** cancels queued tasks at once. For a running task the node terminates the whole process tree
  (including the workers of `uju run -j`). `uju run` writes `shard.json` only at the end, so a piece that
  was cut off is never merged.
- **Lost node connection**: after 60 seconds without a heartbeat the node is shown as `Disconnected`.
  After 5 minutes its task is run once more on another node. If that one is lost too, the task fails.
- **Agent restart or node reboot**: the task process ends together with the agent. A task that the
  reconnected agent does not report is marked as failed.
- **Coordinator restart**: the tasks on the nodes keep running, and the state is reconciled when the
  agents reconnect.
- **Drain**: when an administrator drains a node, it takes no new task and goes offline when its running
  task ends. Use it before a Windows update or a uju redeployment. `ujucluster node drain NODE01,NODE02 --wait`
  waits until all the nodes are offline, so you can redeploy uju right after it and bring the nodes back
  with `ujucluster node online NODE01,NODE02`. A redeployment that changes the uju version stops jobs with
  remaining pieces, by the same-version rule above. Wait for those jobs to end before redeploying, or
  submit them again afterwards with `resubmit --force`.
- **Matching ujucluster versions**: the coordinator and the agents define the shape of task specs and
  plan results together, so they must be the same ujucluster version. A node whose agent reports another
  version in its heartbeat is shown as `Version mismatch` and gets no task. The `Agent` column of
  `ujucluster nodes` and the node card of the web screen show that version. A job that waits because no
  node can take it shows the reason as its job message.
- **Upgrading ujucluster**: upgrade the coordinator and the agents of all nodes together. Wait for
  running jobs to end, drain all nodes with `node drain --wait`, redeploy the coordinator and the agents,
  and bring the nodes back with `node online`. A job whose plan result from another version cannot be
  continued by the current version ends as failed, and `requeue` is refused. Recalculate that job with
  `ujucluster resubmit JOB_ID --force`, as its job message says.

### Completion notice

A job submitted with `ujucluster submit ... --notify` (**Mail at the end** on the web screen) sends one
mail to its owner when it ends (finished, partly failed, failed, or canceled). The mail holds only the
state, the reason, the work folder, the output folder, the number of pieces, and a link to the web
screen. The address is the user name of the account with `[coordinator] mail_domain` appended
(`CORP\kim` becomes `kim@<mail_domain>`). If the coordinator has no `smtp_host`, a submit with `--notify`
is refused. If the mail server does not respond, the coordinator tries again, up to seven attempts in
all, waiting 1 minute after the first failure and doubling the wait each time. If it still fails, the audit log records it (`notify_failed`). A job
that ends again after `requeue` or `retry` sends a notice again.

## Sharing nodes with HPC Pack

While you move from HPC Pack to ujucluster, both schedulers can use the same compute nodes. With
`[hpcpack] enabled = true`, the coordinator assigns tasks to the nodes listed in `nodes` only while it
has borrowed them from HPC Pack. One node goes through these steps.

1. **Borrow**: when there are too few nodes for the queued tasks and HPC Pack has no queued (`Queued`)
   job, the coordinator takes as many nodes as are missing, among those that are `Online` in HPC Pack and
   have no HPC Pack job, and sets them with `Set-HpcNodeState -State Offline` (without `-Force`). Other
   free nodes (nodes that are not shared, nodes already borrowed) are used first. If a job is waiting in
   HPC Pack, nothing is borrowed, so that job gets the nodes first. The node state is `Borrowing`
   (Draining).
2. **Assign**: once HPC Pack has set the node to `Offline`, it is borrowed. From then on HPC Pack gives
   the node no work and the coordinator assigns tasks to it. If HPC Pack assigned a job between the query
   and the change, the node stays `Draining` in HPC Pack until that job ends, and the coordinator waits.
3. **Return**: when a borrowed node has had no task to take for `idle_minutes` (default 5 minutes), the
   coordinator stops assigning to it and returns it with `Set-HpcNodeState -State Online`. While jobs
   follow one another, the node stays borrowed until they end.

- If someone sets a borrowed node online again in HPC Pack, the coordinator treats the node as not
  borrowed in the next cycle and gives it no new task. A running task runs to its end (audit record
  `hpcpack_lost`). If a node that was asked to go offline is still online after 2 minutes, the request is
  considered not accepted and is made again. If a node has been draining for more than 2 minutes, another
  node is borrowed.
- A node removed from `nodes` while borrowed is not returned; only its borrow record is deleted. From
  then on only ujucluster uses that node.
- When there is neither a borrowed node nor a queued task, HPC Pack is not queried.
- A node that is not in `nodes` is used by ujucluster only, as before. A node that is in `nodes` but not
  in HPC Pack gets no task, and `coordinator.log` and `config check` report it. In `nodes`, write the
  computer name shown by `ujucluster nodes` (`NODE01`), not the FQDN.
- HPC Pack is called separately for each node. If one node fails, the others are still borrowed and
  returned.
- Borrow records are kept in the coordinator database, so after a coordinator restart the borrowed nodes
  are still used and are returned in time. While the coordinator is stopped, borrowed nodes stay
  `Offline` in HPC Pack. For a long stop, set those nodes online in HPC Pack.
- Borrowing and returning are written to the audit log (`hpcpack_requested`, `hpcpack_held`,
  `hpcpack_returned`).
- When missing nodes cannot be borrowed, the waiting job's message ends with "Why no node is borrowed
  now", and `coordinator.log` says the same. The reasons are: HPC Pack cannot be read (the HPC Pack
  client tools are not installed on the coordinator server, or its account is not an HPC Pack
  administrator), HPC Pack has queued jobs, a shared node is not ready in ujucluster (drained,
  disconnected, or another agent version), a node is not `Online` in HPC Pack (a node already set
  offline in HPC Pack is never borrowed), or an HPC Pack job is running on the node.

Node states are shown like this.

| ujucluster node state | State in HPC Pack Cluster Manager | Meaning |
| :--- | :--- | :--- |
| HPC Pack | Online | HPC Pack uses the node. It is borrowed when nodes are missing for the queued tasks. |
| Borrowing | Draining → Offline | Offline was requested from HPC Pack, and HPC Pack is draining the node. |
| Available / Running | Offline | A borrowed node. Tasks are assigned as to any other node. |
| Returning | Offline | There is no task to take, and the node is being set online in HPC Pack. On failure this is retried every 15 seconds. |

The HPC Pack name (`hpc_label`) in `nodes --json` and in the tooltips of the web screen is not the second
column of this table. It is the ujucluster state expressed in HPC Pack terms.

A job that waits because all nodes that could take it are with HPC Pack shows the reason as its job
message.

**What to prepare**

- Install the HPC Pack client tools (the PowerShell snap-in `Microsoft.HPC`) on the coordinator server.
  If the coordinator runs on the head node, they are already there.
- The account that runs the coordinator must be an HPC Pack cluster administrator, because
  `Set-HpcNodeState` and `Get-HpcNode` run for administrators only. If the coordinator runs as SYSTEM on
  a server that is not the head node, add the computer account of that server (`CORP\SERVER$`) as an HPC
  Pack administrator.
- Restart the coordinator after changing the settings. `ujucluster config check` queries the node states
  from HPC Pack once. That query runs under the account that ran the command, so for a coordinator that
  runs as SYSTEM, check the result in `coordinator.log`.

**Turning it off**: set `enabled = false` and restart the coordinator. It then does not query HPC Pack
and assigns to all nodes as they are. At startup the coordinator deletes the remaining borrow records and
writes those nodes to `coordinator.log` (audit record `hpcpack_forgotten`). Those nodes stay `Offline` in
HPC Pack. If you keep using HPC Pack, either make sure before turning it off that running jobs have ended
and all nodes are back to `HPC Pack`, or set the nodes from the log online in HPC Pack afterwards.

## Credentials

A node logs on with the user's password, as HPC Pack does, and runs `uju` as that user. Access to
`\\<alias>\<share>\` therefore happens with the user's own permissions, and the audit log of the file
server records the user.

The password is kept as follows.

1. Each node creates a non-exportable key inside its TPM. On a node without a TPM it is a non-exportable
   key in the Windows key store. Only the public key is sent to the coordinator, and the node gets tasks
   only after an administrator approves it.
2. When you register with `ujucluster creds set`, the coordinator stores only the results of encrypting
   the password separately for the public key of each approved node. The plaintext is not stored. If an
   LDAP address is configured, the password is verified before it is stored.
3. When a task is assigned, only the ciphertext for that node is sent. The node decrypts it with its own
   key and uses it only for the logon. Every decryption is recorded at the coordinator, and a decryption
   without an assignment is shown as a warning. A user sees the decryption record of their own credential
   with `ujucluster creds show`.
4. A credential that has not been used for 90 days is deleted. When a new node is approved, an existing
   node re-encrypts the ciphertext for the key of the new node. When no approved node holds a ciphertext
   any more, the credential becomes invalid and that person's jobs stop as `Credential required`. This
   happens when the last node was removed or all nodes were reinstalled and their keys changed.
   Registering again with `ujucluster creds set` lets assignment continue.

What this protects against, and what it does not:

| Path | Result |
| :--- | :--- |
| Leak of the coordinator database file or a backup | Cannot be decrypted. The private keys never leave the node TPMs. |
| Administrator of the coordinator server | Cannot decrypt the stored ciphertexts. Only the memory at the moment of registration can be intercepted. |
| Administrator of a compute node | Can decrypt. This limit is unavoidable as long as the node logs on as that user, and on the normal path it leaves an audit record. Turning on Credential Guard makes extraction from memory harder. |

**After changing your password, register it again with `ujucluster creds set`.** When a logon fails with
the old password, the coordinator invalidates the credential at once and stops the attempts of all other
nodes. This keeps several nodes from retrying with the old password and locking the account. The user's
queued jobs stop as `Credential required` and continue once the credential is registered again.

## Security boundary

- The agent runs as LocalSystem and creates processes as other users. So that this privilege does not
  turn into arbitrary command execution, a node runs only four fixed command templates (plan, run, merge,
  retry). The coordinator sends only the task kind and values. The path of the executable comes from the
  node configuration.
- The agent API accepts only requests authenticated as a node computer account (`DOMAIN\NODE01$`) and
  takes the node name from that account. The domain of the computer must be one of the domains of the
  accounts in `[coordinator] admins`. A computer of the same name in another, trusted domain therefore
  cannot pose as that node (development mode skips this check). When you retire a node, remove it from
  the coordinator too with `ujucluster node remove`, because a new computer of the same name in the same
  domain cannot be told apart by the header alone.
- Permissions on the work folder are not checked separately. The process runs under the user's identity,
  so without permission it fails right there.
- The audit log is append-only.

## Web screen

The web screen uses the same React, Vite, and Tailwind stack as ujuboard. Shared parts such as colors and
fonts, the sidebar, the account button, and the settings window come from `web/board-ui`, so the screens
have the same frame. Buttons, input fields, and tables use the components of this app
(`src/components/ui`). The source is `apps/ujucluster/frontend`, and the build output is the `static/`
folder of the package. It is generated and not in git, so build it before making a wheel. The coordinator
serves this bundle at `/` and `/assets/...`. Screen routes are hashes (`#/jobs/12`), so the link in a
completion mail opens as it is.

The frame is a left sidebar and the main area.

- **Sidebar.** From the top: **New job**, navigation (Jobs, Nodes, and Audit log for administrators), the
  node overview, and the account. The number next to Jobs is the number of your active jobs. The node
  overview draws one dot per node (computing, free, needs attention), and clicking it opens the Nodes
  screen. The button at the top collapses the sidebar to icons, and the collapsed state is saved in the
  browser. On a narrow screen the sidebar is hidden and opens from the menu button in the top bar.
- **Account and settings.** Clicking the account at the bottom of the sidebar opens the settings window
  over the screen. Under **General** you choose the theme (system, light, dark), the language (Korean,
  English; the first visit follows the browser's language), and the notice when a job ends. Under **Credential** you register or delete your password and
  see the decryption record. Under **About** you see your account, your role, the version, and whether
  the coordinator can send completion mails. If the credential is missing or invalid, a dot appears next
  to the account, and clicking the account then opens **Credential** first. The theme, the language, and
  the notice choice are saved in the browser (`localStorage`). Errors and explanations that the
  coordinator produces are in English on the Korean screen too.

The Jobs screen works on the list without leaving it, like the HPC Pack job manager.

- **Right panel.** Clicking a row opens that job in the right panel without changing the screen
  (`#/jobs/12`). The top of the panel states the status and what to do next in one sentence, with the
  reasons left by failed tasks below it. One cell per piece shows which pieces have ended and which have
  failed. Clicking a cell or a task row shows the tail of that task's output and the path of the full log
  file. Drag the left border to change the panel width, and **Use full width** covers the list. `↑` and
  `↓`, or the up and down buttons of the panel, move to the neighboring job in the list, and `Esc` closes
  the panel. On a narrow screen the panel covers the list.
- **Selecting several jobs.** When you select several rows with the check boxes, `Ctrl` or `Shift` click,
  `Shift`+`↑`/`↓`, or `Ctrl+A`, a bar appears at the bottom of the screen. It cancels the selected jobs
  at once, changes their priority, reruns failed pieces, recalculates failed policies, or resubmits them.
  A right click on a row opens the same actions as a menu. Selected jobs to which the action does not
  apply (canceling a job that has already ended, someone else's job) are skipped, and the bar shows the
  applicable count, as in `2/5`. If some are refused, the notice lists the refused jobs with the reasons,
  and only those rows stay selected.
- **Resubmit.** **Resubmit** on one job opens the submit form filled with the values of that job
  (`#/jobs/new/12`). You can change the output folder, the nodes, the number of pieces, and the priority
  before submitting. With several jobs selected, they are submitted at once with their original settings.
  When you resubmit to an output folder in which the earlier job left results, you choose whether to
  overwrite (`resubmit --force`). Without overwriting, the new job fails in the split step with
  `The output folder is not empty`. Two jobs writing to one output folder at the same time would mix
  their results, so the coordinator refuses a submit to the output folder of an unfinished job. The form
  disables the submit button when a job visible in the list is such a job. When several jobs are
  resubmitted, the ones whose output folder overlaps with an unfinished job are left out.
- **New job form.** The values you entered stay until you close the tab, even when you close the form or
  look at another job. If the coordinator refuses the submit, the reason is shown under the form and is
  cleared when you change a value.
- **List view.** **Columns** chooses the visible columns, clicking a column title sorts, and the state
  groups (Active, Finished, Some policies failed, Failed, Canceled) and the search box filter. The chosen
  columns, the sort order, **My jobs** or **Everyone**, and the panel width are saved in the browser
  (`localStorage`). The last values used in the New job form (number of nodes, number of pieces, number
  of workers, priority, merge, mail) are saved too. Nothing is stored at the coordinator, so another PC
  or browser starts with the defaults. The state group and the search text are not saved.
- **Notice when a job ends.** While the Jobs screen is open, a notice appears at the top of the screen
  when one of your jobs ends, and the browser tab title shows the number of your active jobs. Notices for
  failed jobs and jobs with failed policies stay until you close them, and **View** in the notice opens
  the job. Turning off **Notice when a job ends** in the settings hides the notices.

```bash
npm ci                                                 # once, in the repository root (needs npm)
npm run build --workspace apps/ujucluster/frontend     # build the bundle into static/
npm run dev --workspace apps/ujucluster/frontend       # development: port 5175; /api goes to the coordinator at 127.0.0.1:8640
```

If `serve` is started without the bundle, `/` returns a 503 that explains how to build it. The API and
the CLI work without the bundle.

## Installation

Install `ujucluster` from your package index. The coordinator, the nodes, and the user PCs all use the
same package; only the sections of the configuration file differ.

### Coordinator

```powershell
uv venv C:\ujucluster\.venv
uv pip install --python C:\ujucluster\.venv ujucluster
C:\ujucluster\.venv\Scripts\ujucluster.exe -C C:\ujucluster config init
# fill in [coordinator] db and admins (and ldap_url) in C:\ujucluster\ujucluster.toml
C:\ujucluster\.venv\Scripts\ujucluster.exe -C C:\ujucluster serve
```

To keep it running, register `serve` as a Windows service (LocalSystem), for example wrapped with NSSM.
`serve` also writes the reason for a failed start (a database of an earlier schema, a port conflict, and
so on) to `coordinator.log` in the folder of the database. The reason is therefore kept even when the
process is started in a way that does not capture its output (such as a scheduled task).

Put nginx and a Kerberos authentication service on the same server. If the authentication service runs
as SYSTEM, the `HTTP/<coordinator>` SPN does not have to be registered separately (the `HOST/` SPN of the
computer account covers it). If you use an alias as the coordinator address, register
`setspn -S HTTP/<alias> <coordinator>` once, because the Python CLI and the agent do not follow a CNAME
and request the ticket for the name in the address. If the authentication service restricts
`/ujucluster/` by group, allow the group of the node computer accounts too. An agent does not come in as
a person but as `DOMAIN\NODE01$`.

ujucluster does not include the authentication service, and this README has no step-by-step guide for
it yet. Whatever you use, nginx has to do three things for every request under `/ujucluster/`:

- verify the Windows account with Kerberos and refuse the request when that fails;
- pass the account in `X-Remote-User` (`DOMAIN\user` or `user@REALM`), replacing any value the client
  sent in that header. Write `[coordinator] admins` in the form the service passes: the coordinator
  compares the whole name without regard to case, so `CORP\alice` does not match `alice@CORP`;
- add the secret of `proxy_key_file` in the header named by `proxy_key_header`, and forward the request
  to the coordinator with the `/ujucluster` prefix removed.

```nginx
location /ujucluster/ {
    auth_request      /auth;                                    # your authentication service
    auth_request_set  $account $upstream_http_x_remote_user;    # the account it verified
    proxy_set_header  X-Remote-User $account;
    proxy_set_header  X-Proxy-Key   "<contents of proxy_key_file>";
    proxy_pass        http://127.0.0.1:8640/;                   # the trailing slash removes the prefix
}
```

This block shows the three things and is not a tested configuration. How `/auth` answers depends on the
authentication service.

**To move the coordinator to another server**, take the coordinator database (the file of
`[coordinator] db`) along as it is. Nodes then do not have to be approved again, and credentials do not
have to be registered again. Drain all nodes with `node drain --wait`, stop the old coordinator, copy the
database, start the coordinator on the new server, change only `[agent] url` of the agents and
`[client] url` of the users to the new address, and bring the nodes back with `node online`.

### Compute node

A node needs uju installed in a virtual environment of its own (for example `C:\uju\.venv`). The agent
goes into a different virtual environment (`C:\ujucluster\.venv`), so that an upgrade of uju, which has to
wait until the processes of the uju environment have ended, does not have to stop the agent.

```powershell
# put a ujucluster.toml with [agent] url and logon_type filled in into C:\ujucluster
C:\ujucluster\.venv\Scripts\ujucluster.exe -C C:\ujucluster agent
```

Start the agent with a scheduled task that runs at startup as SYSTEM. The reason for a failed start is
kept in `agent.log` in `[agent] state_dir`. On its first run the agent creates the node key and sends an
approval request to the coordinator. The node gets tasks after an administrator approves it with
`ujucluster node approve NODE01` or on the web screen.

`ujucluster node remove NODE01` only removes the node from the list; it does not stop the agent. A running
agent learns at its next heartbeat that it was removed and sends an approval request again, so to take
the node back you only approve it. If the removed node was the last one that held the ciphertext of a
credential, each user has to register again with `ujucluster creds set` (see "Credentials", item 4). To
retire a node for good, stop the agent's scheduled task on that node first and then remove it.

Set `logon_type` to match the right that the node grants to users.

| User right on the node | `logon_type` |
| :--- | :--- |
| Log on as a service | `service` (default) |
| Log on as a batch job | `batch` |

### User PC

```powershell
uv tool install ujucluster --with uju==<uju version of the nodes>
ujucluster config init          # then set [client] url in %APPDATA%\ujucluster\ujucluster.toml to the coordinator address
ujucluster creds set            # register your password once (use --password-stdin in scripts)
ujucluster submit \\server\work\202602 --node-count 3 --wait
```

Stopping `--wait` with Ctrl-C only stops the waiting; the job continues at the coordinator. The exit code
is 130. To cancel the job, run `ujucluster cancel <job number>`. `node drain --wait` behaves the same way.

The `uju` dependency of ujucluster is not pinned to a version. While the nodes run a development version,
uv can pick a release version of uju when `--with` is left out, and ujucluster may then fail to start.
Name the same version as on the nodes.

The configuration file is looked up in the `-C` folder, otherwise upward from the current folder, and
otherwise in `%APPDATA%\ujucluster\ujucluster.toml`. `config init` without `-C` writes to that user
configuration folder, so a configuration created once is found from any folder.

## Configuration

One file, `ujucluster.toml`, has four sections. `ujucluster config init` writes a template.

| Section | Who fills it in | Main keys |
| :--- | :--- | :--- |
| `[client]` | user PC | `url` (`http://<coordinator>/ujucluster`), `auth` (default `negotiate`) |
| `[coordinator]` | coordinator | `db` (local path), `admins`, `proxy_key_file` (the secret shared with nginx), `proxy_key_header` (the header nginx sends it in), `port`, `ldap_url` (verifies credential passwords), time limits, completion notice (`smtp_host`, `mail_from`, `mail_domain`, `public_url`) |
| `[agent]` | compute node | `url` (`http://<coordinator>/ujucluster`), `uju_exe`, `logon_type`, `key_provider` (`tpm`, `cng`), `state_dir` |
| `[hpcpack]` | coordinator | `enabled` (default `false`), `scheduler` (the HPC Pack head node), `nodes` (the shared nodes), `idle_minutes` (default 5) |

`[coordinator] host` accepts only loopback (`127.0.0.1`). Login and HTTPS are handled by nginx. Other
programs on the same server can connect over loopback too, so the coordinator trusts the account header
only when the secret header that nginx adds (`proxy_key_header`, default `X-Proxy-Key`) equals the value in `proxy_key_file`. Create
this file next to the nginx configuration and let only SYSTEM and Administrators read it. If the file is
missing or its secret is shorter than 16 characters, the coordinator does not start. `config check` reads this file too. Setting it together
with `dev = true` is a configuration error (this catches development mode left on at a production
server).

`auth = "header"`, `key_provider = "file"`, and `logon_type = "none"` in `[client]` and `[agent]` are for
development and tests only. `ujucluster config check` reports these values as warnings.

### Trying it on one PC without a domain

The production login (nginx and its authentication service) verifies only Kerberos of domain accounts, so
a PC that is not in a domain cannot get in (NTLM is not accepted). On such a PC, start the coordinator,
the agent, and the CLI on one machine without nginx. With `auth = "header"`, the CLI and the agent send
the same `X-Remote-User` that nginx would pass. The coordinator has `[coordinator] dev = true` and does
not check the secret. It accepts loopback only, so another PC cannot send this header, but any program on
the same PC can come in as anyone. Do not turn this on at a production server.

```toml
format_version = 1

[client]
url = "http://127.0.0.1:8640"
auth = "header"
user = 'DEV\alice'

[coordinator]
db = 'C:\ujucluster-dev\coordinator.db'
admins = ['DEV\alice']
require_unc = false
dev = true

[agent]
url = "http://127.0.0.1:8640"
auth = "header"
uju_exe = 'C:\Users\me\Projects\uju\.venv\Scripts\uju.exe'
logon_type = "none"
key_provider = "file"
key_file = 'C:\ujucluster-dev\node.key'
state_dir = 'C:\ujucluster-dev'
```

The account in `[client] user` and in `admins` can be any name, as long as both are the same. If
`[agent] user` is empty, the agent connects as the computer account (`<computer name>$`). Save this file
as `C:\ujucluster-dev\ujucluster.toml` and start the two processes in two windows.

```powershell
ujucluster -C C:\ujucluster-dev serve
ujucluster -C C:\ujucluster-dev agent
ujucluster -C C:\ujucluster-dev node approve <computer name>
ujucluster -C C:\ujucluster-dev creds set     # with logon_type = "none" the password is not used; enter any value
```

The web screen (`http://127.0.0.1:8640`) was not reached through nginx, so it asks for the account first.
Entering the same account as `[client] user` logs you in as an administrator. `logon_type = "none"` runs
`uju` as the account that started the agent, so the work folder can be any local folder that this account
can read and write.

## Not yet verified on real nodes

The Windows-only code paths could not be run in the development environment. Verify the following on a
real node.

- Whether the PowerShell calls of `[hpcpack]` (`coordinator/hpcpack.py`) work against a real HPC Pack:
  `NetBiosName` and `NodeState` of `Get-HpcNode`; whether `Get-HpcJob` with `-State` returns the queued
  jobs of all users; whether `Get-HpcJob -NodeName` returns only the jobs running on that node; whether a
  node changes to `Draining` and `Offline` after `Set-HpcNodeState -Async`; and whether a coordinator
  running as SYSTEM is accepted as an administrator.

- Whether `uju run` started through `LogonUserW` → `CreateProcessAsUserW` reads and writes
  `\\<alias>\<share>\` with the user's permissions, whether a folder without permission is denied, and
  whether writing still works at the end of a job longer than 10 hours.
- Whether terminating the Job Object also ends the workers of `uju run -j`.
- Whether, after several tasks in a row, the agent log (`agent.log`) has no error 6 (invalid handle) from
  `CloseHandle` or `WaitForSingleObject`, and no task ends with exit code 120. The user profile handle is
  closed by `UnloadUserProfile`, so the agent does not close it again.
- Whether RSA-OAEP (SHA-256) decryption works in the TPM (`Microsoft Platform Crypto Provider`). If not,
  change the OAEP hash of the node key to SHA-1 (`[agent] oaep_hash = "sha1"`, then approve the node
  again).
- Whether the authentication service in front of nginx verifies users and node computer accounts (the
  `pyspnego` tokens of the CLI and the agent), and whether the web screen, the CLI, and the agent all
  work under the `/ujucluster/` subpath.
