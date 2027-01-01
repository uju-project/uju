"""시나리오의 합(`uju.run.aggregate.running_sum`)과 커널의 실패 메시지를 확인합니다."""

from __future__ import annotations

import numpy as np
import pytest

from uju.compiler.failures import Failure
from uju.compiler.kernel.artifact import KernelError
from uju.compiler.kernel.layout import Site
from uju.run.aggregate import running_sum
from uju.run.failures import describe_kernel_error
from uju.run.policytrace import EvaluationFailure
from uju.tables import codes
from uju.tables.messages import describe_error


def _sequential(start: np.ndarray, values: np.ndarray) -> np.ndarray:
    total = np.array(start, dtype=np.float64, copy=True)
    for value in values:
        total += value
    return total


@pytest.mark.parametrize("shape", [(), (3,), (4, 2)])
def test_running_sum_matches_one_add_per_scenario(shape) -> None:
    """더하는 순서가 다르면 값의 마지막 비트가 다릅니다. 그러면 나눠서 실행한 결과와 한 번에 실행한 결과가 다릅니다."""
    rng = np.random.default_rng(7)
    # 크기가 크게 다른 수를 섞어야 순서가 다를 때 값도 달라집니다.
    values = rng.standard_normal((37, *shape)) * 10.0 ** rng.integers(-12, 12, (37, *shape))
    start = rng.standard_normal(shape) * 1e6
    expected = _sequential(start, values)
    assert np.array_equal(running_sum(start, values).view(np.uint64), expected.view(np.uint64))


def test_running_sum_adds_a_zero_to_a_negative_zero() -> None:
    out = running_sum(np.float64(-0.0), np.zeros(3))
    assert np.signbit(out) == np.signbit(_sequential(np.float64(-0.0), np.zeros(3)))


class _Strings:
    def __init__(self, names: list[str]) -> None:
        self.names = names

    def __len__(self) -> int:
        return len(self.names)

    def text(self, code: int) -> str:
        return self.names[code]


class _Pool:
    strings = _Strings(["CURVES"])


class _Model:
    def _get_table_pool(self):
        return _Pool()


def _grid_failure(code: Failure, numbers: tuple[int, int]) -> KernelError:
    return KernelError(code, Site("interest_rate", 54, "grid_cell"), t=84, scenario=0, ints=numbers)


def test_grid_month_miss_names_the_month() -> None:
    text = describe_kernel_error(_grid_failure(Failure.KEY, (2033 * 12 + 1, 17)), _Model())
    assert "The month grid has no column for that month" in text and "203301" in text


def test_grid_row_miss_names_the_table() -> None:
    text = describe_kernel_error(_grid_failure(Failure.KEY, (0, -1)), _Model())
    assert "'CURVES'" in text


def test_grid_cell_not_a_number_names_the_month() -> None:
    text = describe_kernel_error(_grid_failure(Failure.VALUE, (2026 * 12 + 3, 2025 * 12 + 1)), _Model())
    assert "202603" in text and "202501" in text


def test_a_scenario_number_outside_the_table_is_described_with_both_numbers() -> None:
    text = describe_kernel_error(_grid_failure(Failure.INDEX, (2, 2)), _Model())
    assert text == describe_error(IndexError(codes.GRID_SCENARIO_OUTSIDE, 2, 2), _Strings([]))
    assert "scenario number 2, and the table has 2 scenarios, numbered 0 to 1" in text


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        (codes.REF_KEY_COUNT, codes.SCENARIO_KEY_COUNT),
        (codes.REF_NOT_INTEGER, codes.SIM_NOT_INTEGER),
        (codes.REF_IRREGULAR, codes.SIM_NOT_REGULAR),
    ],
)
def test_a_reference_that_cannot_be_read_names_the_reason_and_the_table(reason, message) -> None:
    text = describe_kernel_error(_grid_failure(Failure.VALUE, (0, reason)), _Model())
    assert text == f"{message}: table 'CURVES'"


def test_the_python_path_names_the_table_like_the_engine(tmp_path) -> None:
    """격자 참조의 예외는 문구와 정수만 담습니다. `uju inspect policy` 가 적는 문구도 표 이름으로 풉니다."""
    failure = EvaluationFailure.of("rate", ValueError(codes.SIM_NOT_REGULAR, 0), _Model(), tmp_path)
    assert failure.message == f"{codes.SIM_NOT_REGULAR}: table 'CURVES'"
    assert EvaluationFailure.of("rate", ValueError("plain  words"), _Model(), tmp_path).message == "plain words"


@pytest.mark.parametrize("error", [KeyError(np.array([1, 2])), ValueError([1, 2], 3), KeyError()])
def test_an_exception_of_the_model_is_listed_whatever_its_arguments(error, tmp_path) -> None:
    """모델이 낸 예외의 첫 인자는 문구가 아닐 수 있습니다. 그대로 적습니다."""
    failure = EvaluationFailure.of("rate", error, _Model(), tmp_path)
    assert failure.message == " ".join(str(error).split())
