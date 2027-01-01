"""표 폴더의 표를 이름으로 찾아 읽습니다."""

from __future__ import annotations

import functools
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .decode import TableFile, build_table, read_file
from .files import FILE_THREADS, first_table_files
from .strings import NameIndex, StringPool
from .table import Table

#: 미리 읽어 두는 파일의 크기 합과 수의 상한입니다. 파일 하나가 크기 상한보다 크면 그 파일만 읽어 둡니다.
READ_AHEAD_BYTES = 256 * 2**20
READ_AHEAD_FILES = 256

#: 이보다 작은 파일은 앞서 읽은 묶음을 다 쓴 뒤에 다음 묶음을 읽습니다(:class:`_ReadAhead`).
SMALL_FILE_BYTES = 4 * 2**20


class TablePool:
    """표 폴더의 표를 찾고, 읽은 표를 갖고 있습니다.

    표는 처음 찾을 때 읽습니다. 이름은 대소문자를 가리지 않습니다. 같은 이름의 파일이 여러 폴더에 있으면 앞 폴더의
    파일이고, 대소문자만 달라도 같은 이름입니다. 한 폴더 안에 대소문자만 다른 파일이 둘 있으면 표를 찾지 않고
    `SameTableNameError` 를 냅니다.
    폴더의 파일 목록은 한 번만 읽습니다.
    """

    def __init__(self, dirs: Iterable[Path | str], strings: StringPool | None = None) -> None:
        self.dirs = [Path(folder) for folder in dirs]
        self.strings = StringPool() if strings is None else strings
        self._tables: dict[str, Table] = {}
        self._signatures: dict[Path, str] = {}
        self._read_by_model: set[str] = set()

    @functools.cached_property
    def _files(self) -> dict[str, Path]:
        return first_table_files(self.dirs)

    @functools.cached_property
    def _names(self) -> NameIndex[str]:
        return NameIndex((name, name) for name in self._files)

    def path_of(self, name: str) -> Path | None:
        """표의 파일입니다. 없으면 `None` 입니다."""
        found = self._names.get(name)
        return None if found is None else self._files[found]

    def get(self, name: str) -> Table | None:
        """표입니다. 없으면 `None` 입니다. 조건 안에서 없는 표를 찾는 모델이 있으므로 없는 표에는 예외를 내지 않습니다."""
        found = self._names.get(name)
        if found is None:
            return None
        if found not in self._tables:
            self._tables[found] = self._build(read_file(self._files[found]))
        return self._tables[found]

    def table(self, name: str) -> Table:
        """표입니다. 없으면 `FileNotFoundError` 입니다."""
        table = self.get(name)
        if table is None:
            raise FileNotFoundError(f"Table '{name}' not found (search path: {[str(folder) for folder in self.dirs]})")
        return table

    def loaded(self) -> dict[str, Table]:
        """지금까지 읽어 갖고 있는 표입니다."""
        return dict(self._tables)

    def stream_tables(self) -> Iterator[Table]:
        """표 폴더의 표 전부를 이름 순서로 하나씩 반환합니다. 이때 읽은 표는 갖고 있지 않습니다.

        그래서 메모리는 표 전부의 크기가 아니라 가장 큰 표의 크기만큼 듭니다. 문자열은 이름 순서로 사전에 들어가므로,
        표가 같으면 문자열의 코드도 같습니다.
        """
        names = sorted(self._files)
        with ThreadPoolExecutor(FILE_THREADS) as workers:
            files = _ReadAhead([self._files[name] for name in names if name not in self._tables], workers)
            for name in names:
                table = self._tables.get(name)
                if table is None:
                    table = self._build(files.take())
                    files.fill()
                yield table
                del table  # 다음 표를 만드는 동안 메모리를 쓰지 않도록 놓습니다.

    def _build(self, file: TableFile) -> Table:
        self._signatures[self._files[file.name]] = file.signature
        return build_table(file, self.strings)

    def signatures(self) -> dict[Path, str]:
        """읽은 파일마다의 내용 서명입니다. 읽은 뒤에 파일이 바뀌어도 읽은 내용의 서명입니다."""
        return dict(self._signatures)

    # =========================================================================
    # 모델이 읽은 표
    # =========================================================================
    def mark_read(self, name: str) -> None:
        """모델이 표를 읽었다고 적습니다. 없는 표는 적지 않습니다."""
        found = self._names.get(name)
        if found is not None:
            self._read_by_model.add(found)

    def tables_read(self) -> dict[str, Path]:
        """모델이 읽은 표마다의 파일입니다. 이름 순서입니다. 표 풀을 만들려고 읽은 표는 들어가지 않습니다."""
        return {name: self._files[name] for name in sorted(self._read_by_model)}


class _ReadAhead:
    """파일들을 스레드로 미리 읽어 차례로 꺼냅니다."""

    def __init__(self, paths: Sequence[Path], workers: ThreadPoolExecutor) -> None:
        self._paths = iter(paths)
        self._workers = workers
        self._waiting: deque[tuple[int, Future[TableFile]]] = deque()

    def take(self) -> TableFile:
        """다음 파일을 꺼냅니다. 다 읽을 때까지 기다립니다."""
        if not self._waiting:
            self.fill()
        _size, file = self._waiting.popleft()
        return file.result()

    def fill(self) -> None:
        """상한까지 파일을 읽기 시작합니다.

        큰 파일은 읽는 동안 GIL 을 놓으므로 앞 파일로 표를 만들면서 다음 파일을 읽습니다. 작은 파일은 읽는 일의
        대부분이 파이썬 코드라 함께 하면 둘 다 느려지므로, 읽어 둔 작은 파일을 다 꺼낸 뒤에 읽습니다.
        """
        if any(size < SMALL_FILE_BYTES for size, _file in self._waiting):
            return
        while len(self._waiting) < READ_AHEAD_FILES and sum(size for size, _file in self._waiting) < READ_AHEAD_BYTES:
            path = next(self._paths, None)
            if path is None:
                return
            self._waiting.append((path.stat().st_size, self._workers.submit(read_file, path)))
