"""Probability functions and random numbers for model definitions.

The functions take and return numbers. Inside a definition they are compiled together with the model, so every scenario
is computed at once. Outside a model they are ordinary Python functions.
"""

from __future__ import annotations

import math
import operator

_DENSITY_AT_ZERO = 0.3989422804014327  # 1 / sqrt(2 * pi)
_ROOT_HALF = 0.7071067811865476  # 1 / sqrt(2)


# =============================================================================
# 정규분포
# =============================================================================


def normal_pdf(x: float) -> float:
    """Density of the standard normal distribution at `x`."""
    return _DENSITY_AT_ZERO * math.exp(-0.5 * x * x)


def normal_cdf(x: float) -> float:
    """Probability that a standard normal variable is `x` or less.

    Small probabilities keep their relative accuracy, so write an upper tail as `normal_cdf(-x)`, not `1 - normal_cdf(x)`.
    """
    return 0.5 * math.erfc(-x * _ROOT_HALF)


def normal_inverse(probability: float) -> float:
    """The `x` for which `normal_cdf(x)` is `probability`. Fails unless `0 < probability < 1`."""
    # Wichura 의 알고리즘 AS 241(PPND16)입니다. 상대 오차는 1e-16 쯤입니다.
    if not 0.0 < probability < 1.0:
        raise RuntimeError(f"normal_inverse needs a probability between 0 and 1, not {probability}")
    centered = probability - 0.5
    if abs(centered) <= 0.425:
        r = 0.180625 - centered * centered
        above = 2.5090809287301226727e3
        above = above * r + 3.3430575583588128105e4
        above = above * r + 6.7265770927008700853e4
        above = above * r + 4.5921953931549871457e4
        above = above * r + 1.3731693765509461125e4
        above = above * r + 1.9715909503065514427e3
        above = above * r + 1.3314166789178437745e2
        above = above * r + 3.3871328727963666080e0
        below = 5.2264952788528545610e3
        below = below * r + 2.8729085735721942674e4
        below = below * r + 3.9307895800092710610e4
        below = below * r + 2.1213794301586595867e4
        below = below * r + 5.3941960214247511077e3
        below = below * r + 6.8718700749205790830e2
        below = below * r + 4.2313330701600911252e1
        below = below * r + 1.0
        return centered * above / below
    r = math.sqrt(-math.log(min(probability, 1.0 - probability)))
    if r <= 5.0:
        r -= 1.6
        above = 7.74545014278341407640e-4
        above = above * r + 2.27238449892691845833e-2
        above = above * r + 2.41780725177450611770e-1
        above = above * r + 1.27045825245236838258e0
        above = above * r + 3.64784832476320460504e0
        above = above * r + 5.76949722146069140550e0
        above = above * r + 4.63033784615654529590e0
        above = above * r + 1.42343711074968357734e0
        below = 1.05075007164441684324e-9
        below = below * r + 5.47593808499534494600e-4
        below = below * r + 1.51986665636164571966e-2
        below = below * r + 1.48103976427480074590e-1
        below = below * r + 6.89767334985100004550e-1
        below = below * r + 1.67638483018380384940e0
        below = below * r + 2.05319162663775882187e0
        below = below * r + 1.0
    else:
        r -= 5.0
        above = 2.01033439929228813265e-7
        above = above * r + 2.71155556874348757815e-5
        above = above * r + 1.24266094738807843860e-3
        above = above * r + 2.65321895265761230930e-2
        above = above * r + 2.96560571828504891230e-1
        above = above * r + 1.78482653991729133580e0
        above = above * r + 5.46378491116411436990e0
        above = above * r + 6.65790464350110377720e0
        below = 2.04426310338993978564e-15
        below = below * r + 1.42151175831644588870e-7
        below = below * r + 1.84631831751005468180e-5
        below = below * r + 7.86869131145613259100e-4
        below = below * r + 1.48753612908506148525e-2
        below = below * r + 1.36929880922735805310e-1
        below = below * r + 5.99832206555887937690e-1
        below = below * r + 1.0
    return above / below if centered > 0.0 else -above / below


# =============================================================================
# 난수
# =============================================================================


def random_uniform(seed: int, i: int, j: int = 0, k: int = 0) -> float:
    """A random number between 0 and 1, both excluded, that is fixed by `seed`, `i`, `j` and `k`.

    There is no hidden state: the same four integers give the same number on every machine and in any order. Use them to
    say which number is meant, for example `random_uniform(SEED, self.scenario_id, t)`.
    """
    # Philox4x64-10 입니다(Salmon 외, "Parallel random numbers: as easy as 1, 2, 3", 2011). 카운터가 (i, j, k, 0),
    # 키가 (seed, 0) 이고 첫 워드를 씁니다. C 의 구현은 `compiler/runtime/uju_random.h` 입니다.
    a, b, c, d = (operator.index(word) & _WORD for word in (i, j, k, 0))
    key, other_key = operator.index(seed) & _WORD, 0
    for _ in range(10):
        first, second = 0xD2E7470EE14C6C93 * a, 0xCA5A826395121157 * c
        a, b, c, d = (second >> 64) ^ b ^ key, second & _WORD, (first >> 64) ^ d ^ other_key, first & _WORD
        key, other_key = (key + 0x9E3779B97F4A7C15) & _WORD, (other_key + 0xBB67AE8584CAA73B) & _WORD
    return ((a >> 12) + 0.5) * 2.0**-52


_WORD = 0xFFFFFFFFFFFFFFFF


def random_normal(seed: int, i: int, j: int = 0, k: int = 0) -> float:
    """A standard normal random number that is fixed by `seed`, `i`, `j` and `k`, like `random_uniform`.

    It is `normal_inverse` of that number, so its last bit can differ where the logarithm does (between the engine and
    Python, for example); `random_uniform` itself is the same everywhere.
    """
    return normal_inverse(random_uniform(seed, i, j, k))
