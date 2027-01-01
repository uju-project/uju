"""실행 전 점검의 판정입니다. 실행 입력이 빌드와 표와 계약 파일에 맞는지 워커를 시작하기 전에 검사합니다.

맞지 않는 입력으로 시작하면 워커가 준비를 마친 뒤 첫 계약에서야 중단하거나, 계산하지 않은 0 을 읽습니다.

| 모듈 | 판정하는 것 |
| :--- | :--- |
| :mod:`.inputs` | `[run]` 의 필수 값, 표 폴더, 계약 폴더, `[[run.vars]]` 가 있는지. 저장 시점이 시간 축 안인지 |
| :mod:`.memory` | 집계 그룹의 배열이 가용 메모리에 들어가는지 |
| :mod:`.products` | 계약 파일의 이름으로 정한 상품이 빌드에 있는지 |
| :mod:`.policyfields` | 모델이 읽는 계약 필드가 계약 파일에 있고 자료형이 맞는지 |
| :mod:`.tables` | 모델이 리터럴 이름으로 읽는 표가 있고 키 수와 컬럼이 맞는지 |

판정만 하고 결과를 값으로 반환합니다. 메시지를 출력하고 종료 코드를 정하는 일은 `uju.cli.gate` 가 합니다.

모델을 임포트하지 않습니다. 빌드의 사실은 생성 `main.py` 를 파싱해서 읽고(:class:`uju.build.layout.BuildFacts`), 표와
계약 파일은 parquet 메타데이터를 읽습니다. 메타데이터로 부족할 때만 컬럼 하나를 읽습니다.
"""

from .inputs import InputProblem, blocked_out_dir, missing_inputs, missing_table_dirs, output_time_problem
from .memory import GroupMemory, worker_bytes
from .policyfields import MissingFields, PolicyFileCheck, check_policy_file
from .products import ProductFileCheck, check_product_files
from .tables import TableCheck, check_table

__all__ = [
    "GroupMemory",
    "InputProblem",
    "MissingFields",
    "PolicyFileCheck",
    "ProductFileCheck",
    "TableCheck",
    "blocked_out_dir",
    "check_policy_file",
    "check_product_files",
    "check_table",
    "missing_inputs",
    "missing_table_dirs",
    "output_time_problem",
    "worker_bytes",
]
