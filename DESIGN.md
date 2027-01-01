---
name: uju 대시보드 공통 디자인
description: ujuboard 와 ujucluster 가 함께 쓰는 모양
colors:
  page: "#fcfcfa"
  surface: "#ffffff"
  sidebar: "#f5f4f0"
  surface-pressed: "#f6f5f1"
  fill-hover: "#edebe6"
  hairline: "#e4e2dc"
  input-line: "#ceccc5"
  ink: "#1f1f29"
  ink-muted: "#6d6a64"
  primary: "#473db8"
  on-primary: "#ffffff"
  success: "#25744f"
  warning: "#964a08"
  danger: "#c33228"
  page-dark: "#17181e"
  surface-dark: "#1d1e25"
  sidebar-dark: "#121217"
  surface-pressed-dark: "#24252e"
  fill-hover-dark: "#2c2d3a"
  hairline-dark: "#2f2f3a"
  input-line-dark: "#434451"
  ink-dark: "#e4e2dd"
  ink-muted-dark: "#999aa8"
  primary-dark: "#9590f9"
  on-primary-dark: "#17172c"
  success-dark: "#51c28a"
  warning-dark: "#f3b73f"
  danger-dark: "#ef706c"
typography:
  body:
    fontFamily: "Pretendard Variable, Pretendard, Segoe UI Variable Text, Segoe UI, Malgun Gothic, system-ui, sans-serif"
    fontSize: "14px"
    lineHeight: 1.45
  body-dense:
    fontFamily: "Pretendard Variable, Pretendard, Segoe UI Variable Text, Segoe UI, Malgun Gothic, system-ui, sans-serif"
    fontSize: "13px"
    lineHeight: "18px"
  shell:
    fontSize: "14px"
    lineHeight: "20px"
  shell-sm:
    fontSize: "12px"
    lineHeight: "17px"
  panel-title:
    fontSize: "12px"
    fontWeight: 600
    lineHeight: "16px"
    letterSpacing: "0.03em"
  meta:
    fontSize: "11px"
    lineHeight: "16px"
  code:
    fontFamily: "Cascadia Mono, Cascadia Code, Consolas, SF Mono, Menlo, monospace"
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
  xl: "12px"
spacing:
  sidebar-open: "240px"
  sidebar-collapsed: "60px"
  sidebar-brand-row: "56px"
  nav-item: "36px"
  panel-header: "36px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.lg}"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.xl}"
  input:
    backgroundColor: "{colors.surface-pressed}"
    rounded: "{rounded.lg}"
  nav-item:
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    height: "{spacing.nav-item}"
  nav-item-selected:
    backgroundColor: "{colors.fill-hover}"
    textColor: "{colors.ink}"
---

# Design System: uju 대시보드 공통 디자인

이 파일은 ujuboard 와 ujucluster 두 화면이 함께 따르는 모양입니다. 머리의 값이 기준이고, 본문은 그 값을 어디에
쓰는지 적습니다. 코드에서는 `web/board-ui/src/tokens.css`(색은 HSL), `web/board-ui/tailwind-preset.js`,
`web/board-ui/src/shell.css` 에 있습니다.

## Overview

**Creative North Star: "낮에는 종이, 밤에는 밤하늘"**

업무용 대시보드입니다. 사용자는 숫자와 목록을 오래 읽고 같은 동작을 반복합니다. 그래서 모양은 조용하고
정확해야 하고, 개성은 장식이 아니라 간격, 글자 크기, 정렬의 정밀함에서 나옵니다. 라이트 테마는 따뜻한 미색
종이에 남색 잉크, 다크 테마는 푸른 기가 도는 어두운 면에 옅은 남보라입니다. 두 화면은 한 제품처럼
보여야 합니다. 모양을 바꿀 때는 두 화면을 함께 바꿉니다.

**Key Characteristics:**
- 강조색은 남색 하나입니다.
- 면은 밝기 차이와 1px 경계선으로 나눕니다. 그림자는 본문 위에 겹치는 창과 메뉴에만 씁니다.
- 사이드바, 계정 버튼, 설정 창은 두 화면이 같은 치수와 같은 동작입니다.
- 테마는 시스템, 라이트, 다크 셋이고, 화면 문장은 한국어와 영어로 적습니다.

## Colors

미색 종이와 남색 잉크에 상태색 셋을 더한 차분한 팔레트입니다. 다크 값은 머리의 `-dark` 키입니다.

### Primary
- **남색 잉크** (`primary`): 주요 동작 버튼, 선택 표시, 켜진 항목, 키보드 포커스 고리에만 씁니다.

### Neutral
- **미색 종이** (`page`): 본문 바탕입니다. 상단 막대와 상태 줄도 같은 색입니다.
- **흰 카드** (`surface`): 카드, 창, 패널입니다.
- **사이드바 면** (`sidebar`): 본문보다 한 단계 어둡습니다.
- **눌린 면** (`surface-pressed`): 입력칸의 바탕, 카드 안의 옅은 채움, 표의 줄무늬입니다.
- **hover 채움** (`fill-hover`): 사이드바와 메뉴의 hover, 사이드바에서 고른 항목입니다.
- **경계선** (`hairline`): 면과 패널 사이의 1px 선입니다. 입력칸 테두리와 차트 축은 `input-line` 입니다.
- **글자** (`ink`, `ink-muted`): 본문, 그리고 보조 설명과 라벨입니다.

### 상태색
- **성공** (`success`), **경고** (`warning`), **위험** (`danger`): 상태 배지와 오류 문장에만 씁니다.
  강조색과 다른 초록, 주황, 빨강입니다.

### Named Rules
**The One Ink Rule.** 강조색은 한 화면에서 주요 동작 하나, 선택, 포커스에만 씁니다. 사이드바에서 고른 항목은
강조색이 아니라 `fill-hover` 채움과 중간 굵기 글자로 보입니다.

**The Two Themes Rule.** 새 색은 언제나 라이트와 다크 값을 함께 정합니다.

## Typography

**Body Font:** Pretendard (없으면 Segoe UI, 맑은 고딕). 글꼴 파일은 함께 배포하지 않습니다.
**Mono Font:** Cascadia Mono (없으면 Consolas)

**Character:** 한글이 고른 산세리프 하나로 모든 글자를 씁니다. 굵기와 크기로 위계를 만들고 글꼴을 섞지 않습니다.

### Hierarchy
- **Body** (14px, 줄 높이 1.45): ujucluster 의 본문입니다.
- **Body dense** (13px/18px): 목록과 코드가 많은 ujuboard 의 본문입니다.
- **Shell** (14px/20px, 작은 것 12px/17px): 사이드바, 메뉴, 설정 창입니다. 본문 크기가 달라도 두 화면에서
  같은 크기입니다.
- **Panel title** (600, 12px, 자간 0.03em): 패널 머리의 제목입니다.
- **Meta** (11px/16px): 보조 정보와 상태 줄입니다.

## Layout

왼쪽은 사이드바, 오른쪽은 본문입니다. 사이드바는 펼친 폭 240px, 접은 폭 60px 이고 접으면 아이콘만 남습니다.
사이드바에는 위에서부터 앱 아이콘과 이름(높이 56px), 접기 버튼, 보기 항목(36px, 아이콘 18px), 앱이 넣는 내용,
계정 버튼이 있습니다. 폭이 768px 미만인 화면에서는 접힌 채로 시작하고, 펼치면 본문 위에 겹칩니다. 패널 사이는
1px 경계선이고, 끌어서 폭을 바꿉니다.

## Elevation & Depth

평평합니다. 깊이는 면의 밝기 순서(사이드바 < 본문 < 카드와 창)와 경계선으로 나타냅니다. 그림자는 본문
위에 겹치는 것에만 씁니다.

### Shadow Vocabulary
- **float** (`box-shadow: 0 0 0 1px <hairline>, 0 8px 28px -6px rgb(0 0 0 / 0.18), 0 2px 6px -2px rgb(0 0 0 / 0.08)`):
  설정 창, 메뉴, 팝오버입니다.

### Named Rules
**The Flat Page Rule.** 카드는 그림자 없이 경계선으로만 구분합니다.

## Shapes

모서리는 카드와 창 12px, 버튼과 입력칸 10px 입니다. 높이 28px 이하의 작은 버튼은 8px 나 6px 입니다.
경계선은 언제나 1px 입니다.

## Components

### Buttons
- **Primary:** 남색 바탕에 흰 글자, 10px 모서리입니다. 한 화면의 주요 동작에만 씁니다.
- **나머지:** 바탕 없는 버튼이고 hover 때 `fill-hover` 로 채웁니다.
- **Focus:** 강조색 2px 외곽선이고 2px 떨어뜨립니다(`:focus-visible`). 마우스로 누를 때는 보이지 않습니다.

### Cards / Containers
- 흰 면, 12px 모서리, 1px 경계선, 그림자 없음입니다.

### Inputs / Fields
- 눌린 면 바탕, 10px 모서리입니다. 포커스의 외곽선은 버튼과 같습니다.

### Navigation
- 사이드바 보기 항목은 36px 높이에 아이콘 18px 입니다. hover 와 선택은 `fill-hover` 채움이고 선택은 중간
  굵기 글자를 더합니다.
- 계정 버튼은 사이드바 맨 아래에 있고, 한 번 누르면 설정 창이 열립니다. 버튼의 오른쪽에 톱니바퀴를 둡니다.

### 설정 창
- 「일반」 탭에 테마(시스템, 라이트, 다크)와 언어(한국어, English)가 있고, 「정보」 탭이 이어집니다. 앱은 자기
  탭을 더할 수 있습니다.

## Do's and Don'ts

### Do:
- **Do** 새 화면을 만들기 전에 두 화면을 나란히 놓고 같은 부품과 치수를 씁니다.
- **Do** 아이콘 하나에 뜻 하나를 둡니다. 위아래 화살표는 접고 펴기에만, 톱니바퀴는 설정에만 씁니다.
- **Do** 설정은 추가 클릭 없이 엽니다. 메뉴를 한 번 더 거치게 하지 않습니다.
- **Do** 값은 토큰으로 씁니다. 색 값은 CSS 변수를 읽지 못하는 캔버스와 차트에만 직접 적습니다.

### Don't:
- **Don't** 강조색을 장식이나 넓은 면에 쓰지 않습니다.
- **Don't** 그러데이션, 빛나는 효과, 이모지 라벨, 카드 안의 카드를 쓰지 않습니다.
- **Don't** 한 화면만 다른 사이드바, 다른 모서리, 다른 글자 크기를 두지 않습니다.
- **Don't** 다크 값 없이 색을 더하지 않습니다.
