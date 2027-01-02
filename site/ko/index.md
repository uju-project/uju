---
title: Python 으로 쓰는 계리 모델
hide:
  - navigation
  - toc
---

<div class="home-hero" markdown>
<div markdown>

# 계리 모델을 Python 클래스로 쓰고, 컴파일한 엔진으로 실행합니다.

uju 는 계리 프로젝션 모델을 위한 프레임워크입니다. 변수마다 정의를 한 번 씁니다. 시간과 무관한 값은
프로퍼티로, 시간에 따라 달라지는 값은 `t` 를 받는 메서드로 씁니다. uju 는 소스를 읽어 출력에 필요한 변수와
계산 순서를 찾고, 그 정의를 몇 초 만에 네이티브 코드로 컴파일합니다.

[시작하기](quickstart.md){ .md-button .md-button--primary }
[설치](install.md){ .md-button }
[GitHub](https://github.com/uju-project/uju){ .md-button }

</div>
<div markdown>

```python
class Model(Uju):
    @property
    def premium(self) -> float:
        return float(self.policy_field("premium", default=0.0))

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

</div>
</div>

<div class="home-speed" markdown>

## 같은 모델을 Python 으로 계산할 때보다 20배 빠릅니다

한국 종신보험 계약 만 건을 115세까지 매달 계산한 시간입니다.

<dl>
<dt>Python</dt><dd><span class="bar" style="--share: 1">108초</span></dd>
<dt>uju</dt><dd><span class="bar uju" style="--share: 0.048">5초</span></dd>
</dl>

정의도 결과도 같습니다. [어떻게 쟀는지 보기](why-uju.md#measure)

</div>

<figure class="home-board" markdown>
<img class="only-light" src="../images/ujuboard-light.png" alt="정기보험 모델의 의존 그래프와 월별 준비금을 보여 주는 ujuboard 화면" width="1440" height="860">
<img class="only-dark" src="../images/ujuboard-dark.png" alt="정기보험 모델의 의존 그래프와 월별 준비금을 보여 주는 ujuboard 화면" width="1440" height="860">
<figcaption markdown>같은 모델을 [ujuboard](ujuboard.md) 로 연 화면입니다. 변수가 무엇을 읽는지와 시간에 따른 값을 봅니다.</figcaption>
</figure>

## uju 를 쓰는 이유

<div class="home-why" markdown>

모델이 곧 명세입니다

:   정의는 구현하려는 수식과 같은 모양으로 읽힙니다. 계산 순서를 따로 관리하지
    않습니다. 각 정의가 무엇을 읽는지에서 uju 가 순서를 구합니다.

요청한 것만 계산합니다

:   출력 변수를 정하면 uju 가 의존 그래프를 거슬러 올라가 필요한 변수만
    고릅니다.

컴파일한 속도로 실행합니다

:   정의를 모델마다 네이티브 엔진으로 컴파일합니다. 읽기 쉬운 모델이 계약과
    시나리오가 많아도 빠르게 실행됩니다. 방법은 [빠른 이유](performance.md)에 있습니다.

실행 전에 점검합니다

:   `uju check` 는 아무것도 실행하지 않고 중복 정의, 빠진 입력, 순서를 정할 수 없는
    정의를 알려 줍니다.

입력과 출력이 평범한 파일입니다

:   계약과 표는 parquet 파일이고, 결과도 pandas 로 읽는 parquet
    파일입니다.

</div>

## 1분 안에 실행해 보기

```console
git clone https://github.com/uju-project/uju uju
cd uju/examples/term-life
uv sync
uv run python make_data.py
uv run uju run
```

각 단계의 설명은 [빠른 시작](quickstart.md)에 있습니다.

## 도구

| 도구 | 하는 일 |
| --- | --- |
| `uju` | 프레임워크와 명령줄 도구입니다. 점검, 빌드, 실행, 비교를 합니다. |
| [`ujuboard`](ujuboard.md) | 모델의 의존 그래프와 계산 값을 브라우저에서 탐색하는 대시보드입니다. |
| [`ujucluster`](ujucluster.md) | 실행을 여러 Windows 연산 노드에 나눠 배정하는 작업 스케줄러입니다. |

## 다음에 읽을 것

| 하려는 일 | 읽을 쪽 |
| --- | --- |
| 모델을 1분 안에 실행해 보기 | [빠른 시작](quickstart.md) |
| uju 의 장점 보기 | [왜 uju 인가](why-uju.md) |
| 자기 모델 쓰기 | [모델 작성](guide/model.md), [표와 입력](guide/inputs.md) |
| 정의에서 부를 수 있는 함수 알기 | [함수](reference/functions.md), [모델 문법](reference/grammar.md) |
| uju 가 클래스로 무엇을 하는지 이해하기 | [uju 의 작동 방식](how-it-works.md), [빠른 이유](performance.md) |
| 대규모로 실행하기 | [실행과 결과](guide/running.md), [ujucluster](ujucluster.md) |

uju 는 Apache License 2.0 으로 공개한 오픈소스입니다.
