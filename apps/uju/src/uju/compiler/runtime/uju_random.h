/* `uju.stats.random_uniform` 입니다. 네 정수에 난수 하나를 정해 두는 함수라 상태가 없습니다. 그래서 시나리오를 나누는 방법이나
 * 계산하는 순서가 달라도 값이 같습니다.
 *
 * Philox4x64-10 입니다(Salmon 외, "Parallel random numbers: as easy as 1, 2, 3", 2011). 카운터는 (i, j, k, 0), 키는
 * (seed, 0) 이고, 첫 워드의 위 52비트로 0 과 1 사이의 실수를 만듭니다. 0 과 1 은 나오지 않습니다. 파이썬의 구현과 비트까지
 * 같아야 합니다. */
#pragma once
#include <stdint.h>

static inline double uju_random_uniform(int64_t seed, int64_t i, int64_t j, int64_t k)
{
    uint64_t a = (uint64_t)i, b = (uint64_t)j, c = (uint64_t)k, d = 0;
    uint64_t key = (uint64_t)seed, other_key = 0;
    for (int round = 0; round < 10; round++) {
        unsigned __int128 first = (unsigned __int128)UINT64_C(0xD2E7470EE14C6C93) * a;
        unsigned __int128 second = (unsigned __int128)UINT64_C(0xCA5A826395121157) * c;
        a = (uint64_t)(second >> 64) ^ b ^ key;
        c = (uint64_t)(first >> 64) ^ d ^ other_key;
        b = (uint64_t)second;
        d = (uint64_t)first;
        key += UINT64_C(0x9E3779B97F4A7C15);
        other_key += UINT64_C(0xBB67AE8584CAA73B);
    }
    return ((double)(a >> 12) + 0.5) * 0x1p-52;
}
