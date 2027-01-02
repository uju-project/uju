# 왜 uju 인가

계약 한 건의 계산을 종이에 쓰듯 적으면 됩니다. uju 가 그것을 컴파일한 엔진으로 바꿔 모든 계약과 시나리오를
실행합니다.

## 읽기 쉬운 그대로 빠릅니다

| 종신보험 계약 만 건 | 시간 |
| --- | ---: |
| 그냥 Python 으로 쓴 모델 | 108초 |
| uju, 코어 하나 | 5초 |
| uju, 코어 네 개 | 2.3초 |

Python 모델을 빠르게 하려면 보통 모델을 고쳐 씁니다. 수식이 배열 계산으로 바뀌고, 모델은 상품의 모습에서
멀어집니다. uju 에서는 정의를 그대로 둡니다. 안에서 하는 일은 [빠른 이유](performance.md)에 있습니다.

## 고치고 바로 다시 실행합니다

상품 모델의 첫 빌드는 1~2초이고, 바뀌지 않은 모델은 다시 빌드하지 않습니다. 가정을 바꾸고 전체 계약을 실행해
결과를 보기까지 생각이 끊기지 않습니다.

## 계산 순서를 관리하지 않습니다

```python
def in_force(self, t: int) -> float:
    if t == 0:
        return 1.0
    return self.in_force(t - 1) * (1.0 - self.qx_m)

def reserve(self, t: int) -> float:
    if t >= self.projection_months - 1:
        return self.net_cash_flow(t)
    return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

`in_force` 는 지난달을 읽고 `reserve` 는 다음 달을 읽습니다. uju 는 소스에서 이것을 알아내 하나는 앞으로, 하나는 뒤로
계산합니다. 반복문을 쓸 일이 없고, 변수를 더할 때 순서를 다시 맞출 일도 없습니다.

## 실수를 실행 전에 찾습니다

`uju check` 는 아무것도 실행하지 않고 모델과 입력을 읽습니다. 빠진 칸, 맞지 않는 표의 키, 두 번 정의한 이름, 기간을
벗어난 달을 몇 초 만에 알려 줍니다. 긴 실행이 끝날 때까지 기다리지 않아도 됩니다.

## 모든 숫자를 설명할 수 있습니다

`uju inspect policy` 는 계약 한 건을 차례로 계산해 값과 표 조회를 하나하나 보여 줍니다. [ujuboard](ujuboard.md) 는 같은
내용을 변수의 의존 그래프와 함께 브라우저에서 보여 줍니다.

## 노트북에서 클러스터까지 그대로 갑니다

`uju run --jobs` 는 컴퓨터 한 대의 모든 코어를 쓰고, [ujucluster](ujucluster.md) 는 같은 실행을 여러 대로 나눕니다. 모델은
바꾸지 않습니다. 계약으로 나눈 실행은 계약마다의 값이 마지막 자리까지 같습니다.

## 쓰던 수식을 그대로 옮깁니다

Python 으로 모델을 써 보셨다면 uju 모델도 낯설지 않습니다. 같은 수식을 modelx 와 uju 로 쓴 것입니다.

=== "modelx"

    ```python
    def reserve(t):
        if t >= term_months:
            return 0.0
        return net_cash_flow(t) + reserve(t + 1) * discount_m
    ```

=== "uju"

    ```python
    def reserve(self, t: int) -> float:
        if t >= self.term_months:
            return 0.0
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
    ```

[예제](https://github.com/uju-project/uju/tree/main/examples)에는 [lifelib](https://lifelib.io) 의 상품 22종을 이렇게 옮긴 모델이 들어 있습니다. 정의에
쓸 수 있는 Python 은 [모델 문법](reference/grammar.md)에 있습니다.

## 속도를 잰 방법 {#measure}

[한국 종신보험 예제](https://github.com/uju-project/uju/tree/main/examples/kr/whole-life)의 계약 열 건을 되풀이해 만 건으로 늘렸고, 시나리오
하나, 최대 1,032개월입니다. 두 쪽 모두 같은 정의로 달마다의 순현금흐름을 모든 계약에 대해 더합니다. Intel Xeon 2.30GHz 의
코어 하나로 Linux, Python 3.12, uju 0.42.0 에서 쟀습니다.

- **그냥 Python** 은 한 번 계산한 값을 기억해 두 번 계산하지 않는 평범한 클래스입니다. 세 번 잰 가운뎃값이고 시작 시간은
  뺐습니다.
- **uju** 는 시작과 저장까지 더한 `uju run` 명령 전체의 시간입니다. 첫 빌드 뒤에 다섯 번 잰 가운뎃값입니다.

두 쪽의 현금흐름 합계는 11자리까지 같습니다. 배율은 모델, 계약 수, 저장하는 값에 따라 달라집니다. 직접 재 보려면 예제
폴더에서 아래를 실행합니다.

```console
uv sync
uv run python compare_with_python.py
```
