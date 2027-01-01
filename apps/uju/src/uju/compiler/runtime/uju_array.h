/* 배열을 계산하는 numpy 함수입니다(`uju.compiler.kernel.arrayfunctions`). 커널만 씁니다.
 *
 * 이름이 `uju_np_` 로 시작하는 함수는 스칼라를, `uju_vnp_` 로 시작하는 함수는 레인을 계산합니다. numpy 처럼 실패하지
 * 않고, 정의되지 않은 값은 NaN 입니다. */
#pragma once
#include "uju_rt.h"

/* ---- 원소마다의 함수 --------------------------------------------------------------------------------------------- */

#define UJU_NP1(name, function)                                                                                        \
    UJU_INLINE double uju_np_##name(double x) { return function(x); }                                                  \
    UJU_INLINE uju_vf uju_vnp_##name(uju_vf x)                                                                         \
    {                                                                                                                  \
        uju_vf r;                                                                                                      \
        UJU_LANES(l) r[l] = function(x[l]);                                                                            \
        return r;                                                                                                      \
    }

UJU_NP1(sqrt, sqrt)
UJU_NP1(exp, UJU_LIBM(exp))
UJU_NP1(expm1, UJU_LIBM(expm1))
UJU_NP1(log, UJU_LIBM(log))
UJU_NP1(log1p, UJU_LIBM(log1p))
UJU_NP1(log2, UJU_LIBM(log2))
UJU_NP1(log10, UJU_LIBM(log10))
UJU_NP1(sin, UJU_LIBM(sin))
UJU_NP1(cos, UJU_LIBM(cos))
UJU_NP1(tan, UJU_LIBM(tan))
UJU_NP1(arcsin, UJU_LIBM(asin))
UJU_NP1(arccos, UJU_LIBM(acos))
UJU_NP1(arctan, UJU_LIBM(atan))
UJU_NP1(sinh, UJU_LIBM(sinh))
UJU_NP1(cosh, UJU_LIBM(cosh))
UJU_NP1(tanh, UJU_LIBM(tanh))
UJU_NP1(rint, rint)

UJU_INLINE double uju_np_arctan2(double y, double x) { return UJU_LIBM(atan2)(y, x); }
UJU_EACH_LANE(np_arctan2)

/* 한쪽이라도 NaN 이면 NaN 입니다. */
UJU_INLINE double uju_np_minimum(double a, double b)
{
    if (a != a) return a;
    if (b != b) return b;
    return a <= b ? a : b;
}
UJU_EACH_LANE(np_minimum)

/* 0 이면 부호와 관계없이 0 이고, NaN 이면 NaN 입니다. */
UJU_INLINE double uju_np_sign_f(double x) { return x > 0 ? 1.0 : x < 0 ? -1.0 : x == 0 ? 0.0 : x; }
UJU_INLINE int64_t uju_np_sign_i(int64_t x) { return (x > 0) - (x < 0); }
UJU_INLINE uju_vf uju_vnp_sign_f(uju_vf x)
{
    uju_vf r;
    UJU_LANES(l) r[l] = uju_np_sign_f(x[l]);
    return r;
}
UJU_INLINE uju_vi uju_vnp_sign_i(uju_vi x) { return (uju_vi)(x < 0) - (uju_vi)(x > 0); }

/* 배열의 정수 나눗셈입니다. 0 으로 나누면 0 입니다. */
UJU_INLINE int64_t uju_np_floordiv(int64_t a, int64_t b)
{
    if (b == 0) return 0;
    int64_t q = a / b;
    return a % b != 0 && (a < 0) != (b < 0) ? q - 1 : q;
}
UJU_INLINE int64_t uju_np_mod(int64_t a, int64_t b)
{
    if (b == 0) return 0;
    int64_t r = a % b;
    return r != 0 && (r < 0) != (b < 0) ? r + b : r;
}
UJU_INLINE uju_vi uju_vnp_floordiv(uju_vi a, uju_vi b)
{
    uju_vi r;
    UJU_LANES(l) r[l] = uju_np_floordiv(a[l], b[l]);
    return r;
}
UJU_INLINE uju_vi uju_vnp_mod(uju_vi a, uju_vi b)
{
    uju_vi r;
    UJU_LANES(l) r[l] = uju_np_mod(a[l], b[l]);
    return r;
}

/* ---- 합 ---------------------------------------------------------------------------------------------------------- */

/* 메모리에 붙어 있는 실수 `n` 개의 합입니다. numpy 는 반올림 오차를 줄이려고 둘로 나누어 더하고, 128개 이하이면 여덟
 * 자리에 나누어 더합니다. 순서가 같아야 값도 같습니다. */
#define UJU_PAIRWISE_SUM(name, V)                                                                                      \
    static V name(const V *a, int64_t n)                                                                               \
    {                                                                                                                  \
        if (n < 8) {                                                                                                   \
            V r = (V){0} - 0.0;                                                                                        \
            for (int64_t k = 0; k < n; k++) r += a[k];                                                                 \
            return r;                                                                                                  \
        }                                                                                                              \
        if (n > 128) {                                                                                                 \
            int64_t half = n / 2;                                                                                      \
            half -= half % 8;                                                                                          \
            return name(a, half) + name(a + half, n - half);                                                           \
        }                                                                                                              \
        V r[8];                                                                                                        \
        int64_t k = 8;                                                                                                 \
        for (int j = 0; j < 8; j++) r[j] = a[j];                                                                       \
        for (; k < n - n % 8; k += 8) {                                                                                \
            for (int j = 0; j < 8; j++) r[j] += a[k + j];                                                              \
        }                                                                                                              \
        V sum = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));                                     \
        for (; k < n; k++) sum += a[k];                                                                                \
        return sum;                                                                                                    \
    }
UJU_PAIRWISE_SUM(uju_pairwise_f, double)
UJU_PAIRWISE_SUM(uju_vpairwise_f, uju_vf)

UJU_INLINE double uju_np_sum(const double *a, int64_t n) { return 0.0 + uju_pairwise_f(a, n); }
UJU_INLINE uju_vf uju_vnp_sum(const uju_vf *a, int64_t n) { return 0.0 + uju_vpairwise_f(a, n); }

/* ---- 찾기 -------------------------------------------------------------------------------------------------------- */

/* 정렬된 실수 `n` 개에서 `x` 를 넣을 위치입니다. 이웃한 원소는 `stride` 만큼 떨어져 있습니다. `after` 이면 같은 값의
 * 뒤이고, 아니면 앞입니다. NaN 은 가장 큰 수로 봅니다. */
UJU_INLINE int64_t uju_np_searchsorted(const double *a, int64_t n, int64_t stride, double x, int after)
{
    int64_t low = 0, high = n;
    while (low < high) {
        int64_t middle = low + (high - low) / 2;
        double value = a[middle * stride];
        int before = after ? !(x < value || (value != value && x == x)) : value < x || (x != x && value == value);
        if (before) low = middle + 1;
        else high = middle;
    }
    return low;
}

/* 점 `(xp[k], fp[k])` 를 이은 직선에서 `x` 의 값입니다. 점의 밖이면 끝점의 값입니다. */
UJU_INLINE double uju_np_interp(const double *xp, int64_t xs, const double *fp, int64_t fs, int64_t n, double x)
{
    if (x != x) return x;
    int64_t j = uju_np_searchsorted(xp, n, xs, x, 1) - 1;
    if (j < 0) return fp[0];
    if (j >= n - 1) return fp[(n - 1) * fs];
    double x0 = xp[j * xs], x1 = xp[(j + 1) * xs], f0 = fp[j * fs], f1 = fp[(j + 1) * fs];
    if (x0 == x) return f0;
    double slope = (f1 - f0) / (x1 - x0);
    double r = slope * (x - x0) + f0;
    if (r != r) {
        r = slope * (x - x1) + f1;
        if (r != r && f0 == f1) r = f0;
    }
    return r;
}
