---
name: release-check
description: >-
  정식 버전을 내기 전에 여러 에이전트로 후보를 되풀이해 점검하는 절차입니다. 배포물(uju·ujuboard·ujucluster 와
  uju 를 쓰는 저장소의 패키지)을 정식 번호로 내기 전에, 「출시 전 반복 검증」·「정식판 전 점검」을 시작하거나 한 번 더 할 때, 점검에서 찾은
  문제를 고칠지 이슈로 둘지 정할 때 읽습니다. 버전 번호와 태그는 스킬 `release` 가 정합니다.
---

<!-- tools/repo/sync_skills.py 가 만듭니다. 손으로 고치지 않습니다. -->

이 저장소의 [.agents/skills/release-check/SKILL.md](../../../.agents/skills/release-check/SKILL.md) 를 읽고 그대로 따릅니다.
그 문서의 상대 경로와 스킬 폴더(CLAUDE_SKILL_DIR)는 `.agents/skills/release-check/` 기준입니다.
