# ujucluster changelog

## 0.3.0

The web page has a new look. Scheduling, the command line and the configuration file are unchanged.

- **New look.** The page has a lighter design with the same controls everywhere, and the font is included, so it looks the same on every PC. Short notices now appear at the bottom right.

The sidebar opens unfolded once after the upgrade, even if you had folded it.

Upgrade the coordinator and the agents of all nodes together: a node with another version of ujucluster gets no work. Let running jobs end and drain the nodes first, as described in [Upgrading ujucluster](https://github.com/uju-project/uju/blob/ujucluster/v0.3.0/apps/ujucluster/README.md#failures-and-outages). You do not have to upgrade uju on the nodes at the same time. Then upgrade each user PC:

```console
uv tool install ujucluster==0.3.0 --with uju==<uju version of the nodes>
```

Read more in the [documentation](https://uju-project.github.io/uju/ujucluster/).

## 0.2.0

The first public release of ujucluster, a job scheduler that spreads uju runs across Windows compute nodes.

- **One job, many nodes.** `ujucluster submit` splits a run into pieces, runs them on the nodes and merges the results into one output folder.
- **Runs as the user.** Each node runs uju as the person who submitted the job, so the permissions of the shared folder apply as they are.
- **Recovery.** Run again only the pieces that did not finish, or only the policies that failed.
- **Command line and web page.** Follow jobs and nodes, read logs, and cancel or resubmit from either one. The web page is in English and Korean.
- **Sharing nodes with Microsoft HPC Pack.** Both schedulers can use the same nodes while you move from one to the other.

ujucluster is at an early stage. Some parts that run only on Windows have not been verified on real nodes yet; check [the list](https://github.com/uju-project/uju/blob/ujucluster/v0.2.0/apps/ujucluster/README.md#not-yet-verified-on-real-nodes) before you rely on it. It needs uju 0.40.0 or later, and a Windows domain with nginx in front for the login.

```console
uv tool install ujucluster --with uju==0.40.0
```

Read more in the [documentation](https://uju-project.github.io/uju/ujucluster/).
