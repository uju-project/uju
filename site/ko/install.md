# 설치

uju 는 **Python 3.12 이상**이 필요하고 Windows, Linux, macOS 에서 실행됩니다. Python 과 패키지는
[uv](https://docs.astral.sh/uv/) 로 관리하기를 권합니다.

## 프로젝트에 설치

```console
uv add uju
```

프레임워크와 `uju` 명령이 설치됩니다. 엔진을 빌드할 때 쓰는 C 컴파일러도 Python 패키지로 함께 설치되므로
따로 설치할 것이 없습니다.

나머지 두 도구는 별도 패키지입니다. 필요한 것만 추가합니다.

```console
uv add ujuboard      # 대시보드
uv add ujucluster    # 작업 스케줄러
```

## 지원하는 운영체제

| | Windows | Linux | macOS |
| :--- | :--- | :--- | :--- |
| `uju`, `ujuboard` | 테스트함 | 테스트함 | 테스트함 |
| `ujucluster` 조정자와 명령줄 | 테스트함 | 테스트함 | 테스트함 |
| `ujucluster` 연산 노드 | Windows 만, 초기 단계 | 지원하지 않음 | 지원하지 않음 |

「테스트함」은 변경마다 전체 테스트를 그 운영체제에서 실행한다는 뜻입니다.

- uju 는 AVX2 가 있는 x86-64 프로세서용으로 엔진을 컴파일합니다. 2015년 무렵부터 나온 Intel 과 AMD 프로세서는
  대부분 해당합니다. macOS 13 이상에서는 Apple silicon 용으로도 컴파일합니다. Windows 와 Linux 의 ARM 용
  Python 에서는 `uju build` 와 `uju run` 이 오류로 멈추고, `uju doctor` 가 이를 알립니다.
  Apple silicon Mac 에서는 Apple silicon 용 Python 을 쓰세요. Intel 용 Python 은 macOS 15 이상에서만 엔진을 실행합니다.
- ujucluster 의 연산 노드는 작업을 제출한 사람의 계정으로 로그온하고 키를 Windows 키 저장소에 두므로 Windows 에서만
  실행됩니다. 노드의 Windows 전용 코드 가운데 일부는 실제 노드에서 아직 확인하지 않았습니다.
  [ujucluster](ujucluster.md) 를 참고하세요.

## 머신 점검

```console
uv run uju doctor
```

`uju doctor` 는 이 머신이 모델을 빌드하고 실행할 준비가 됐는지 알려 줍니다. 설정 파일과 모델이 없어도
실행됩니다.

## 새 모델 시작

```console
uvx uju init my-model
cd my-model
uv sync
```

`uju init` 은 표준 구조의 프로젝트를 만듭니다. 모델 패키지, 설정 파일(`uju.toml`), 표와 시나리오와 계약을
넣을 폴더가 생깁니다. 바로 실행되는 모델을 보려면 [빠른 시작](quickstart.md)을 따라 하세요.
