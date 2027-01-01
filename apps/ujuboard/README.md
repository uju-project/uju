# ujuboard

`ujuboard` is a dashboard for exploring one uju model in the browser: its dependency graph and its
computed values. The graph, the source of each variable, and the metadata come from an index (built by
the same function as `uju index`). Values are computed live. The model package is loaded on the first
compute request.

**The board has no configuration file of its own.** What to open and what to compute come from the same
work folder `uju.toml` that `uju run` reads, so the board starts from the settings of a run. What you
change in the board stays in the board on this PC: `uju run` and `ujuboard export` read neither the
values changed on the Run tab nor the tables edited in the board. `uju` does not know about the board,
and there is no `uju serve` command.

This document covers running the dashboard, building the frontend, and deployment.

The board is a **React (Vite) frontend with a FastAPI backend**. FastAPI serves the built static bundle
on the same port. The board makes no request to an outside network (such as a CDN) at run time, so it
works on an air-gapped network.

## Features

- A view of the variable dependency graph (strong and weak edges), drawn with `react-force-graph-2d`
  (canvas, d3-force): neighbor view or the whole DAG, node search, depth control, and upstream and
  downstream highlighting.
- A searchable combo box to select a variable, then its values (a scalar, a 1-D time series, an N-D
  array, or a record) in an ECharts chart and a virtual-scroll table, with dimension slicers. A string
  definition (`-> str`) and the string fields of a record are shown as text in the table and are not
  drawn in the chart.
- Comparison of several variables overlaid in one chart.
- Variable search in the top bar. It matches names (a contiguous match, a match that ignores
  underscores, and scattered letters such as `debe` for `death_benefit`) and docstrings, highlights the
  matched letters, and shows the docstring under each result.
- The full path of the opened model folder (the parent of the model package) is shown read-only at the
  top of the run settings. The version, and the product set by the policy file on the Run tab, are shown
  in the status bar at the bottom. They are not selectors. In a build with several products, computing
  with another policy file reloads the graph, the source, and the values of that product.
- Explicit computing: you check the inputs on the Run tab and press **Compute**. The values you change
  are remembered on this PC for each pair of model folder and work folder.
- After you edit the model code or a table, you press **Compute** without restarting the board, and the
  graph and the values follow the edit. If it fails, the **Problem** box on the Run tab shows the file
  and line to fix and opens it in VS Code.
- View files (`*.ujuview`): the run inputs and the selected variable are downloaded as one file that you
  hand to another person.
- Table editing: you choose a table of the table folders in the **Tables** panel on the left (Alt+3),
  edit it on the **Table** tab in the center, and save. **Compute** then uses the edited table. Saving
  writes to this PC. The original table file is written only when you press **Apply to original**.
- Data export: the table is copied to the clipboard as TSV.
- Metadata and source code tabs (syntax highlighting; long lines scroll horizontally, and Alt+Z or the
  settings window turns on word wrap), and a persistent layout.
- Sidebar: you choose a view (Variables, Run, Tables) in the left sidebar. The collapse button at the top
  folds it down to icons.
- Account and settings: the account button at the bottom of the sidebar opens the settings window, where
  you choose the theme (system, light, dark), the language (Korean, English; the first visit follows the
  browser's language), and word wrap in code. The
  account is the login name passed by the proxy. When you open the board directly on the same PC, it is
  the account that started the board.

## What the board opens: the model folder and the work folder

```powershell
uv run ujuboard                              # the model of the work folder (no subcommand = serve)
uv run ujuboard --model \\nas\models\releases\1.4.1   # one published folder
uv run ujuboard p12345-reserve.ujuview       # a view file from another person
uv run ujuboard -C D:\work\mymodel serve      # name the work folder (the folder with uju.toml)
```

**The model folder is the parent of the model package.** It means the same as `uju --model MODEL_DIR` and
is resolved in the same order: `--model`, then `[model] path` in the work folder `uju.toml`, and if
neither is given, the model package directly under the work folder. The positional argument accepts only
a view file (`*.ujuview`), and anything else is refused as not a view file. If you pass the package
folder itself (`--model mymodel/`), the board reports that it found no package and stops. If the
published folder has a `publish.json`, the board checks that the folder matches the manifest, as
`uju run` does.

**The work folder is the folder that has `uju.toml`.** The rule is the same as `uju -C`: you name it with
`-C/--directory`, or the board walks up from the current folder to the first `uju.toml`. The option works
before or after the subcommand. The board **only reads** this file. Without a `uju.toml` the model still
opens, and the Run tab starts empty. A model that declares products (`uju_spec.products`) is the
exception. The board reads the products to index only from `[build] products` in this file. Without that
entry it stops with `[failed]` before it makes the copy, with the same message as `uju build`
(`Choose [build] products (candidates: …).`). The same applies when you open a view file.

### The model copy: nothing is written to the model folder

The board does not open the model folder directly. It copies the package to the user cache and builds
the index (`index/`) and the node positions (`board/`) in that copy. A read-only published folder (UNC)
therefore opens too. If the network drops during a session, or the same label is replaced, the open
board never imports mixed code. No `uju build` output is needed.

```text
<cache>/<package>-<version>-<8-character fingerprint>/
  <model package>/    copy of the model code; imported when values are computed
  index/              the index: graph, definitions, records, enums (same function as `uju index`)
  board/              the node positions of the graph (positions.jsonl)
  snapshot.json       completion marker of the copy: original folder, uju version, source digest
```

The cache is `%LOCALAPPDATA%\ujuboard\Cache` on Windows, `~/Library/Caches/ujuboard` on macOS, and
`$XDG_CACHE_HOME/ujuboard` elsewhere (`~/.cache/ujuboard` if unset). It is a separate folder from the
build cache of `uju`, so `uju cache` does not look at it.

The fingerprint covers the source digest (the contents of the package files), the settings that reach
the index (`[build] products`, `[run] num_scenarios`, `[run.axes]`), and the uju version. When you open
a view file, `num_scenarios` and `axes` are the values in that file and not those of the work folder
`uju.toml`, because the board imports the model with those values. A copy with the same fingerprint is
reused as it is, so opening the same model a second time copies nothing and indexes nothing. The first
open prints one line and takes the time to index and place the graph (tens of seconds for a large
model). Each start keeps the copy it opens and the five most recently used other copies, and deletes the
rest. A deleted copy can always be built again.

### Run inputs

**The Run tab starts from `[run]` in the work folder `uju.toml`.** The board reads it with the same
function as `uju run` (`uju.run.job.root_job`), and relative paths are resolved against the folder of
that file. If a path does not exist, the board names the entry and stops. If the file has an entry that
is not defined (a misspelled key such as `num_scenario`, or a misspelled table name), the board prints
the same list as `uju run` and stops with `[failed]` before it makes the model copy. Nothing reads such a
value, so computing anyway would give the numbers of the model defaults. An axis name in `[run.axes]`
that the model does not declare, or a variable name in `[[run.vars]]` that the model does not know, also
stops the board with `[failed]` and the same message as `uju run`. That check needs the model analysis,
so it happens after the copy is made: before the server starts for `serve`, and before computing for
`export`. Axes are fixed when the model is imported, so they cannot be changed in a running board.
`[run]` also holds values the board does not use, and it usually has no policy or scenario number, but
you do not have to enter the table folders, the policy file, and the valuation date again.

**Values are computed when you press Compute on the Run tab.** Starting the board computes nothing, and
the first screen opens the Run tab until something has been computed. If you select a variable before
that, the value panel points you to the Run tab. The targets are the **Variables to compute** on the Run
tab and everything upstream of them. When you select another variable afterwards, the board extends the
computation upstream with the same inputs.

- **You choose the Variables to compute by searching.** As you type, the variables of the graph are
  offered, and the ones you choose stack up as chips. If `uju.toml` has recorded variables
  (`[[run.vars]]`), the field starts with them. You cannot press Compute while it is empty. The board
  does not compute every variable, because a model can contain definitions that are intentionally left
  without an implementation, and computing everything can then fail. A batch run does not compute those
  definitions either.
- **You choose the policy file from the list of the policy folder.** The browser cannot see folders of
  this PC, so the board sends the list of parquet files in that folder (in file name order, the order in
  which `uju run` numbers policies). The policy folder is filled from `[run] policy_dir` if it is set,
  and otherwise from the folder of the policy file. On a PC where neither is set, you enter the folder
  once.
- When the inputs differ from the last computed values, the Run tab says so. The status bar always shows
  the computed values (valuation date, `policy_id`, `scenario_id`). Only when you start the board with a
  view file or open one, opening the file is itself the compute request, and the board computes at once.
- **Tabs of one board share one computation.** The board keeps one model in memory. When Compute is
  pressed in another tab or window, the status bar and the values of this tab follow that computation.
  The status bar is read again when you return to this tab or window or select a variable, and values of
  a computation other than the one in the status bar are not shown. If the computation of the other tab
  reloaded edited code or used the policy file of another product, the graph, the search list, the code,
  and the dependency panel are read again too. The inputs of this tab stay as they are, so the Run tab
  reports that they differ from the last computed values. To compare two policies, start a second board.

**Static analysis runs at startup, independent of the run inputs.** `ModelAnalyzer` needs only the model
class, and a large model takes tens of seconds; if it were deferred, the user's first compute would pay
for it. The board analyzes the **graph view** (`ModelAnalyzer(gates=False)`). Dependencies, time
direction, policy and scenario dependence, and cycle detection are the same. The kernel tier and the
build gates are not evaluated, because the board computes on the Python path and uses neither. On a
large model this shortens the analysis considerably. Code that would fail a build gate still opens and
computes in the board. `uju build` reports such code.

The static analyzer that a model instance looks up when it reads the policy file to decide the product
is this graph view too. Before it creates an instance, the board registers on the model class how to
build that analyzer (`uju.core.use_static_analyzers`). Otherwise `Uju` would build the default analyzer
from scratch, which adds tens of seconds on a large model at startup and at every code reload.

### Edited code and tables: Compute reads them again

A modeler who edits code or a table in VS Code does not have to restart the board. **Compute first
checks whether the model folder changed.** The board does not compute by itself on every edit. A large
model is expensive to compute, and an editor with auto save writes the file on every keystroke.

- **Code**: if the digest of the package source differs from the copy, the board makes a new copy of the
  edited model and switches to it. As a spreadsheet re-reads only the dependencies of the cell whose
  formula changed, **a definition whose source text is unchanged reuses the earlier analysis**
  (`uju.analysis.reuse`). The definitions analyzed again are the edited ones and the ones that mention a
  name that appeared or disappeared. A definition pushed down by lines added above it only gets new line
  numbers. If you edit a line outside the definitions (a module constant, a helper function, an import),
  any definition may have read it, so all are analyzed again. Time direction and policy and scenario
  dependence propagate along the graph, so they are always computed again. Positions are carried over
  when the dependencies are unchanged. When there are few new nodes, the existing nodes stay and only
  the new ones are placed near their neighbors. On a large model, reloading after one edited
  definition takes a few seconds instead of tens of seconds from scratch.
- **Tables**: if the size or modification time of a parquet file in the table folders (`table_dirs`) or
  of the policy file differs from the last compute, the board creates a new model and reads the tables
  again.
- **Values**: after a reload, the closure of the targets is computed from the start. The board does not
  recompute only what is downstream of the edited definition.

The status under Compute reports what was read again (`Analyzed 1 definition again.`). If the model
folder cannot be reached (a dropped UNC connection), the board skips the code check and computes with
the current copy.

**If it fails, the Problem box appears on the Run tab.** It shows what a traceback would show in a
terminal, split into the stage (`Read code` or `Compute`), the exception and its message, and the
locations in the model code. A location is **a file and line in the model folder**, not in the cache
copy, and the line that failed is at the top. The **VS Code** button opens that line. If the function is
a variable of the graph, clicking its name selects that variable. For an exception during computing, the
box adds the variable and time being computed (`While computing: A(t=0)`). The full traceback is folded.
While a problem is shown, the value panel shows no values and points to the Run tab. The problem
disappears when Compute succeeds after the fix.
If a Run tab value is invalid and cannot be applied to the model, the reason appears in the status under
Compute instead of the Problem box. This is the case for a `projection_months` of 0 or less, a
`valuation_month` outside 1 to 12, a policy file whose product cannot be determined, a `policy_id` out
of range (negative, or not less than the number of rows in the policy file), and a negative
`scenario_id`. The upper limit of `scenario_id` is set by the scenario tables of the model, so the board
does not check it. Starting with a view file and `ujuboard export` check the same ranges before
computing and do not compute when a value is out of range (`export` prints one `[failed]` line).
The Problem box of an earlier compute is cleared when you press Compute again.

When values are computed, only the **closure** of the requested outputs is in scope. For a model with
products, the board passes the product being viewed to the model (`index/build.json` decides it). A
policy without a product is then computed with the same product as in a batch run.

**Values changed on the Run tab are remembered on this PC for each pair of model folder and work
folder.** Only the fields you changed from the `uju.toml` value at that time are remembered. When you
close the board and open the same model folder from the same work folder again, the changed fields start
with the remembered values and the other fields with the current `uju.toml` values. The status bar names
the remembered fields (you press Compute again). So when you write the valuation date of the next
quarter or a new table folder into `uju.toml`, the board computes with it too, unless you had changed
that field on the Run tab. Opening the same model from another work folder starts from the `uju.toml` of
that folder. This keeps a model that is opened from a different work folder per product (`[build]
products`) from inheriting the policy file of another product. If the product of the remembered policy
file is not in this board, the warning in the status bar also says that the value is a remembered one.
**Reset to uju.toml** in the header of the Run tab returns to the `[run]` values and clears the memory.
Fields that `uju.toml` does not have (policy number, scenario number, and so on) return to the model
values. A board that was started with a received view file, or on which a view file was dropped, no
longer remembers anything. The values of the file are not fields changed on this PC; if they were
remembered, the next plain start would compute with the table folders of the received file instead of
`uju.toml`. The memory file is JSON that holds only the changed fields, so it does not open as a view
file. It is stored in `%LOCALAPPDATA%\ujuboard\State\recent` on Windows,
`~/Library/Application Support/ujuboard/recent` on macOS, and `$XDG_STATE_HOME/ujuboard/recent` elsewhere
(`~/.local/state/ujuboard/recent` if unset).

- **Nothing is written to `uju.toml`.** Several people and `uju run` read that file. If the board
  changed it, the value would silently carry over to other people and to batch runs. A value to keep is
  written into `uju.toml` by a person.
- **The run inputs are not kept in browser storage.** The port differs at every start, so the browser sees a
  different storage each time.
- `snapshot.json` in the cache only marks that the model copy is complete. It has nothing to do with the
  run inputs. The run inputs are held by this memory and by view files.

### Editing tables: Save writes to this PC, Apply to original writes the source

**Tables** in the sidebar (Alt+3) lists the tables of the table folders on the Run tab (`table_dirs`),
folder by folder. Clicking a table opens it on the **Table** tab in the center, where you edit cells. An
edited cell is used in computes only after you **Save**.

- **Choosing a table**: the list starts with the edited tables, then the tables of the selected
  variable, then the list of each table folder. The tables of a variable are the ones named in its code
  (`self.table_lookup("name", …)`) and the ones the variable actually read in the last compute. A table
  whose name is decided at run time, as in `self.table_lookup(self.assumption_table, …)`, therefore
  appears after a compute (marked `read`). Only the tables of the branches taken in that compute appear,
  so for a variable that reads different tables by policy or scenario, choose from the folder lists or
  type the name in the box above. Recording which tables were read happens only on the model instance of
  the board; `uju run` and the kernel are unchanged. **Collapse all** folds the groups, and the up and
  down keys move between tables. When several folders have a table of the same name, only the table of
  the first folder is listed, as in the table pool.
- **Editing**: double-click a cell, press Enter or F2 on the selected cell, or just type. Enter moves to
  the cell below, Tab to the cell on the right, and Esc cancels. Several cells copied from Excel can be
  pasted starting at the selected cell. Key (index) columns and boolean and date columns cannot be
  edited. A value that does not fit, such as `1.5` in an integer column, is rejected with the reason.
  Clearing a numeric cell gives an empty value (NaN).
- **Saving**: an edited cell first exists only in the memory of the board server, and a ● appears next
  to the table name and in the list. **Save** (Ctrl+S) writes it to the edited tables folder. Ctrl+Z undoes
  one edit at a time and Ctrl+Y redoes it, also after saving. **Discard** drops the unsaved edits. If a
  table has unsaved edits, the browser asks when you close the window, and the edits are lost when the
  board stops.
- **Compute reads saved tables only.** If you press Compute while a table has unsaved edits, the board
  asks: **Save and compute**, **Compute with saved tables**, or **Cancel**.
- **Filtering, sorting, and column width**: the filter button in the table header opens a filter box per
  column. For a number column you write `1..5` (both ends included; one end may be left out), `>=3`,
  `<3`, `!=0`, or `3`. For a text column you write text that the cell contains, and `=abc` matches cells
  with exactly that text. Clicking a column name cycles through ascending, descending, and the original
  order. Row numbers stay the original numbers when you filter or sort, and you edit that row. Drag a
  column border to change the width, and double-click it to fit the content. With the whole table
  selected by Ctrl+A (or the top-left cell), double-clicking a border, or **Fit all column widths** in
  the header, fits every column. Column widths are remembered in the browser per table.
- **Wide view**: the full-screen button at the right of the center panel header (the same button as on
  the other panels) or Alt+M hides the right and bottom panels for a while. Pressing it again shows them
  as before.
- **Where Save writes**: several people and `uju run` read the table folders, and a published folder
  (UNC) must not change. **Save** therefore writes the edited table to a user folder on this PC (the
  edited tables folder), one per model folder: `%LOCALAPPDATA%\ujuboard\State\tables` on Windows,
  `~/Library/Application Support/ujuboard/tables` on macOS, and `$XDG_STATE_HOME/ujuboard/tables`
  elsewhere. When the board creates the model, it puts this folder first in `table_dirs`, so the edited
  table is read before the original of the same name. The folder is not shown in the `table_dirs` field
  of the Run tab or in view files. Only **Apply to original** writes to an original table file.
- **Edited tables folder**: the folder button in the header of the Tables panel opens the **Edited
  tables folder** box. It shows the path of that folder and the original path of each edited
  table. When the board server runs on the same PC as the browser, **Open folder** opens the folder in
  the file manager of the board server (Windows Explorer, macOS Finder, `xdg-open` elsewhere). When you
  are connected to a board started on another PC, the folder is on that PC and is not opened; **Copy
  path** copies the path.
- **Apply to original**: **Apply to original**, in the Edited tables folder box or in the header of the
  Table tab, overwrites the original parquet with the saved edited table. The board writes a temporary
  file in the folder of the original and then swaps it in, so a half-written original is never left
  behind. The previous original is kept under the same name in `backups\<date-time>\` in the edited
  tables folder, and its original path is written next to it in `<name>.source.json`. To undo an apply, copy
  that file back to the original path. The applied edited table is deleted, so the next compute reads
  the original (which now has the edited values). Unsaved edits are not applied, so save first. If the
  original changed after the edit, the board asks once more before overwriting. If you overwrite, the
  original that changed in the meantime remains only in the backup. The permission bits and group of the
  new original file are those of the previous original, and the owner is the person who applied. On
  Linux and macOS, if that person is not in the group of the original and the group cannot be given, the
  board does not apply and shows the reason.
- **Tables that cannot be applied**: if the folder of the table file or a folder above it has a
  `publish.json`, the table belongs to a published folder made by `uju publish`
  (`<publish root>\<version>\tables\<set>\` and so on) and is not applied. The same holds when the
  original file is read-only or no file can be created in its folder. It also holds when the table
  folders on the Run tab were changed so that the original the edit was made from and the current
  original are files in different folders (so that a table of the same name in another folder is not
  overwritten). **Apply to original** is then disabled, and the reason is shown below it and on the
  Table tab. The board server decides this. It checks that the folder is writable by creating and
  deleting an empty temporary file, and uses the result for 30 seconds.
- **Seeing and reverting edited cells**: saved cells that differ from the original and unsaved cells are
  shown in different colors. **Revert to original** in the header of the Table tab, or the revert button
  in the list on the left, deletes the edited table. The next compute uses the original. Saving values
  that are equal to the original again also deletes the edited table.
- **When the original changes**: the board tells you when the original table changed after your edit or
  is no longer in the table folders. Computes use the edited table. **Apply to original** asks before it
  overwrites.
- **Edited tables are not put into view files.** The recipient computes with the original tables, so the
  board tells you when you save a view file while edited tables exist. To share edited values, put them
  into the original table with **Apply to original**.

### View files: handing one case to someone

**Save view file** on the Run tab downloads the current state as one `*.ujuview` file. It works like
passing a spreadsheet file around. When the recipient opens it, the board computes again.

```toml
format = 1

[model]
folder = "\\\\nas\\models\\releases\\1.4.1"   # the opened model folder
package = "mymodel"
version = "1.4.1"
digest = "1d5379ed63c8312a"                  # source digest; tells whether it is the same model

[run]                                        # all run inputs; paths are absolute
valuation_year = 2026
policy_filepath = "\\\\nas\\data\\policies\\term.parquet"
policy_id = 12345
scenario_id = 2
compute_vars = ["reserve"]                   # Variables to compute
policy_dir = "\\\\nas\\data\\policies"           # the policy folder

[view]
product = "term"
variable = "reserve"
```

- **The Variables to compute and the policy folder are included.** The same variables are computed even
  when the recipient has no `uju.toml`. For a model that declares products, the recipient's `uju.toml`
  needs `[build] products` (see the work folder above). If the file has no variables to compute, the
  recorded variables of the opening PC are used. If there are none either, the board fills in the inputs
  and asks you to choose. If the file names a variable the model does not know, `export` stops with
  `[failed]`; Compute leaves that variable out and names it in the status bar.
- **Computed results are not included.** The values of thousands of variables would take hundreds of
  megabytes, and if the recipient's model or tables differ, the numbers would be wrong.
- **There are two ways to open one.** Start a new board with `ujuboard serve file.ujuview`, or drop the
  file on a running board window (**Open view file** on the Run tab does the same). Opening selects the
  variable chosen in the file.
- **A file saved from another model** is not opened in the running board. The board asks you to start a
  new one with `ujuboard serve <file>`. If the contents of the same folder changed when you start a new
  board (the digest differs), the board opens and reports it in the status bar. A new board is also
  needed when values that are fixed at model import, such as `num_scenarios` and `[run.axes]`, differ.
- **Paths that do not exist on this PC** (for example a table folder the recipient does not have) do not
  block opening. The status bar lists them.
- When the board was started with a view file, the reset button returns to the values of that file. View
  files and `uju.toml` are not modified.
- The extension is `.ujuview`, but the content is TOML. The separate extension lets the board recognize
  a dropped file and `ujuboard <file>` by extension (as VS Code does with `.code-workspace`). To get TOML
  highlighting in VS Code, add this line to the user settings (`settings.json`):

  ```json
  "files.associations": { "*.ujuview": "toml" }
  ```
- A link is not used for sharing, because the board address (port) differs for each person.

## Running (operation)

The frontend must be built so that `src/ujuboard/static/` exists.

```bash
uv run ujuboard                       # no subcommand = serve
uv run ujuboard serve --port 8050
uv run ujuboard [-q|-v] <command>     # output level; works before or after the subcommand
```

`-q/--quiet` hides progress lines and the per-item `[ok]`, `[info]`, and `[skip]` lines, and still prints
the closing `[done]` line and `[warning]`, `[error]`, and `[failed]`. `-v/--verbose` does the opposite.
Giving both is a usage error (exit code 2). All uju command-line tools follow the same rule.

With `--port` the board uses only that port. Without it, the board picks a free port from 49152 upward.
The port is opened before the model copy is made. If the port is out of range or already in use, the
board does not wait: it prints one `[failed]` line and ends with exit code 1. Pressing Ctrl-C once lets
the running computation finish, then closes the server and ends with exit code 0. Pressing it again in
the meantime gives the same `[failed]` line and exit code 130 as Ctrl-C in the other commands.
`--host` and `--port` are command-line options because they are **values that end with the process and
do not affect any output**.

> The board holds its in-memory state (the model and the compute cache) in one process, so it runs with
> a single uvicorn worker only.

## Publishing behind a reverse proxy

When nginx or a similar proxy serves the board and adds the `X-Forwarded-Prefix` header (the subpath, or
`/` at the root of the site), two things turn on automatically. No rebuild or extra option is needed.

- **Subpath correction**: assets are built with relative paths. The board injects one
  `<base href="<prefix>/">` line into `index.html` at run time so that assets and `/api` calls resolve.
- **Read-only**: for traffic that came through the proxy, compute requests and setting changes are
  refused with 403, and the frontend hides the Run tab. Direct local access without the header
  (`127.0.0.1:<port>`) is still allowed, so an administrator can pre-warm the model in the same process.

This one header decides whether a request came through the proxy. If the proxy does not add the header,
public traffic is allowed to write, so set it in the proxy configuration.

A change request (compute, table save, apply to original, open folder, and so on) that another web page
makes the browser send is refused with 403, with or without a proxy. The request is refused when the
`Sec-Fetch-Site` header that the browser adds is neither `same-origin` nor `none`. A browser leaves that
header out when the board's address is neither HTTPS nor an address of the same PC
(`http://192.168.0.5:9920`); the request is then refused when its `Origin` header is not the address the
request came to (`http://` and `Host`). Requests with neither header (from scripts, for example) are
accepted.

Any request that did not come through the proxy, a read included, is refused when its `Host` header is
not an address of the board (`127.0.0.1`, `localhost`, `[::1]`, the `--host` value and the addresses it
resolves to). A change request must also name the board port. A page that re-resolves its own domain name to an address of
this PC (DNS rebinding) is treated as the same site by the browser and could otherwise read the model's
source and values, but its domain name stays in `Host`. With `--host 0.0.0.0`, which accepts any address,
other PCs connect by IP, so a `Host` that is an IP address is accepted too. To connect by name, pass that
name as `--host`.
A request that carries `X-Forwarded-Prefix` is taken as the proxy's and is not checked this way; such a
request can read but cannot change anything.

The board has no login. With `--host 0.0.0.0` or a name other PCs can reach, anyone on the network who
can reach the port can compute and change tables. To let other people look at a model, put the board
behind a proxy as above.

## Exporting values (without the dashboard)

To compare values with figures computed elsewhere, the board writes a long-format CSV without starting
a server. The format is easy to join with other tables that use the same columns.

```bash
uv run ujuboard export --out values.csv
uv run ujuboard export --out values.csv --vars reserve,premium
uv run ujuboard export p12345-reserve.ujuview --out values.csv   # with the settings of a view file
```

**Working without a server is a separate verb.** No flag changes the meaning of `serve`.

The columns are `variable,field,t,index,value`. `--vars` is a **comma-separated list** (list syntax is a
single comma everywhere). When it is given, the board computes those variables and their dependencies
and writes those variables. When it is omitted, the variables the Run tab starts with are used as if
passed with `--vars`: `compute_vars` of the view file, or else the recorded variables (`[[run.vars]]`)
of the work folder `uju.toml`. Only when neither exists is every variable computed. Computing everything
is not the default for the same reason as Compute in the dashboard: for some models it can fail. The
model is chosen as in `serve`. You pass a view file as the positional argument or a model folder with
`--model`. The inputs come from the view file if one is given, and otherwise from `[run]` in the work
folder `uju.toml`.

**The export computes from files only, so the same files give the same CSV on any PC.** It reads the
original tables of the table folders. It does not use what the board keeps on this PC: the tables edited
and saved in the board, and the Run tab values the board remembers. The values can therefore differ from
the ones on the board, and the export prints an `[info]` line that names the edited tables or the
remembered fields it did not use. To export with edited values, put them into the original table with
**Apply to original** first. To export with other inputs, write them into `uju.toml` or pass a view
file.

## Building the frontend

> From this section on, the steps are for **developing in the repository**. An installed wheel already
> contains the built `static/`.

Build on a machine with internet access and npm, and ship the wheel that contains the output
(`src/ujuboard/static/`). Run the commands in the repository root.

```bash
npm ci
npm run build --workspace apps/ujuboard/frontend
```

The frontend shares components with the other apps in the repository (`web/board-ui`), and the root
`package.json` ties them together as npm workspaces with one lock file. The build removes the previous
`static/` and writes a new one, so no asset with an old hash is left to disagree with `index.html`.

### Frontend development mode

```bash
# 1) start the backend (API)
uv run ujuboard --port 8050

# 2) in another terminal, start the Vite dev server (HMR; /api is proxied to 8050)
cd apps/ujuboard/frontend
npm run dev   # http://localhost:5173
```

## Deployment (air-gapped network)

1. On a connected machine, build the frontend as above so that `src/ujuboard/static/` exists.
2. Build the wheel that includes the static assets with `uv build --package ujuboard --wheel`.
   If the version must go up, run `uv version --package ujuboard --bump patch` first.
3. Download the Python dependencies (`fastapi`, `uvicorn`, and so on) into a wheelhouse beforehand and
   carry it into the air-gapped network together with the wheel.
4. On the air-gapped network, run `uv pip install --no-index --find-links <wheelhouse> ujuboard`. Then
   run `ujuboard` in the folder that has `uju.toml`, or open a model with `ujuboard --model <model folder>`.
