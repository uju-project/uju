"""준비 프로그램입니다. 커널이 읽는 호스트 정의와 그 정의가 읽는 계약 상수를 해석기 대신 C 로 계산합니다.

해석기(:class:`uju.ir.interpret.Evaluator`)와 같은 값을 냅니다. 같은 값이라고 확신할 수 없는 경우를 만나면 C 는 그
정의의 계산을 그만두고(`Failure.FALLBACK`), 해석기가 그 정의를 다시 계산합니다. 그래서 C 는 드문 경우를 모두 흉내 내지
않아도 됩니다.

- :mod:`~uju.compiler.prep.program` 이 정의를 하나씩 C 함수로 옮기고 소스를 만듭니다. 옮기지 못한 정의와, 그것을 읽는
  정의는 해석기가 계산합니다.
- :mod:`~uju.compiler.prep.runner` 가 라이브러리를 불러와 해석기에 C 의 값을 줍니다. C 는 해석기처럼 읽을 때 계산합니다.
  분기 안에서만 읽는 정의는 그 분기를 실행할 때만 계산합니다.
- :mod:`~uju.compiler.prep.layout` 은 둘이 함께 쓰는 메모리 배치입니다.

C 함수는 커널의 것과 같은 코드(:mod:`uju.compiler.emit`)에 해석기의 규칙을 더해 만듭니다. 규칙은 네 모듈로 나눕니다.
수는 :mod:`~uju.compiler.prep.numbers`, 문자는 :mod:`~uju.compiler.prep.texts`, 시나리오 축 전체를 다루는 numpy 식은
:mod:`~uju.compiler.prep.vectors`, 표와 그 밖의 입력은 :mod:`~uju.compiler.prep.inputs` 입니다.
"""
