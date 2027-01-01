/* 준비 프로그램의 수 연산입니다(`uju.compiler.prep.numbers`).
 *
 * 해석기의 값에는 파이썬의 수와 numpy 스칼라가 섞여 있습니다. 둘의 결과가 다른 경우는 모두 해석기에 넘깁니다. 정수
 * 오버플로, 0 으로 나누기, 음수의 거듭제곱, 2^53 을 넘는 정수의 실수 변환이 그렇습니다.
 */
#pragma once

/* 파이썬이 쓰는 라이브러리의 함수입니다. 호스트가 `uju_prep_init` 으로 넘깁니다. 순서는
 * `uju.compiler.prep.library.MATH_FUNCTIONS` 와 같습니다. */
static struct uju_host_math {
    double (*pow)(double, double);
    double (*fmod)(double, double);
    double (*atan2)(double, double);
    double (*exp)(double);
    double (*expm1)(double);
    double (*log)(double);
    double (*log1p)(double);
    double (*log2)(double);
    double (*log10)(double);
    double (*sin)(double);
    double (*cos)(double);
    double (*tan)(double);
    double (*asin)(double);
    double (*acos)(double);
    double (*atan)(double);
    double (*sinh)(double);
    double (*cosh)(double);
    double (*tanh)(double);
    double (*erf)(double);
    double (*erfc)(double);
} uju_host;

/* `base ** power` 를 `out` 에 쓰는 호스트의 함수입니다. numpy 로 계산합니다. `whole` 이면 지수는 파이썬 정수입니다.
 * 실패하면 0 이 아닌 값을 반환합니다. */
static int64_t (*uju_host_vector_pow)(const double *base, int64_t n, double power, int64_t whole, double *out);

/* ---- 정수 -------------------------------------------------------------------------------------------------------- */

UJU_INLINE int64_t uju_p_add(uju_ctx *ctx, int64_t a, int64_t b)
{
    int64_t r;
    if (__builtin_add_overflow(a, b, &r)) UJU_FALLBACK(ctx);
    return r;
}

UJU_INLINE int64_t uju_p_sub(uju_ctx *ctx, int64_t a, int64_t b)
{
    int64_t r;
    if (__builtin_sub_overflow(a, b, &r)) UJU_FALLBACK(ctx);
    return r;
}

UJU_INLINE int64_t uju_p_mul(uju_ctx *ctx, int64_t a, int64_t b)
{
    int64_t r;
    if (__builtin_mul_overflow(a, b, &r)) UJU_FALLBACK(ctx);
    return r;
}

UJU_INLINE int64_t uju_p_neg_i(uju_ctx *ctx, int64_t a) { return uju_p_sub(ctx, 0, a); }
UJU_INLINE int64_t uju_p_abs(uju_ctx *ctx, int64_t a) { return a < 0 ? uju_p_neg_i(ctx, a) : a; }

UJU_INLINE int64_t uju_p_floordiv_i(uju_ctx *ctx, int64_t a, int64_t b)
{
    if (b == 0 || (a == INT64_MIN && b == -1)) UJU_FALLBACK(ctx);
    return uju_floordiv_i(ctx, a, b, 0, -1);
}

UJU_INLINE int64_t uju_p_mod_i(uju_ctx *ctx, int64_t a, int64_t b)
{
    if (b == 0 || (a == INT64_MIN && b == -1)) UJU_FALLBACK(ctx);
    return uju_mod_i(ctx, a, b, 0, -1);
}

UJU_INLINE int64_t uju_p_pow_i(uju_ctx *ctx, int64_t a, int64_t b)
{
    if (b < 0) UJU_FALLBACK(ctx);
    int64_t result = 1, base = a;
    while (b > 0) {
        if (b & 1) result = uju_p_mul(ctx, result, base);
        b >>= 1;
        if (b > 0) base = uju_p_mul(ctx, base, base);
    }
    return result;
}

UJU_INLINE double uju_p_int_to_f(uju_ctx *ctx, int64_t x)
{
    const int64_t exact = (int64_t)UJU_EXACT;
    if (x > exact || x < -exact) UJU_FALLBACK(ctx);
    return (double)x;
}

/* ---- 실수 -------------------------------------------------------------------------------------------------------- */

UJU_INLINE double uju_p_div_f(uju_ctx *ctx, double a, double b)
{
    if (b == 0.0) UJU_FALLBACK(ctx);
    return a / b;
}

UJU_INLINE double uju_p_floordiv_f(uju_ctx *ctx, double a, double b)
{
    if (b == 0.0) UJU_FALLBACK(ctx);
    return uju_floordiv_f(a, b);
}

UJU_INLINE double uju_p_mod_f(uju_ctx *ctx, double a, double b)
{
    if (b == 0.0) UJU_FALLBACK(ctx);
    return uju_mod_f(a, b);
}

/* 파이썬의 `float.__pow__` 와 numpy 가 모두 라이브러리의 `pow` 를 그대로 부르는 경우만 계산합니다. */
UJU_INLINE double uju_p_pow_f(uju_ctx *ctx, double x, double y)
{
    if (!isfinite(x) || !isfinite(y) || x < 0.0 || (x == 0.0 && y < 0.0)) UJU_FALLBACK(ctx);
    double r = uju_host.pow(x, y);
    if (!isfinite(r)) UJU_FALLBACK(ctx);
    return r;
}

/* 파이썬 `math` 의 함수입니다. 파이썬이 실패하는 인자는 해석기에 넘깁니다. */
UJU_INLINE double uju_p_math_result(uju_ctx *ctx, double r, int any_nan)
{
    if (isinf(r) || (isnan(r) && !any_nan)) UJU_FALLBACK(ctx);
    return r;
}

#define UJU_P_MATH1(name, function)                                                                                    \
    UJU_INLINE double uju_p_math_##name(uju_ctx *ctx, double x)                                                        \
    {                                                                                                                  \
        return uju_p_math_result(ctx, function(x), isnan(x));                                                          \
    }
#define UJU_P_MATH2(name, function)                                                                                    \
    UJU_INLINE double uju_p_math_##name(uju_ctx *ctx, double x, double y)                                              \
    {                                                                                                                  \
        return uju_p_math_result(ctx, function(x, y), isnan(x) || isnan(y));                                           \
    }

UJU_P_MATH1(sqrt, sqrt)
UJU_P_MATH1(fabs, fabs)
UJU_P_MATH2(copysign, copysign)
UJU_P_MATH2(pow, uju_host.pow)
UJU_P_MATH2(fmod, uju_host.fmod)
UJU_P_MATH2(atan2, uju_host.atan2)
UJU_P_MATH1(exp, uju_host.exp)
UJU_P_MATH1(expm1, uju_host.expm1)
UJU_P_MATH1(log, uju_host.log)
UJU_P_MATH1(log1p, uju_host.log1p)
UJU_P_MATH1(log2, uju_host.log2)
UJU_P_MATH1(log10, uju_host.log10)
UJU_P_MATH1(sin, uju_host.sin)
UJU_P_MATH1(cos, uju_host.cos)
UJU_P_MATH1(tan, uju_host.tan)
UJU_P_MATH1(asin, uju_host.asin)
UJU_P_MATH1(acos, uju_host.acos)
UJU_P_MATH1(atan, uju_host.atan)
UJU_P_MATH1(sinh, uju_host.sinh)
UJU_P_MATH1(cosh, uju_host.cosh)
UJU_P_MATH1(tanh, uju_host.tanh)
UJU_P_MATH1(erf, uju_host.erf)
UJU_P_MATH1(erfc, uju_host.erfc)

/* `np.maximum(a, b)` 입니다. 부호가 다른 두 0 가운데 어느 쪽인지는 numpy 가 쓰는 SIMD 명령에 따라 다릅니다. */
UJU_INLINE double uju_p_np_maximum(uju_ctx *ctx, double a, double b)
{
    if (a == 0.0 && b == 0.0 && signbit(a) != signbit(b)) UJU_FALLBACK(ctx);
    return uju_np_maximum(a, b);
}

/* 벡터의 거듭제곱입니다. numpy 의 벡터 연산은 라이브러리의 `pow` 와 값이 다를 수 있어 호스트가 계산합니다. */
static void uju_p_vector_pow(uju_ctx *ctx, const double *base, int64_t n, double power, int64_t whole, double *out)
{
    if (uju_host_vector_pow(base, n, power, whole, out)) UJU_FALLBACK(ctx);
}

/* ---- 정수일 수도 있는 실수 --------------------------------------------------------------------------------------- */

/* C 에서는 실수이지만 해석기에서는 정수일 수 있는 값의 연산입니다. 정수로 계산해도 같은 값인 경우만 계산합니다. */

/* 두 값 a 와 b 로 계산한 결과 r 입니다. */
UJU_INLINE double uju_p_whole(uju_ctx *ctx, double a, double b, double r)
{
    if (a == floor(a) && b == floor(b)) {
        int exact = fabs(a) < UJU_EXACT && fabs(b) < UJU_EXACT && fabs(r) < UJU_EXACT;
        /* 정수에는 -0 이 없습니다. */
        if (!exact || (r == 0.0 && signbit(r))) UJU_FALLBACK(ctx);
    }
    return r;
}

UJU_INLINE double uju_p_neg_f(uju_ctx *ctx, double a)
{
    if (a == 0.0) UJU_FALLBACK(ctx);
    return -a;
}

UJU_INLINE double uju_p_whole_pow(uju_ctx *ctx, double x, double y)
{
    double r = uju_p_pow_f(ctx, x, y);
    if (x == floor(x) && y == floor(y)) {
        if (fabs(x) >= UJU_EXACT || fabs(y) >= UJU_EXACT) UJU_FALLBACK(ctx);
        if (r != uju_p_int_to_f(ctx, uju_p_pow_i(ctx, (int64_t)x, (int64_t)y))) UJU_FALLBACK(ctx);
    }
    return r;
}

/* ---- 정수로 바꾸기 ----------------------------------------------------------------------------------------------- */

/* `np.int64(x)` 입니다. 반환값이나 Record 의 정수 필드에 쓰는 값을 바꿉니다. */
UJU_INLINE int64_t uju_p_cast_f(uju_ctx *ctx, double x)
{
    if (!(x >= -0x1p63 && x < 0x1p63)) UJU_FALLBACK(ctx);
    return (int64_t)x;
}

/* 파이썬의 `int(x)` 입니다. 범위 밖의 값은 파이썬에서 큰 정수입니다. */
UJU_INLINE int64_t uju_p_int_f(uju_ctx *ctx, double x)
{
    if (x != x) UJU_FAIL(ctx, UJU_E_VALUE);
    if (isinf(x)) UJU_FAIL(ctx, UJU_E_OVERFLOW);
    return uju_p_cast_f(ctx, x);
}

/* `uju.exact_int(x)` 입니다. */
UJU_INLINE int64_t uju_p_exact_int_f(uju_ctx *ctx, double x)
{
    if (!(isfinite(x) && x == floor(x))) UJU_FAIL(ctx, UJU_E_VALUE);
    return uju_p_cast_f(ctx, x);
}

/* ---- 자릿수 반올림 ----------------------------------------------------------------------------------------------- */

/* `value` 에 곱할 배율 `10 ** digits` 입니다. `whole` 은 해석기의 값이 정수일 수 있는지입니다. 그러면 곱도 정수로
 * 계산하므로 2^53 안에서만 값이 같습니다. */
UJU_INLINE double uju_p_round_scale(uju_ctx *ctx, double value, int64_t digits, int whole)
{
    /* 배율이 int64 를 넘으면 numpy 스칼라와 파이썬 정수의 곱이 다릅니다. */
    if (digits > 18) UJU_FALLBACK(ctx);
    double scale = digits >= 0 ? uju_pow10[digits] : uju_host.pow(10.0, (double)digits);
    double scaled = fabs(value * scale);
    if (scale == 0.0 || !isfinite(scaled)) UJU_FALLBACK(ctx);
    if (whole && digits >= 0 && value == floor(value) && scaled >= UJU_EXACT) UJU_FALLBACK(ctx);
    return scale;
}

UJU_INLINE double uju_p_round_half_away(uju_ctx *ctx, double value, int64_t digits, int whole)
{
    double scale = uju_p_round_scale(ctx, value, digits, whole), scaled = value * scale;
    return copysign(floor(fabs(scaled) + 0.5), scaled) / scale;
}

UJU_INLINE double uju_p_round_away(uju_ctx *ctx, double value, int64_t digits, int whole)
{
    double scale = uju_p_round_scale(ctx, value, digits, whole), scaled = value * scale;
    return copysign(ceil(fabs(scaled)), scaled) / scale;
}

UJU_INLINE double uju_p_round_toward_zero(uju_ctx *ctx, double value, int64_t digits, int whole)
{
    double scale = uju_p_round_scale(ctx, value, digits, whole), scaled = value * scale;
    return copysign(floor(fabs(scaled)), scaled) / scale;
}

/* 벡터(`uju.compiler.prep.vectors`)의 원소를 읽는 곳이 범위 밖일 때 대신 읽는 0 입니다. */
static const double uju_vector_zero[1] = {0.0};

/* ---- 그 밖 ------------------------------------------------------------------------------------------------------- */

UJU_INLINE int64_t uju_p_wrap(uju_ctx *ctx, int64_t i, int64_t n) { return uju_wrap(ctx, i, n, 0, -1); }

/* 정수나 bool 배열을 `at` 으로 읽을 때 인덱스가 범위 밖인 경우입니다. 해석기의 값은 실수 0.0 입니다. */
UJU_INLINE int64_t uju_p_at_miss(uju_ctx *ctx)
{
    UJU_FALLBACK(ctx);
    return 0;
}

UJU_INLINE int uju_is_leap(int64_t year) { return year % 4 == 0 && (year % 100 != 0 || year % 400 == 0); }

/* `calendar.monthrange(year, month)[which]` 입니다. 0 은 첫날의 요일(월요일이 0)이고 1 은 그달의 날 수입니다. */
UJU_INLINE int64_t uju_p_monthrange(uju_ctx *ctx, int64_t year, int64_t month, int which)
{
    static const int64_t days[13] = {0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    static const int64_t before[13] = {0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334};
    if (month < 1 || month > 12) UJU_FALLBACK(ctx);
    if (which == 1) return days[month] + (month == 2 && uju_is_leap(year));
    /* 달력은 400년마다 같습니다. 파이썬처럼 1년부터 9999년 밖의 연도는 2000년대로 옮깁니다. */
    if (year < 1 || year > 9999) year = 2000 + ((year % 400) + 400) % 400;
    int64_t past = year - 1;
    int64_t new_year = past * 365 + past / 4 - past / 100 + past / 400;
    return (new_year + before[month] + (month > 2 && uju_is_leap(year))) % 7;
}
