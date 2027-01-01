"""모델이 이름을 리터럴로 적어 읽는 표가 표 폴더에 있고, 키와 컬럼이 맞는지 확인합니다.

분석기가 `self.table_lookup("이름", …)` 같은 호출을 모으고(`ModelAnalyzer.table_reads`), 빌드가 `main.py` 의
`TABLE_READS` 로 씁니다. `uju check` 와 `uju run` 의 실행 전 점검이 parquet 의 메타데이터와 비교합니다. 분기 안에서만
읽는 표는 실행에 쓰이는지 알 수 없으므로, 없어도 `[info]` 로만 적습니다.
"""

from __future__ import annotations

import ast
import json
import textwrap
from pathlib import Path

import pandas as pd
import pytest
from modelfolder import write_work_folder

from uju import ModelSpec, Uju, case
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import TableRead, TableReads
from uju.analysis.tablereads import scan_table_reads
from uju.build.layout import BuildFacts
from uju.cli import gate
from uju.cli.main import main
from uju.run import preflight


def _reads(source: str) -> list[TableRead]:
    return list(scan_table_reads(ast.parse(textwrap.dedent(source))))


# =============================================================================
# 표를 읽는 호출 찾기
# =============================================================================
def test_the_scanner_reads_every_table_method_and_the_name_position() -> None:
    reads = _reads(
        """
        def x(self):
            a = self.table_lookup("rates", self.prod, self.sex, "RATE")
            b = self.table_lookup_text("names", self.prod)
            c = self.table_cell("cells", 3, "COL", default=0.0)
            d = self.table_cell_text("cells", -1, column="TXT")
            e = self.table_row_count("cells") + self.table_column_count("cells")
            f = self.scenario_column("curves", "KRW", 2026, 1)
            g = self.grid_ref(out, "grid", "KRW")
            return a
        """
    )

    assert reads == [
        TableRead("table_lookup", "rates", 3, "RATE"),
        TableRead("table_lookup_text", "names", 1, None),
        TableRead("table_cell", "cells", None, "COL"),
        TableRead("table_cell_text", "cells", None, "TXT"),
        TableRead("table_row_count", "cells"),
        TableRead("table_column_count", "cells"),
        TableRead("scenario_column", "curves", 1),
        TableRead("grid_ref", "grid", 1),
    ]


def test_non_literal_names_and_spread_keys_are_not_counted() -> None:
    reads = _reads(
        """
        def x(self):
            a = self.table_lookup(self.NAME, "A")            # 이름이 다른 속성에서 옵니다
            b = self.table_lookup("rates_" + self.BASIS, "A")   # 실행 중에 만든 이름
            c = self.table_lookup("spread", *self.KEYS)      # 키가 몇 개인지 알 수 없습니다
            d = table_lookup("bare", "A")                    # self 가 없습니다. 다른 점검이 찾습니다
            return a
        """
    )

    assert reads == [TableRead("table_lookup", "spread", None, None)]


@pytest.mark.parametrize(
    ("body", "guarded"),
    [
        ('return self.table_lookup("T", "A")', False),
        ('x = self.table_lookup("T", "A")\nreturn x', False),
        ('if self.table_lookup("T", "A") > 0:\n    return 1\nreturn 0', False),  # if 의 판정은 늘 지납니다
        ('if self.FLAG:\n    return self.table_lookup("T", "A")\nreturn 0', True),
        ('if self.FLAG:\n    return 0\nreturn self.table_lookup("T", "A")', True),  # 조기 return 뒤
        (
            'if self.FLAG:\n    x = 1\nreturn self.table_lookup("T", "A")',
            False,
        ),  # 가지가 빠져나가지 않으면 뒤도 지납니다
        ('try:\n    return self.table_lookup("T", "A")\nexcept KeyError:\n    return 0', True),
        ('return self.table_lookup("T", "A") if self.FLAG else 0', True),
        ('return self.FLAG and self.table_lookup("T", "A")', True),
        ('return self.table_lookup("T", "A") or 0', False),  # 단락 논리의 첫 항은 지납니다
        ('for i in range(3):\n    x = self.table_lookup("T", "A")\nreturn 0', True),
        ('return sum(self.table_lookup("T", k) for k in self.KEYS)', True),
    ],
)
def test_reads_inside_a_branch_are_guarded(body: str, guarded: bool) -> None:
    [read] = _reads("def x(self):\n" + textwrap.indent(body, "    "))

    assert read.guarded is guarded


def test_a_read_that_is_both_guarded_and_not_counts_once_each() -> None:
    reads = _reads(
        """
        def x(self):
            if self.FLAG:
                x = self.table_lookup("T", "A")
            return self.table_lookup("T", "A")
        """
    )

    assert reads == [TableRead("table_lookup", "T", 1, "A", True), TableRead("table_lookup", "T", 1, "A", False)]


# =============================================================================
# 분석기
# =============================================================================
class Product:
    A = "a"
    B = "b"


class TableModel(Uju):
    uju_spec = ModelSpec(products=(Product.A, Product.B))

    @property
    def prod(self) -> str:
        return self.policy_field("PROD", default="")

    @property
    def rate(self) -> float:
        return self.table_lookup("rates", self.prod, "M", "RATE")

    @case(Product.A)
    @property
    def load(self) -> float:
        return self.table_lookup("loads_a", self.prod)

    @case(Product.B)
    @property
    def load(self) -> float:
        return self.table_cell("loads_b", 1, "LOAD")

    @property
    def unused(self) -> float:
        """기록 변수의 계산에 쓰이지 않으므로 세지 않습니다."""
        return self.table_lookup("nowhere", "X")

    def out(self, t: int) -> float:
        return self.rate + self.load + t


def test_the_analyzer_collects_the_tables_of_the_output_closure_per_product() -> None:
    analyzer = ModelAnalyzer(TableModel)

    a = analyzer.for_product(Product.A).table_reads(["out"])
    b = analyzer.for_product(Product.B).table_reads(["out"])

    assert sorted(a.tables) == ["loads_a", "rates"]
    assert sorted(b.tables) == ["loads_b", "rates"]
    [site] = a.tables["rates"]
    assert (site.reader, site.method, site.keys, site.column, site.guarded) == (
        "rate",
        "table_lookup",
        3,
        "RATE",
        False,
    )
    [site] = b.tables["loads_b"]
    assert (site.reader, site.method, site.keys, site.column) == ("load", "table_cell", None, "LOAD")
    merged = TableReads.merge([a, b])
    assert sorted(merged.tables) == ["loads_a", "loads_b", "rates"]
    assert TableReads.from_literal(merged.as_literal()) == merged


def test_without_names_every_attribute_counts() -> None:
    assert "nowhere" in ModelAnalyzer(TableModel).table_reads().tables


# =============================================================================
# 실행 전 점검
# =============================================================================
def _keyed(folder: Path, name: str, keys: list[str], **columns) -> None:
    """키가 인덱스인 표를 씁니다. `df.set_index([...]).to_parquet` 과 같습니다."""
    folder.mkdir(exist_ok=True)
    frame = pd.DataFrame({**{key: ["A"] for key in keys}, **{column: [value] for column, value in columns.items()}})
    frame.set_index(keys).to_parquet(folder / f"{name}.parquet")


def _flat(folder: Path, name: str, **columns) -> None:
    """키가 없는 표를 씁니다. `to_parquet(index=False)` 로 저장한 것과 같습니다."""
    folder.mkdir(exist_ok=True)
    pd.DataFrame({column: [value] for column, value in columns.items()}).to_parquet(
        folder / f"{name}.parquet", index=False
    )


def _reads_of(*sites) -> TableReads:
    """`(표, 읽는 속성, 메서드, 키 수, 컬럼, 가지 안)` 들로 만든 표 읽기입니다."""
    tables: dict[str, list[tuple]] = {}
    for table, *site in sites:
        tables.setdefault(table, []).append(tuple(site))
    return TableReads.from_literal(tables)


def _check_tables(folder: Path, reads: TableReads) -> dict[str, preflight.TableCheck]:
    return {name: preflight.check_table([folder], name, sites, None) for name, sites in reads.tables.items()}


def test_a_flat_table_is_an_error_naming_the_key_levels_and_the_fix(tmp_path, capsys) -> None:
    """`index=False` 로 저장한 `rates.parquet` 을 키 둘 + 컬럼으로 읽는 호출."""
    folder = tmp_path / "tables"
    _flat(folder, "rates", PROD="A", SEX="M", RATE=0.01)

    reads = _reads_of(("rates", "rate", "table_lookup", 3, "RATE", False))

    [problem] = _check_tables(folder, reads)["rates"].problems
    assert (
        "Table 'rates' has 0 key levels ≠ the keys given by the table_lookup call of rate: 2 + value column 'RATE'"
        in problem
    )
    assert "set_index([...])" in problem
    assert not gate.report_table_reads([folder], reads, None)
    err = capsys.readouterr().err
    assert (
        "[error] Table 'rates' has 0 key levels" in err
        and "→ Put the table parquet under that name in a folder of [run] table_dirs" in err
    )


def test_a_missing_table_is_an_error_when_read_unconditionally_and_a_note_inside_a_branch(tmp_path, capsys) -> None:
    """`rate.parquet` 오타. 가지 안에서만 읽는 표는 밟히는지 몰라 `[info]` 입니다."""
    folder = tmp_path / "tables"
    _keyed(folder, "rate", ["PROD"], RATE=0.01)
    reads = _reads_of(
        ("rates", "rate", "table_lookup", 2, "RATE", False),
        ("Rider_Limits", "top_up_cap", "table_lookup", 2, None, True),
    )

    checks = _check_tables(folder, reads)
    assert checks["rates"].path is None and checks["Rider_Limits"].path is None
    [problem] = checks["rates"].problems
    assert "Table 'rates' is in none of [run] table_dirs (read by: rate)" in problem
    [note] = checks["Rider_Limits"].notes
    assert "the read is inside a branch, so only policies that take it fail" in note
    assert not gate.report_table_reads([folder], reads, None)
    captured = capsys.readouterr()
    assert "[info] Table 'Rider_Limits' is in none of [run] table_dirs" in captured.out
    assert "[error] Table 'rates' is in none of [run] table_dirs" in captured.err


def test_a_guarded_read_of_a_missing_table_alone_passes_with_a_note(tmp_path, capsys) -> None:
    assert gate.report_table_reads([tmp_path], _reads_of(("nowhere", "x", "table_lookup", 1, None, True)), None)

    captured = capsys.readouterr()
    assert "[info] Table 'nowhere'" in captured.out and "[ok]" not in captured.out


def test_names_match_like_the_pool(tmp_path, capsys) -> None:
    """이름은 표 풀처럼 대소문자를 가리지 않습니다(`TablePool.path_of`)."""
    folder = tmp_path / "tables"
    _keyed(folder, "Rates", ["PROD", "SEX"], RATE=0.01, Loading=0.1)
    reads = _reads_of(
        ("RATES", "rate", "table_lookup", 3, "rate", False),  # 키 둘 + 값 컬럼(대소문자 무시)
        ("Rates", "load", "table_lookup", 2, None, False),  # 키 둘, 첫 컬럼
        ("rates", "rows", "table_row_count", None, None, False),
        ("rates", "cell", "table_cell", None, "SEX", False),  # 행 번호 조회는 키 레벨도 컬럼입니다
    )

    checks = _check_tables(folder, reads)
    assert not any(check.problems for check in checks.values())
    assert {name: check.path.name for name, check in checks.items()} == {
        "RATES": "Rates.parquet",
        "Rates": "Rates.parquet",
        "rates": "Rates.parquet",
    }
    assert gate.report_table_reads([folder], reads, None)
    assert (
        "[ok] 3 tables read by literal name are in [run] table_dirs, and the key level counts and columns match the calls"
        in capsys.readouterr().out
    )


def test_a_wrong_column_name_and_too_few_keys_are_errors(tmp_path) -> None:
    folder = tmp_path / "tables"
    _keyed(folder, "rates", ["PROD", "SEX"], RATE=0.01)
    reads = _reads_of(
        ("rates", "col", "table_lookup", 3, "NOPE", False),
        ("rates", "few", "table_lookup", 1, None, False),
        ("rates", "cell", "table_cell", None, "NOPE", False),
    )

    problems = _check_tables(folder, reads)["rates"].problems

    assert any("has no column 'NOPE': the table_lookup call of col (1 value column: RATE)" in p for p in problems)
    assert any("has 2(PROD, SEX) key levels ≠ the keys given by the table_lookup call of few: 1" in p for p in problems)
    assert any("has no column 'NOPE': the table_cell call of cell (3 columns: PROD, SEX, RATE)" in p for p in problems)
    assert len(problems) == 3


def test_a_range_index_without_a_name_is_a_table_without_keys(tmp_path) -> None:
    """pandas 의 기본 `RangeIndex` 로 쓴 parquet 은 키가 없는 표입니다. 행 번호로만 읽습니다."""
    folder = tmp_path / "tables"
    folder.mkdir()
    pd.DataFrame({"A": [1.0, 2.0]}).to_parquet(
        folder / "plain.parquet"
    )  # index=True 이지만 RangeIndex 는 컬럼이 없습니다

    [problem] = _check_tables(folder, _reads_of(("plain", "x", "table_lookup", 2, None, False)))["plain"].problems

    assert (
        "has 0 key levels ≠ the keys given by the table_lookup call of x: 2 (1 if the last one is the value column)"
        in problem
    )


# =============================================================================
# 빌드가 쓰는 `TABLE_READS`
# =============================================================================
class SimpleTableModel(Uju):
    @property
    def rate(self) -> float:
        return self.table_lookup("rates", "A", "RATE")

    def out(self, t: int) -> float:
        return self.rate + t


def test_gate_stops_run_before_launching(tmp_path, run_job, capsys) -> None:
    """모델이 키로 읽는 표에 키가 없으면 계산하기 전에 중단합니다."""
    folder = tmp_path / "tables"
    _flat(folder, "rates", PROD="A", RATE=0.01)
    facts = BuildFacts(tmp_path / "main.py", {"TABLE_READS": {"rates": [("rate", "table_lookup", 2, "RATE", False)]}})
    job = run_job(table_dirs=[str(folder)])

    with pytest.raises(SystemExit):
        gate.gate(job, facts)
    err = capsys.readouterr().err
    assert (
        "has 0 key levels ≠ the keys given by the table_lookup call of rate: 1 + value column 'RATE'" in err
        and "[failed]" in err
    )

    (folder / "rates.parquet").unlink()
    _keyed(folder, "rates", ["PROD"], RATE=0.01)
    gate.gate(job, facts)
    assert "[ok] 1 table read by literal name is in [run] table_dirs" in capsys.readouterr().out


# =============================================================================
# `uju check`
# =============================================================================
def _check(model_cls: type, folder: Path, monkeypatch, capsys) -> tuple[bool, str, str]:
    from uju.cli.check import closure
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"table_dirs": [str(folder)]})
    ok = closure.report_table_reads(closure.Closure.build(ModelAnalyzer(model_cls), recorded=["out"]))
    captured = capsys.readouterr()
    return ok, captured.out, captured.err


def test_check_fails_on_a_flat_table_and_passes_once_keys_are_declared(tmp_path, monkeypatch, capsys) -> None:
    folder = tmp_path / "tables"
    _flat(folder, "rates", PROD="A", RATE=0.01)

    ok, _out, err = _check(SimpleTableModel, folder, monkeypatch, capsys)
    assert (
        not ok and "[error] Table 'rates' has 0 key levels ≠ the keys given by the table_lookup call of rate: 1" in err
    )

    (folder / "rates.parquet").unlink()
    _keyed(folder, "rates", ["PROD"], RATE=0.01)
    ok, out, _err = _check(SimpleTableModel, folder, monkeypatch, capsys)
    assert ok and "[ok] 1 table read by literal name" in out


def test_check_command_gates_a_small_package_and_names_the_item(tmp_path, capsys) -> None:
    """키가 없는 표가 있으면 `uju check` 는 종료 코드 1 이고, `--json` 에 `table_reads` 항목이 있습니다."""
    model = textwrap.dedent("""\
        from uju import Uju


        class Model(Uju):
            @property
            def rate(self) -> float:
                return self.table_lookup("rates", "A", "RATE")

            def out(self, t: int) -> float:
                return self.rate + t
        """)
    work = write_work_folder(tmp_path / "mymodel", model, vars={"out": [0]}, policies={"P": {"X": [1.0]}})
    tables = work.root / "tables"

    def table_reads() -> tuple[int, dict]:
        status = main(["-C", str(work.root), "check", "--json"])
        out, err = capsys.readouterr()
        assert out, err
        document = json.loads(out)
        assert document["exit_code"] == status
        [item] = [item for item in document["items"] if item["name"] == "table_reads"]
        return status, item

    _flat(tables, "rates", PROD="A", RATE=0.01)
    status, item = table_reads()
    assert status == 1
    assert item["status"] == "error" and item["table"] == "rates" and item["readers"] == ["rate"]
    assert "0 key levels" in item["message"]

    (tables / "rates.parquet").unlink()
    _keyed(tables, "rates", ["PROD"], RATE=0.01)
    status, item = table_reads()
    assert status == 0 and item["status"] == "ok"
