# ujuboard changelog

## 0.10.0

A new look, a clearer dependency graph and one way to start the board.

- **`ujuboard serve` is gone.** Run `ujuboard` instead; the two did the same thing. Options stay the same, so `ujuboard serve --port 8700` becomes `ujuboard --port 8700`, and a view file opens with `ujuboard FILE`. Change any script or service that still has `serve` in its command. `ujuboard export` is unchanged.
- **Dependency graph.** Large models are easier to read: dots are smaller, lines around busy variables are lighter, and names no longer overlap. Small models show the name of every variable. The colors of the neighbors show which variables the selected one reads and which read it.
- **New look.** The screen has a lighter design with the same controls everywhere, and the font is included, so it looks the same on every PC. Discarding an edited table or applying it to the original file now asks in the board instead of in a browser dialog.
- **macOS.** The board runs on macOS together with uju 0.41.0 or later.

On Windows and Linux the board still works with uju 0.40.0.

```console
uv lock --upgrade-package ujuboard --upgrade-package uju
uv sync
```

Read more in the [documentation](https://uju-project.github.io/uju/ujuboard/).

## 0.9.0

The first public release of ujuboard, a dashboard for exploring a uju model in the browser.

- **Dependency graph.** See what a variable reads and what reads it, search by name or description, and open its source next to the graph.
- **Computed values.** Choose the inputs, press Compute, and look at any variable as a chart and a table. Several variables can be overlaid in one chart.
- **Edit and compute again.** After you change the model code or a table, Compute uses the change without a restart. Tables can be edited in the board; the original file changes only when you apply the edit to it.
- **Sharing and export.** A view file hands one case to another person, and `ujuboard export` writes values as CSV without the browser.

The board reads the same `uju.toml` as `uju run` and makes no request to an outside network. The screen is in English and Korean. It needs uju 0.40.0 or later.

The board has no login. To let other people see a model, put it [behind a reverse proxy](https://github.com/uju-project/uju/blob/ujuboard/v0.9.0/apps/ujuboard/README.md#publishing-behind-a-reverse-proxy).

```console
uv add ujuboard
```

Read more in the [documentation](https://uju-project.github.io/uju/ujuboard/).
