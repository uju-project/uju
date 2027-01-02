"""Times this model as plain Python and as a uju run, on the policies of this example repeated to a given number.

    uv run python compare_with_python.py                    # 10,000 policies, a few minutes
    uv run python compare_with_python.py --policies 1000

Plain Python is an ordinary class with the same definitions. It remembers every value it has computed, so nothing is
computed twice, and it uses lists and dicts where uju's own Python functions would add checks. Its time leaves out
startup and reading the inputs. The time of uju is that of the whole `uju run` command after the first build, on one
core, with startup and saving included. Both add up the net cash flow of every month over all policies.
"""

import argparse
import functools
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import whole_life

HERE = Path(__file__).resolve().parent
TABLE_KEYS = {"last_age": ["sex"], "mortality": ["sex", "age"], "lapse": ["basis"]}


def read_rows(path: Path) -> list[dict]:
    """The rows of a parquet file. uju reads text in upper case, so this does too."""
    frame = pd.read_parquet(path)
    if frame.index.names != [None]:
        frame = frame.reset_index()
    rows = frame.to_dict("records")
    return [{name: value.upper() if isinstance(value, str) else value for name, value in row.items()} for row in rows]


def remember(definition):
    """A method of `t` that computes each month once."""
    name = f"_{definition.__name__}"

    def method(self, t):
        values = self.__dict__.setdefault(name, {})
        if t not in values:
            values[t] = definition(self, t)
        return values[t]

    return method


def plain_class(tables: dict) -> type:
    """The definitions of the model in an ordinary class."""
    members = {"table_lookup": lambda self, *key: tables[key]}
    for name, member in vars(whole_life.Model).items():
        definition = getattr(member, "func", None) or getattr(member, "fget", None) or member
        if name.startswith("_") or not callable(definition):
            continue
        if definition.__code__.co_argcount == 2:
            members[name] = remember(definition)
        else:
            members[name] = functools.cached_property(definition)
            members[name].__set_name__(None, name)
    return type("PlainModel", (), members)


def put(values: list, index: int, value: float) -> None:
    values[index] = value


def run_plain(data: Path) -> tuple[float, float]:
    """The seconds taken and the total of the net cash flows."""
    tables = {}
    for name, keys in TABLE_KEYS.items():
        for row in read_rows(data / "tables" / f"{name}.parquet"):
            for column in row.keys() - set(keys):
                tables[name, *(row[key] for key in keys), column] = row[column]
    whole_life.at = list.__getitem__
    whole_life.put = put
    whole_life.return_value = lambda: [0.0] * whole_life.MAX_YEARS
    model_class = plain_class(tables)
    policies = read_rows(data / "policies" / "policies.parquet")
    sys.setrecursionlimit(20_000)

    total = 0.0
    start = time.perf_counter()
    for policy in policies:
        model = model_class()
        model.__dict__.update(policy)
        for t in range(model.months):
            total += model.net_cash_flow(t)
    return time.perf_counter() - start, total


def run_uju(folder: Path) -> tuple[float, float]:
    # The totals of every month are saved whichever month is asked for.
    command = [sys.executable, "-m", "uju", "run", "--quiet", "--vars", "net_cash_flow(0)"]
    subprocess.run(command, cwd=folder, check=True)  # the first run builds the model
    start = time.perf_counter()
    subprocess.run(command, cwd=folder, check=True)
    seconds = time.perf_counter() - start
    months = pd.read_parquet(folder / "out" / "1" / "policies.by_month.parquet")
    return seconds, months["net_cash_flow"].sum()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policies", type=int, default=10_000)
    count = parser.parse_args().policies

    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / HERE.name
        shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("data", "out", "build", ".venv", "__pycache__"))
        subprocess.run([sys.executable, "make_data.py"], cwd=folder, check=True, stdout=subprocess.DEVNULL)
        policies = folder / "data" / "policies" / "policies.parquet"
        frame = pd.read_parquet(policies)
        repeats = -(-count // len(frame))
        pd.concat([frame] * repeats, ignore_index=True).head(count).to_parquet(policies)

        uju_seconds, uju_total = run_uju(folder)
        plain_seconds, plain_total = run_plain(folder / "data")

    print(f"{count:,} policies")
    print(f"plain Python  {plain_seconds:8.1f} s   net cash flow {plain_total:.6f}")
    print(f"uju run       {uju_seconds:8.1f} s   net cash flow {uju_total:.6f}")
    print(f"uju is {plain_seconds / uju_seconds:.1f} times as fast")


if __name__ == "__main__":
    main()
