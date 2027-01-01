/* 커널의 삼각함수, 쌍곡선함수, `expm1`, `log1p`, `log2`, `log10`, `erf`, `erfc` 입니다. `uju_pow.h` 처럼 라이브러리에 넣어
 * 두므로 운영체제와 CPU 가 달라도 값이 비트까지 같습니다.
 *
 * 알고리즘과 상수는 FreeBSD msun 과 musl 1.2 의 것입니다. glibc 2.39 의 값과 `erfc` 는 4 ulp, `tanh` 는 3 ulp, `sinh`,
 * `cosh`, `log10` 은 2 ulp, 나머지는 1 ulp 까지 다릅니다. 바꾼 것은 다음과 같습니다.
 *
 * - 부동소수 예외를 알리려고 하던 계산을 지웠습니다.
 * - 실수의 비트를 읽고 쓰는 매크로를 함수로 바꾸었습니다.
 *
 * 함수마다의 특수값은 C99 부속서 F 와 같습니다. 정의되지 않는 인자의 값은 NaN 입니다.
 *
 * ====================================================
 * Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
 * Copyright (C) 2004 by Sun Microsystems, Inc. All rights reserved.
 *
 * Developed at SunPro, a Sun Microsystems, Inc. business.
 * Permission to use, copy, modify, and distribute this
 * software is freely granted, provided that this notice
 * is preserved.
 * ====================================================
 * (musl: Copyright © 2005-2020 Rich Felker, et al. MIT 허가서)
 */
#pragma once
#include <math.h>
#include <stdint.h>

#include "uju_pow.h"

/* 실수의 위 32비트입니다. */
static inline uint32_t uju_high_word(double x) { return (uint32_t)(uju_asuint64(x) >> 32); }
/* 부호를 뺀 위 32비트입니다. 크기를 견줄 때 씁니다. */
static inline uint32_t uju_magnitude(double x) { return uju_high_word(x) & 0x7fffffff; }
/* 아래 32비트를 0 으로 바꾼 값입니다. 이 값끼리 곱하면 반올림이 없습니다. */
static inline double uju_clear_low(double x) { return uju_asdouble(uju_asuint64(x) & 0xffffffff00000000ULL); }

/* ---- 삼각함수의 인자 줄이기 -------------------------------------------------------------------------------------- */

/* 2/pi 를 24비트씩 나눈 것입니다. */
static const int32_t uju_two_over_pi[] = {
    0xA2F983, 0x6E4E44, 0x1529FC, 0x2757D1, 0xF534DD, 0xC0DB62, 0x95993C, 0x439041, 0xFE5163, 0xABDEBB, 0xC561B7,
    0x246E3A, 0x424DD2, 0xE00649, 0x2EEA09, 0xD1921C, 0xFE1DEB, 0x1CB129, 0xA73EE8, 0x8235F5, 0x2EBB44, 0x84E99C,
    0x7026B4, 0x5F7E41, 0x3991D6, 0x398353, 0x39F49C, 0x845F8B, 0xBDF928, 0x3B1FF8, 0x97FFDE, 0x05980F, 0xEF2F11,
    0x8B5A0A, 0x6D1F6D, 0x367ECF, 0x27CB09, 0xB74F46, 0x3F669E, 0x5FEA2D, 0x7527BA, 0xC7EBE5, 0xF17B3D, 0x0739F7,
    0x8A5292, 0xEA6BFB, 0x5FB11F, 0x8D5D08, 0x560330, 0x46FC7B, 0x6BABF0, 0xCFBC20, 0x9AF436, 0x1DA9E3, 0x91615E,
    0xE61B08, 0x659985, 0x5F14A0, 0x68408D, 0xFFD880, 0x4D7327, 0x310606, 0x1556CA, 0x73A8C9, 0x60E27B, 0xC08C6B,
};

/* pi/2 를 24비트씩 나눈 것입니다. */
static const double uju_half_pi_parts[] = {
    1.57079625129699707031e+00, 7.54978941586159635335e-08, 5.39030252995776476554e-15, 3.28200341580791294123e-22,
    1.27065575308067607349e-29, 1.22933308981111328932e-36, 2.73370053816464559624e-44, 2.16741683877804819444e-51,
};

/* 24비트씩 나눈 큰 수 `x[0..nx-1]` 을 pi/2 로 나눈 나머지 `y[0] + y[1]` 과 몫의 아래 세 비트입니다. `e0` 는 `x[0]` 의
 * 지수입니다. 원본의 `__rem_pio2_large` 를 배정도에만 쓰게 한 것입니다. */
static inline int uju_rem_pio2_large(const double *x, double *y, int e0, int nx)
{
    enum { JK = 4 };
    int32_t iq[20];
    double f[20], fq[20], q[20];
    int jx = nx - 1;
    int jv = (e0 - 3) / 24 < 0 ? 0 : (e0 - 3) / 24;
    int q0 = e0 - 24 * (jv + 1);
    for (int i = 0, j = jv - jx; i <= jx + JK; i++, j++) f[i] = j < 0 ? 0.0 : (double)uju_two_over_pi[j];
    for (int i = 0; i <= JK; i++) {
        double fw = 0.0;
        for (int j = 0; j <= jx; j++) fw += x[j] * f[jx + i - j];
        q[i] = fw;
    }

    int jz = JK, n, ih;
    double z;
    for (;;) {
        z = q[jz];
        for (int i = 0, j = jz; j > 0; i++, j--) {
            double fw = (double)(int32_t)(0x1p-24 * z);
            iq[i] = (int32_t)(z - 0x1p24 * fw);
            z = q[j - 1] + fw;
        }
        z = scalbn(z, q0);
        z -= 8.0 * floor(z * 0.125);
        n = (int32_t)z;
        z -= (double)n;
        ih = 0;
        if (q0 > 0) {
            int i = iq[jz - 1] >> (24 - q0);
            n += i;
            iq[jz - 1] -= i << (24 - q0);
            ih = iq[jz - 1] >> (23 - q0);
        } else if (q0 == 0) {
            ih = iq[jz - 1] >> 23;
        } else if (z >= 0.5) {
            ih = 2;
        }
        if (ih > 0) {
            n += 1;
            int carry = 0;
            for (int i = 0; i < jz; i++) {
                int32_t j = iq[i];
                if (carry) {
                    iq[i] = 0xffffff - j;
                } else if (j != 0) {
                    carry = 1;
                    iq[i] = 0x1000000 - j;
                }
            }
            if (q0 == 1) iq[jz - 1] &= 0x7fffff;
            if (q0 == 2) iq[jz - 1] &= 0x3fffff;
            if (ih == 2) {
                z = 1.0 - z;
                if (carry) z -= scalbn(1.0, q0);
            }
        }
        if (z != 0.0) break;
        int32_t nonzero = 0;
        for (int i = jz - 1; i >= JK; i--) nonzero |= iq[i];
        if (nonzero) break;
        /* 0 이 아닌 자리가 나올 때까지 2/pi 의 자리를 더 씁니다. */
        int k = 1;
        while (iq[JK - k] == 0) k++;
        for (int i = jz + 1; i <= jz + k; i++) {
            f[jx + i] = (double)uju_two_over_pi[jv + i];
            double fw = 0.0;
            for (int j = 0; j <= jx; j++) fw += x[j] * f[jx + i - j];
            q[i] = fw;
        }
        jz += k;
    }

    if (z == 0.0) {
        do {
            jz--;
            q0 -= 24;
        } while (iq[jz] == 0);
    } else {
        z = scalbn(z, -q0);
        if (z >= 0x1p24) {
            double fw = (double)(int32_t)(0x1p-24 * z);
            iq[jz] = (int32_t)(z - 0x1p24 * fw);
            jz += 1;
            q0 += 24;
            iq[jz] = (int32_t)fw;
        } else {
            iq[jz] = (int32_t)z;
        }
    }

    double fw = scalbn(1.0, q0);
    for (int i = jz; i >= 0; i--) {
        q[i] = fw * (double)iq[i];
        fw *= 0x1p-24;
    }
    for (int i = jz; i >= 0; i--) {
        fw = 0.0;
        for (int k = 0; k <= JK && k <= jz - i; k++) fw += uju_half_pi_parts[k] * q[i + k];
        fq[jz - i] = fw;
    }
    fw = 0.0;
    for (int i = jz; i >= 0; i--) fw += fq[i];
    y[0] = ih ? -fw : fw;
    fw = fq[0] - fw;
    for (int i = 1; i <= jz; i++) fw += fq[i];
    y[1] = ih ? -fw : fw;
    return n & 7;
}

/* `x` 를 pi/2 로 나눈 나머지 `y[0] + y[1]` 과 몫입니다. 나머지의 크기는 pi/4 이하입니다. `x` 는 유한해야 합니다.
 *
 * 몫이 2^20 보다 작으면 pi/2 를 33비트씩 나누어 뺍니다. 뺀 뒤에 남은 자리가 모자라면 다음 33비트를 씁니다. */
static inline int uju_rem_pio2(double x, double *y)
{
    static const double toint = 0x1.8p52, pio4 = 0x1.921fb54442d18p-1, invpio2 = 6.36619772367581382433e-01;
    static const double pio2_1 = 1.57079632673412561417e+00, pio2_1t = 6.07710050650619224932e-11;
    static const double pio2_2 = 6.07710050630396597660e-11, pio2_2t = 2.02226624879595063154e-21;
    static const double pio2_3 = 2.02226624871116645580e-21, pio2_3t = 8.47842766036889956997e-32;
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x413921fb) {
        double fn = x * invpio2 + toint - toint;
        double r = x - fn * pio2_1;
        double w = fn * pio2_1t;
        double shift = r - w < -pio4 ? -1.0 : r - w > pio4 ? 1.0 : 0.0;
        if (shift != 0.0) {
            fn += shift;
            r = x - fn * pio2_1;
            w = fn * pio2_1t;
        }
        y[0] = r - w;
        int ex = (int)(ix >> 20);
        if (ex - (int)(uju_asuint64(y[0]) >> 52 & 0x7ff) > 16) {
            double t = r;
            w = fn * pio2_2;
            r = t - w;
            w = fn * pio2_2t - ((t - r) - w);
            y[0] = r - w;
            if (ex - (int)(uju_asuint64(y[0]) >> 52 & 0x7ff) > 49) {
                t = r;
                w = fn * pio2_3;
                r = t - w;
                w = fn * pio2_3t - ((t - r) - w);
                y[0] = r - w;
            }
        }
        y[1] = (r - y[0]) - w;
        return (int32_t)fn;
    }
    double tx[3], ty[2];
    double z = uju_asdouble((uju_asuint64(x) & (UINT64_MAX >> 12)) | (uint64_t)(0x3ff + 23) << 52);
    for (int i = 0; i < 2; i++) {
        tx[i] = (double)(int32_t)z;
        z = (z - tx[i]) * 0x1p24;
    }
    tx[2] = z;
    int last = 2;
    while (tx[last] == 0.0) last--;
    int n = uju_rem_pio2_large(tx, ty, (int)(ix >> 20) - (0x3ff + 23), last + 1);
    double sign = x < 0 ? -1.0 : 1.0;
    y[0] = sign * ty[0];
    y[1] = sign * ty[1];
    return x < 0 ? -n : n;
}

/* ---- 삼각함수 ---------------------------------------------------------------------------------------------------- */

/* pi/4 이하의 `x + y` 의 사인, 코사인입니다. `y` 는 `x` 를 줄이면서 남은 나머지입니다. */
static inline double uju_sin_kernel(double x, double y)
{
    static const double S1 = -1.66666666666666324348e-01, S2 = 8.33333333332248946124e-03;
    static const double S3 = -1.98412698298579493134e-04, S4 = 2.75573137070700676789e-06;
    static const double S5 = -2.50507602534068634195e-08, S6 = 1.58969099521155010221e-10;
    double z = x * x;
    double w = z * z;
    double r = S2 + z * (S3 + z * S4) + z * w * (S5 + z * S6);
    double v = z * x;
    return x - ((z * (0.5 * y - v * r) - y) - v * S1);
}

static inline double uju_cos_kernel(double x, double y)
{
    static const double C1 = 4.16666666666666019037e-02, C2 = -1.38888888888741095749e-03;
    static const double C3 = 2.48015872894767294178e-05, C4 = -2.75573143513906633035e-07;
    static const double C5 = 2.08757232129817482790e-09, C6 = -1.13596475577881948265e-11;
    double z = x * x;
    double w = z * z;
    double r = z * (C1 + z * (C2 + z * C3)) + w * w * (C4 + z * (C5 + z * C6));
    double hz = 0.5 * z;
    w = 1.0 - hz;
    return w + (((1.0 - w) - hz) + (z * r - x * y));
}

/* pi/4 이하의 `x + y` 의 탄젠트입니다. `odd` 이면 `-1/tan` 입니다. */
static inline double uju_tan_kernel(double x, double y, int odd)
{
    static const double T[] = {
        3.33333333333334091986e-01, 1.33333333333201242699e-01, 5.39682539762260521377e-02, 2.18694882948595424599e-02,
        8.86323982359930005737e-03, 3.59207910759131235356e-03, 1.45620945432529025516e-03, 5.88041240820264096874e-04,
        2.46463134818469906812e-04, 7.81794442939557092300e-05, 7.14072491382608190305e-05, -1.85586374855275456654e-05,
        2.59073051863633712884e-05,
    };
    static const double pio4 = 7.85398163397448278999e-01, pio4lo = 3.06161699786838301793e-17;
    int big = uju_magnitude(x) >= 0x3FE59428, sign = big && x < 0;
    if (big) {
        if (sign) x = -x, y = -y;
        x = (pio4 - x) + (pio4lo - y);
        y = 0.0;
    }
    double z = x * x;
    double w = z * z;
    double r = T[1] + w * (T[3] + w * (T[5] + w * (T[7] + w * (T[9] + w * T[11]))));
    double v = z * (T[2] + w * (T[4] + w * (T[6] + w * (T[8] + w * (T[10] + w * T[12])))));
    double s = z * x;
    r = y + z * (s * (r + v) + y) + s * T[0];
    w = x + r;
    if (big) {
        s = 1 - 2 * odd;
        v = s - 2.0 * (x + (r - w * w / (w + s)));
        return sign ? -v : v;
    }
    if (!odd) return w;
    double w0 = uju_clear_low(w);
    v = r - (w0 - x);
    double a = -1.0 / w;
    double a0 = uju_clear_low(a);
    return a0 + a * (1.0 + a0 * w0 + a0 * v);
}

static inline double uju_sin(double x)
{
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x3e500000) return x;
    if (ix <= 0x3fe921fb) return uju_sin_kernel(x, 0.0);
    if (ix >= 0x7ff00000) return x - x;
    double y[2];
    int n = uju_rem_pio2(x, y);
    double r = n & 1 ? uju_cos_kernel(y[0], y[1]) : uju_sin_kernel(y[0], y[1]);
    return n & 2 ? -r : r;
}

static inline double uju_cos(double x)
{
    uint32_t ix = uju_magnitude(x);
    if (ix <= 0x3fe921fb) return uju_cos_kernel(x, 0.0);
    if (ix >= 0x7ff00000) return x - x;
    double y[2];
    int n = uju_rem_pio2(x, y);
    double r = n & 1 ? uju_sin_kernel(y[0], y[1]) : uju_cos_kernel(y[0], y[1]);
    return (n + 1) & 2 ? -r : r;
}

static inline double uju_tan(double x)
{
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x3e400000) return x;
    if (ix <= 0x3fe921fb) return uju_tan_kernel(x, 0.0, 0);
    if (ix >= 0x7ff00000) return x - x;
    double y[2];
    int n = uju_rem_pio2(x, y);
    return uju_tan_kernel(y[0], y[1], n & 1);
}

/* ---- 역삼각함수 -------------------------------------------------------------------------------------------------- */

static const double uju_pio2_hi = 1.57079632679489655800e+00, uju_pio2_lo = 6.12323399573676603587e-17;

/* `(asin(x) - x) / x` 입니다. `z` 는 `x` 의 제곱입니다. */
static inline double uju_asin_ratio(double z)
{
    static const double pS0 = 1.66666666666666657415e-01, pS1 = -3.25565818622400915405e-01;
    static const double pS2 = 2.01212532134862925881e-01, pS3 = -4.00555345006794114027e-02;
    static const double pS4 = 7.91534994289814532176e-04, pS5 = 3.47933107596021167570e-05;
    static const double qS1 = -2.40339491173441421878e+00, qS2 = 2.02094576023350569471e+00;
    static const double qS3 = -6.88283971605453293030e-01, qS4 = 7.70381505559019352791e-02;
    double p = z * (pS0 + z * (pS1 + z * (pS2 + z * (pS3 + z * (pS4 + z * pS5)))));
    double q = 1.0 + z * (qS1 + z * (qS2 + z * (qS3 + z * qS4)));
    return p / q;
}

static inline double uju_asin(double x)
{
    uint32_t ix = uju_magnitude(x);
    double ax = fabs(x);
    if (!(ax < 1.0)) return ax == 1.0 ? x * uju_pio2_hi : NAN;
    if (ix < 0x3fe00000) return ix < 0x3e500000 ? x : x + x * uju_asin_ratio(x * x);
    double z = (1.0 - ax) * 0.5;
    double s = sqrt(z);
    double r = uju_asin_ratio(z);
    double result;
    if (ix >= 0x3fef3333) {
        result = uju_pio2_hi - (2 * (s + s * r) - uju_pio2_lo);
    } else {
        double f = uju_clear_low(s);
        double c = (z - f * f) / (s + f);
        result = 0.5 * uju_pio2_hi - (2 * s * r - (uju_pio2_lo - 2 * c) - (0.5 * uju_pio2_hi - 2 * f));
    }
    return x < 0 ? -result : result;
}

static inline double uju_acos(double x)
{
    if (!(fabs(x) < 1.0)) return x == 1.0 ? 0.0 : x == -1.0 ? 2 * uju_pio2_hi : NAN;
    if (uju_magnitude(x) < 0x3fe00000) return uju_pio2_hi - (x - (uju_pio2_lo - x * uju_asin_ratio(x * x)));
    if (x < 0) {
        double z = (1.0 + x) * 0.5;
        double s = sqrt(z);
        double w = uju_asin_ratio(z) * s - uju_pio2_lo;
        return 2 * (uju_pio2_hi - (s + w));
    }
    double z = (1.0 - x) * 0.5;
    double s = sqrt(z);
    double df = uju_clear_low(s);
    double c = (z - df * df) / (s + df);
    double w = uju_asin_ratio(z) * s + c;
    return 2 * (df + w);
}

static inline double uju_atan(double x)
{
    static const double hi[] = {4.63647609000806093515e-01, 7.85398163397448278999e-01, 9.82793723247329054082e-01,
                                1.57079632679489655800e+00};
    static const double lo[] = {2.26987774529616870924e-17, 3.06161699786838301793e-17, 1.39033110312309984516e-17,
                                6.12323399573676603587e-17};
    static const double A[] = {
        3.33333333333329318027e-01, -1.99999999998764832476e-01, 1.42857142725034663711e-01, -1.11111104054623557880e-01,
        9.09088713343650656196e-02, -7.69187620504482999495e-02, 6.66107313738753120669e-02, -5.83357013379057348645e-02,
        4.97687799461593236017e-02, -3.65315727442169155270e-02, 1.62858201153657823623e-02,
    };
    if (x != x) return x;
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x3e400000) return x;
    if (ix >= 0x44100000) return x < 0 ? -hi[3] : hi[3];
    double ax = fabs(x), r;
    int id = ix < 0x3fdc0000 ? -1 : ix < 0x3fe60000 ? 0 : ix < 0x3ff30000 ? 1 : ix < 0x40038000 ? 2 : 3;
    switch (id) {
    case 0: r = (2.0 * ax - 1.0) / (2.0 + ax); break;
    case 1: r = (ax - 1.0) / (ax + 1.0); break;
    case 2: r = (ax - 1.5) / (1.0 + 1.5 * ax); break;
    case 3: r = -1.0 / ax; break;
    default: r = x;
    }
    double z = r * r;
    double w = z * z;
    double s1 = z * (A[0] + w * (A[2] + w * (A[4] + w * (A[6] + w * (A[8] + w * A[10])))));
    double s2 = w * (A[1] + w * (A[3] + w * (A[5] + w * (A[7] + w * A[9]))));
    if (id < 0) return r - r * (s1 + s2);
    z = hi[id] - (r * (s1 + s2) - lo[id] - r);
    return x < 0 ? -z : z;
}

static inline double uju_atan2(double y, double x)
{
    static const double pi = 3.1415926535897931160E+00, pi_lo = 1.2246467991473531772E-16;
    if (x != x || y != y) return x + y;
    int left = signbit(x) != 0;
    double result;
    if (y == 0.0) {
        result = left ? pi : 0.0;
    } else if (x == 0.0) {
        result = pi / 2;
    } else if (isinf(x)) {
        result = isinf(y) ? (left ? 3 * pi / 4 : pi / 4) : (left ? pi : 0.0);
    } else {
        uint32_t ix = uju_magnitude(x), iy = uju_magnitude(y);
        if (ix + (64 << 20) < iy || isinf(y)) {
            result = pi / 2;
        } else {
            /* 왼쪽 절반에서는 비가 아주 작으면 0 으로 봅니다. pi 에서 빼도 값이 달라지지 않습니다. */
            double z = left && iy + (64 << 20) < ix ? 0.0 : uju_atan(fabs(y / x));
            result = left ? pi - (z - pi_lo) : z;
        }
    }
    return signbit(y) ? -result : result;
}

/* ---- 지수와 로그 ------------------------------------------------------------------------------------------------- */

static const double uju_ln2_hi = 6.93147180369123816490e-01, uju_ln2_lo = 1.90821492927058770002e-10;

static inline double uju_expm1(double x)
{
    static const double invln2 = 1.44269504088896338700e+00;
    static const double Q1 = -3.33333333333331316428e-02, Q2 = 1.58730158725481460165e-03;
    static const double Q3 = -7.93650757867487942473e-05, Q4 = 4.00821782732936239552e-06;
    static const double Q5 = -2.01099218183624371326e-07;
    if (x != x) return x;
    uint32_t hx = uju_magnitude(x);
    int negative = x < 0;
    if (hx >= 0x4043687A) {
        if (negative) return -1;
        if (x > 7.09782712893383973096e+02) return INFINITY;
    }
    int k = 0;
    double c = 0.0;
    if (hx > 0x3fd62e42) {
        k = hx < 0x3FF0A2B2 ? (negative ? -1 : 1) : (int)(invln2 * x + (negative ? -0.5 : 0.5));
        double hi = x - k * uju_ln2_hi;
        double lo = k * uju_ln2_lo;
        x = hi - lo;
        c = (hi - x) - lo;
    } else if (hx < 0x3c900000) {
        return x;
    }
    double hfx = 0.5 * x;
    double hxs = x * hfx;
    double r1 = 1.0 + hxs * (Q1 + hxs * (Q2 + hxs * (Q3 + hxs * (Q4 + hxs * Q5))));
    double t = 3.0 - r1 * hfx;
    double e = hxs * ((r1 - t) / (6.0 - x * t));
    if (k == 0) return x - (x * e - hxs);
    e = x * (e - c) - c;
    e -= hxs;
    if (k == -1) return 0.5 * (x - e) - 0.5;
    if (k == 1) return x < -0.25 ? -2.0 * (e - (x + 0.5)) : 1.0 + 2.0 * (x - e);
    double twopk = uju_asdouble((uint64_t)(0x3ff + k) << 52);
    if (k < 0 || k > 56) {
        double y = x - e + 1.0;
        return (k == 1024 ? y * 2.0 * 0x1p1023 : y * twopk) - 1.0;
    }
    double twomk = uju_asdouble((uint64_t)(0x3ff - k) << 52);
    return (k < 20 ? x - e + (1 - twomk) : x - (e + twomk) + 1) * twopk;
}

/* `log(1 + f)` 를 `f - hfsq + s * (hfsq + R)` 로 적을 때의 `R` 입니다. `s` 는 `f / (2 + f)` 입니다. */
static inline double uju_log_series(double s)
{
    static const double Lg1 = 6.666666666666735130e-01, Lg2 = 3.999999999940941908e-01, Lg3 = 2.857142874366239149e-01;
    static const double Lg4 = 2.222219843214978396e-01, Lg5 = 1.818357216161805012e-01, Lg6 = 1.531383769920937332e-01;
    static const double Lg7 = 1.479819860511658591e-01;
    double z = s * s;
    double w = z * z;
    double t1 = w * (Lg2 + w * (Lg4 + w * Lg6));
    double t2 = z * (Lg1 + w * (Lg3 + w * (Lg5 + w * Lg7)));
    return t2 + t1;
}

/* `x` 를 `2^k * m` 으로 나눕니다. `m` 은 `sqrt(2)/2` 와 `sqrt(2)` 사이입니다. */
static inline double uju_log_split(double x, int *k)
{
    uint32_t hx = uju_high_word(x) + (0x3ff00000 - 0x3fe6a09e);
    *k = (int)(hx >> 20) - 0x3ff;
    hx = (hx & 0x000fffff) + 0x3fe6a09e;
    return uju_asdouble((uint64_t)hx << 32 | (uju_asuint64(x) & 0xffffffff));
}

static inline double uju_log1p(double x)
{
    if (!(x > -1.0)) return x == -1.0 ? -INFINITY : NAN;
    if (x == INFINITY) return x;
    uint32_t hx = uju_high_word(x);
    if (hx << 1 < 0x3ca00000u << 1) return x;
    int k = 0;
    double c = 0.0, f = x;
    if (!(hx < 0x3fda827a || (hx >> 31 && hx <= 0xbfd2bec4))) {
        double u = 1 + x;
        double m = uju_log_split(u, &k);
        if (k < 54) c = (k >= 2 ? 1 - (u - x) : x - (u - 1)) / u;
        f = m - 1;
    }
    double hfsq = 0.5 * f * f;
    double s = f / (2.0 + f);
    double dk = k;
    return s * (hfsq + uju_log_series(s)) + (dk * uju_ln2_lo + c) - hfsq + f + dk * uju_ln2_hi;
}

/* `log2` 와 `log10` 입니다. `inv_hi + inv_lo` 는 밑의 로그의 역수이고 `two_hi + two_lo` 는 그 밑의 `log(2)` 입니다. */
static inline double uju_log_base(double x, double inv_hi, double inv_lo, double two_hi, double two_lo)
{
    if (!(x > 0.0)) return x == 0.0 ? -INFINITY : NAN;
    if (x == INFINITY) return x;
    if (x == 1.0) return 0.0;
    int scaled = x < 0x1p-1022 ? 54 : 0, k;
    double f = uju_log_split(scaled ? x * 0x1p54 : x, &k) - 1.0;
    double hfsq = 0.5 * f * f;
    double s = f / (2.0 + f);
    double hi = uju_clear_low(f - hfsq);
    double lo = f - hi - hfsq + s * (hfsq + uju_log_series(s));
    double dk = k - scaled;
    double val_hi = hi * inv_hi;
    double val_lo = dk * two_lo + (lo + hi) * inv_lo + lo * inv_hi;
    double y = dk * two_hi;
    double w = y + val_hi;
    return val_lo + ((y - w) + val_hi) + w;
}

static inline double uju_log2(double x)
{
    return uju_log_base(x, 1.44269504072144627571e+00, 1.67517131648865118353e-10, 1.0, 0.0);
}

static inline double uju_log10(double x)
{
    return uju_log_base(x, 4.34294481878168880939e-01, 2.50829467116452752298e-11, 3.01029995663611771306e-01,
                        3.69423907715893078616e-13);
}

/* ---- 쌍곡선함수 -------------------------------------------------------------------------------------------------- */

/* `exp(x)` 의 절반입니다. `exp(x)` 가 오버플로인 크기에서도 정확합니다. */
static inline double uju_half_exp_large(double x)
{
    double scale = 0x1p1021;
    return uju_exp(x - 0x1.62066151add8bp+10) * scale * scale;
}

static inline double uju_sinh(double x)
{
    double ax = fabs(x), r;
    uint32_t w = uju_magnitude(x);
    if (w < 0x3ff00000 - (26 << 20)) return x;
    if (w < 0x40862e42) {
        double t = uju_expm1(ax);
        r = 0.5 * (w < 0x3ff00000 ? 2 * t - t * t / (t + 1) : t + t / (t + 1));
    } else {
        r = uju_half_exp_large(ax);
    }
    return x < 0 ? -r : r;
}

static inline double uju_cosh(double x)
{
    double ax = fabs(x);
    uint32_t w = uju_magnitude(x);
    if (w < 0x3ff00000 - (26 << 20)) return 1;
    if (w < 0x3fe62e42) {
        double t = uju_expm1(ax);
        return 1 + t * t / (2 * (1 + t));
    }
    if (w < 0x40862e42) {
        double t = uju_exp(ax);
        return 0.5 * (t + 1 / t);
    }
    return uju_half_exp_large(ax);
}

static inline double uju_tanh(double x)
{
    if (x != x) return x;
    double ax = fabs(x), t = ax;
    uint32_t w = uju_magnitude(x);
    if (w > 0x40340000) {
        t = 1;
    } else if (w > 0x3fe193ea) {
        t = 1 - 2 / (uju_expm1(2 * ax) + 2);
    } else if (w > 0x3fd058ae) {
        t = uju_expm1(2 * ax);
        t = t / (t + 2);
    } else if (w >= 0x00100000) {
        t = uju_expm1(-2 * ax);
        t = -t / (t + 2);
    }
    return signbit(x) ? -t : t;
}

/* ---- 오차함수 ---------------------------------------------------------------------------------------------------- */

/* 크기가 0.84375 보다 작은 `x` 의 `erf(x) / x - 1` 입니다. */
static inline double uju_erf_ratio(double x)
{
    static const double pp0 = 1.28379167095512558561e-01, pp1 = -3.25042107247001499370e-01;
    static const double pp2 = -2.84817495755985104766e-02, pp3 = -5.77027029648944159157e-03;
    static const double pp4 = -2.37630166566501626084e-05;
    static const double qq1 = 3.97917223959155352819e-01, qq2 = 6.50222499887672944485e-02;
    static const double qq3 = 5.08130628187576562776e-03, qq4 = 1.32494738004321644526e-04;
    static const double qq5 = -3.96022827877536812320e-06;
    double z = x * x;
    double r = pp0 + z * (pp1 + z * (pp2 + z * (pp3 + z * pp4)));
    double s = 1.0 + z * (qq1 + z * (qq2 + z * (qq3 + z * (qq4 + z * qq5))));
    return r / s;
}

/* 크기가 0.84375 와 28 사이인 `x` 의 `erfc(|x|)` 입니다. */
static inline double uju_erfc_tail(double x)
{
    static const double erx = 8.45062911510467529297e-01;
    static const double pa0 = -2.36211856075265944077e-03, pa1 = 4.14856118683748331666e-01;
    static const double pa2 = -3.72207876035701323847e-01, pa3 = 3.18346619901161753674e-01;
    static const double pa4 = -1.10894694282396677476e-01, pa5 = 3.54783043256182359371e-02;
    static const double pa6 = -2.16637559486879084300e-03;
    static const double qa1 = 1.06420880400844228286e-01, qa2 = 5.40397917702171048937e-01;
    static const double qa3 = 7.18286544141962662868e-02, qa4 = 1.26171219808761642112e-01;
    static const double qa5 = 1.36370839120290507362e-02, qa6 = 1.19844998467991074170e-02;
    static const double ra0 = -9.86494403484714822705e-03, ra1 = -6.93858572707181764372e-01;
    static const double ra2 = -1.05586262253232909814e+01, ra3 = -6.23753324503260060396e+01;
    static const double ra4 = -1.62396669462573470355e+02, ra5 = -1.84605092906711035994e+02;
    static const double ra6 = -8.12874355063065934246e+01, ra7 = -9.81432934416914548592e+00;
    static const double sa1 = 1.96512716674392571292e+01, sa2 = 1.37657754143519042600e+02;
    static const double sa3 = 4.34565877475229228821e+02, sa4 = 6.45387271733267880336e+02;
    static const double sa5 = 4.29008140027567833386e+02, sa6 = 1.08635005541779435134e+02;
    static const double sa7 = 6.57024977031928170135e+00, sa8 = -6.04244152148580987438e-02;
    static const double rb0 = -9.86494292470009928597e-03, rb1 = -7.99283237680523006574e-01;
    static const double rb2 = -1.77579549177547519889e+01, rb3 = -1.60636384855821916062e+02;
    static const double rb4 = -6.37566443368389627722e+02, rb5 = -1.02509513161107724954e+03;
    static const double rb6 = -4.83519191608651397019e+02;
    static const double sb1 = 3.03380607434824582924e+01, sb2 = 3.25792512996573918826e+02;
    static const double sb3 = 1.53672958608443695994e+03, sb4 = 3.19985821950859553908e+03;
    static const double sb5 = 2.55305040643316442583e+03, sb6 = 4.74528541206955367215e+02;
    static const double sb7 = -2.24409524465858183362e+01;
    uint32_t ix = uju_magnitude(x);
    x = fabs(x);
    if (ix < 0x3ff40000) {
        double s = x - 1;
        double p = pa0 + s * (pa1 + s * (pa2 + s * (pa3 + s * (pa4 + s * (pa5 + s * pa6)))));
        double q = 1 + s * (qa1 + s * (qa2 + s * (qa3 + s * (qa4 + s * (qa5 + s * qa6)))));
        return 1 - erx - p / q;
    }
    double s = 1 / (x * x), r, d;
    if (ix < 0x4006db6d) {
        r = ra0 + s * (ra1 + s * (ra2 + s * (ra3 + s * (ra4 + s * (ra5 + s * (ra6 + s * ra7))))));
        d = 1.0 + s * (sa1 + s * (sa2 + s * (sa3 + s * (sa4 + s * (sa5 + s * (sa6 + s * (sa7 + s * sa8)))))));
    } else {
        r = rb0 + s * (rb1 + s * (rb2 + s * (rb3 + s * (rb4 + s * (rb5 + s * rb6)))));
        d = 1.0 + s * (sb1 + s * (sb2 + s * (sb3 + s * (sb4 + s * (sb5 + s * (sb6 + s * sb7))))));
    }
    double z = uju_clear_low(x);
    return uju_exp(-z * z - 0.5625) * uju_exp((z - x) * (z + x) + r / d) / x;
}

static inline double uju_erf(double x)
{
    if (x != x) return x;
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x3e300000) return 0.125 * (8 * x + 1.02703333676410069053e+00 * x);
    if (ix < 0x3feb0000) return x + x * uju_erf_ratio(x);
    double y = ix < 0x40180000 ? 1 - uju_erfc_tail(x) : 1;
    return x < 0 ? -y : y;
}

static inline double uju_erfc(double x)
{
    if (x != x) return x;
    uint32_t ix = uju_magnitude(x);
    if (ix < 0x3c700000) return 1.0 - x;
    if (ix < 0x3feb0000) {
        double y = uju_erf_ratio(x);
        return x < 0.25 ? 1.0 - (x + x * y) : 0.5 - (x - 0.5 + x * y);
    }
    double y = ix < 0x403c0000 ? uju_erfc_tail(x) : 0.0;
    return x < 0 ? 2 - y : y;
}
