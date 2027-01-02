# ujuboard

A dashboard for exploring one [uju](https://pypi.org/project/uju/) model in the browser: its dependency
graph, the source of every variable, and the values of one policy over time.

![ujuboard showing the dependency graph of a term life model and the reserve by month](https://uju-project.github.io/uju/images/ujuboard-light.png)

- Search a variable, and see what it reads and what reads it.
- Choose a policy and a scenario, and see each value as a chart and a table.
- Edit the model code or a table, and compute again without restarting.
- Save what you are looking at as a file that someone else can open.

## Use

Run it in the folder that holds the `uju.toml` of your model.

```console
uv add ujuboard
uv run ujuboard
```

The board opens in your browser. It makes no request to the internet, so it works on a closed network.

## Links

- [Guide](https://uju-project.github.io/uju/ujuboard/), also in [Korean](https://uju-project.github.io/uju/ko/ujuboard/)
- [Full reference](https://github.com/uju-project/uju/blob/main/apps/ujuboard/README.md)
- [Changes](https://github.com/uju-project/uju/blob/main/apps/ujuboard/CHANGELOG.md)
- [Source and issues](https://github.com/uju-project/uju)
