"""uju 모델 실행을 여러 연산 노드에 나눠 배정하는 작업 스케줄러입니다.

실행 파일의 진입점은 `cli/main.py` 의 `main` 입니다. 이 모듈은 버전 문자열만 정의하고 다른 모듈을 임포트하지
않습니다. 그래서 `ujucluster --help` 가 웹 스택(FastAPI·uvicorn)을 임포트하지 않습니다.
"""

from importlib.metadata import version

__version__ = version("ujucluster")
