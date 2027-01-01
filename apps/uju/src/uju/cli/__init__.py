"""uju CLI 입니다. 인자, 사람이 읽는 출력, 종료 코드만 다룹니다.

진입점과 파서는 :mod:`uju.cli.main`, 명령은 `*_cmd.py`, 인자 문법은 :mod:`uju.cli.args`, 출력 규약은
:mod:`uju.cli.output` 에 있습니다. 여기서는 아무것도 임포트하지 않습니다. 임포트하면 `uju.cli.args` 하나만 쓰는 모듈도
CLI 전체를 읽습니다.
"""
