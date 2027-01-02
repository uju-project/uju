# ujucluster

A job scheduler that spreads [uju](https://pypi.org/project/uju/) model runs across Windows compute nodes.
It covers what a uju run needs and nothing else: a job queue, assignment of pieces to nodes, completion
and failure detection, cancel and rerun, and an overview of the nodes.

- A **coordinator** keeps the jobs and serves the web page and the API.
- An **agent** on each node asks the coordinator for work and runs `uju` as the person who submitted the job.

ujucluster is at an early stage. Parts of the code that runs only on a Windows node have not been verified
on real nodes yet.

## Submit a run

With a coordinator and nodes in place, submit a work folder on a share that every node can read.

```console
uv tool install ujucluster --with uju==<uju version of the nodes>
ujucluster creds set
ujucluster submit \\server\work\2026-12 --node-count 4 --wait
```

Setting up the coordinator and the nodes is described in the full reference.

## Links

- [Guide](https://uju-project.github.io/uju/ujucluster/), also in [Korean](https://uju-project.github.io/uju/ko/ujucluster/)
- [Full reference](https://github.com/uju-project/uju/blob/main/apps/ujucluster/README.md)
- [Changes](https://github.com/uju-project/uju/blob/main/apps/ujucluster/CHANGELOG.md)
- [Source and issues](https://github.com/uju-project/uju)
