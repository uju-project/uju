---
name: release
description: >-
  배포물 셋(uju·ujuboard·ujucluster)의 버전과 릴리스 절차입니다. 버전을 올릴 때, 개발판(.devN)이나 정식 릴리스
  wheel 을 만들 때, 릴리스 태그를 달 때, 다른 배포물의 uju 하한을 올릴 때 읽습니다.
---

# 버전과 릴리스

버전을 갖는 배포물은 `uju`, `ujuboard`, `ujucluster` 셋이고 모두 SemVer 0.x 입니다. wheel 을 배포할 때만 `main` 에서 올립니다.

**버전은 사용자가 요청할 때만 올립니다.** 요청을 받으면 `minor` 와 `patch` 는 아래 도구의 제안대로 정합니다. `major`(0.x 에서 1.0 으로 가는 것 포함)는 제안하고 확인을 받습니다.

## 올릴 버전 요소

`uv run python tools/repo/suggest_bump.py [--package NAME]` 이 마지막 릴리스 태그 뒤에 그 배포물을 바꾼 커밋의 type 으로 요소를 고릅니다. `feat` 와 0.x 의 `!` 는
`minor`, `fix`·`perf`·`refactor`·`build` 는 `patch` 이고, 나머지 type 은 릴리스하지 않습니다. 번호는 `uv version --package NAME` 으로만 올리고 `pyproject.toml` 의 `version` 을 직접 고치지 않습니다.

## 개발판

정식 번호를 내기 전에 다른 환경에 설치해 시험할 wheel 은 개발판(`0.41.0.dev1`)입니다. 시험할 때마다 정식 번호를 쓰면 사용자가 받는 번호가 건너뜁니다.

- **개발판 번호는 커밋하지 않습니다.** 빌드용 임시 worktree 에서만 번호를 바꿉니다. 저장소의 번호는 언제나 마지막 정식 번호이고, 이력에 시험 과정이 남지 않습니다.
- **개발판은 PyPI 와 TestPyPI 에 올리지 않습니다.** 둘 다 공개이고, 한 번 쓴 번호는 지워도 다시 쓸 수 없습니다. 「Release」 워크플로도 릴리스 태그가 있는 버전만 빌드합니다. wheel 파일은 시험할 환경에 직접 전합니다.
- 번호는 다음 정식 번호(`suggest_bump.py` 의 제안)에 `.dev1`, `.dev2` 를 붙입니다. 한 번 전한 번호는 다시 쓰지 않습니다.
- 개발판은 번호를 정확히 적거나 `--prerelease allow` 를 준 쪽에서만 설치됩니다.
- `ujuboard` 와 `ujucluster` 의 하한 `uju>=X.Y.Z` 가 아직 나오지 않은 정식 번호이면 uju 개발판과 함께 설치되지 않습니다. 같은 임시 worktree 에서 하한을 그 개발판 번호로 낮춰 빌드합니다. 커밋된 하한은 정식 번호를 가리킵니다.

```powershell
uv run pytest; uv run ruff check                        # 둘 다 통과한 커밋에서만
git worktree add --detach ..\uju-build HEAD
cd ..\uju-build
uv version --package uju 0.41.0.dev1 --frozen            # --frozen 은 uv.lock 을 그대로 둡니다
uv run python tools/repo/build_frontend.py --no-zip     # ujuboard, ujucluster 만
uv build --package uju --wheel --out-dir dist            # dist/ 의 wheel 을 꺼낸 뒤 worktree 를 지웁니다
```

## 정식 릴리스

`main` 에서, 작업 트리가 깨끗하고 `uv run pytest` 와 `uv run ruff check` 가 통과한 상태에서 실행합니다. 배포물마다 커밋과 태그가 하나씩입니다.

```powershell
uv run python tools/repo/suggest_bump.py --package NAME
uv version --package NAME --bump <요소>
# apps/NAME/CHANGELOG.md 맨 위에 `## X.Y.Z` 절을 씁니다(아래 「소개 글」)
git commit -am "build(NAME): X.Y.Z 릴리스"               # 제목은 이대로. 본문에 올린 이유
uv run python tools/repo/build_frontend.py --no-zip    # ujuboard, ujucluster 만
uv build --package NAME --wheel                        # dist/ 의 파일 목록을 확인합니다
git push origin main                                   # Actions 가 릴리스 커밋에 NAME/vX.Y.Z 를 답니다
git fetch origin --prune --prune-tags --force          # Actions 가 끝난 뒤. 로컬 태그를 GitHub 와 같게 합니다
```

- **확인할 것은 명령의 종료 코드가 아니라 wheel 의 파일 목록입니다.** 같은 버전의 wheel 을 덮어쓰지 않습니다. 내용이 달라졌으면 번호를 새로 올립니다.
- **wheel 은 Actions 의 「Release」 워크플로가 빌드해 PyPI 에 올립니다.** 릴리스 커밋이 `main` 에 올라간 뒤 사람이 Actions 화면에서
  배포물을 골라 실행합니다. 워크플로는 `main` 에서만 실행되고 그 버전의 릴리스 태그를 빌드합니다. 손으로 빌드한 wheel 은 올리지
  않습니다.
- 게시가 끝나면 같은 워크플로가 그 태그의 GitHub Release 를 만듭니다. 게시는 됐는데 Release 만 실패했으면 Actions 화면에서 실패한
  작업만 다시 실행합니다. 처음부터 다시 실행하면 PyPI 가 같은 번호를 거절합니다.
- **`uju` 를 올리면 `ujuboard` 와 `ujucluster` 의 하한 `uju>=X.Y.Z` 를 확인합니다.** 두 앱이 새 uju 의 API 를 쓰는데 하한이 낮으면, 그 앱만 올린 환경에서 앱이 시작하지 못합니다. `suggest_bump.py` 가 두 앱의 제안에 고칠 하한을 적습니다. 하한은 그 앱의 릴리스 커밋에서 함께 올립니다.

## 소개 글

GitHub Release 의 본문은 릴리스 태그에 있는 `apps/NAME/CHANGELOG.md` 의 `## X.Y.Z` 절입니다. 그래서 릴리스 커밋에 함께 넣습니다.
절이 없으면 테스트와 「Release」 워크플로가 실패합니다.

- 그 배포물을 쓰는 사람이 읽는 글이므로 영어로, 쓰는 사람이 알아챌 변화만 적습니다. 커밋 목록을 옮기지 않습니다.
- 사용법이나 파일 형식이 바뀌면 무엇을 어떻게 고쳐야 하는지 적습니다.
- 링크는 전체 주소로 적습니다. GitHub Release 에서는 저장소의 상대 경로가 열리지 않습니다.
- 문단 하나는 한 줄로 씁니다. GitHub Release 는 문단 안의 줄바꿈을 그대로 줄바꿈으로 보여 줍니다.

## 릴리스 태그

- **태그는 GitHub Actions 의 「Release tags」 워크플로만 답니다. 손으로 `git tag` 하지 않습니다.** 같은 이름의 태그를 두 곳에서 만들면 가리키는 커밋이 같아도 태그 객체가 달라 push 와 fetch 가 거절됩니다.
- 워크플로는 `apps/*/pyproject.toml` 을 바꾼 `main` push 마다 `tools/repo/tag_releases.py` 로 릴리스 커밋을 찾습니다. 그래서 **릴리스 커밋의 제목은 정확히 `build(NAME): X.Y.Z 릴리스`** 여야 하고, 버전은 그 커밋의 `pyproject.toml` 과 같아야 합니다. 하나라도 맞지 않으면 어떤 태그도 달지 않고 실패합니다. 여러 배포물을 한 제목(`build: uju X.Y.Z, ujuboard X.Y.Z 릴리스`)에 적는 것은 부모가 없는 저장소의 첫 커밋뿐입니다.
- 태그가 생기지 않았으면 Actions 화면에서 워크플로를 직접 실행합니다. 매번 `main` 의 이력 전체를 보므로 빠진 태그를 답니다.
- 태그 이름 `<배포물>/v<버전>` 은 바꾸지 않습니다. `suggest_bump.py` 가 마지막 릴리스를 찾는 기준입니다.

## 클라우드 세션에서 릴리스할 때

`main` 에 직접 커밋할 수 없으므로 릴리스 커밋을 PR 브랜치에 만듭니다. 그 브랜치에는 릴리스 커밋만 둡니다. PR 이 병합되면 워크플로가 태그를 답니다.

## 릴리스 사이의 변경

번호가 오르지 않아도 uju 의 소스가 바뀌면 빌드 캐시와 빌드 폴더의 지문이 달라집니다(`apps/uju/src/uju/build/AGENTS.md` 의 「지문」). 작업 트리가 릴리스 커밋과 다른 PC 에서
만든 빌드 폴더는, 같은 번호의 wheel 을 설치한 노드에서 거절됩니다. 노드는 자신의 캐시로 빌드합니다.
