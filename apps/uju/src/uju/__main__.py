"""`python -m uju` 로 CLI 를 실행합니다.

`uju run` 은 `uju build` 를 하위 프로세스로 실행할 때 `sys.executable -m uju` 를 씁니다. 콘솔 스크립트의 경로는 설치
방법마다 다르고 `PATH` 에 없을 수도 있습니다.
"""

from uju.cli.main import main

raise SystemExit(main())
