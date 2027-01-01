"""문자를 다루는 함수(`uju.idioms`)의 값입니다.

- `text_mid` 의 시작 위치는 0 부터입니다. 파이썬 슬라이스와 같습니다.
- `text_right(x, 0)` 은 빈 문자열입니다. 슬라이스 `[-0:]` 는 문자열 전체입니다.
- 수와 문자를 서로 바꾸는 두 함수를 이어 부르면 원래 값입니다.
"""

from uju import num_to_text, text_left, text_length, text_mid, text_right, text_to_num


def test_text_mid_is_zero_based() -> None:
    assert text_mid("ABCDE", 0, 2) == "AB"
    assert text_mid("ABCDE", 1, 3) == "BCD"
    # 파이썬 슬라이스와 같은 답입니다.
    assert text_mid("ABCDE", 2, 9) == "ABCDE"[2 : 2 + 9]


def test_text_right_treats_zero_as_empty() -> None:
    assert text_right("ABCDE", 2) == "DE"
    assert text_right("ABCDE", 0) == ""  # `[-0:]` 는 전체입니다


def test_left_and_length() -> None:
    assert text_left("ABCDE", 2) == "AB"
    assert text_length("ABCDE") == 5


def test_number_text_roundtrip() -> None:
    assert num_to_text(113, 0) == "113"
    assert num_to_text(1.5, 2) == "1.50"
    assert text_to_num("113") == 113.0
