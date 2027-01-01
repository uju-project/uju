/* 준비 프로그램이 쓰는 런타임입니다(`uju.compiler.prep`).
 *
 * 준비 프로그램은 커널이 읽는 계약 상수를 해석기 대신 계산합니다. 값의 뜻은 해석기(`uju.ir.interpret`)와 같습니다.
 * 해석기와 같은 값을 낼 수 없는 경우에는 정의를 해석기에 넘깁니다(`UJU_FALLBACK`). 모델의 `try` 는 이 실패를 잡지
 * 않습니다.
 *
 * 생성 소스는 `uju_rt.h`, 문자 상수, 이 파일, 정의의 목록, `uju_prep_defs.h`, 정의의 순서로 되어 있습니다.
 *
 * - `uju_prep_math.h`: 수의 연산
 * - `uju_prep_text.h`: 문자의 연산
 * - `uju_prep_table.h`: 표 읽기
 * - `uju_prep_defs.h`: 정의를 읽을 때 계산하는 일과, 호스트가 부르는 함수
 */
#pragma once
#include <stdlib.h>

#include "uju_rt.h"

/* 해석기에 넘긴다는 실패 코드입니다(`uju.compiler.failures.Failure.FALLBACK`). */
enum { UJU_E_FALLBACK = 100 };

#define UJU_FAIL(ctx, code) uju_raise((ctx), (code), 0, -1, 0, 0)
#define UJU_FALLBACK(ctx) UJU_FAIL((ctx), UJU_E_FALLBACK)

/* 절댓값이 이 수 이하인 정수는 실수로 바꿔도 값이 그대로입니다. */
#define UJU_EXACT 0x1p53

/* ---- 상태 -------------------------------------------------------------------------------------------------------- */

/* 정의나 입력 하나의 상태입니다. 음수는 실패 코드이고, 다시 읽으면 같은 코드로 실패합니다. */
enum { UJU_PENDING = 0, UJU_RUNNING = 1, UJU_DONE = 2 };

typedef struct uju_pst {
    /* 호스트가 만든 버퍼입니다(`uju.compiler.prep.runner`). */
    int8_t *status;         /* 프로퍼티마다의 상태 */
    char *values;           /* 프로퍼티의 값 */
    int8_t *time_status;    /* 시점마다, 시간 메서드마다의 상태 */
    char *time_values;      /* 시점마다, 시간 메서드의 값 */
    int8_t *input_status;   /* 호스트가 읽는 입력마다의 상태 */
    uint64_t *input_values; /* 호스트가 읽은 입력의 값 */

    /* 계약을 시작할 때 정합니다. */
    int64_t run_values[UJU_RUN_SCALARS];   /* 실행 인자. 순서는 `uju.compiler.prep.layout.RUN_SCALARS` 입니다 */
    int64_t run_failures[UJU_RUN_SCALARS]; /* 호스트가 실행 인자를 읽다 실패한 코드. 없으면 0 */
    int64_t axis;                          /* 시간 축의 길이 */
    int64_t full_end;                      /* 계산이 끝나는 시점. 아직 모르면 -1 */
    int64_t lanes;                         /* 시나리오의 수 */

    /* 정의를 계산하는 동안 바뀝니다. */
    int64_t depth;           /* 겹쳐서 계산하는 정의의 수 */
    uint64_t *top;           /* 지역 배열의 작업 공간에서 비어 있는 곳의 시작 */
    struct uju_block *block; /* 마지막에 잡은 힙 배열 */
} uju_pst;

static uju_pst uju_state;
static uju_fail uju_failure;
static uju_ctx uju_context = {.fail = &uju_failure, .t = -1};

/* 정의 하나입니다. */
typedef struct uju_def {
    void (*compute)(uju_ctx *, uju_pst *, int64_t t);
    int64_t offset; /* `values` 나, `time_values` 의 한 시점에서 값이 있는 바이트 위치 */
} uju_def;

/* ---- 힙 배열 ----------------------------------------------------------------------------------------------------- */

/* 큰 지역 배열입니다. 정의를 다 계산하거나 실패하면 그 정의가 잡은 배열을 놓습니다. */
typedef struct uju_block {
    struct uju_block *before;
    uint64_t words[];
} uju_block;

/* 0 으로 채운 배열을 잡습니다. 메모리가 모자라면 해석기에 넘깁니다. 해석기는 파이썬의 `MemoryError` 를 냅니다. */
static double *uju_heap(uju_ctx *ctx, int64_t words)
{
    uju_block *block = calloc(1, sizeof(uju_block) + (size_t)words * sizeof(uint64_t));
    if (!block) UJU_FALLBACK(ctx);
    block->before = uju_state.block;
    uju_state.block = block;
    return (double *)block->words;
}

static void uju_free_blocks(uju_pst *st, const uju_block *until)
{
    while (st->block != until) {
        uju_block *block = st->block;
        st->block = block->before;
        free(block);
    }
}

/* ---- 호스트가 넘기는 값 ------------------------------------------------------------------------------------------ */

/* 입력 `site` 를 읽어 `input_values[site]` 에 쓰는 호스트의 함수입니다. 실패하면 실패 코드를 반환합니다. `name` 은 C 가
 * 만든 필드 이름의 코드입니다. 호스트는 입력의 인자를 계산하면서 `uju_prep_get` 을 다시 부를 수 있습니다. */
static int64_t (*uju_read_input)(int64_t site, int64_t name);

/* 입력의 값입니다. 처음 쓸 때 호스트가 읽습니다. */
UJU_INLINE const uint64_t *uju_input(uju_ctx *ctx, uju_pst *st, int64_t site)
{
    int8_t *status = &st->input_status[site];
    if (*status == UJU_PENDING) {
        int64_t failure = uju_read_input(site, 0);
        *status = failure ? (int8_t)-failure : UJU_DONE;
    }
    if (*status < 0) UJU_FAIL(ctx, -*status);
    return &st->input_values[site];
}

/* 이름이 `name` 인 필드의 값입니다. 호스트가 매번 읽어 같은 곳에 쓰므로, 다음 이름을 읽기 전에 값을 복사해야 합니다. */
UJU_INLINE const uint64_t *uju_named_input(uju_ctx *ctx, uju_pst *st, int64_t site, int64_t name)
{
    int64_t failure = uju_read_input(site, name);
    if (failure) UJU_FAIL(ctx, failure);
    return &st->input_values[site];
}

UJU_INLINE int64_t uju_run_scalar(uju_ctx *ctx, const uju_pst *st, int64_t k)
{
    if (st->run_failures[k]) UJU_FAIL(ctx, st->run_failures[k]);
    return st->run_values[k];
}

#include "uju_prep_math.h"
#include "uju_prep_text.h"
/* 표 읽기는 문자의 함수를 씁니다. */
#include "uju_prep_table.h"
