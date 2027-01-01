# ujuboard changelog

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
