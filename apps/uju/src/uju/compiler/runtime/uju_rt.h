/* 커널과 준비 프로그램이 쓰는 런타임입니다(`uju.compiler`).
 *
 * 커널은 이 파일을 include 하기 전에 벡터 하나에 담는 시나리오의 수 `UJU_W` 를 정합니다. 값은 두 가지입니다.
 *
 * - 스칼라: 실수는 `double` 이고 정수, bool, 문자 코드는 `int64_t` 입니다. 시나리오와 무관한 정의를 계산합니다.
 * - 레인: 시나리오 `UJU_W` 개의 값을 담은 벡터입니다. 실수는 `uju_vf`, 정수와 문자 코드는 `uju_vi` 입니다. bool 은 참인
 *   레인이 -1 인 마스크(`uju_vi`)입니다.
 *
 * 레인 하나의 값은 같은 시나리오를 스칼라로 계산한 값과 비트까지 같습니다. 레인마다 스칼라와 같은 IEEE 연산을 같은
 * 순서로 하기 때문입니다(`-ffp-contract=off`).
 *
 * 연산의 결과는 numpy 스칼라와 같습니다. 실수를 0 으로 나누면 무한이나 NaN 이고 `//` 와 `%` 는 내림 나눗셈입니다.
 * 정수를 0 으로 나누거나, NaN 과 무한을 정수로 바꾸거나, 배열 밖의 인덱스를 읽으면 실패합니다(`uju_raise`).
 *
 * 이름 끝의 `_f` 는 실수, `_i` 는 정수를 받는 함수입니다.
 */
#pragma once
#include <math.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "uju_libm.h"
#include "uju_random.h"
#include "uju_pow.h"

#ifndef UJU_W
#define UJU_W 1
#endif

/* macOS 의 `setjmp` 는 시그널 마스크까지 저장하느라 시스템 호출을 합니다. 밑줄로 시작하는 함수는 저장하지 않습니다. */
#ifdef __APPLE__
#define setjmp _setjmp
#define longjmp _longjmp
#endif

#ifdef _WIN32
#define UJU_EXPORT __declspec(dllexport)
#else
#define UJU_EXPORT __attribute__((visibility("default")))
#endif

#define UJU_INLINE static inline __attribute__((always_inline))

/* clang 에만 있는 속성입니다. */
#ifdef __clang__
#define UJU_NO_BUILTIN(name) __attribute__((no_builtin(name)))
#else
#define UJU_NO_BUILTIN(name)
#endif

/* ---- 실패 -------------------------------------------------------------------------------------------------------- */

/* 실패 코드입니다. `uju.compiler.failures.Failure` 와 같은 값입니다. */
enum {
    UJU_OK = 0,
    UJU_E_INDEX = 1,           /* IndexError: 배열 밖의 인덱스, 시간 축 밖의 시점, 표 밖의 시나리오 번호 */
    UJU_E_VALUE = 2,           /* ValueError: NaN 의 정수 변환, 표의 숫자가 아닌 값 */
    UJU_E_OVERFLOW = 3,        /* OverflowError: 무한이나 범위 밖의 정수 변환 */
    UJU_E_ZERO_DIVISION = 4,   /* ZeroDivisionError: 정수를 0 으로 나눔 */
    UJU_E_KEY = 5,             /* KeyError: 표에 없는 행이나 달 */
    UJU_E_FILE_NOT_FOUND = 6,  /* FileNotFoundError: 없는 표 */
    UJU_E_RUNTIME = 7,         /* RuntimeError: 모델의 raise */
    UJU_E_NOT_IMPLEMENTED = 8, /* NotImplementedError: 모델의 raise */
    UJU_E_LANE_MISMATCH = 9,   /* LaneMismatchError: 시나리오 수가 모자란 표 */
    UJU_E_TIME_ORDER = 10,     /* IndexError: 같은 루프가 아직 계산하지 않은 시점 */
    UJU_E_UNBOUND = 11,        /* UnboundLocalError: 대입하지 않은 지역 이름 */
    UJU_E_HOST = 12,           /* 호스트가 계산하지 못한 값. 호스트의 예외를 냅니다 */
    UJU_E_TRACE = 13,          /* 호스트 식의 값이 모자람. 컴파일러의 오류입니다 */
};

/* 실패 기록입니다. 이 값으로 파이썬 예외를 만듭니다(`uju.compiler.kernel.artifact`, `uju.compiler.prep.runner`). */
typedef struct uju_fail {
    int64_t code;
    int64_t site;     /* 실패한 곳의 번호 */
    int64_t t;
    int64_t scenario; /* 계약 상수이면 -1 */
    int64_t ints[2];  /* 실패의 종류마다 다른 정수. 인덱스 오류이면 인덱스와 배열의 길이입니다 */
} uju_fail;

/* 계약 하나를 계산하는 동안의 상태입니다. 실패하면 `jmp` 로 돌아갑니다. */
typedef struct uju_ctx {
    jmp_buf jmp;
    uju_fail *fail;
    int64_t t;
    const int64_t *scenarios;
} uju_ctx;

/* 실패를 기록하고 계산을 중단합니다. `lane` 은 실패한 레인이고, 레인이 없는 정의에서는 -1 입니다. */
static __attribute__((noinline, noreturn, cold)) void uju_raise(
    uju_ctx *ctx, int64_t code, int64_t site, int64_t lane, int64_t first, int64_t second)
{
    uju_fail *fail = ctx->fail;
    fail->code = code;
    fail->site = site;
    fail->t = ctx->t;
    fail->scenario = lane >= 0 && ctx->scenarios ? ctx->scenarios[lane] : -1;
    fail->ints[0] = first;
    fail->ints[1] = second;
    longjmp(ctx->jmp, 1);
}

/* ---- 0 으로 채우기와 복사 ---------------------------------------------------------------------------------------- */

/* 스칼라는 모두 8바이트라서 크기를 8바이트 단위로 받습니다.
 *
 * clang 은 이런 루프를 memset 과 memcpy 호출로 바꿉니다. zig 의 windows-gnu 대상에 있는 memset 은 한 바이트씩 채워서
 * 커널 시간의 대부분을 썼습니다. 그래서 바꾸지 않게 합니다. 함수가 다른 함수 안에 펼쳐지면 속성이 없어지므로 빌드 옵션
 * `-fno-builtin-memset` 도 함께 씁니다(`uju.compiler.toolchain.FLAGS`). */
UJU_NO_BUILTIN("memset") UJU_INLINE void uju_zero(void *dst, int64_t words)
{
    uint64_t *d = (uint64_t *)dst;
    for (int64_t k = 0; k < words; k++) d[k] = 0;
}

UJU_NO_BUILTIN("memcpy") UJU_INLINE void uju_copy(void *dst, const void *src, int64_t words)
{
    uint64_t *d = (uint64_t *)dst;
    const uint64_t *s = (const uint64_t *)src;
    for (int64_t k = 0; k < words; k++) d[k] = s[k];
}

/* 검사 모드는 정의를 부를 때마다 값을 저장할 곳을 NaN 이나 큰 정수로 덮습니다. 0 으로 채우지 않은 곳을 읽으면 값이
 * 해석기와 달라집니다. */
#ifdef UJU_CHECK
UJU_NO_BUILTIN("memset") UJU_INLINE void uju_poison(void *dst, int64_t words)
{
    uint64_t *d = (uint64_t *)dst;
    for (int64_t k = 0; k < words; k++) d[k] = UINT64_C(0x7FF4DEADBEEF0000) + (uint64_t)k;
}
#define UJU_POISON(dst, words) uju_poison((dst), (words))
#else
#define UJU_POISON(dst, words) ((void)0)
#endif

/* ---- 레인 -------------------------------------------------------------------------------------------------------- */

typedef double uju_vf __attribute__((vector_size(UJU_W * 8), aligned(8)));
typedef int64_t uju_vi __attribute__((vector_size(UJU_W * 8), aligned(8)));
typedef uint64_t uju_vu __attribute__((vector_size(UJU_W * 8), aligned(8)));

#define UJU_LANES(l) for (int l = 0; l < UJU_W; l++)

UJU_INLINE uju_vf uju_splat_f(double x)
{
    uju_vf v;
    UJU_LANES(l) v[l] = x;
    return v;
}

UJU_INLINE uju_vi uju_splat_i(int64_t x)
{
    uju_vi v;
    UJU_LANES(l) v[l] = x;
    return v;
}

/* 마스크가 참(-1)인 레인은 a, 거짓(0)인 레인은 b 입니다. */
UJU_INLINE uju_vf uju_sel_f(uju_vi m, uju_vf a, uju_vf b) { return (uju_vf)(((uju_vi)a & m) | ((uju_vi)b & ~m)); }
UJU_INLINE uju_vi uju_sel_i(uju_vi m, uju_vi a, uju_vi b) { return (a & m) | (b & ~m); }

/* 마스크에 참인 레인이 있는지 확인합니다. */
UJU_INLINE int uju_any(uju_vi m)
{
    int64_t found = 0;
    UJU_LANES(l) found |= m[l];
    return found != 0;
}

/* 마스크에서 참인 첫 레인의 번호입니다. 없으면 -1 입니다. */
UJU_INLINE int64_t uju_first(uju_vi m)
{
    UJU_LANES(l)
    {
        if (m[l]) return l;
    }
    return -1;
}

UJU_INLINE int64_t uju_hmax(uju_vi x)
{
    int64_t top = x[0];
    UJU_LANES(l) top = x[l] > top ? x[l] : top;
    return top;
}

/* 0 이 아닌 레인의 마스크입니다. NaN 도 참입니다. */
UJU_INLINE uju_vi uju_truth_f(uju_vf x) { return (uju_vi)(x != uju_splat_f(0.0)); }
UJU_INLINE uju_vi uju_truth_i(uju_vi x) { return (uju_vi)(x != uju_splat_i(0)); }

/* 마스크를 0 과 1 로 바꿉니다. */
UJU_INLINE uju_vi uju_mask_to_int(uju_vi m) { return m & uju_splat_i(1); }
UJU_INLINE uju_vf uju_i_to_f(uju_vi x) { return __builtin_convertvector(x, uju_vf); }
UJU_INLINE uju_vf uju_mask_to_f(uju_vi m) { return uju_i_to_f(uju_mask_to_int(m)); }

UJU_INLINE uju_vf uju_vrandom_uniform(uju_vi seed, uju_vi i, uju_vi j, uju_vi k)
{
    uju_vf r;
    UJU_LANES(l) r[l] = uju_random_uniform(seed[l], i[l], j[l], k[l]);
    return r;
}

/* ---- 실패하지 않는 연산 ------------------------------------------------------------------------------------------ */

/* 실수 둘을 받는 스칼라 함수를 레인마다 부르는 `uju_v<이름>` 을 만듭니다. */
#define UJU_EACH_LANE(name)                                                                                            \
    UJU_INLINE uju_vf uju_v##name(uju_vf a, uju_vf b)                                                                  \
    {                                                                                                                  \
        uju_vf r;                                                                                                      \
        UJU_LANES(l) r[l] = uju_##name(a[l], b[l]);                                                                    \
        return r;                                                                                                      \
    }

UJU_INLINE double uju_abs_f(double x) { return fabs(x); }
UJU_INLINE int64_t uju_abs_i(int64_t x) { return x < 0 ? -x : x; }
UJU_INLINE uju_vf uju_vabs_f(uju_vf x) { return (uju_vf)((uju_vi)x & uju_splat_i(INT64_MAX)); }
UJU_INLINE uju_vi uju_vabs_i(uju_vi x) { return uju_sel_i((uju_vi)(x < uju_splat_i(0)), -x, x); }

/* 파이썬의 `min(a, b)` 와 `max(a, b)` 입니다. 두 값이 같거나 b 가 NaN 이면 a 입니다. */
UJU_INLINE double uju_min_f(double a, double b) { return b < a ? b : a; }
UJU_INLINE double uju_max_f(double a, double b) { return b > a ? b : a; }
UJU_INLINE int64_t uju_min_i(int64_t a, int64_t b) { return b < a ? b : a; }
UJU_INLINE int64_t uju_max_i(int64_t a, int64_t b) { return b > a ? b : a; }
UJU_INLINE uju_vf uju_vmin_f(uju_vf a, uju_vf b) { return uju_sel_f((uju_vi)(b < a), b, a); }
UJU_INLINE uju_vf uju_vmax_f(uju_vf a, uju_vf b) { return uju_sel_f((uju_vi)(b > a), b, a); }
UJU_INLINE uju_vi uju_vmin_i(uju_vi a, uju_vi b) { return uju_sel_i((uju_vi)(b < a), b, a); }
UJU_INLINE uju_vi uju_vmax_i(uju_vi a, uju_vi b) { return uju_sel_i((uju_vi)(b > a), b, a); }

/* `np.maximum(a, b)` 입니다. 한쪽이라도 NaN 이면 NaN 입니다. */
UJU_INLINE double uju_np_maximum(double a, double b)
{
    if (a != a) return a;
    if (b != b) return b;
    return a >= b ? a : b;
}
UJU_EACH_LANE(np_maximum)

/* 실수를 정수로 만드는 함수와, NaN 이나 무한인지 보는 함수입니다. */
#define UJU_WHOLE(name)                                                                                                \
    UJU_INLINE double uju_##name(double x) { return name(x); }                                                         \
    UJU_INLINE uju_vf uju_v##name(uju_vf x)                                                                            \
    {                                                                                                                  \
        uju_vf r;                                                                                                      \
        UJU_LANES(l) r[l] = name(x[l]);                                                                                \
        return r;                                                                                                      \
    }
UJU_WHOLE(floor)
UJU_WHOLE(ceil)
UJU_WHOLE(trunc)

UJU_INLINE int64_t uju_isnan(double x) { return x != x; }
UJU_INLINE int64_t uju_isinf(double x) { return fabs(x) == INFINITY; }
UJU_INLINE int64_t uju_isfinite(double x) { return fabs(x) < INFINITY; }
UJU_INLINE uju_vi uju_visnan(uju_vf x) { return (uju_vi)(x != x); }
UJU_INLINE uju_vi uju_visinf(uju_vf x) { return (uju_vi)(uju_vabs_f(x) == uju_splat_f(INFINITY)); }
UJU_INLINE uju_vi uju_visfinite(uju_vf x) { return (uju_vi)(uju_vabs_f(x) < uju_splat_f(INFINITY)); }

/* 실수의 `a // b` 와 `a % b` 입니다. CPython 과 numpy 의 식 그대로입니다. */
UJU_INLINE double uju_floordiv_f(double a, double b)
{
    if (b == 0.0) return a / b;
    double mod = fmod(a, b);
    double div = (a - mod) / b;
    if (mod != 0.0 && (b < 0) != (mod < 0)) div -= 1.0;
    if (div == 0.0) return copysign(0.0, a / b);
    double floordiv = floor(div);
    if (div - floordiv > 0.5) floordiv += 1.0;
    return floordiv;
}
UJU_EACH_LANE(floordiv_f)

UJU_INLINE double uju_mod_f(double a, double b)
{
    double mod = fmod(a, b);
    if (b == 0.0) return mod;
    if (mod == 0.0) return copysign(0.0, b);
    if ((b < 0) != (mod < 0)) mod += b;
    return mod;
}
UJU_EACH_LANE(mod_f)

/* ---- 실패할 수 있는 연산 ----------------------------------------------------------------------------------------- */

/* 스칼라 함수 `uju_<이름>(ctx, 인자, site, lane)` 을 레인 정의에서 부르는 함수 둘을 만듭니다.
 *
 * - `uju_v<이름>(ctx, 인자, m, site)`: 마스크 m 이 참인 레인마다 계산합니다. 나머지 레인은 0 입니다.
 * - `uju_<이름>_m(ctx, 인자, m, site)`: 모든 레인이 같은 값을 받는 식입니다. 참인 레인이 없으면 계산하지 않고 0 입니다.
 *
 * 인자는 `(double, uju_vf)` 처럼 스칼라 타입과 레인 타입의 짝입니다. */
#define UJU_CHECKED1(name, R, VR, A, VA)                                                                               \
    UJU_INLINE VR uju_v##name(uju_ctx *ctx, VA a, uju_vi m, int64_t site)                                              \
    {                                                                                                                  \
        VR r = {0};                                                                                                    \
        UJU_LANES(l)                                                                                                   \
        {                                                                                                              \
            if (m[l]) r[l] = uju_##name(ctx, a[l], site, l);                                                           \
        }                                                                                                              \
        return r;                                                                                                      \
    }                                                                                                                  \
    UJU_INLINE R uju_##name##_m(uju_ctx *ctx, A a, uju_vi m, int64_t site)                                             \
    {                                                                                                                  \
        return uju_any(m) ? uju_##name(ctx, a, site, uju_first(m)) : 0;                                                \
    }

#define UJU_CHECKED2(name, R, VR, A, VA, B, VB)                                                                        \
    UJU_INLINE VR uju_v##name(uju_ctx *ctx, VA a, VB b, uju_vi m, int64_t site)                                        \
    {                                                                                                                  \
        VR r = {0};                                                                                                    \
        UJU_LANES(l)                                                                                                   \
        {                                                                                                              \
            if (m[l]) r[l] = uju_##name(ctx, a[l], b[l], site, l);                                                     \
        }                                                                                                              \
        return r;                                                                                                      \
    }                                                                                                                  \
    UJU_INLINE R uju_##name##_m(uju_ctx *ctx, A a, B b, uju_vi m, int64_t site)                                        \
    {                                                                                                                  \
        return uju_any(m) ? uju_##name(ctx, a, b, site, uju_first(m)) : 0;                                             \
    }

/* 정수의 `a // b` 와 `a % b` 입니다. */
UJU_INLINE int64_t uju_floordiv_i(uju_ctx *ctx, int64_t a, int64_t b, int64_t site, int64_t lane)
{
    if (b == 0) uju_raise(ctx, UJU_E_ZERO_DIVISION, site, lane, a, 0);
    int64_t q = a / b;
    if (a % b != 0 && (a < 0) != (b < 0)) q -= 1;
    return q;
}
UJU_CHECKED2(floordiv_i, int64_t, uju_vi, int64_t, uju_vi, int64_t, uju_vi)

UJU_INLINE int64_t uju_mod_i(uju_ctx *ctx, int64_t a, int64_t b, int64_t site, int64_t lane)
{
    if (b == 0) uju_raise(ctx, UJU_E_ZERO_DIVISION, site, lane, a, 0);
    int64_t r = a % b;
    if (r != 0 && (r < 0) != (b < 0)) r += b;
    return r;
}
UJU_CHECKED2(mod_i, int64_t, uju_vi, int64_t, uju_vi, int64_t, uju_vi)

/* 정수의 `a ** b` 입니다. numpy 의 int64 처럼 오버플로는 상위 비트를 버리고(`-fwrapv`), 지수가 음수이면 실패합니다. */
UJU_INLINE int64_t uju_pow_i(uju_ctx *ctx, int64_t a, int64_t b, int64_t site, int64_t lane)
{
    if (b < 0) uju_raise(ctx, UJU_E_VALUE, site, lane, a, b);
    uint64_t result = 1, base = (uint64_t)a;
    while (b > 0) {
        if (b & 1) result *= base;
        b >>= 1;
        base *= base;
    }
    return (int64_t)result;
}
UJU_CHECKED2(pow_i, int64_t, uju_vi, int64_t, uju_vi, int64_t, uju_vi)

/* `int(x)` 입니다. 소수점 아래를 버립니다. */
UJU_INLINE int64_t uju_int_f(uju_ctx *ctx, double x, int64_t site, int64_t lane)
{
    if (x != x) uju_raise(ctx, UJU_E_VALUE, site, lane, 0, 0);
    if (!(x >= -0x1p63 && x < 0x1p63)) uju_raise(ctx, UJU_E_OVERFLOW, site, lane, 0, 0);
    return (int64_t)x;
}
UJU_CHECKED1(int_f, int64_t, uju_vi, double, uju_vf)

/* `uju.exact_int(x)` 입니다. 정수가 아니면 실패합니다. */
UJU_INLINE int64_t uju_exact_int_f(uju_ctx *ctx, double x, int64_t site, int64_t lane)
{
    if (!(isfinite(x) && x == floor(x))) uju_raise(ctx, UJU_E_VALUE, site, lane, 0, 0);
    return uju_int_f(ctx, x, site, lane);
}
UJU_CHECKED1(exact_int_f, int64_t, uju_vi, double, uju_vf)

/* ---- 거듭제곱과 `math` 의 함수 ----------------------------------------------------------------------------------- */

/* 어느 플랫폼에서나 같은 비트가 나오게 `uju_pow.h` 와 `uju_libm.h` 의 구현을 씁니다. 결과가 유한하지 않아도 실패하지
 * 않습니다.
 *
 * 검사 모드는 결과와 실패를 해석기와 비교하므로, 해석기가 부르는 libm 을 부르고 파이썬 `math` 와 같은 때 실패합니다. NaN
 * 이 아닌 인자의 결과가 NaN 이면 정의되지 않은 값입니다(ValueError). 유한한 인자의 결과가 무한이면 함수마다 정한 예외를
 * 냅니다. */
#ifdef UJU_CHECK
#define UJU_LIBM(name) name
#define UJU_MATH_RESULT(r, any_nan, all_finite, infinite)                                                              \
    if (isnan(r) && !(any_nan)) uju_raise(ctx, UJU_E_VALUE, site, lane, 0, 0);                                         \
    if (isinf(r) && (all_finite)) uju_raise(ctx, (infinite), site, lane, 0, 0);
#else
#define UJU_LIBM(name) uju_##name
#define UJU_MATH_RESULT(r, any_nan, all_finite, infinite) (void)ctx, (void)site, (void)lane;
#endif

/* `math.<이름>(x)` 를 계산하는 `uju_math_<이름>` 과 레인 함수를 만듭니다. `infinite` 는 유한한 인자의 결과가 무한일 때의
 * 실패 코드입니다. */
#define UJU_MATH1(name, function, infinite)                                                                            \
    UJU_INLINE double uju_math_##name(uju_ctx *ctx, double x, int64_t site, int64_t lane)                              \
    {                                                                                                                  \
        double r = function(x);                                                                                        \
        UJU_MATH_RESULT(r, isnan(x), isfinite(x), infinite)                                                            \
        return r;                                                                                                      \
    }                                                                                                                  \
    UJU_CHECKED1(math_##name, double, uju_vf, double, uju_vf)

#define UJU_MATH2(name, function, infinite)                                                                            \
    UJU_INLINE double uju_math_##name(uju_ctx *ctx, double x, double y, int64_t site, int64_t lane)                    \
    {                                                                                                                  \
        double r = function(x, y);                                                                                     \
        UJU_MATH_RESULT(r, isnan(x) || isnan(y), isfinite(x) && isfinite(y), infinite)                                 \
        return r;                                                                                                      \
    }                                                                                                                  \
    UJU_CHECKED2(math_##name, double, uju_vf, double, uju_vf, double, uju_vf)

/* 결과를 IEEE 754 가 정하는 함수는 어느 라이브러리나 값이 같습니다. */
UJU_MATH1(sqrt, sqrt, UJU_E_VALUE)
UJU_MATH1(fabs, fabs, UJU_E_VALUE)
UJU_MATH2(fmod, fmod, UJU_E_VALUE)
UJU_MATH2(copysign, copysign, UJU_E_VALUE)
UJU_MATH1(exp, UJU_LIBM(exp), UJU_E_OVERFLOW)
UJU_MATH1(expm1, UJU_LIBM(expm1), UJU_E_OVERFLOW)
UJU_MATH1(log, UJU_LIBM(log), UJU_E_VALUE)
UJU_MATH1(log1p, UJU_LIBM(log1p), UJU_E_VALUE)
UJU_MATH1(log2, UJU_LIBM(log2), UJU_E_VALUE)
UJU_MATH1(log10, UJU_LIBM(log10), UJU_E_VALUE)
UJU_MATH2(pow, UJU_LIBM(pow), x == 0.0 ? UJU_E_VALUE : UJU_E_OVERFLOW)
UJU_MATH1(sin, UJU_LIBM(sin), UJU_E_VALUE)
UJU_MATH1(cos, UJU_LIBM(cos), UJU_E_VALUE)
UJU_MATH1(tan, UJU_LIBM(tan), UJU_E_VALUE)
UJU_MATH1(asin, UJU_LIBM(asin), UJU_E_VALUE)
UJU_MATH1(acos, UJU_LIBM(acos), UJU_E_VALUE)
UJU_MATH1(atan, UJU_LIBM(atan), UJU_E_VALUE)
UJU_MATH2(atan2, UJU_LIBM(atan2), UJU_E_VALUE)
UJU_MATH1(sinh, UJU_LIBM(sinh), UJU_E_OVERFLOW)
UJU_MATH1(cosh, UJU_LIBM(cosh), UJU_E_OVERFLOW)
UJU_MATH1(tanh, UJU_LIBM(tanh), UJU_E_VALUE)
UJU_MATH1(erf, UJU_LIBM(erf), UJU_E_VALUE)
UJU_MATH1(erfc, UJU_LIBM(erfc), UJU_E_VALUE)

/* 실수의 `a ** b` 입니다. */
UJU_INLINE double uju_pow_f(double x, double y) { return UJU_LIBM(pow)(x, y); }
#ifdef UJU_CHECK
UJU_EACH_LANE(pow_f)
#else
/* 스칼라의 `uju_pow` 와 같은 연산을 벡터로 합니다. 특수한 값이 있는 레인만 스칼라 함수로 다시 계산합니다. */
UJU_INLINE uju_vf uju_vpow_f(uju_vf x, uju_vf y)
{
    const uju_vu one = (uju_vu)uju_splat_i(1);
    uju_vu ix = (uju_vu)x, iy = (uju_vu)y;
    uju_vu topx = ix >> 52, topy = iy >> 52;
    uju_vi special = (uju_vi)(topx - one >= (uju_vu)uju_splat_i(0x7ff - 0x001)) |
                     (uju_vi)((topy & (uju_vu)uju_splat_i(0x7ff)) - (uju_vu)uju_splat_i(0x3be) >=
                              (uju_vu)uju_splat_i(0x43e - 0x3be));
    /* log_inline */
    const double *A = uju_pow_log_data.poly;
    uju_vu tmp = ix - (uju_vu)uju_splat_i((int64_t)UJU_POW_OFF);
    uju_vu i = (tmp >> (52 - UJU_POW_LOG_TABLE_BITS)) % (uju_vu)uju_splat_i(UJU_POW_N);
    uju_vi k = (uju_vi)tmp >> 52;
    uju_vu iz = ix - (tmp & (uju_vu)uju_splat_i((int64_t)(0xfffULL << 52)));
    uju_vf z = (uju_vf)iz;
    uju_vf kd = __builtin_convertvector(k, uju_vf);
    uju_vf invc, logc, logctail;
    UJU_LANES(l)
    {
        invc[l] = uju_pow_log_data.tab[i[l]].invc;
        logc[l] = uju_pow_log_data.tab[i[l]].logc;
        logctail[l] = uju_pow_log_data.tab[i[l]].logctail;
    }
    uju_vf zhi = (uju_vf)((iz + (uju_vu)uju_splat_i(1LL << 31)) & (uju_vu)uju_splat_i((int64_t)(-1ULL << 32)));
    uju_vf zlo = z - zhi;
    uju_vf rhi = zhi * invc - 1.0;
    uju_vf rlo = zlo * invc;
    uju_vf r = rhi + rlo;
    uju_vf t1 = kd * uju_pow_log_data.ln2hi + logc;
    uju_vf t2 = t1 + r;
    uju_vf lo1 = kd * uju_pow_log_data.ln2lo + logctail;
    uju_vf lo2 = t1 - t2 + r;
    uju_vf ar = A[0] * r;
    uju_vf ar2 = r * ar;
    uju_vf ar3 = r * ar2;
    uju_vf arhi = A[0] * rhi;
    uju_vf arhi2 = rhi * arhi;
    uju_vf hi = t2 + arhi2;
    uju_vf lo3 = rlo * (ar + arhi);
    uju_vf lo4 = t2 - hi + arhi2;
    uju_vf p = (ar3 * (A[1] + r * A[2] + ar2 * (A[3] + r * A[4] + ar2 * (A[5] + r * A[6]))));
    uju_vf lo = lo1 + lo2 + lo3 + lo4 + p;
    uju_vf yv = hi + lo;
    uju_vf tail = hi - yv + lo;
    hi = yv;
    /* y * log(x) */
    uju_vf yhi = (uju_vf)(iy & (uju_vu)uju_splat_i((int64_t)(-1ULL << 27)));
    uju_vf ylo = y - yhi;
    uju_vf lhi = (uju_vf)((uju_vu)hi & (uju_vu)uju_splat_i((int64_t)(-1ULL << 27)));
    uju_vf llo = hi - lhi + tail;
    uju_vf ehi = yhi * lhi;
    uju_vf elo = ylo * lhi + y * llo;
    /* exp_inline(ehi, elo, 0) */
    const double *P = uju_exp_data.poly;
    uju_vu abstop = ((uju_vu)ehi >> 52) & (uju_vu)uju_splat_i(0x7ff);
    special |= (uju_vi)(abstop - (uju_vu)uju_splat_i(uju_top12(0x1p-54)) >=
                        (uju_vu)uju_splat_i(uju_top12(512.0) - uju_top12(0x1p-54)));
    uju_vf zz = uju_exp_data.invln2N * ehi;
    uju_vf kd2 = zz + uju_exp_data.shift;
    uju_vu ki = (uju_vu)kd2;
    kd2 -= uju_exp_data.shift;
    uju_vf re = ehi + kd2 * uju_exp_data.negln2hiN + kd2 * uju_exp_data.negln2loN;
    re += elo;
    uju_vu idx = (ki % (uju_vu)uju_splat_i(UJU_EXP_N)) * (uju_vu)uju_splat_i(2);
    uju_vu top = ki << (52 - UJU_EXP_TABLE_BITS);
    uju_vf etail;
    uju_vu sbits;
    UJU_LANES(l)
    {
        etail[l] = uju_asdouble(uju_exp_data.tab[idx[l]]);
        sbits[l] = uju_exp_data.tab[idx[l] + 1] + top[l];
    }
    uju_vf r2 = re * re;
    uju_vf tmpe = etail + re + r2 * (P[0] + re * P[1]) + r2 * r2 * (P[2] + re * P[3]);
    uju_vf scale = (uju_vf)sbits;
    uju_vf result = scale + scale * tmpe;
    if (__builtin_expect(uju_any(special), 0)) {
        UJU_LANES(l)
        {
            if (special[l]) result[l] = uju_pow(x[l], y[l]);
        }
    }
    return result;
}
#endif

/* ---- 자릿수 반올림 ----------------------------------------------------------------------------------------------- */

/* `float(10 ** d)` 입니다(d 는 0 부터 308). 정확한 정수를 실수로 바꾼 값입니다. */
static const double uju_pow10[309] = {
    0x1.0000000000000p+0, 0x1.4000000000000p+3, 0x1.9000000000000p+6, 0x1.f400000000000p+9,
    0x1.3880000000000p+13, 0x1.86a0000000000p+16, 0x1.e848000000000p+19, 0x1.312d000000000p+23,
    0x1.7d78400000000p+26, 0x1.dcd6500000000p+29, 0x1.2a05f20000000p+33, 0x1.74876e8000000p+36,
    0x1.d1a94a2000000p+39, 0x1.2309ce5400000p+43, 0x1.6bcc41e900000p+46, 0x1.c6bf526340000p+49,
    0x1.1c37937e08000p+53, 0x1.6345785d8a000p+56, 0x1.bc16d674ec800p+59, 0x1.158e460913d00p+63,
    0x1.5af1d78b58c40p+66, 0x1.b1ae4d6e2ef50p+69, 0x1.0f0cf064dd592p+73, 0x1.52d02c7e14af6p+76,
    0x1.a784379d99db4p+79, 0x1.08b2a2c280291p+83, 0x1.4adf4b7320335p+86, 0x1.9d971e4fe8402p+89,
    0x1.027e72f1f1281p+93, 0x1.431e0fae6d721p+96, 0x1.93e5939a08ceap+99, 0x1.f8def8808b024p+102,
    0x1.3b8b5b5056e17p+106, 0x1.8a6e32246c99cp+109, 0x1.ed09bead87c03p+112, 0x1.3426172c74d82p+116,
    0x1.812f9cf7920e3p+119, 0x1.e17b84357691bp+122, 0x1.2ced32a16a1b1p+126, 0x1.78287f49c4a1dp+129,
    0x1.d6329f1c35ca5p+132, 0x1.25dfa371a19e7p+136, 0x1.6f578c4e0a061p+139, 0x1.cb2d6f618c879p+142,
    0x1.1efc659cf7d4cp+146, 0x1.66bb7f0435c9ep+149, 0x1.c06a5ec5433c6p+152, 0x1.18427b3b4a05cp+156,
    0x1.5e531a0a1c873p+159, 0x1.b5e7e08ca3a8fp+162, 0x1.11b0ec57e649ap+166, 0x1.561d276ddfdc0p+169,
    0x1.aba4714957d30p+172, 0x1.0b46c6cdd6e3ep+176, 0x1.4e1878814c9cep+179, 0x1.a19e96a19fc41p+182,
    0x1.05031e2503da9p+186, 0x1.4643e5ae44d13p+189, 0x1.97d4df19d6057p+192, 0x1.fdca16e04b86dp+195,
    0x1.3e9e4e4c2f344p+199, 0x1.8e45e1df3b015p+202, 0x1.f1d75a5709c1bp+205, 0x1.3726987666191p+209,
    0x1.84f03e93ff9f5p+212, 0x1.e62c4e38ff872p+215, 0x1.2fdbb0e39fb47p+219, 0x1.7bd29d1c87a19p+222,
    0x1.dac74463a989fp+225, 0x1.28bc8abe49f64p+229, 0x1.72ebad6ddc73dp+232, 0x1.cfa698c95390cp+235,
    0x1.21c81f7dd43a7p+239, 0x1.6a3a275d49491p+242, 0x1.c4c8b1349b9b5p+245, 0x1.1afd6ec0e1411p+249,
    0x1.61bcca7119916p+252, 0x1.ba2bfd0d5ff5bp+255, 0x1.145b7e285bf99p+259, 0x1.59725db272f7fp+262,
    0x1.afcef51f0fb5fp+265, 0x1.0de1593369d1bp+269, 0x1.5159af8044462p+272, 0x1.a5b01b605557bp+275,
    0x1.078e111c3556dp+279, 0x1.4971956342ac8p+282, 0x1.9bcdfabc1357ap+285, 0x1.0160bcb58c16cp+289,
    0x1.41b8ebe2ef1c7p+292, 0x1.922726dbaae39p+295, 0x1.f6b0f092959c7p+298, 0x1.3a2e965b9d81dp+302,
    0x1.88ba3bf284e24p+305, 0x1.eae8caef261adp+308, 0x1.32d17ed577d0cp+312, 0x1.7f85de8ad5c4fp+315,
    0x1.df67562d8b363p+318, 0x1.2ba095dc7701ep+322, 0x1.7688bb5394c25p+325, 0x1.d42aea2879f2ep+328,
    0x1.249ad2594c37dp+332, 0x1.6dc186ef9f45cp+335, 0x1.c931e8ab87173p+338, 0x1.1dbf316b346e8p+342,
    0x1.652efdc6018a2p+345, 0x1.be7abd3781ecap+348, 0x1.170cb642b133fp+352, 0x1.5ccfe3d35d80ep+355,
    0x1.b403dcc834e12p+358, 0x1.108269fd210cbp+362, 0x1.54a3047c694fep+365, 0x1.a9cbc59b83a3dp+368,
    0x1.0a1f5b8132466p+372, 0x1.4ca732617ed80p+375, 0x1.9fd0fef9de8e0p+378, 0x1.03e29f5c2b18cp+382,
    0x1.44db473335defp+385, 0x1.961219000356bp+388, 0x1.fb969f40042c5p+391, 0x1.3d3e2388029bbp+395,
    0x1.8c8dac6a0342ap+398, 0x1.efb1178484135p+401, 0x1.35ceaeb2d28c1p+405, 0x1.83425a5f872f1p+408,
    0x1.e412f0f768fadp+411, 0x1.2e8bd69aa19ccp+415, 0x1.7a2ecc414a03fp+418, 0x1.d8ba7f519c84fp+421,
    0x1.27748f9301d32p+425, 0x1.7151b377c247ep+428, 0x1.cda62055b2d9ep+431, 0x1.2087d4358fc82p+435,
    0x1.68a9c942f3ba3p+438, 0x1.c2d43b93b0a8cp+441, 0x1.19c4a53c4e697p+445, 0x1.6035ce8b6203dp+448,
    0x1.b843422e3a84dp+451, 0x1.132a095ce4930p+455, 0x1.57f48bb41db7cp+458, 0x1.adf1aea12525bp+461,
    0x1.0cb70d24b7379p+465, 0x1.4fe4d06de5057p+468, 0x1.a3de04895e46dp+471, 0x1.066ac2d5daec4p+475,
    0x1.4805738b51a75p+478, 0x1.9a06d06e26112p+481, 0x1.00444244d7cabp+485, 0x1.405552d60dbd6p+488,
    0x1.906aa78b912ccp+491, 0x1.f485516e7577fp+494, 0x1.38d352e5096afp+498, 0x1.8708279e4bc5bp+501,
    0x1.e8ca3185deb72p+504, 0x1.317e5ef3ab327p+508, 0x1.7dddf6b095ff1p+511, 0x1.dd55745cbb7edp+514,
    0x1.2a5568b9f52f4p+518, 0x1.74eac2e8727b1p+521, 0x1.d22573a28f19dp+524, 0x1.2357684599702p+528,
    0x1.6c2d4256ffcc3p+531, 0x1.c73892ecbfbf4p+534, 0x1.1c835bd3f7d78p+538, 0x1.63a432c8f5cd6p+541,
    0x1.bc8d3f7b3340cp+544, 0x1.15d847ad00087p+548, 0x1.5b4e5998400a9p+551, 0x1.b221effe500d4p+554,
    0x1.0f5535fef2084p+558, 0x1.532a837eae8a5p+561, 0x1.a7f5245e5a2cfp+564, 0x1.08f936baf85c1p+568,
    0x1.4b378469b6732p+571, 0x1.9e056584240fep+574, 0x1.02c35f729689fp+578, 0x1.4374374f3c2c6p+581,
    0x1.945145230b378p+584, 0x1.f965966bce056p+587, 0x1.3bdf7e0360c36p+591, 0x1.8ad75d8438f43p+594,
    0x1.ed8d34e547314p+597, 0x1.3478410f4c7ecp+601, 0x1.819651531f9e8p+604, 0x1.e1fbe5a7e7861p+607,
    0x1.2d3d6f88f0b3dp+611, 0x1.788ccb6b2ce0cp+614, 0x1.d6affe45f818fp+617, 0x1.262dfeebbb0f9p+621,
    0x1.6fb97ea6a9d38p+624, 0x1.cba7de5054486p+627, 0x1.1f48eaf234ad4p+631, 0x1.671b25aec1d89p+634,
    0x1.c0e1ef1a724ebp+637, 0x1.188d357087713p+641, 0x1.5eb082cca94d7p+644, 0x1.b65ca37fd3a0dp+647,
    0x1.11f9e62fe4448p+651, 0x1.56785fbbdd55ap+654, 0x1.ac1677aad4ab1p+657, 0x1.0b8e0acac4eafp+661,
    0x1.4e718d7d7625ap+664, 0x1.a20df0dcd3af1p+667, 0x1.0548b68a044d6p+671, 0x1.469ae42c8560cp+674,
    0x1.98419d37a6b8fp+677, 0x1.fe52048590673p+680, 0x1.3ef342d37a408p+684, 0x1.8eb0138858d0ap+687,
    0x1.f25c186a6f04cp+690, 0x1.37798f4285630p+694, 0x1.8557f31326bbbp+697, 0x1.e6adefd7f06aap+700,
    0x1.302cb5e6f642ap+704, 0x1.7c37e360b3d35p+707, 0x1.db45dc38e0c82p+710, 0x1.290ba9a38c7d1p+714,
    0x1.734e940c6f9c6p+717, 0x1.d022390f8b837p+720, 0x1.221563a9b7323p+724, 0x1.6a9abc9424febp+727,
    0x1.c5416bb92e3e6p+730, 0x1.1b48e353bce70p+734, 0x1.621b1c28ac20cp+737, 0x1.baa1e332d728fp+740,
    0x1.14a52dffc6799p+744, 0x1.59ce797fb817fp+747, 0x1.b04217dfa61dfp+750, 0x1.0e294eebc7d2cp+754,
    0x1.51b3a2a6b9c76p+757, 0x1.a6208b5068394p+760, 0x1.07d457124123dp+764, 0x1.49c96cd6d16ccp+767,
    0x1.9c3bc80c85c7fp+770, 0x1.01a55d07d39cfp+774, 0x1.420eb449c8843p+777, 0x1.9292615c3aa54p+780,
    0x1.f736f9b3494e9p+783, 0x1.3a825c100dd11p+787, 0x1.8922f31411456p+790, 0x1.eb6bafd91596bp+793,
    0x1.33234de7ad7e3p+797, 0x1.7fec216198ddcp+800, 0x1.dfe729b9ff153p+803, 0x1.2bf07a143f6d4p+807,
    0x1.76ec98994f489p+810, 0x1.d4a7bebfa31abp+813, 0x1.24e8d737c5f0bp+817, 0x1.6e230d05b76cdp+820,
    0x1.c9abd04725481p+823, 0x1.1e0b622c774d0p+827, 0x1.658e3ab795204p+830, 0x1.bef1c9657a686p+833,
    0x1.17571ddf6c814p+837, 0x1.5d2ce55747a18p+840, 0x1.b4781ead1989ep+843, 0x1.10cb132c2ff63p+847,
    0x1.54fdd7f73bf3cp+850, 0x1.aa3d4df50af0bp+853, 0x1.0a6650b926d67p+857, 0x1.4cffe4e7708c0p+860,
    0x1.a03fde214caf1p+863, 0x1.0427ead4cfed6p+867, 0x1.4531e58a03e8cp+870, 0x1.967e5eec84e2fp+873,
    0x1.fc1df6a7a61bbp+876, 0x1.3d92ba28c7d15p+880, 0x1.8cf768b2f9c5ap+883, 0x1.f03542dfb8370p+886,
    0x1.362149cbd3226p+890, 0x1.83a99c3ec7eb0p+893, 0x1.e494034e79e5cp+896, 0x1.2edc82110c2f9p+900,
    0x1.7a93a2954f3b8p+903, 0x1.d9388b3aa30a5p+906, 0x1.27c35704a5e67p+910, 0x1.71b42cc5cf601p+913,
    0x1.ce2137f743382p+916, 0x1.20d4c2fa8a031p+920, 0x1.6909f3b92c83dp+923, 0x1.c34c70a777a4dp+926,
    0x1.1a0fc668aac70p+930, 0x1.6093b802d578cp+933, 0x1.b8b8a6038ad6fp+936, 0x1.137367c236c65p+940,
    0x1.585041b2c477fp+943, 0x1.ae64521f7595ep+946, 0x1.0cfeb353a97dbp+950, 0x1.503e602893dd2p+953,
    0x1.a44df832b8d46p+956, 0x1.06b0bb1fb384cp+960, 0x1.485ce9e7a065fp+963, 0x1.9a742461887f6p+966,
    0x1.008896bcf54fap+970, 0x1.40aabc6c32a38p+973, 0x1.90d56b873f4c7p+976, 0x1.f50ac6690f1f8p+979,
    0x1.3926bc01a973bp+983, 0x1.87706b0213d0ap+986, 0x1.e94c85c298c4cp+989, 0x1.31cfd3999f7b0p+993,
    0x1.7e43c8800759cp+996, 0x1.ddd4baa009303p+999, 0x1.2aa4f4a405be2p+1003, 0x1.754e31cd072dap+1006,
    0x1.d2a1be4048f90p+1009, 0x1.23a516e82d9bap+1013, 0x1.6c8e5ca239029p+1016, 0x1.c7b1f3cac7433p+1019,
    0x1.1ccf385ebc8a0p+1023
};

/* `uju.idioms` 의 반올림 함수 셋입니다. 자릿수가 음수이면 `10.0 ** d` 를 곱합니다.
 *
 * 값이 유한하지 않아도 실패하지 않습니다. 커널은 파이썬 경로가 읽지 않는 시점도 계산하므로, 결과에 쓰지 않는 NaN 때문에
 * 계약이 실패하면 안 됩니다. 검사 모드는 `math.floor` 처럼 실패합니다. */
UJU_INLINE double uju_round_scale(uju_ctx *ctx, int64_t digits, int64_t site, int64_t lane)
{
    if (digits >= 309) uju_raise(ctx, UJU_E_OVERFLOW, site, lane, digits, 0);
    if (digits >= 0) return uju_pow10[digits];
    double scale = uju_pow_f(10.0, (double)digits);
    if (scale == 0.0) uju_raise(ctx, UJU_E_ZERO_DIVISION, site, lane, digits, 0);
    return scale;
}

UJU_INLINE double uju_round_scaled(uju_ctx *ctx, double value, double scale, int64_t site, int64_t lane)
{
    double scaled = value * scale;
#ifdef UJU_CHECK
    if (scaled != scaled) uju_raise(ctx, UJU_E_VALUE, site, lane, 0, 0);
    if (isinf(scaled)) uju_raise(ctx, UJU_E_OVERFLOW, site, lane, 0, 0);
#else
    (void)ctx, (void)site, (void)lane;
#endif
    return scaled;
}

UJU_INLINE double uju_round_half_away(uju_ctx *ctx, double value, int64_t digits, int64_t site, int64_t lane)
{
    double scale = uju_round_scale(ctx, digits, site, lane);
    double scaled = uju_round_scaled(ctx, value, scale, site, lane);
    return copysign(floor(fabs(scaled) + 0.5), scaled) / scale;
}
UJU_CHECKED2(round_half_away, double, uju_vf, double, uju_vf, int64_t, uju_vi)

UJU_INLINE double uju_round_away(uju_ctx *ctx, double value, int64_t digits, int64_t site, int64_t lane)
{
    double scale = uju_round_scale(ctx, digits, site, lane);
    double scaled = uju_round_scaled(ctx, value, scale, site, lane);
    return copysign(ceil(fabs(scaled)), scaled) / scale;
}
UJU_CHECKED2(round_away, double, uju_vf, double, uju_vf, int64_t, uju_vi)

UJU_INLINE double uju_round_toward_zero(uju_ctx *ctx, double value, int64_t digits, int64_t site, int64_t lane)
{
    double scale = uju_round_scale(ctx, digits, site, lane);
    double scaled = uju_round_scaled(ctx, value, scale, site, lane);
    return copysign(floor(fabs(scaled)), scaled) / scale;
}
UJU_CHECKED2(round_toward_zero, double, uju_vf, double, uju_vf, int64_t, uju_vi)

/* ---- 인덱스 ------------------------------------------------------------------------------------------------------ */

/* 길이가 n 인 축의 인덱스입니다. 음수는 뒤에서 셉니다. 축의 밖이면 실패합니다. */
UJU_INLINE int64_t uju_wrap(uju_ctx *ctx, int64_t i, int64_t n, int64_t site, int64_t lane)
{
    if (i < -n || i >= n) uju_raise(ctx, UJU_E_INDEX, site, lane, i, n);
    return i < 0 ? i + n : i;
}

/* 축의 밖일 때만 마스크를 확인합니다. 인덱스는 대부분 축의 안이라 이 순서가 빠릅니다. */
UJU_INLINE int64_t uju_wrap_m(uju_ctx *ctx, int64_t i, int64_t n, uju_vi m, int64_t site)
{
    if (i < -n || i >= n) {
        if (uju_any(m)) uju_raise(ctx, UJU_E_INDEX, site, uju_first(m), i, n);
        return 0;
    }
    return i < 0 ? i + n : i;
}

UJU_INLINE uju_vi uju_vwrap(uju_ctx *ctx, uju_vi i, int64_t n, uju_vi m, int64_t site)
{
    uju_vi r = {0};
    UJU_LANES(l)
    {
        if (m[l]) r[l] = uju_wrap(ctx, i[l], n, site, l);
    }
    return r;
}

/* `uju.at` 의 인덱스입니다. 축의 안인 레인의 마스크와, 축의 밖이면 0 인 인덱스입니다. */
UJU_INLINE uju_vi uju_vin(uju_vi i, int64_t n) { return (uju_vi)(i >= -n) & (uju_vi)(i < n); }

UJU_INLINE uju_vi uju_vwrap_soft(uju_vi i, int64_t n)
{
    uju_vi r = uju_sel_i((uju_vi)(i < 0), i + n, i);
    return uju_sel_i(uju_vin(i, n), r, uju_splat_i(0));
}

/* 레인마다의 `len(range(start, stop, step))` 입니다. 간격이 0 이면 0 입니다. */
UJU_INLINE uju_vi uju_range_len(uju_vi start, uju_vi stop, uju_vi step)
{
    uju_vi r;
    UJU_LANES(l)
    {
        int64_t a = start[l], b = stop[l], s = step[l];
        if (s > 0) r[l] = b > a ? (b - a + s - 1) / s : 0;
        else if (s < 0) r[l] = a > b ? (a - b - s - 1) / (-s) : 0;
        else r[l] = 0;
    }
    return r;
}

/* `slice(lower, upper, step).indices(n)` 의 시작을 `start` 에 쓰고 원소의 수를 반환합니다. `lower_none` 과 `upper_none`
 * 은 그 끝을 생략했는지입니다. */
UJU_INLINE int64_t uju_slice(uju_ctx *ctx, int64_t lower, int64_t upper, int64_t step, int64_t n, int lower_none,
                             int upper_none, int64_t site, int64_t *start)
{
    if (step == 0) uju_raise(ctx, UJU_E_VALUE, site, -1, 0, 0);
    /* 간격이 음수이면 마지막 원소에서 시작해 -1 에서 끝납니다. */
    int64_t first = step > 0 ? 0 : -1, last = step > 0 ? n : n - 1;
    if (lower < 0) lower += n;
    if (upper < 0) upper += n;
    lower = lower < first ? first : lower > last ? last : lower;
    upper = upper < first ? first : upper > last ? last : upper;
    if (lower_none) lower = step > 0 ? first : last;
    if (upper_none) upper = step > 0 ? last : first;
    *start = lower;
    if (step > 0) return upper > lower ? (upper - lower + step - 1) / step : 0;
    return lower > upper ? (lower - upper - step - 1) / (-step) : 0;
}

/* ---- 시나리오마다 다른 표 ---------------------------------------------------------------------------------------- */

/* 격자 참조(`uju.tables.grid.grid_ref`)의 정수 다섯이 각각 어디에 있는지입니다. `uju.tables.codes` 와 같은 값입니다. */
enum {
    UJU_REF_BASE = 0,
    UJU_REF_STRIDE = 1,
    UJU_REF_COUNT = 2,
    UJU_REF_START = 3,
    UJU_REF_NCOLS = 4,
};

/* 읽을 수 없는 표이면 `UJU_REF_BASE` 에 이유가 있고, 다른 곳에 표 이름의 코드가 있습니다. */
enum { UJU_REF_NAME = 1 };
enum {
    UJU_REF_ROW_ABSENT = -1,
    UJU_REF_TABLE_ABSENT = -2,
    UJU_REF_LANES_SHORT = -3,
    UJU_REF_KEY_COUNT = -4,
    UJU_REF_NOT_INTEGER = -5,
    UJU_REF_IRREGULAR = -6,
};

/* 읽을 수 없는 곳을 읽은 결과입니다. 없는 행이나 달이면 `fallback` 이고, 기본값을 받지 않았으면 실패합니다. 표를
 * 벗어난 시나리오 번호는 달과 기본값이 무엇이든 실패입니다. */
static __attribute__((noinline, cold)) double uju_grid_miss(uju_ctx *ctx, const int64_t *ref, int64_t scenario,
                                                            int64_t month, int has_fallback, double fallback,
                                                            int64_t site, int64_t lane)
{
    int64_t base = ref[UJU_REF_BASE], name = ref[UJU_REF_NAME];
    if (base == UJU_REF_TABLE_ABSENT) uju_raise(ctx, UJU_E_FILE_NOT_FOUND, site, lane, name, 0);
    if (base == UJU_REF_LANES_SHORT) uju_raise(ctx, UJU_E_LANE_MISMATCH, site, lane, name, ref[UJU_REF_COUNT]);
    if (base < UJU_REF_LANES_SHORT) uju_raise(ctx, UJU_E_VALUE, site, lane, name, base);
    /* 읽을 수 없는 참조는 간격의 자리에 표 이름의 코드가 있습니다. */
    if (base >= 0 && ref[UJU_REF_STRIDE] && (scenario < 0 || scenario >= ref[UJU_REF_COUNT]))
        uju_raise(ctx, UJU_E_INDEX, site, lane, scenario, ref[UJU_REF_COUNT]);
    if (!has_fallback) uju_raise(ctx, UJU_E_KEY, site, lane, base < 0 ? name : month, base);
    return fallback;
}

/* `grid_ref` 가 가리키는 표에서 시나리오와 달의 값을 읽습니다(`uju.tables.grid.grid_cell`). */
UJU_INLINE double uju_grid_cell(uju_ctx *ctx, const double *pool, const int64_t *ref, int64_t scenario, int64_t month,
                                int has_fallback, double fallback, int64_t site, int64_t lane)
{
    int64_t base = ref[UJU_REF_BASE], stride = ref[UJU_REF_STRIDE];
    int64_t column = month - ref[UJU_REF_START];
    /* 시나리오 번호를 확인하지 않으면 풀에서 이웃한 다른 행이나 다른 표를 읽습니다. 시나리오가 하나인 참조는
     * 간격이 0 이라 어느 번호로 읽어도 같은 행입니다. 시간 루프 안이라 확인 셋을 분기 하나로 합칩니다. 부호 없는
     * 수로 견주면 음수도 범위 밖입니다. */
    int outside = (stride != 0) & ((uint64_t)scenario >= (uint64_t)ref[UJU_REF_COUNT]);
    if ((base < 0) | outside | ((uint64_t)column >= (uint64_t)ref[UJU_REF_NCOLS]))
        return uju_grid_miss(ctx, ref, scenario, month, has_fallback, fallback, site, lane);
    double value = pool[base + scenario * stride + column];
    if (value != value) uju_raise(ctx, UJU_E_VALUE, site, lane, month, ref[UJU_REF_START]);
    return value;
}

UJU_INLINE double uju_grid_cell_m(uju_ctx *ctx, const double *pool, const int64_t *ref, int64_t scenario,
                                  int64_t month, int has_fallback, double fallback, uju_vi m, int64_t site)
{
    if (!uju_any(m)) return 0.0;
    return uju_grid_cell(ctx, pool, ref, scenario, month, has_fallback, fallback, site, uju_first(m));
}

UJU_INLINE uju_vf uju_vgrid_cell(uju_ctx *ctx, const double *pool, const int64_t *ref, uju_vi scenario, uju_vi month,
                                 int has_fallback, double fallback, uju_vi m, int64_t site)
{
    uju_vf r = {0};
    UJU_LANES(l)
    {
        if (m[l]) r[l] = uju_grid_cell(ctx, pool, ref, scenario[l], month[l], has_fallback, fallback, site, l);
    }
    return r;
}
