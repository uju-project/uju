"""`math` 의 함수를 커널과 준비 프로그램이 파이썬과 같게 계산하는지 확인합니다."""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
from irmodels import load_source
from kernelvalues import RUN_RTOL, Compiled, assert_same_values, differences, scenarios

from uju.compiler.toolchain import FLAGS, RUNTIME_DIR, host_target, zig_command
from uju.ir.vocabulary import REAL_FUNCTIONS

_ONE = [name for name, count in REAL_FUNCTIONS.items() if count == 1]
_TWO = [name for name, count in REAL_FUNCTIONS.items() if count == 2]


def _model(tmp_path: Path, definitions: list[str]) -> type:
    """시간 메서드들을 가진 모델입니다. `level` 은 시나리오마다 다르고 `shared` 는 같습니다. 둘 다 0 과 1 사이입니다."""
    body = [
        "def level(self, t: int) -> float: return 0.06 * (t + 1) * (1 + 0.1 * self.scenario_id)",
        "def shared(self, t: int) -> float: return 0.09 * (t + 1)",
        *definitions,
    ]
    path = tmp_path / "mathmodel.py"
    path.write_text(
        "import math\nfrom uju import Uju\n\n\nclass Model(Uju):\n" + "".join(f"    {line}\n" for line in body),
        encoding="utf-8",
    )
    return load_source(path).Model


def _every_function() -> list[str]:
    lines = []
    for source in ("level", "shared"):
        x = f"self.{source}(t)"
        lines += [f"def {name}_{source}(self, t: int) -> float: return math.{name}({x})" for name in _ONE]
        lines += [
            f"def {name}_{source}(self, t: int) -> float: return math.{name}({x}, 1.7) + math.{name}(2, {x})"
            for name in _TWO
        ]
        lines += [
            f"def {name}_{source}(self, t: int) -> int: return math.{name}({x} * 9 - 4) + math.{name}(t - 2)"
            for name in ("floor", "ceil", "trunc")
        ]
        lines += [
            f"def {name}_{source}(self, t: int) -> bool: return math.{name}({x}) or math.{name}(math.inf * t)"
            for name in ("isnan", "isinf", "isfinite")
        ]
        lines.append(
            f"def log_base_{source}(self, t: int) -> float: return math.log({x}, 2) * math.pi + math.log(8, 2)"
        )
    calls = " + ".join([*(f"math.{name}(0.4)" for name in _ONE), *(f"math.{name}(0.4, 0.3)" for name in _TWO)])
    lines += ["@property", f"def prepared(self) -> float: return {calls} + math.floor(3.7)"]
    return [*lines, "def reads_prepared(self, t: int) -> float: return self.prepared * t"]


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_every_function_matches_python(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, _every_function())
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    contracts = [scenarios(model_cls, 5, months=10)]
    rtol = None if check and sys.platform != "win32" else RUN_RTOL
    for prepared in (False, True):
        assert_same_values(compiled, contracts, rtol=rtol, prepared=prepared)


@pytest.mark.parametrize(
    ("call", "error"),
    [
        ("math.sqrt(-1.0 * t)", ValueError),
        ("math.log(0.0 * t)", ValueError),
        ("math.log1p(-1.0 - t)", ValueError),
        ("math.acos(2.0 + t)", ValueError),
        ("math.sin(math.inf * (t + 1))", ValueError),
        ("math.fmod(1.0 + t, 0.0)", ValueError),
        ("math.pow(0.0 * t, -1)", ValueError),
        ("math.pow(-1.5 - t, 0.5)", ValueError),
        ("math.pow(10.0 + t, 400)", OverflowError),
        ("math.exp(710.0 + t)", OverflowError),
        ("math.expm1(711.0 + t)", OverflowError),
        ("math.sinh(-712.0 - t)", OverflowError),
        ("math.floor(math.inf * (t + 1))", OverflowError),
        ("math.ceil(math.nan * t)", ValueError),
    ],
)
def test_an_argument_outside_the_domain_fails_like_python(
    call: str, error: type[Exception], tmp_path: Path, build_dir
) -> None:
    model_cls = _model(tmp_path, [f"def value(self, t: int) -> float: return {call}"])
    with pytest.raises(error):
        eval(call, {"math": math, "t": 1})
    lines, _compared = differences(Compiled(model_cls, build_dir, lanes=4), scenarios(model_cls, 2))
    assert not lines


#: 아래 프로그램이 부른 함수의 결과를 모은 FNV-1a 지문입니다. 어느 운영체제와 CPU 에서 빌드해도 같습니다.
_DIGEST = "d035986c28d0f2c4"

_PROGRAM = r"""
#include <stdio.h>
#include <string.h>
#include "uju_libm.h"

static uint64_t s = 88172645463325252ULL;
static uint64_t rnd(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
static double unif(double a, double b) { return a + (b - a) * ((rnd() >> 11) * 0x1p-53); }
static uint64_t digest = 14695981039346656037ULL;

/* 두 실수 사이에 있는 실수의 수입니다. 0 의 부호와 NaN 이 다르면 아주 큰 수입니다. */
static double apart(double a, double b)
{
    if (a != a || b != b) return a != a && b != b ? 0 : 1e300;
    if (a == 0 && b == 0) return signbit(a) == signbit(b) ? 0 : 1e300;
    int64_t i, j;
    memcpy(&i, &a, 8);
    memcpy(&j, &b, 8);
    if (i < 0) i = INT64_MIN - i;
    if (j < 0) j = INT64_MIN - j;
    return fabs((double)(i - j));
}

static double worst;
static void compare(double own, double libm)
{
    uint64_t bits;
    memcpy(&bits, &own, 8);
    if (own != own) bits = 0x7ff8000000000000ULL;
    digest = (digest ^ bits) * 1099511628211ULL;
    double found = apart(own, libm);
    if (found > worst) worst = found;
}

static const double special[] = {0.0, -0.0, 1.0, -1.0, INFINITY, -INFINITY, NAN, 5e-324, -1e-310, 1e308, 0.5, -0.5,
                                 0.84375, 1.25, 6, 28, -28, 3.141592653589793, 1.5707963267948966, 1e22, 710, -710, 711};
#define COUNT (int)(sizeof(special) / sizeof(special[0]))

#define CHECK(name, low, high)                                                                                         \
    worst = 0;                                                                                                         \
    for (int k = 0; k < COUNT; k++) compare(uju_##name(special[k]), name(special[k]));                                 \
    for (int k = 0; k < 200000; k++) {                                                                                 \
        double x = k & 1 ? unif(low, high) : copysign(uju_exp(unif(-40, 3)), unif(-1, 1));                             \
        compare(uju_##name(x), name(x));                                                                               \
    }                                                                                                                  \
    printf("%s %g\n", #name, worst);

int main(void)
{
    CHECK(sin, -1e8, 1e8)
    CHECK(cos, -1e8, 1e8)
    CHECK(tan, -1e8, 1e8)
    CHECK(asin, -1, 1)
    CHECK(acos, -1, 1)
    CHECK(atan, -10, 10)
    CHECK(sinh, -712, 712)
    CHECK(cosh, -712, 712)
    CHECK(tanh, -3, 3)
    CHECK(expm1, -60, 712)
    CHECK(log1p, -1, 5)
    CHECK(log2, 0, 1e6)
    CHECK(log10, 0, 1e6)
    CHECK(erf, -7, 7)
    CHECK(erfc, -7, 27)
    worst = 0;
    for (int i = 0; i < COUNT; i++)
        for (int j = 0; j < COUNT; j++) compare(uju_atan2(special[i], special[j]), atan2(special[i], special[j]));
    for (int k = 0; k < 200000; k++) {
        double y = unif(-5, 5), x = unif(-5, 5);
        compare(uju_atan2(y, x), atan2(y, x));
    }
    printf("atan2 %g\n", worst);
    printf("digest %016llx\n", (unsigned long long)digest);
    return 0;
}
"""

#: glibc 의 값과 다를 수 있는 가장 큰 거리입니다. 단위는 이웃한 두 실수의 간격(ulp)입니다. 적지 않은 함수는 1 입니다.
_APART = {"erfc": 4, "tanh": 3, "sinh": 2, "cosh": 2, "log10": 2}


@pytest.mark.skipif(sys.platform == "win32", reason="The program is built for POSIX")
def test_the_bundled_functions_give_fixed_values_close_to_glibc(tmp_path: Path) -> None:
    source, program = tmp_path / "libm_check.c", tmp_path / "libm_check"
    source.write_text(_PROGRAM, encoding="utf-8")
    target = host_target()
    options = ["-fno-builtin", f"-march={target.cpu}", "-target", target.triple, f"-I{RUNTIME_DIR}"]
    build = [*zig_command(), *FLAGS, *options, "-o", str(program), str(source), "-lm"]
    subprocess.run(build, check=True, capture_output=True, text=True)
    output = subprocess.run([str(program)], check=True, capture_output=True, text=True).stdout
    found = dict(line.split() for line in output.splitlines())
    assert found.pop("digest") == _DIGEST
    if sys.platform == "linux" and os.confstr("CS_GNU_LIBC_VERSION") == "glibc 2.39":
        assert {name: far for name, far in found.items() if float(far) > _APART.get(name, 1)} == {}
