"""`uju check` 의 3~8절입니다. 표준 파일 `records.py`, `enums.py`, `sizes.py` 의 정의를 봅니다.

쓰지 않는 정의, 두 번 적은 정의, Record 에 없는 필드를 알립니다. 종료 코드에는 반영하지 않습니다. 표준 파일은 없어도
되고, 없는 파일을 보는 절은 `[skip]` 으로 적습니다.
"""

from __future__ import annotations

import dataclasses
import functools
import importlib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.modelclasses import package_name, record_classes
from uju.analysis.standardfiles import Definitions, RecordUses, name_collisions, names_read, record_uses, repeated
from uju.modelpackage import (
    ENUMS_FILE,
    RECORD_MODULE,
    RECORDS_FILE,
    SIZES_FILE,
    STANDARD_MODEL_MODULE_FILES,
    model_python_files,
    standard_module_note,
)
from uju.nameorigin import in_package
from uju.plural import counted
from uju.schema import Record
from uju.sourcetree import file_tree
from uju.spec import SPEC_ATTRIBUTE, ModelSpec

from .. import output as cli_output
from .lines import emit, section


class _StandardFiles:
    """모델 패키지의 표준 파일과, 모델이 그 정의를 쓰는 방식입니다."""

    def __init__(self, analyzer: ModelAnalyzer, package_dir: Path) -> None:
        self._analyzer = analyzer
        self.package = package_name(analyzer.model_cls)
        #: 있는 파일마다의 정의입니다.
        self.definitions = {
            name: Definitions.of(path.read_text(encoding="utf-8"), str(path))
            for name in STANDARD_MODEL_MODULE_FILES
            if (path := package_dir / name).is_file()
        }
        self._trees = [tree for path in model_python_files(package_dir) if (tree := file_tree(path)) is not None]
        # 모델은 다른 패키지의 믹스인도 상속할 수 있습니다.
        self._trees += [
            info.tree() for info in analyzer.attributes.values() if not in_package(info.module, self.package)
        ]

    @functools.cached_property
    def names_read(self) -> set[str]:
        return names_read(self._trees)

    @functools.cached_property
    def records(self) -> dict[str, type[Record]]:
        """`records.py` 에서 임포트할 수 있는 Record 입니다. 다른 모듈에서 가져온 것도 들어 있습니다."""
        return record_classes([importlib.import_module(f"{self.package}.{RECORD_MODULE}")])

    @functools.cached_property
    def record_uses(self) -> RecordUses:
        return record_uses(self._trees, self._analyzer.attributes)

    def used_records(self) -> list[tuple[str, type[Record]]]:
        """`records.py` 의 Record 가운데 모델이 값으로 쓰는 것입니다."""
        return [(name, record) for name, record in self.records.items() if record in self.record_uses.names]

    def unused(self, names: Iterable[str]) -> list[str]:
        return sorted(set(names) - self.names_read)


class _Problems(NamedTuple):
    """같은 종류의 문제들입니다."""

    status: str
    #: `--json` 에 적는 종류입니다.
    kind: str
    #: 문제의 수를 적을 때 쓰는 명사입니다.
    noun: str
    #: 이름으로 출력할 문구를 만듭니다.
    message: Callable[[str], str]
    #: 문제마다 `--json` 에 적는 이름입니다. 출력할 때는 `Record.필드` 처럼 점으로 잇습니다.
    items: list[dict[str, str]]


def _report(fine: str, *groups: _Problems) -> None:
    """문제를 모두 출력합니다. 하나도 없으면 `fine` 을 출력합니다."""
    for group in groups:
        for item in group.items:
            emit(group.status, group.message(".".join(item.values())), kind=group.kind, **item)
        if group.items:
            cli_output.narrate(f"  -> {counted(len(group.items), group.noun)} found")
    if not any(group.items for group in groups):
        emit("ok", fine)


# =============================================================================
# 절마다의 점검
# =============================================================================


def _report_enums(files: _StandardFiles) -> None:
    enums = files.definitions[ENUMS_FILE]
    names = enums.class_names()
    _report(
        "all IntEnum classes are fine",
        _Problems(
            "info",
            "unused_enum",
            "unused IntEnum class",
            "unused: {}".format,
            [{"enum": name} for name in files.unused(names)],
        ),
        _Problems(
            "warning",
            "duplicate_enum",
            "duplicate class",
            "duplicate class: {}".format,
            [{"enum": name} for name in repeated(names)],
        ),
        _Problems(
            "warning",
            "duplicate_member",
            "duplicate member",
            "duplicate member: {}".format,
            [{"enum": name, "member": member} for name, member in enums.repeated_members()],
        ),
    )


def _report_constants(files: _StandardFiles) -> None:
    names = [
        name
        for file in (RECORDS_FILE, SIZES_FILE)
        if file in files.definitions
        for name in files.definitions[file].constants
    ]
    unused = files.unused(names)
    # 모델 계약을 상수로 적으면 계약은 기본값으로 남고, 오류 없이 다른 구간을 계산합니다.
    contract = {field.name.upper() for field in dataclasses.fields(ModelSpec)}
    _report(
        "all constants are fine",
        _Problems(
            "warning",
            "unused_spec_constant",
            "constant named like a model contract entry",
            lambda name: (
                f"Nothing reads a constant named like a model contract entry: {name}. A contract entry must be "
                f"written in `{SPEC_ATTRIBUTE} = ModelSpec({name.lower()}=…)` to be part of the contract"
            ),
            [{"constant": name} for name in unused if name in contract],
        ),
        _Problems(
            "info",
            "unused_constant",
            "unused constant",
            "unused: {}".format,
            [{"constant": name} for name in unused if name not in contract],
        ),
        _Problems(
            "warning",
            "duplicate_constant",
            "duplicate constant",
            "duplicate: {}".format,
            [{"constant": name} for name in repeated(names)],
        ),
    )


def _report_record_classes(files: _StandardFiles) -> None:
    names = files.definitions[RECORDS_FILE].class_names()
    known = set(files.records.values())
    missing = sorted(record.__name__ for record in files.record_uses.names if record not in known)
    _report(
        "all Record classes are fine",
        _Problems(
            "warning", "missing_record", "missing class", "missing class: {}".format, [{"record": n} for n in missing]
        ),
        _Problems(
            "info",
            "unused_record",
            "unused Record class",
            "unused: {}".format,
            [{"record": name} for name in files.unused(names)],
        ),
        _Problems(
            "warning",
            "duplicate_record",
            "duplicate class",
            "duplicate: {}".format,
            [{"record": name} for name in repeated(names)],
        ),
    )


def _report_record_fields(files: _StandardFiles) -> None:
    uses = files.record_uses
    _report(
        "all Record attributes are fine",
        _Problems(
            "warning",
            "missing_attribute",
            "missing attribute",
            "missing attribute: {}".format,
            [
                {"record": record.__name__, "attribute": field}
                for record in uses.names
                for field in uses.missing_fields(record)
            ],
        ),
        _Problems(
            "info",
            "unused_attribute",
            "unused attribute",
            "unused: {}".format,
            [
                {"record": name, "attribute": field}
                for name, record in files.used_records()
                for field in uses.unused_fields(record)
            ],
        ),
        _Problems(
            "warning",
            "duplicate_attribute",
            "duplicate attribute",
            "duplicate: {}".format,
            [
                {"record": name, "attribute": field}
                for name, field in files.definitions[RECORDS_FILE].repeated_members()
            ],
        ),
    )


def _report_field_types(files: _StandardFiles) -> None:
    _report(
        "all Record attribute types fit how the model reads them",
        _Problems(
            "info",
            "type_suggestion",
            "type suggestion",
            "type suggestion: {}: int".format,
            [
                {"record": name, "attribute": field}
                for name, record in files.used_records()
                for field in files.record_uses.integer_fields(record)
            ],
        ),
    )


#: 이름이 겹치는 종류마다의 문구입니다(`analysis.standardfiles.NameCollision`).
_COLLISION_MESSAGES = {
    "duplicate_constant": "constant '{}' duplicated: {} <-> {}",
    "duplicate_class": "class '{}' duplicated: {} <-> {}",
    "constant_class_conflict": "'{}': constant ({}) conflicts with class ({})",
}


def _report_name_collisions(files: _StandardFiles) -> None:
    found = name_collisions({name: files.definitions[name] for name in _COLLISION_FILES if name in files.definitions})
    for kind, name, places in found:
        emit("warning", _COLLISION_MESSAGES[kind].format(name, *places), kind=kind, symbol=name, files=list(places))
    if not found:
        emit("ok", "no duplicates across files")


# =============================================================================
# 절의 차례
# =============================================================================

_COLLISION_FILES = (ENUMS_FILE, RECORDS_FILE)


class _Section(NamedTuple):
    title: str
    #: `--json` 에 적는 점검 이름입니다.
    check: str
    #: 이 가운데 하나라도 있으면 점검합니다.
    files: tuple[str, ...]
    report: Callable[[_StandardFiles], None]


_FIRST_STEP = 3
_SECTIONS = (
    _Section("Checking IntEnum classes", "enums", (ENUMS_FILE,), _report_enums),
    _Section("Checking constants", "constants", (SIZES_FILE, RECORDS_FILE), _report_constants),
    _Section("Checking Record classes", "record_classes", (RECORDS_FILE,), _report_record_classes),
    _Section("Checking Record attributes", "record_attributes", (RECORDS_FILE,), _report_record_fields),
    _Section("Inferring Record attribute types", "record_types", (RECORDS_FILE,), _report_field_types),
    _Section("Checking duplicates across files", "file_duplicates", _COLLISION_FILES, _report_name_collisions),
)


def report_sections(analyzer: ModelAnalyzer, package_dir: Path) -> None:
    files = _StandardFiles(analyzer, package_dir)
    for step, (title, check, needed, report) in enumerate(_SECTIONS, start=_FIRST_STEP):
        section(step, title)
        with cli_output.check_section(check):
            if any(name in files.definitions for name in needed):
                report(files)
            else:
                emit(
                    "info",
                    standard_module_note(files.package, needed[0]),
                    tag=cli_output.SKIP,
                    kind="missing_standard_file",
                    file=needed[0],
                )
        cli_output.narrate("")
