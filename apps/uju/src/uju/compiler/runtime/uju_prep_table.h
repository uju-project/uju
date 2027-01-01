/* 준비 프로그램의 표 읽기입니다(`uju.compiler.prep.inputs`).
 *
 * 이어 붙인 표 풀(`uju.tables.flat.FlatTables`)을 읽습니다. 규칙은 파이썬의 `uju.tablemethods`, `uju.tables.reader`,
 * `uju.tables.grid` 와 같습니다. 파이썬은 이름을 찾을 때 대소문자까지 같은 것을 먼저 찾습니다. 풀에는 대문자로 바꾼
 * 이름만 있으므로, 대소문자만 다른 이름이 둘 이상이면 해석기에 넘깁니다.
 */
#pragma once

/* 표 풀입니다. `code_table` 부터 `key_nan` 까지는 `FlatTables` 의 필드이고 이름과 순서가 같습니다. 나머지는
 * `uju.compiler.prep.tableview` 가 만듭니다. */
typedef struct uju_tables {
    const int32_t *code_table;
    const double *canon_value;
    const int32_t *canon_code;
    const int64_t *n_rows, *n_keys, *n_cols;
    const int64_t *month_start;
    const int64_t *sim_stride, *sim_count;
    const double *sim_first;
    const int64_t *kind_off;
    const int8_t *key_kinds;
    const int64_t *key_off;
    const double *keys, *sorted_keys;
    const int64_t *row_off, *sorted_rows;
    const int64_t *val_off;
    const double *numeric;
    const int32_t *texts;
    const uint8_t *blank;
    const int64_t *tx_off;
    const int64_t *col_off;
    const uint8_t *col_is_int;
    const int64_t *cols_off;
    const int32_t *cols_code, *cols_index;
    const int64_t *flat_off;
    const int32_t *flat_code, *flat_index;
    const uint8_t *key_nan;

    const uint8_t *cols_collide; /* 표마다, 대소문자만 다른 컬럼 이름이 있는지 */
    const uint8_t *flat_collide; /* 표마다, 키 레벨까지 더하면 그런 이름이 있는지 */
    const char *pool_blob;       /* 표 사전의 문자를 이어 붙인 것. 코드 c 의 문자는 `pool_off[c]` 부터입니다 */
    const int64_t *pool_off;
    int64_t names_collide;       /* 대소문자만 다른 표 이름이 있는지 */
    int64_t n_codes, n_canon, n_tables;
} uju_tables;

/* `uju.tables.codes` 와 같은 값입니다. */
enum { UJU_KIND_TEXT = 0, UJU_KIND_INT = 1 };
enum { UJU_SIM_NONE = -1, UJU_SIM_IRREGULAR = -2 };
#define UJU_NOT_MONTHS (-(INT64_C(1) << 62))

/* 이보다 키 레벨이 많은 표는 해석기가 읽습니다. */
#define UJU_MAX_KEYS 32

static const uju_tables *uju_T;

/* 모델이 읽은 표입니다. 호스트가 표 풀에 알립니다. */
static struct {
    uint8_t *seen;
    int64_t *list;
    int64_t count;
} uju_reads;

/* ---- 표 사전 ----------------------------------------------------------------------------------------------------- */

static const char *uju_pool_text(int64_t code, int64_t *size)
{
    *size = uju_T->pool_off[code + 1] - uju_T->pool_off[code];
    return uju_T->pool_blob + uju_T->pool_off[code];
}

static uju_index uju_pool = {.text = uju_pool_text};

/* 표 사전 코드마다의 문자 코드입니다. 계약을 시작하면 만든 문자를 지우므로 `contract` 가 이번 계약인 것만 맞습니다. */
typedef struct uju_pool_entry {
    int64_t contract, text;
} uju_pool_entry;

static uju_pool_entry *uju_pool_entries;
static int64_t uju_contract;

/* 표 사전의 문자를 읽은 값입니다. */
static int64_t uju_from_pool(uju_ctx *ctx, int64_t code)
{
    uju_pool_entry *entry = &uju_pool_entries[code];
    if (entry->contract != uju_contract) {
        int64_t size;
        const char *s = uju_pool_text(code, &size);
        entry->text = uju_intern(ctx, s, size);
        entry->contract = uju_contract;
    }
    return entry->text;
}

/* 문자 상수마다의 표 사전 코드입니다. */
static int32_t uju_literal_codes[UJU_NLIT];

/* 문자의 표 사전 코드입니다. 어느 표에도 없는 문자이면 -1 입니다. 대문자로 바꾸지 못하면 해석기에 넘깁니다. */
static int64_t uju_table_code(uju_ctx *ctx, int64_t text)
{
    enum { NOT_UPPER = -3 };
    int32_t *code = text >= 0 ? &uju_literal_codes[text] : &uju_made.table_codes[-1 - text];
    if (*code == UJU_CODE_UNKNOWN) {
        int64_t size;
        const char *s = uju_text(text, &size);
        int upper = uju_upper(ctx, s, size);
        *code = upper ? (int32_t)uju_index_find(&uju_pool, uju_draft.bytes, uju_draft.size) : NOT_UPPER;
    }
    if (*code == NOT_UPPER) UJU_FALLBACK(ctx);
    return *code;
}

/* ---- 키 ---------------------------------------------------------------------------------------------------------- */

/* 조회하는 키나 이름 하나입니다. 문자이거나 수입니다. */
typedef struct uju_key {
    int is_text;
    int64_t text;
    double number;
} uju_key;

UJU_INLINE uju_key uju_text_key(int64_t text) { return (uju_key){.is_text = 1, .text = text}; }
UJU_INLINE uju_key uju_number_key(double number) { return (uju_key){.number = number}; }

/* 이름이나 문자 키로 쓸 때의 표 사전 코드입니다. 수는 그 표기(`uju.tables.strings.canonical_text`)의 코드입니다. 없으면
 * -1 입니다. */
static int64_t uju_key_code(uju_ctx *ctx, const uju_key *key)
{
    if (key->is_text) return uju_table_code(ctx, key->text);
    const uju_tables *T = uju_T;
    if (key->number != key->number) UJU_FALLBACK(ctx);
    int64_t low = 0, high = T->n_canon;
    while (low < high) {
        int64_t middle = (low + high) / 2;
        if (T->canon_value[middle] < key->number) low = middle + 1;
        else high = middle;
    }
    return low < T->n_canon && T->canon_value[low] == key->number ? T->canon_code[low] : -1;
}

/* 키 행렬에 있는 값으로 바꿉니다(`uju.tables.table.key_value`). 맞을 수 없는 키는 NaN 입니다. */
static double uju_key_value(uju_ctx *ctx, int64_t table, int64_t level, const uju_key *key)
{
    const uju_tables *T = uju_T;
    if (T->key_kinds[T->kind_off[table] + level] == UJU_KIND_TEXT) {
        int64_t code = uju_key_code(ctx, key);
        return code < 0 ? NAN : (double)code;
    }
    if (!key->is_text) return key->number;
    int64_t size;
    const char *s = uju_text(key->text, &size);
    double value = NAN;
    if (uju_parse_float(s, size, &value) == UJU_UNSURE) UJU_FALLBACK(ctx);
    return value;
}

/* ---- 표, 컬럼, 행 찾기 ------------------------------------------------------------------------------------------- */

/* 표의 번호입니다. 없으면 -1 이고, 있으면 읽은 표로 적습니다. `code` 는 이름의 표 사전 코드입니다. */
static int64_t uju_find_table(uju_ctx *ctx, int64_t code)
{
    if (uju_T->names_collide) UJU_FALLBACK(ctx);
    int64_t table = code < 0 ? -1 : uju_T->code_table[code];
    if (table >= 0 && !uju_reads.seen[table]) {
        uju_reads.seen[table] = 1;
        uju_reads.list[uju_reads.count++] = table;
    }
    return table;
}

static int64_t uju_table(uju_ctx *ctx, int64_t name)
{
    int64_t table = uju_find_table(ctx, uju_table_code(ctx, name));
    if (table < 0) UJU_FAIL(ctx, UJU_E_FILE_NOT_FOUND);
    return table;
}

/* 코드의 순서로 적은 이름에서 `wanted` 의 컬럼 번호를 찾습니다. 없으면 -1 입니다. */
static int64_t uju_find_column(const int32_t *codes, const int32_t *columns, int64_t low, int64_t high, int64_t wanted)
{
    const int64_t end = high;
    while (low < high) {
        int64_t middle = (low + high) / 2;
        if (codes[middle] < wanted) low = middle + 1;
        else high = middle;
    }
    return low < end && codes[low] == wanted ? columns[low] : -1;
}

/* 값 컬럼의 번호입니다. */
static int64_t uju_column(uju_ctx *ctx, int64_t table, const uju_key *name)
{
    const uju_tables *T = uju_T;
    if (T->cols_collide[table]) UJU_FALLBACK(ctx);
    int64_t code = uju_key_code(ctx, name);
    return uju_find_column(T->cols_code, T->cols_index, T->cols_off[table], T->cols_off[table + 1], code);
}

/* 키 레벨이나 값 컬럼의 번호입니다. 키 레벨 k 의 번호는 `-k - 1` 이라, 첫 키 레벨은 없는 것과 같습니다. */
static int64_t uju_level_or_column(uju_ctx *ctx, int64_t table, const uju_key *name)
{
    const uju_tables *T = uju_T;
    if (T->flat_collide[table]) UJU_FALLBACK(ctx);
    int64_t code = uju_key_code(ctx, name);
    return uju_find_column(T->flat_code, T->flat_index, T->flat_off[table], T->flat_off[table + 1], code);
}

/* 키가 모두 맞는 첫 행입니다. 없으면 -1 입니다. 키의 수가 키 레벨보다 하나 적으면 첫 레벨은 첫 시나리오입니다. */
static int64_t uju_find_row(uju_ctx *ctx, int64_t table, const uju_key *keys, int64_t n)
{
    const uju_tables *T = uju_T;
    const int64_t levels = T->n_keys[table], rows = T->n_rows[table], given = levels - n;
    if (levels > UJU_MAX_KEYS || T->key_nan[table]) UJU_FALLBACK(ctx);
    double wanted[UJU_MAX_KEYS];
    for (int64_t level = 0; level < levels; level++) {
        wanted[level] = level < given ? T->sim_first[table] : uju_key_value(ctx, table, level, &keys[level - given]);
        if (wanted[level] != wanted[level]) return -1;
    }
    /* 키의 사전순으로 정렬한 행에서, 찾는 키보다 작지 않은 첫 행을 찾습니다. */
    const double *sorted = T->sorted_keys + T->key_off[table];
    int64_t low = 0, high = rows, matched = 0;
    while (low < high) {
        int64_t middle = (low + high) / 2, level = 0;
        while (level < levels && sorted[level * rows + middle] == wanted[level]) level++;
        if (level < levels && sorted[level * rows + middle] < wanted[level]) {
            low = middle + 1;
        } else {
            high = middle;
            matched = level == levels;
        }
    }
    return matched ? T->sorted_rows[T->row_off[table] + low] : -1;
}

/* ---- 원소 읽기 --------------------------------------------------------------------------------------------------- */

typedef struct uju_cell {
    int64_t table, row, column; /* 음수 컬럼은 키 레벨입니다 */
} uju_cell;

/* 키로 원소를 찾습니다. 키가 키 레벨보다 하나 많으면 마지막 키는 값 컬럼의 이름입니다. 찾지 못하면 0 을 반환합니다. */
static int uju_find_cell(uju_ctx *ctx, int64_t name, const uju_key *keys, int64_t n, uju_cell *cell)
{
    int64_t table = uju_table(ctx, name), levels = uju_T->n_keys[table];
    if (uju_T->n_cols[table] == 0) UJU_FALLBACK(ctx);
    if (n != levels && n != levels + 1) return 0;
    int64_t column = n == levels ? 0 : uju_column(ctx, table, &keys[levels]);
    *cell = (uju_cell){table, uju_find_row(ctx, table, keys, levels), column};
    return cell->row >= 0 && column >= 0;
}

/* 행 번호와 컬럼 이름으로 원소를 찾습니다. 행은 1부터 세고, 0 이하는 마지막 행에서 거꾸로 셉니다. */
static int uju_find_place(uju_ctx *ctx, int64_t name, const uju_key place[2], uju_cell *cell)
{
    int64_t table = uju_table(ctx, name), rows = uju_T->n_rows[table];
    double position = place[0].number;
    if (position != position) UJU_FAIL(ctx, UJU_E_VALUE);
    if (isinf(position)) UJU_FAIL(ctx, UJU_E_OVERFLOW);
    if (fabs(position) >= 0x1p62) return 0;
    int64_t row = (int64_t)position - 1, column = uju_level_or_column(ctx, table, &place[1]);
    if (row < 0) row += rows;
    *cell = (uju_cell){table, row, column};
    return row >= 0 && row < rows && column != -1;
}

/* 원소의 수입니다. 문자이거나 빈칸이면 NaN 입니다. */
static double uju_raw_number(const uju_cell *cell)
{
    const uju_tables *T = uju_T;
    const int64_t table = cell->table;
    if (cell->column >= 0) return T->numeric[T->val_off[table] + cell->row * T->n_cols[table] + cell->column];
    int64_t level = -cell->column - 1;
    if (T->key_kinds[T->kind_off[table] + level] == UJU_KIND_TEXT) return NAN;
    return T->keys[T->key_off[table] + level * T->n_rows[table] + cell->row];
}

/* 문자 컬럼이 있는 표에서 원소가 `texts` 와 `blank` 의 몇 번째인지입니다. 문자 컬럼이 없는 표이면 -1 입니다. */
static int64_t uju_text_place(const uju_cell *cell)
{
    const uju_tables *T = uju_T;
    int64_t start = T->tx_off[cell->table];
    return start < 0 ? -1 : start + cell->row * T->n_cols[cell->table] + cell->column;
}

/* 수로 읽습니다. 빈칸은 0 이고, 수가 아닌 문자는 `ValueError` 입니다. */
static double uju_cell_number(uju_ctx *ctx, const uju_cell *cell)
{
    double value = uju_raw_number(cell);
    if (cell->column >= 0) {
        int64_t place = uju_text_place(cell);
        if (place < 0 ? value != value : uju_T->blank[place]) return 0.0;
    }
    if (value != value) UJU_FAIL(ctx, UJU_E_VALUE);
    return value;
}

/* 문자로 읽습니다. 정수 컬럼의 수는 소수점 없이 적습니다. */
static int64_t uju_cell_text(uju_ctx *ctx, const uju_cell *cell)
{
    const uju_tables *T = uju_T;
    int whole;
    if (cell->column >= 0) {
        int64_t place = uju_text_place(cell);
        if (place >= 0 && T->texts[place] >= 0) return uju_from_pool(ctx, T->texts[place]);
        whole = T->col_is_int[T->col_off[cell->table] + cell->column];
    } else {
        int64_t level = -cell->column - 1;
        int8_t kind = T->key_kinds[T->kind_off[cell->table] + level];
        if (kind == UJU_KIND_TEXT) {
            double code = T->keys[T->key_off[cell->table] + level * T->n_rows[cell->table] + cell->row];
            return uju_from_pool(ctx, (int64_t)code);
        }
        whole = kind == UJU_KIND_INT;
    }
    double value = uju_raw_number(cell);
    if (!whole) return uju_float_text(ctx, value);
    return uju_int_text(ctx, uju_p_cast_f(ctx, value));
}

/* 모델이 부르는 메서드입니다. 찾지 못하면 0 을 반환합니다. */
static int uju_t_lookup(uju_ctx *ctx, int64_t name, const uju_key *keys, int64_t n, double *out)
{
    uju_cell cell;
    if (!uju_find_cell(ctx, name, keys, n, &cell)) return 0;
    *out = uju_cell_number(ctx, &cell);
    return 1;
}

static int uju_t_lookup_text(uju_ctx *ctx, int64_t name, const uju_key *keys, int64_t n, int64_t *out)
{
    uju_cell cell;
    if (!uju_find_cell(ctx, name, keys, n, &cell)) return 0;
    *out = uju_cell_text(ctx, &cell);
    return 1;
}

static int uju_t_cell(uju_ctx *ctx, int64_t name, const uju_key place[2], double *out)
{
    uju_cell cell;
    if (!uju_find_place(ctx, name, place, &cell)) return 0;
    *out = uju_cell_number(ctx, &cell);
    return 1;
}

static int uju_t_cell_text(uju_ctx *ctx, int64_t name, const uju_key place[2], int64_t *out)
{
    uju_cell cell;
    if (!uju_find_place(ctx, name, place, &cell)) return 0;
    *out = uju_cell_text(ctx, &cell);
    return 1;
}

static int64_t uju_t_row_count(uju_ctx *ctx, int64_t name) { return uju_T->n_rows[uju_table(ctx, name)]; }
static int64_t uju_t_column_count(uju_ctx *ctx, int64_t name) { return uju_T->n_cols[uju_table(ctx, name)]; }

/* ---- 월 격자 ----------------------------------------------------------------------------------------------------- */

UJU_INLINE void uju_set_reference(int64_t *ref, int64_t a, int64_t b, int64_t c, int64_t d, int64_t e)
{
    ref[0] = a, ref[1] = b, ref[2] = c, ref[3] = d, ref[4] = e;
}

/* `uju.tables.grid.grid_ref` 입니다. 읽을 수 없는 표이면 실패하지 않고 읽을 수 없는 참조를 적습니다. */
static void uju_t_grid_ref(uju_ctx *ctx, int64_t name, const uju_key *keys, int64_t n, int64_t *ref)
{
    const uju_tables *T = uju_T;
    int64_t code = uju_table_code(ctx, name), table = uju_find_table(ctx, code);
    if (table < 0) {
        uju_set_reference(ref, UJU_REF_TABLE_ABSENT, code, 0, 0, 0);
        return;
    }
    /* 월 격자가 아닌 표는 해석기가 표 이름을 적은 `ValueError` 를 냅니다. */
    if (T->month_start[table] == UJU_NOT_MONTHS) UJU_FALLBACK(ctx);

    int64_t levels = T->n_keys[table], stride = 0, count = 1, failure = 0;
    if (n == levels - 1) {
        stride = T->sim_stride[table], count = T->sim_count[table];
        if (stride < 0) failure = stride == UJU_SIM_NONE ? UJU_REF_NOT_INTEGER : UJU_REF_IRREGULAR;
    } else if (n != levels) {
        failure = UJU_REF_KEY_COUNT;
    }
    if (failure) {
        uju_set_reference(ref, failure, code, n, levels, 0);
        return;
    }
    int64_t row = uju_find_row(ctx, table, keys, n);
    if (row < 0) {
        uju_set_reference(ref, UJU_REF_ROW_ABSENT, code, 0, 0, 0);
        return;
    }
    if (count != 1 && count < uju_state.lanes) {
        uju_set_reference(ref, UJU_REF_LANES_SHORT, code, count, uju_state.lanes, 0);
        return;
    }
    int64_t n_cols = T->n_cols[table], step = count == 1 ? 0 : stride * n_cols;
    uju_set_reference(ref, T->val_off[table] + row * n_cols, step, count, T->month_start[table], n_cols);
}

/* `uju.tables.grid.grid_cell` 입니다. 행이나 달이 없으면 기본값이고, 그 밖의 실패는 해석기가 냅니다. */
static double uju_t_grid_cell(uju_ctx *ctx, const int64_t *ref, int64_t scenario, int64_t month, int has_fallback,
                              double fallback)
{
    int64_t base = ref[UJU_REF_BASE], stride = ref[UJU_REF_STRIDE], column = month - ref[UJU_REF_START];
    /* 표를 벗어난 시나리오 번호는 달과 기본값이 무엇이든 실패이므로 달보다 먼저 봅니다. */
    if (base >= 0 && stride && (scenario < 0 || scenario >= uju_state.lanes)) UJU_FALLBACK(ctx);
    if (base < 0 || column < 0 || column >= ref[UJU_REF_NCOLS]) {
        if (has_fallback && base >= UJU_REF_ROW_ABSENT) return fallback;
        UJU_FALLBACK(ctx);
    }
    double value = uju_T->numeric[base + scenario * stride + column];
    if (value != value) UJU_FALLBACK(ctx);
    return value;
}

/* `scenario_column(표, *키, 연, 월)` 의 값 `lanes` 개를 `out` 에 씁니다. `month` 는 `연 * 12 + 월` 입니다. */
static void uju_t_month_column(uju_ctx *ctx, int64_t name, const uju_key *keys, int64_t n, int64_t month, int64_t lanes,
                               double *out)
{
    int64_t ref[5];
    uju_t_grid_ref(ctx, name, keys, n, ref);
    /* 시나리오가 하나인 표는 파이썬에서 길이가 1 인 배열입니다. */
    if (lanes != uju_state.lanes || (ref[UJU_REF_COUNT] == 1 && lanes != 1)) UJU_FALLBACK(ctx);
    for (int64_t s = 0; s < lanes; s++) out[s] = uju_t_grid_cell(ctx, ref, s, month, 0, 0.0);
}
