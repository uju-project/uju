/* 커널의 `pow`, `exp`, `log` 입니다. 라이브러리에 넣어 두므로 운영체제와 CPU 가 달라도 값이 비트까지 같습니다.
 *
 * 알고리즘과 상수는 ARM optimized-routines(2018)의 pow.c, exp.c, log.c 입니다. musl 1.2 와 glibc 2.28 이후도 같은
 * 코드를 씁니다. `pow` 의 오차는 0.54 ulp 이하입니다. 바꾼 것은 다음과 같습니다.
 *
 * - FMA 를 쓰는 코드를 지웠습니다. FMA 가 있는 CPU 에서 마지막 비트가 달라지기 때문입니다. 그래서 FMA 를 쓰지 않을 때의
 *   glibc 와 값이 같습니다.
 * - `errno` 를 바꾸거나 부동소수 예외를 알리지 않습니다.
 * - 벡터 함수 `uju_vpow_f` 를 더했습니다(`uju_rt.h`). 레인마다의 값은 스칼라 함수와 비트까지 같습니다. 특수값이 있는
 *   레인은 스칼라 함수를 부르고, 나머지는 같은 연산을 같은 순서로 합니다.
 *
 * Copyright (c) 2018, Arm Limited. SPDX-License-Identifier: MIT
 * (musl: Copyright © 2005-2020 Rich Felker, et al. MIT 허가서)
 */
#pragma once
#include <math.h>
#include <stdint.h>
#include <string.h>

#include "uju_log_data.h"
#include "uju_pow_data.h"

static inline uint64_t uju_asuint64(double x)
{
    uint64_t u;
    memcpy(&u, &x, 8);
    return u;
}

static inline double uju_asdouble(uint64_t u)
{
    double x;
    memcpy(&x, &u, 8);
    return x;
}

static inline uint32_t uju_top12(double x) { return (uint32_t)(uju_asuint64(x) >> 52); }

/* 오버플로, 언더플로, 정의되지 않은 연산의 값입니다. 원본의 `__math_oflow`, `__math_uflow`, `__math_invalid` 입니다. */
static inline double uju_pow_oflow(uint32_t sign) { return sign ? -INFINITY : INFINITY; }
static inline double uju_pow_uflow(uint32_t sign) { return sign ? -0.0 : 0.0; }
static inline double uju_pow_invalid(double x)
{
    (void)x;
    return NAN;
}

#define UJU_POW_OFF 0x3fe6955500000000ULL
#define UJU_POW_N (1 << UJU_POW_LOG_TABLE_BITS)
#define UJU_EXP_N (1 << UJU_EXP_TABLE_BITS)
#define UJU_SIGN_BIAS (0x800 << UJU_EXP_TABLE_BITS)

/* `log(x)` 와, 반올림으로 잃은 나머지입니다. `ix` 는 `x` 의 비트입니다. 비정규수는 지수를 음수로 정규화한 것입니다. */
static inline double uju_pow_log_inline(uint64_t ix, double *tail)
{
    const double *A = uju_pow_log_data.poly;
    uint64_t tmp = ix - UJU_POW_OFF;
    int i = (int)((tmp >> (52 - UJU_POW_LOG_TABLE_BITS)) % UJU_POW_N);
    int k = (int)((int64_t)tmp >> 52);
    uint64_t iz = ix - (tmp & 0xfffULL << 52);
    double z = uju_asdouble(iz);
    double kd = (double)k;
    double invc = uju_pow_log_data.tab[i].invc;
    double logc = uju_pow_log_data.tab[i].logc;
    double logctail = uju_pow_log_data.tab[i].logctail;
    double zhi = uju_asdouble((iz + (1ULL << 31)) & (-1ULL << 32));
    double zlo = z - zhi;
    double rhi = zhi * invc - 1.0;
    double rlo = zlo * invc;
    double r = rhi + rlo;
    double t1 = kd * uju_pow_log_data.ln2hi + logc;
    double t2 = t1 + r;
    double lo1 = kd * uju_pow_log_data.ln2lo + logctail;
    double lo2 = t1 - t2 + r;
    double ar = A[0] * r;
    double ar2 = r * ar;
    double ar3 = r * ar2;
    double arhi = A[0] * rhi;
    double arhi2 = rhi * arhi;
    double hi = t2 + arhi2;
    double lo3 = rlo * (ar + arhi);
    double lo4 = t2 - hi + arhi2;
    double p = (ar3 * (A[1] + r * A[2] + ar2 * (A[3] + r * A[4] + ar2 * (A[5] + r * A[6]))));
    double lo = lo1 + lo2 + lo3 + lo4 + p;
    double y = hi + lo;
    *tail = hi - y + lo;
    return y;
}

/* `scale * (1 + tmp)` 가 오버플로나 언더플로일 수 있는 경우입니다. 원본의 `specialcase` 입니다. */
static inline double uju_pow_specialcase(double tmp, uint64_t sbits, uint64_t ki)
{
    double scale, y;
    if ((ki & 0x80000000) == 0) {
        sbits -= 1009ull << 52;
        scale = uju_asdouble(sbits);
        y = 0x1p1009 * (scale + scale * tmp);
        return y;
    }
    sbits += 1022ull << 52;
    scale = uju_asdouble(sbits);
    y = scale + scale * tmp;
    if (fabs(y) < 1.0) {
        double hi, lo, one = 1.0;
        if (y < 0.0) one = -1.0;
        lo = scale - y + scale * tmp;
        hi = one + y;
        lo = one - hi + y + lo;
        y = (hi + lo) - one;
        if (y == 0.0) y = uju_asdouble(sbits & 0x8000000000000000ULL);
    }
    y = 0x1p-1022 * y;
    return y;
}

/* `sign * exp(x + xtail)` 입니다. 원본의 `exp_inline` 입니다. */
static inline double uju_pow_exp_inline(double x, double xtail, uint32_t sign_bias)
{
    const double *P = uju_exp_data.poly;
    uint32_t abstop = uju_top12(x) & 0x7ff;
    if (abstop - uju_top12(0x1p-54) >= uju_top12(512.0) - uju_top12(0x1p-54)) {
        if (abstop - uju_top12(0x1p-54) >= 0x80000000) {
            double one = 1.0 + x;
            return sign_bias ? -one : one;
        }
        if (abstop >= uju_top12(1024.0)) {
            if (uju_asuint64(x) >> 63) return uju_pow_uflow(sign_bias);
            return uju_pow_oflow(sign_bias);
        }
        abstop = 0;
    }
    double z = uju_exp_data.invln2N * x;
    double kd = z + uju_exp_data.shift;
    uint64_t ki = uju_asuint64(kd);
    kd -= uju_exp_data.shift;
    double r = x + kd * uju_exp_data.negln2hiN + kd * uju_exp_data.negln2loN;
    r += xtail;
    uint64_t idx = 2 * (ki % UJU_EXP_N);
    uint64_t top = (ki + sign_bias) << (52 - UJU_EXP_TABLE_BITS);
    double tail = uju_asdouble(uju_exp_data.tab[idx]);
    uint64_t sbits = uju_exp_data.tab[idx + 1] + top;
    double r2 = r * r;
    double tmp = tail + r + r2 * (P[0] + r * P[1]) + r2 * r2 * (P[2] + r * P[3]);
    if (abstop == 0) return uju_pow_specialcase(tmp, sbits, ki);
    double scale = uju_asdouble(sbits);
    return scale + scale * tmp;
}

/* 정수가 아니면 0, 홀수이면 1, 짝수이면 2 입니다. `iy` 는 0 이 아닌 유한한 값의 비트입니다. */
static inline int uju_pow_checkint(uint64_t iy)
{
    int e = (int)(iy >> 52 & 0x7ff);
    if (e < 0x3ff) return 0;
    if (e > 0x3ff + 52) return 2;
    if (iy & ((1ULL << (0x3ff + 52 - e)) - 1)) return 0;
    if (iy & (1ULL << (0x3ff + 52 - e))) return 1;
    return 2;
}

/* 0, 무한, NaN 의 비트인지입니다. */
static inline int uju_pow_zeroinfnan(uint64_t i) { return 2 * i - 1 >= 2 * uju_asuint64(INFINITY) - 1; }

/* `pow(x, y)` 입니다. */
static inline double uju_pow(double x, double y)
{
    uint32_t sign_bias = 0;
    uint64_t ix = uju_asuint64(x), iy = uju_asuint64(y);
    uint32_t topx = uju_top12(x), topy = uju_top12(y);
    if (topx - 0x001 >= 0x7ff - 0x001 || (topy & 0x7ff) - 0x3be >= 0x43e - 0x3be) {
        if (uju_pow_zeroinfnan(iy)) {
            if (2 * iy == 0) return 1.0;
            if (ix == uju_asuint64(1.0)) return 1.0;
            if (2 * ix > 2 * uju_asuint64(INFINITY) || 2 * iy > 2 * uju_asuint64(INFINITY)) return x + y;
            if (2 * ix == 2 * uju_asuint64(1.0)) return 1.0;
            if ((2 * ix < 2 * uju_asuint64(1.0)) == !(iy >> 63)) return 0.0;
            return y * y;
        }
        if (uju_pow_zeroinfnan(ix)) {
            double x2 = x * x;
            if (ix >> 63 && uju_pow_checkint(iy) == 1) x2 = -x2;
            return iy >> 63 ? 1 / x2 : x2;
        }
        if (ix >> 63) {
            int yint = uju_pow_checkint(iy);
            if (yint == 0) return uju_pow_invalid(x);
            if (yint == 1) sign_bias = UJU_SIGN_BIAS;
            ix &= 0x7fffffffffffffffULL;
            topx &= 0x7ff;
        }
        if ((topy & 0x7ff) - 0x3be >= 0x43e - 0x3be) {
            if (ix == uju_asuint64(1.0)) return 1.0;
            if ((topy & 0x7ff) < 0x3be) return ix > uju_asuint64(1.0) ? 1.0 + y : 1.0 - y;
            return (ix > uju_asuint64(1.0)) == (topy < 0x800) ? uju_pow_oflow(0) : uju_pow_uflow(0);
        }
        if (topx == 0) {
            ix = uju_asuint64(x * 0x1p52);
            ix &= 0x7fffffffffffffffULL;
            ix -= 52ULL << 52;
        }
    }
    double lo;
    double hi = uju_pow_log_inline(ix, &lo);
    double yhi = uju_asdouble(iy & -1ULL << 27);
    double ylo = y - yhi;
    double lhi = uju_asdouble(uju_asuint64(hi) & -1ULL << 27);
    double llo = hi - lhi + lo;
    double ehi = yhi * lhi;
    double elo = ylo * lhi + y * llo;
    return uju_pow_exp_inline(ehi, elo, sign_bias);
}

/* `exp(x)` 입니다. 표와 다항식은 `pow` 와 함께 씁니다. */
static inline double uju_exp_specialcase(double tmp, uint64_t sbits, uint64_t ki)
{
    double scale, y;
    if ((ki & 0x80000000) == 0) {
        sbits -= 1009ull << 52;
        scale = uju_asdouble(sbits);
        y = 0x1p1009 * (scale + scale * tmp);
        return y;
    }
    sbits += 1022ull << 52;
    scale = uju_asdouble(sbits);
    y = scale + scale * tmp;
    if (y < 1.0) {
        double hi, lo;
        lo = scale - y + scale * tmp;
        hi = 1.0 + y;
        lo = 1.0 - hi + y + lo;
        y = (hi + lo) - 1.0;
        if (y == 0.0) y = 0.0;
    }
    y = 0x1p-1022 * y;
    return y;
}

static inline double uju_exp(double x)
{
    const double *P = uju_exp_data.poly;
    uint32_t abstop = uju_top12(x) & 0x7ff;
    if (abstop - uju_top12(0x1p-54) >= uju_top12(512.0) - uju_top12(0x1p-54)) {
        if (abstop - uju_top12(0x1p-54) >= 0x80000000) return 1.0 + x;
        if (abstop >= uju_top12(1024.0)) {
            if (uju_asuint64(x) == uju_asuint64(-INFINITY)) return 0.0;
            if (abstop >= uju_top12(INFINITY)) return 1.0 + x;
            if (uju_asuint64(x) >> 63) return uju_pow_uflow(0);
            return uju_pow_oflow(0);
        }
        abstop = 0;
    }
    double z = uju_exp_data.invln2N * x;
    double kd = z + uju_exp_data.shift;
    uint64_t ki = uju_asuint64(kd);
    kd -= uju_exp_data.shift;
    double r = x + kd * uju_exp_data.negln2hiN + kd * uju_exp_data.negln2loN;
    uint64_t idx = 2 * (ki % UJU_EXP_N);
    uint64_t top = ki << (52 - UJU_EXP_TABLE_BITS);
    double tail = uju_asdouble(uju_exp_data.tab[idx]);
    uint64_t sbits = uju_exp_data.tab[idx + 1] + top;
    double r2 = r * r;
    double tmp = tail + r + r2 * (P[0] + r * P[1]) + r2 * r2 * (P[2] + r * P[3]);
    if (abstop == 0) return uju_exp_specialcase(tmp, sbits, ki);
    double scale = uju_asdouble(sbits);
    return scale + scale * tmp;
}

/* `log(x)` 입니다. 0 은 -inf 이고, 음수와 NaN 은 NaN 입니다. */
#define UJU_LOG_N (1 << UJU_LOG_TABLE_BITS)
#define UJU_LOG_OFF 0x3fe6000000000000ULL

static inline double uju_log(double x)
{
    const double *A = uju_log_data.poly;
    const double *B = uju_log_data.poly1;
    uint64_t ix = uju_asuint64(x);
    uint32_t top = (uint32_t)(ix >> 48);
    const uint64_t lo_bound = uju_asuint64(1.0 - 0x1p-4);
    const uint64_t hi_bound = uju_asuint64(1.0 + 0x1.09p-4);
    if (ix - lo_bound < hi_bound - lo_bound) {
        if (ix == uju_asuint64(1.0)) return 0;
        double r = x - 1.0;
        double r2 = r * r;
        double r3 = r * r2;
        double y = r3 * (B[1] + r * B[2] + r2 * B[3] +
                         r3 * (B[4] + r * B[5] + r2 * B[6] + r3 * (B[7] + r * B[8] + r2 * B[9] + r3 * B[10])));
        double w = r * 0x1p27;
        double rhi = r + w - w;
        double rlo = r - rhi;
        w = rhi * rhi * B[0];
        double hi = r + w;
        double lo = r - hi + w;
        lo += B[0] * rlo * (rhi + r);
        y += lo;
        y += hi;
        return y;
    }
    if (top - 0x0010 >= 0x7ff0 - 0x0010) {
        if (ix * 2 == 0) return -INFINITY;
        if (ix == uju_asuint64(INFINITY)) return x;
        if ((top & 0x8000) || (top & 0x7ff0) == 0x7ff0) return NAN;
        ix = uju_asuint64(x * 0x1p52);
        ix -= 52ULL << 52;
    }
    uint64_t tmp = ix - UJU_LOG_OFF;
    int i = (int)((tmp >> (52 - UJU_LOG_TABLE_BITS)) % UJU_LOG_N);
    int k = (int)((int64_t)tmp >> 52);
    uint64_t iz = ix - (tmp & 0xfffULL << 52);
    double invc = uju_log_data.tab[i].invc;
    double logc = uju_log_data.tab[i].logc;
    double z = uju_asdouble(iz);
    double r = (z - uju_log_data.tab2[i].chi - uju_log_data.tab2[i].clo) * invc;
    double kd = (double)k;
    double w = kd * uju_log_data.ln2hi + logc;
    double hi = w + r;
    double lo = w - hi + r + kd * uju_log_data.ln2lo;
    double r2 = r * r;
    double y = lo + r2 * A[0] + r * r2 * (A[1] + r * A[2] + r2 * (A[3] + r * A[4])) + hi;
    return y;
}
