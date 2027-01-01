/* 준비 프로그램의 문자 연산입니다(`uju.compiler.prep.texts`).
 *
 * 문자의 값은 코드이고, 같은 문자는 같은 코드입니다. 0 이상은 소스에 있는 문자 상수입니다. 0 은 빈 문자열이고, 앞부분은
 * 커널의 문자 상수와 같은 코드입니다. 음수는 계산하면서 만든 문자이고 계약을 시작할 때 모두 지웁니다.
 *
 * 문자는 UTF-8 로 두고, 글자 수와 글자의 위치는 파이썬처럼 코드 포인트로 셉니다.
 */
#pragma once

/* ---- 버퍼 -------------------------------------------------------------------------------------------------------- */

/* 길이가 늘어나는 바이트열입니다. */
typedef struct uju_buffer {
    char *bytes;
    int64_t size, capacity;
} uju_buffer;

static void uju_append(uju_ctx *ctx, uju_buffer *buffer, const char *s, int64_t size)
{
    if (buffer->size + size >= buffer->capacity) {
        int64_t capacity = 2 * (buffer->size + size) + 256;
        char *bytes = realloc(buffer->bytes, (size_t)capacity);
        if (!bytes) UJU_FALLBACK(ctx);
        buffer->bytes = bytes;
        buffer->capacity = capacity;
    }
    if (size) memcpy(buffer->bytes + buffer->size, s, (size_t)size);
    buffer->size += size;
}

UJU_INLINE void uju_append_char(uju_ctx *ctx, uju_buffer *buffer, char c) { uju_append(ctx, buffer, &c, 1); }

/* 새 문자를 만드는 버퍼입니다. 만든 문자를 `uju_intern` 이 복사해 갑니다. */
static uju_buffer uju_draft;

/* ---- 문자의 해시 ------------------------------------------------------------------------------------------------- */

/* 번호로 문자를 찾는 함수입니다. 크기를 `size` 에 씁니다. */
typedef const char *(*uju_text_of)(int64_t number, int64_t *size);

/* 문자로 번호를 찾는 해시입니다. */
typedef struct uju_index {
    uju_text_of text;
    int64_t *slots; /* 번호. 빈 곳은 -1 */
    int64_t mask;   /* 크기 - 1. 크기는 2 의 거듭제곱입니다 */
} uju_index;

static uint64_t uju_hash(const char *s, int64_t size)
{
    uint64_t h = UINT64_C(1469598103934665603);
    for (int64_t i = 0; i < size; i++) h = (h ^ (uint8_t)s[i]) * UINT64_C(1099511628211);
    return h ^ (h >> 29);
}

static int64_t uju_index_find(const uju_index *index, const char *s, int64_t size)
{
    int64_t i = (int64_t)uju_hash(s, size) & index->mask;
    for (; index->slots[i] >= 0; i = (i + 1) & index->mask) {
        int64_t found;
        const char *text = index->text(index->slots[i], &found);
        if (found == size && memcmp(text, s, (size_t)size) == 0) return index->slots[i];
    }
    return -1;
}

static void uju_index_add(uju_index *index, int64_t number)
{
    int64_t size;
    const char *s = index->text(number, &size);
    int64_t i = (int64_t)uju_hash(s, size) & index->mask;
    while (index->slots[i] >= 0) i = (i + 1) & index->mask;
    index->slots[i] = number;
}

/* 0 부터 `count` 앞까지의 번호를 넣어 새로 만듭니다. `room` 개까지 더 넣을 수 있습니다. 메모리가 모자라면 0 입니다. */
static int uju_index_build(uju_index *index, int64_t count, int64_t room)
{
    int64_t size = 16;
    while (size < 2 * (count + room)) size *= 2;
    int64_t *slots = realloc(index->slots, (size_t)size * sizeof(int64_t));
    if (!slots) return 0;
    for (int64_t i = 0; i < size; i++) slots[i] = -1;
    index->slots = slots;
    index->mask = size - 1;
    for (int64_t number = 0; number < count; number++) uju_index_add(index, number);
    return 1;
}

/* ---- 문자의 코드 ------------------------------------------------------------------------------------------------- */

static const char *uju_literal_text(int64_t code, int64_t *size)
{
    *size = uju_lit_off[code + 1] - uju_lit_off[code];
    return uju_lit_blob + uju_lit_off[code];
}

static uju_index uju_literals = {.text = uju_literal_text};

/* 계산하면서 만든 문자입니다. `k` 번째 문자의 코드는 `-1 - k` 입니다. */
static struct {
    uju_buffer bytes;
    int64_t *ends;        /* 문자마다 `bytes` 에서 끝나는 위치 */
    int32_t *table_codes; /* 문자마다의 표 사전 코드(`uju_table_code`) */
    int64_t count, capacity;
} uju_made;

static const char *uju_made_text(int64_t k, int64_t *size)
{
    int64_t start = k ? uju_made.ends[k - 1] : 0;
    *size = uju_made.ends[k] - start;
    return uju_made.bytes.bytes + start;
}

static uju_index uju_made_index = {.text = uju_made_text};

static const char *uju_text(int64_t code, int64_t *size)
{
    return code >= 0 ? uju_literal_text(code, size) : uju_made_text(-1 - code, size);
}

/* 만든 문자를 두는 배열을 두 배로 늘립니다. 메모리가 모자라면 0 을 반환합니다. */
static int uju_made_grow(void)
{
    int64_t capacity = uju_made.capacity ? 2 * uju_made.capacity : 1024;
    int64_t *ends = realloc(uju_made.ends, (size_t)capacity * sizeof(int64_t));
    if (!ends) return 0;
    uju_made.ends = ends;
    int32_t *table_codes = realloc(uju_made.table_codes, (size_t)capacity * sizeof(int32_t));
    if (!table_codes) return 0;
    uju_made.table_codes = table_codes;
    if (!uju_index_build(&uju_made_index, uju_made.count, capacity - uju_made.count)) return 0;
    uju_made.capacity = capacity;
    return 1;
}

static void uju_made_clear(void)
{
    uju_made.bytes.size = uju_made.count = 0;
    for (int64_t i = 0; i <= uju_made_index.mask; i++) uju_made_index.slots[i] = -1;
}

/* 표 사전 코드를 아직 찾지 않았다는 표시입니다. */
enum { UJU_CODE_UNKNOWN = -2 };

/* 문자의 코드입니다. 처음 보는 문자이면 새 코드를 정합니다. */
static int64_t uju_intern(uju_ctx *ctx, const char *s, int64_t size)
{
    int64_t literal = uju_index_find(&uju_literals, s, size);
    if (literal >= 0) return literal;
    int64_t made = uju_index_find(&uju_made_index, s, size);
    if (made >= 0) return -1 - made;
    if (uju_made.count == uju_made.capacity && !uju_made_grow()) UJU_FALLBACK(ctx);
    uju_append(ctx, &uju_made.bytes, s, size);
    made = uju_made.count++;
    uju_made.ends[made] = uju_made.bytes.size;
    uju_made.table_codes[made] = UJU_CODE_UNKNOWN;
    uju_index_add(&uju_made_index, made);
    return -1 - made;
}

/* 버퍼에 만든 문자의 코드입니다. */
UJU_INLINE int64_t uju_intern_draft(uju_ctx *ctx) { return uju_intern(ctx, uju_draft.bytes, uju_draft.size); }

/* ---- 자르기와 잇기 ----------------------------------------------------------------------------------------------- */

/* UTF-8 에서 글자의 둘째 바이트부터입니다. */
UJU_INLINE int uju_is_continuation(char c) { return ((uint8_t)c & 0xC0) == 0x80; }

/* 앞에서 `count` 글자가 쓰는 바이트 수입니다. */
static int64_t uju_prefix_size(const char *s, int64_t size, int64_t count)
{
    int64_t i = 0;
    for (; count > 0 && i < size; count--) {
        i++;
        while (i < size && uju_is_continuation(s[i])) i++;
    }
    return i;
}

static int64_t uju_text_length(int64_t code)
{
    int64_t size, length = 0;
    const char *s = uju_text(code, &size);
    for (int64_t i = 0; i < size; i++) length += !uju_is_continuation(s[i]);
    return length;
}

/* `문자[lower:upper]` 입니다. */
static int64_t uju_text_slice(uju_ctx *ctx, int64_t code, int64_t lower, int64_t upper)
{
    int64_t length = uju_text_length(code), start, size;
    int64_t count = uju_slice(ctx, lower, upper, 1, length, 0, 0, 0, &start);
    if (count == length) return code;
    const char *s = uju_text(code, &size);
    int64_t skipped = uju_prefix_size(s, size, start);
    uju_draft.size = 0;
    uju_append(ctx, &uju_draft, s + skipped, uju_prefix_size(s + skipped, size - skipped, count));
    return uju_intern_draft(ctx);
}

/* `uju.text_left(s, n)` 과 `uju.text_right(s, n)` 과 `uju.text_mid(s, offset, n)` 입니다. */
static int64_t uju_text_left(uju_ctx *ctx, int64_t code, int64_t n) { return uju_text_slice(ctx, code, 0, n); }

static int64_t uju_text_right(uju_ctx *ctx, int64_t code, int64_t n)
{
    return n > 0 ? uju_text_slice(ctx, code, -n, INT64_MAX) : 0;
}

static int64_t uju_text_mid(uju_ctx *ctx, int64_t code, int64_t offset, int64_t n)
{
    return uju_text_slice(ctx, code, offset, uju_p_add(ctx, offset, n));
}

static int64_t uju_text_concat(uju_ctx *ctx, int64_t a, int64_t b)
{
    if (a == 0) return b;
    if (b == 0) return a;
    uju_draft.size = 0;
    for (int k = 0; k < 2; k++) {
        int64_t size;
        const char *s = uju_text(k ? b : a, &size);
        uju_append(ctx, &uju_draft, s, size);
    }
    return uju_intern_draft(ctx);
}

/* Record 의 문자 필드에 쓰는 문자입니다. `width` 글자를 넘으면 `ValueError` 입니다. */
static int64_t uju_text_fit(uju_ctx *ctx, int64_t code, int64_t width)
{
    if (uju_text_length(code) > width) UJU_FAIL(ctx, UJU_E_VALUE);
    return code;
}

/* numpy 의 고정폭 문자 배열에 쓰는 문자입니다. `width` 글자를 넘는 부분은 버립니다. */
static int64_t uju_text_clip(uju_ctx *ctx, int64_t code, int64_t width)
{
    return uju_text_slice(ctx, code, 0, width);
}

/* ---- 대문자로 바꾸기 --------------------------------------------------------------------------------------------- */

/* 파이썬의 `str.upper()` 를 버퍼에 쓰고 1 을 반환합니다. ASCII 와, 바꿔도 그대로인 글자(`uju_caseless`)만 바꿀 수
 * 있습니다. 다른 글자가 있으면 0 을 반환합니다. */
static int uju_upper(uju_ctx *ctx, const char *s, int64_t size)
{
    uju_draft.size = 0;
    uju_append(ctx, &uju_draft, s, size);
    for (int64_t i = 0; i < size;) {
        uint8_t first = (uint8_t)s[i];
        if (first < 0x80) {
            if (first >= 'a' && first <= 'z') uju_draft.bytes[i] = (char)(first - 'a' + 'A');
            i++;
            continue;
        }
        /* 표의 글자는 모두 UTF-8 에서 두 바이트나 세 바이트입니다. */
        if (first >= 0xF0) return 0;
        int64_t width = first >= 0xE0 ? 3 : 2;
        uint32_t code = first & (width == 3 ? 0x0F : 0x1F);
        for (int64_t k = 1; k < width; k++) code = code << 6 | ((uint8_t)s[i + k] & 0x3F);
        int64_t low = 0, high = UJU_NCASELESS;
        while (low < high) {
            int64_t middle = (low + high) / 2;
            if (uju_caseless[middle][1] < code) low = middle + 1;
            else high = middle;
        }
        if (low == UJU_NCASELESS || code < uju_caseless[low][0]) return 0;
        i += width;
    }
    return 1;
}

/* ---- 문자를 수로 ------------------------------------------------------------------------------------------------- */

enum { UJU_NOT_A_NUMBER, UJU_NUMBER, UJU_UNSURE };

UJU_INLINE int uju_is_space(char c) { return c == ' ' || (c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x1f); }
UJU_INLINE int uju_is_digit(char c) { return c >= '0' && c <= '9'; }

/* 파이썬의 `float(문자)` 입니다. 값을 정확히 구할 수 있는 표기만 계산합니다. 유효 숫자가 2^53 이하의 정수이고, 10^22
 * 이하를 한 번 곱하거나 나누는 표기입니다. ASCII 가 아닌 글자, 밑줄, 무한, NaN 도 `UJU_UNSURE` 입니다. */
static int uju_parse_float(const char *s, int64_t size, double *out)
{
    const char *end = s + size;
    for (const char *p = s; p < end; p++) {
        if ((uint8_t)*p >= 0x80 || *p == '_') return UJU_UNSURE;
    }
    while (s < end && uju_is_space(*s)) s++;
    while (s < end && uju_is_space(end[-1])) end--;
    int negative = s < end && *s == '-';
    if (s < end && (*s == '-' || *s == '+')) s++;
    if (s < end && (*s == 'i' || *s == 'I' || *s == 'n' || *s == 'N')) return UJU_UNSURE;

    /* 값은 `whole * 10 ** exponent` 입니다. 끝의 0 은 뒤에 다른 숫자가 있을 때만 `whole` 에 넣습니다. */
    uint64_t whole = 0;
    int64_t exponent = 0, digits = 0, zeros = 0;
    int point = 0;
    for (; s < end && (uju_is_digit(*s) || (*s == '.' && !point)); s++) {
        if (*s == '.') {
            point = 1;
            continue;
        }
        digits++;
        exponent -= point;
        if (*s == '0') {
            zeros++;
            continue;
        }
        for (; zeros >= 0; zeros--) {
            if (whole > (uint64_t)UJU_EXACT) return UJU_UNSURE;
            whole *= 10;
        }
        whole += (uint64_t)(*s - '0');
        zeros = 0;
    }
    if (!digits) return UJU_NOT_A_NUMBER;
    if (s < end && (*s == 'e' || *s == 'E')) {
        s++;
        int below = s < end && *s == '-';
        if (s < end && (*s == '-' || *s == '+')) s++;
        if (s == end) return UJU_NOT_A_NUMBER;
        int64_t given = 0;
        for (; s < end && uju_is_digit(*s); s++) given = given < 100000 ? given * 10 + (*s - '0') : given;
        exponent += below ? -given : given;
    }
    if (s != end) return UJU_NOT_A_NUMBER;

    double value = (double)whole;
    if (whole) {
        exponent += zeros;
        if (whole > (uint64_t)UJU_EXACT || exponent > 22 || exponent < -22) return UJU_UNSURE;
        value = exponent >= 0 ? value * uju_pow10[exponent] : value / uju_pow10[-exponent];
    }
    *out = negative ? -value : value;
    return UJU_NUMBER;
}

/* `float(문자)` 와 `uju.text_to_num` 입니다. */
static double uju_text_to_num(uju_ctx *ctx, int64_t code)
{
    int64_t size;
    const char *s = uju_text(code, &size);
    double value = 0.0;
    int found = uju_parse_float(s, size, &value);
    if (found == UJU_UNSURE) UJU_FALLBACK(ctx);
    if (found == UJU_NOT_A_NUMBER) UJU_FAIL(ctx, UJU_E_VALUE);
    return value;
}

/* ---- 수를 문자로 ------------------------------------------------------------------------------------------------- */

/* 십진 표기를 버퍼에 더합니다. `digits` 자리보다 짧으면 앞을 0 으로 채우고, 끝에서 `point` 자리 앞에 점을 찍습니다. */
static void uju_append_decimal(uju_ctx *ctx, unsigned __int128 value, int64_t digits, int64_t point)
{
    char reversed[48];
    int64_t count = 0;
    do {
        reversed[count++] = (char)('0' + (int)(value % 10));
        value /= 10;
    } while (value);
    while (count < digits) reversed[count++] = '0';
    while (count > 0) {
        uju_append_char(ctx, &uju_draft, reversed[--count]);
        if (count == point && point > 0) uju_append_char(ctx, &uju_draft, '.');
    }
}

/* `str(정수)` 입니다. */
static int64_t uju_int_text(uju_ctx *ctx, int64_t value)
{
    uju_draft.size = 0;
    if (value < 0) uju_append_char(ctx, &uju_draft, '-');
    uju_append_decimal(ctx, value < 0 ? -(uint64_t)value : (uint64_t)value, 1, 0);
    return uju_intern_draft(ctx);
}

/* `str(실수)` 입니다. `3.0` 처럼 소수점 아래가 없는 값과, 무한과 NaN 만 계산합니다. */
static int64_t uju_float_text(uju_ctx *ctx, double value)
{
    if (value != value) return uju_intern(ctx, "nan", 3);
    if (isinf(value)) return value > 0 ? uju_intern(ctx, "inf", 3) : uju_intern(ctx, "-inf", 4);
    /* 10^16 부터는 지수로 적습니다. */
    if (value != floor(value) || fabs(value) >= 1e16) UJU_FALLBACK(ctx);
    uju_draft.size = 0;
    if (signbit(value)) uju_append_char(ctx, &uju_draft, '-');
    uju_append_decimal(ctx, (uint64_t)fabs(value), 1, 0);
    uju_append(ctx, &uju_draft, ".0", 2);
    return uju_intern_draft(ctx);
}

/* `uju.num_to_text(value, digits)`, 곧 `f"{value:.{digits}f}"` 입니다.
 *
 * 값은 `mantissa * 2 ** exponent` 입니다. 10^digits 를 곱하고 반올림한 정수를 정확히 구합니다. 꼭 절반이면 짝수로
 * 반올림합니다. */
static int64_t uju_num_to_text(uju_ctx *ctx, double value, int64_t digits)
{
    if (digits < 0 || digits > 20 || !isfinite(value)) UJU_FALLBACK(ctx);
    int exponent;
    unsigned __int128 scaled = (uint64_t)ldexp(frexp(fabs(value), &exponent), 53);
    for (int64_t k = 0; k < digits; k++) scaled *= 5;
    int64_t shift = exponent - 53 + digits;
    if (shift >= 0) {
        if (shift > 126 || scaled >> (126 - shift)) UJU_FALLBACK(ctx);
        scaled <<= shift;
    } else if (shift < -120) {
        scaled = 0;
    } else {
        unsigned __int128 half = (unsigned __int128)1 << (-shift - 1), rest = scaled & (2 * half - 1);
        scaled >>= -shift;
        if (rest > half || (rest == half && (scaled & 1))) scaled++;
    }
    uju_draft.size = 0;
    if (signbit(value)) uju_append_char(ctx, &uju_draft, '-');
    uju_append_decimal(ctx, scaled, digits + 1, digits);
    return uju_intern_draft(ctx);
}
