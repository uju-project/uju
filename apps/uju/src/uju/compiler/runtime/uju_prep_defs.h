/* 정의를 읽을 때 계산하는 일과, 호스트가 부르는 함수입니다.
 *
 * 생성 소스는 이 파일을 include 하기 전에 정의의 목록 `uju_defs` 를 정합니다. 앞의 `UJU_PROPERTIES` 개는 프로퍼티이고
 * 나머지는 시간 메서드입니다. 정의는 처음 읽을 때 계산하고, 값이나 실패를 계약이 끝날 때까지 보관합니다.
 */
#pragma once

/* 정의를 이보다 깊게 겹쳐 계산해야 하면 해석기에 넘깁니다. */
#ifndef UJU_DEPTH
#define UJU_DEPTH 200
#endif

/* 지역 배열의 작업 공간입니다. */
static uint64_t uju_stack[UJU_STACK + 1];

/* 계산이 끝난 뒤의 시점에서 읽는 0 입니다. */
static const char uju_zeros[UJU_STEP_SIZE + 1];

/* 정의마다, 해석기에 넘긴 횟수입니다. */
static int64_t uju_fallback_counts[UJU_DEFINITIONS + 1];

/* ---- 계산 -------------------------------------------------------------------------------------------------------- */

/* 정의를 계산하고 상태를 적습니다. 실패하면 부른 쪽도 같은 코드로 실패합니다. `t` 는 시간 메서드의 시점입니다. */
static __attribute__((noinline)) void uju_compute(uju_ctx *ctx, uju_pst *st, int64_t k, int64_t t, int8_t *status)
{
    if (*status < 0) UJU_FAIL(ctx, -*status);
    if (*status == UJU_RUNNING || st->depth == UJU_DEPTH) UJU_FALLBACK(ctx);
    jmp_buf caller;
    memcpy(caller, ctx->jmp, sizeof(jmp_buf));
    const int64_t depth = st->depth;
    uint64_t *const top = st->top;
    uju_block *const block = st->block;

    *status = UJU_RUNNING;
    st->depth = depth + 1;
    if (setjmp(ctx->jmp) == 0) {
        uju_defs[k].compute(ctx, st, t);
        *status = UJU_DONE;
    } else {
        *status = (int8_t)-ctx->fail->code;
    }
    memcpy(ctx->jmp, caller, sizeof(jmp_buf));
    st->depth = depth;
    st->top = top;
    uju_free_blocks(st, block);
    if (*status == UJU_DONE) return;
    uju_fallback_counts[k] += *status == -UJU_E_FALLBACK;
    longjmp(ctx->jmp, 1);
}

/* 정의의 값을 두는 곳입니다. */
UJU_INLINE char *uju_storage(const uju_pst *st, int64_t k, int64_t t)
{
    return (k < UJU_PROPERTIES ? st->values : st->time_values + t * UJU_STEP_SIZE) + uju_defs[k].offset;
}

UJU_INLINE const char *uju_property(uju_ctx *ctx, uju_pst *st, int64_t k)
{
    if (st->status[k] != UJU_DONE) uju_compute(ctx, st, k, 0, &st->status[k]);
    return uju_storage(st, k, 0);
}

/* 시간 메서드의 시점 `t` 의 값입니다. 시간 축 밖은 `IndexError` 이고, 계산이 끝난 뒤의 시점은 0 입니다. */
UJU_INLINE const char *uju_time_value(uju_ctx *ctx, uju_pst *st, int64_t k, int64_t t)
{
    if (t < 0 || t >= st->full_end) {
        if (st->full_end < 0) UJU_FALLBACK(ctx);
        if (t < 0 || t >= st->axis) UJU_FAIL(ctx, UJU_E_INDEX);
        return uju_zeros;
    }
    int8_t *status = &st->time_status[t * (UJU_DEFINITIONS - UJU_PROPERTIES) + k - UJU_PROPERTIES];
    if (*status != UJU_DONE) uju_compute(ctx, st, k, t, status);
    return uju_storage(st, k, t);
}

/* 정의가 쓸 작업 공간을 잡습니다. 정의를 다 계산하면 `uju_compute` 가 놓습니다. */
UJU_INLINE uint64_t *uju_scratch(uju_ctx *ctx, uju_pst *st, int64_t words)
{
    uint64_t *start = st->top;
    if (words > uju_stack + UJU_STACK - start) UJU_FALLBACK(ctx);
    st->top = start + words;
    return start;
}

/* ---- 호스트가 부르는 함수 ---------------------------------------------------------------------------------------- */

/* 라이브러리를 불러온 뒤와 표 풀이 바뀔 때마다 부릅니다. 표를 읽지 않는 프로그램이면 `tables` 는 NULL 입니다. `math` 는
 * `uju_host_math` 의 순서로 놓은 함수의 주소입니다. 메모리가 모자라면 0 을 반환합니다. */
UJU_EXPORT int64_t uju_prep_init(const uju_tables *tables, const void *const *math, void *vector_pow, void *read_input)
{
    memcpy(&uju_host, math, sizeof(uju_host));
    uju_host_vector_pow = vector_pow;
    uju_read_input = read_input;
    for (int64_t code = 0; code < UJU_NLIT; code++) uju_literal_codes[code] = UJU_CODE_UNKNOWN;
    if (!uju_index_build(&uju_literals, UJU_NLIT, 0)) return 0;
    if (!uju_made.capacity && !uju_made_grow()) return 0;
    uju_T = tables;
    if (!tables) return 1;
    free(uju_pool_entries);
    free(uju_reads.seen);
    free(uju_reads.list);
    uju_contract = uju_reads.count = 0;
    uju_pool_entries = calloc((size_t)tables->n_codes + 1, sizeof(uju_pool_entry));
    uju_reads.seen = calloc((size_t)tables->n_tables + 1, sizeof(uint8_t));
    uju_reads.list = calloc((size_t)tables->n_tables + 1, sizeof(int64_t));
    if (!uju_pool_entries || !uju_reads.seen || !uju_reads.list) return 0;
    return uju_index_build(&uju_pool, tables->n_codes, 0);
}

/* 값과 상태를 두는 버퍼를 받습니다. 버퍼를 다시 만들 때마다 부릅니다. */
UJU_EXPORT void uju_prep_buffers(int8_t *status, char *values, int8_t *time_status, char *time_values,
                                 int8_t *input_status, uint64_t *input_values)
{
    uju_pst *st = &uju_state;
    st->status = status;
    st->values = values;
    st->time_status = time_status;
    st->time_values = time_values;
    st->input_status = input_status;
    st->input_values = input_values;
}

/* 계약을 시작합니다. 버퍼의 상태는 호스트가 0 으로 채웁니다. */
UJU_EXPORT void uju_prep_begin(int64_t axis, int64_t full_end, int64_t lanes)
{
    uju_state.axis = axis;
    uju_state.full_end = full_end;
    uju_state.lanes = lanes;
    uju_state.top = uju_stack;
    uju_contract++;
    uju_made_clear();
}

/* 실행 인자 하나를 정합니다. 문자의 코드가 계약마다 다르므로 `uju_prep_begin` 뒤에 부릅니다. */
UJU_EXPORT void uju_prep_set_run(int64_t k, int64_t value, int64_t failure)
{
    uju_state.run_values[k] = value;
    uju_state.run_failures[k] = failure;
}

/* 계산이 끝나는 시점을 정합니다. 그 전에는 시간 메서드를 계산하지 않습니다. */
UJU_EXPORT void uju_prep_set_end(int64_t full_end) { uju_state.full_end = full_end; }

/* 아래의 두 함수는 정의를 계산하다가 호스트가 입력을 읽는 동안에도 부릅니다. 그래서 실패한 정의가 돌아갈 곳(`jmp`)을
 * 되돌려 놓습니다. */

/* 정의 `k` 를 계산합니다. 값을 버퍼에 썼으면 1 이고, 해석기가 계산해야 하면 0 입니다. */
UJU_EXPORT int64_t uju_prep_get(int64_t k, int64_t t)
{
    uju_pst *st = &uju_state;
    if (k >= UJU_PROPERTIES && (t < 0 || t >= st->full_end)) return 0;
    jmp_buf caller;
    memcpy(caller, uju_context.jmp, sizeof(jmp_buf));
    int64_t computed = 0;
    if (setjmp(uju_context.jmp) == 0) {
        if (k < UJU_PROPERTIES) uju_property(&uju_context, st, k);
        else uju_time_value(&uju_context, st, k, t);
        computed = 1;
    }
    memcpy(uju_context.jmp, caller, sizeof(jmp_buf));
    return computed;
}

/* 문자의 코드를 `out` 에 쓰고 1 을 반환합니다. 메모리가 모자라면 0 입니다. */
UJU_EXPORT int64_t uju_prep_intern(const char *s, int64_t size, int64_t *out)
{
    jmp_buf caller;
    memcpy(caller, uju_context.jmp, sizeof(jmp_buf));
    int64_t found = 0;
    if (setjmp(uju_context.jmp) == 0) {
        *out = uju_intern(&uju_context, s, size);
        found = 1;
    }
    memcpy(uju_context.jmp, caller, sizeof(jmp_buf));
    return found;
}

UJU_EXPORT const char *uju_prep_text(int64_t code, int64_t *size) { return uju_text(code, size); }

UJU_EXPORT const int64_t *uju_prep_fallbacks(void) { return uju_fallback_counts; }

/* 지난번에 부른 뒤로 처음 읽은 표의 번호를 `tables` 로 알리고 그 수를 반환합니다. */
UJU_EXPORT int64_t uju_prep_reads(const int64_t **tables)
{
    int64_t count = uju_reads.count;
    *tables = uju_reads.list;
    uju_reads.count = 0;
    return count;
}
