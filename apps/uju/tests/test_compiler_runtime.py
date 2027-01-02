"""C 런타임의 `pow`, `exp`, `log`(`uju/compiler/runtime/uju_pow.h`)가 정해진 값을 내는지 확인합니다.

이 함수들은 glibc 2.39 에서 FMA 를 쓰지 않을 때의 값과 비트까지 같습니다. glibc 의 버전이 다르면 구현도 다르므로, 결과를
모두 모은 지문을 :data:`_DIGEST` 와 비교합니다. glibc 2.39 에서는 glibc 의 값과도 비교합니다. 벡터 함수(`uju_vpow_f`)는
레인마다 스칼라 함수와 비트까지 같아야 합니다.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from uju.compiler.toolchain import FLAGS, RUNTIME_DIR, host_target, zig_command

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="The program is built for POSIX")

#: 아래 프로그램이 부른 `uju_exp`, `uju_log`, `uju_pow` 의 결과를 모은 FNV-1a 지문입니다. 모든 결과가 glibc 2.39 와 같을
#: 때 얻었습니다.
_DIGEST = "65af66c4f01e1f88"

_PROGRAM = r"""
#define UJU_W 8
#include <stdio.h>
#include "uju_rt.h"

static uint64_t s = 88172645463325252ULL;
static uint64_t rnd(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
static double unif(double a, double b) { return a + (b - a) * ((rnd() >> 11) * 0x1p-53); }
static int same(double a, double b) { return memcmp(&a, &b, 8) == 0 || (a != a && b != b); }
static uint64_t digest = 14695981039346656037ULL;
static double mix(double v) {
    uint64_t b;
    memcpy(&b, &v, 8);
    if (v != v) b = 0x7ff8000000000000ULL;
    digest = (digest ^ b) * 1099511628211ULL;
    return v;
}

int main(void)
{
    long bad_pow = 0, bad_exp = 0, bad_log = 0, bad_lane = 0;
    static const double special[] = {0.0, -0.0, 1.0, -1.0, INFINITY, -INFINITY, NAN, 1e-310, -1e-310, 1e308,
                                     709.78, -745.2, -708.5, 710.0, 0.9999, 1.0001, 5e-324, 2.0, 0.5, -2.5};
    const int n_special = sizeof(special) / sizeof(special[0]);
    for (int i = 0; i < n_special; i++) {
        bad_exp += !same(mix(uju_exp(special[i])), exp(special[i]));
        bad_log += !same(mix(uju_log(special[i])), log(special[i]));
        for (int j = 0; j < n_special; j++)
            bad_pow += !same(mix(uju_pow(special[i], special[j])), pow(special[i], special[j]));
    }
    for (int k = 0; k < 200000; k++) {
        int kind = k % 4;
        double x = kind == 0 ? unif(-750, 750) : kind == 1 ? unif(-1, 1) : kind == 2 ? unif(-1e-5, 1e-5)
                                                                                  : uju_exp(unif(-740, 709));
        bad_exp += !same(mix(uju_exp(x)), exp(x));
        double y = kind == 0 ? fabs(x) : kind == 1 ? 1 + x * 0.1 : kind == 2 ? 1 + x : x;
        bad_log += !same(mix(uju_log(y)), log(y));
        double base = kind == 3 ? unif(-3, 3) : unif(0, 2), power = kind == 0 ? unif(-400, 400) : unif(-30, 30);
        if (kind == 2) power = (double)(int64_t)power;
        bad_pow += !same(mix(uju_pow(base, power)), pow(base, power));
    }
    for (int k = 0; k < 20000; k++) {
        uju_vf xs, ys;
        UJU_LANES(l)
        {
            xs[l] = (k + l) % 5 == 0 ? special[(k + l) % n_special] : unif(0, 3);
            ys[l] = (k * 7 + l) % 9 == 0 ? special[(k * 3 + l) % n_special] : unif(-60, 60);
        }
        uju_vf r = uju_vpow_f(xs, ys);
        UJU_LANES(l) bad_lane += !same(r[l], uju_pow(xs[l], ys[l]));
    }
    printf("%ld %ld %ld %ld %016llx\n", bad_pow, bad_exp, bad_log, bad_lane, (unsigned long long)digest);
    return 0;
}
"""


def test_runtime_math_is_glibc_without_fma_and_lanes_match_scalars(tmp_path) -> None:
    source = tmp_path / "math_check.c"
    source.write_text(_PROGRAM, encoding="utf-8")
    program = tmp_path / "math_check"
    # `-fno-builtin` 이 없으면 인자가 상수인 호출을 컴파일러가 계산해, glibc 의 값과 비교하지 못합니다.
    target = host_target()
    build = [
        *zig_command(),
        *FLAGS,
        "-fno-builtin",
        f"-march={target.cpu}",
        "-target",
        target.triple,
        f"-I{RUNTIME_DIR}",
    ]
    subprocess.run([*build, "-o", str(program), str(source), "-lm"], check=True, capture_output=True, text=True)
    # glibc 는 FMA 가 있는 CPU 에서 FMA 를 쓰는 함수를 고릅니다.
    env = dict(os.environ, GLIBC_TUNABLES="glibc.cpu.hwcaps=-AVX2,-FMA,-AVX512F")
    result = subprocess.run([str(program)], check=True, capture_output=True, text=True, env=env)
    *counts, digest = result.stdout.split()
    bad_pow, bad_exp, bad_log, bad_lane = (int(part) for part in counts)
    assert bad_lane == 0
    assert digest == _DIGEST
    if sys.platform == "linux" and os.confstr("CS_GNU_LIBC_VERSION") == "glibc 2.39":
        assert (bad_pow, bad_exp, bad_log) == (0, 0, 0)
