# ujuboard

ujuboard is a dashboard for one model in the browser. It shows the dependency graph, the source and
analysis of every variable, and the values of one policy over time. It reads the same `uju.toml` as `uju
run`, so the board starts from the inputs of a run.

```console
uv add ujuboard
uv run ujuboard                          # the model of this work folder
uv run ujuboard --model \\server\models\1.2.0
uv run ujuboard case-1234.ujuview        # a view file someone sent you
```

The board opens in your browser. It makes no request to the internet, so it works on a closed network.

## What you can do

- **Follow the graph.** Search a variable by name or docstring (`debe` finds `death_benefit`), see what
  it reads and what reads it, and widen or narrow the neighborhood. Strong and weak edges are drawn
  differently.
- **Read the definition.** The source of each variable with its file and line, its return form, time
  direction, and whether it depends on the policy and the scenario.
- **See values.** Pick a policy, a scenario and a run id on the Run tab and press **Compute**. Each
  variable shows as a number, a time series, an array with slicers or a Record, in a chart and a table.
  Several variables can be overlaid in one chart.
- **Edit and compute again.** Change the model code in your editor and press Compute; the board reloads
  only what changed. Definitions whose source did not change keep their analysis, so a reload after one
  edit takes seconds.
- **Find the error.** When computing fails, the Problem box shows the stage, the exception and the
  lines in your model, with the failing line first. A button opens that line in VS Code.
- **Edit tables.** Open a table from the Tables panel, change cells and save. Saving writes a copy on
  this PC that Compute uses; **Apply to original** writes the source file.
- **Hand a case to someone.** **Save view file** downloads the run inputs and the selected variable as a
  `.ujuview` file. The person who opens it computes the same case on their own board, with the original
  tables: tables edited on your board are not in the file.
- **Export.** `ujuboard export --out values.csv --vars reserve` writes values as CSV without starting the
  board. It computes from `uju.toml` (or a view file) and the original tables. Run tab values and edited
  tables that the board keeps on this PC are not used, and the export says so when there are any.

## What it opens

- The **model folder** is chosen as for `uju run`: `--model`, then `[model] path` of `uju.toml`, then the
  package directly under the work folder.
- The **work folder** is the folder with `uju.toml`, found upward from the current folder or given with
  `-C`. The board only reads it. Values you change on the Run tab are remembered on your PC for that pair
  of folders, not written to `uju.toml`.
- The board copies the model into its own cache and builds the graph there, so a read-only published
  folder opens too, and nothing is written to the model folder. The first open of a large model takes
  some seconds to index and lay out the graph; later opens reuse the copy.

## Values come from the Python path

The board computes with the Python path, the same interpreter as `uju inspect policy`, one policy and one
scenario at a time. It needs no build. Most numbers are bit-identical to the engine, and the others
differ in the last bits of a real power, `exp` or `log` (see
[Two ways to compute](how-it-works.md#two-ways-to-compute)). It computes only the closure of the
variables you choose to compute, so a large model stays responsive.

## Sharing a board

Behind a reverse proxy (nginx under a path such as `/board/`) that sets `X-Forwarded-Prefix`, the board
serves the right paths and becomes read-only for traffic through the proxy: people can explore a model
that an administrator opened, but cannot compute or change settings.

The board has no login of its own. Started with `--host 0.0.0.0`, anyone who can reach the port can
compute and change tables, so share a board through a proxy. A change request that another web site
makes the browser send is refused, and so is any direct request addressed to a name that is not the
board's own address.

```console
uv run ujuboard serve --port 8050
```

The board keeps its state in one process, so it runs with a single worker.
