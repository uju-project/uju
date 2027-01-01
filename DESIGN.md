---
name: uju 대시보드 공통 디자인
description: ujuboard 와 ujucluster 가 함께 쓰는 모양
colors:
  page: "#f4f3ef"
  surface: "#ffffff"
  surface-pressed: "#f5f4f1"
  fill-hover: "#eceae4"
  hairline: "#e6e4de"
  input-line: "#ceccc5"
  ink: "#1f1f29"
  ink-secondary: "#504e49"
  ink-muted: "#6d6a64"
  primary: "#473db8"
  on-primary: "#ffffff"
  success: "#25744f"
  warning: "#964a08"
  danger: "#c33228"
  info: "#23527c"
  page-dark: "#121217"
  surface-dark: "#1d1e25"
  surface-pressed-dark: "#24252e"
  fill-hover-dark: "#2c2d3a"
  hairline-dark: "#2a2b35"
  input-line-dark: "#434451"
  ink-dark: "#e4e2dd"
  ink-secondary-dark: "#b7b8c2"
  ink-muted-dark: "#999aa8"
  primary-dark: "#9590f9"
  on-primary-dark: "#17172c"
  success-dark: "#51c28a"
  warning-dark: "#f3b73f"
  danger-dark: "#ef706c"
  info-dark: "#9cc7ee"
typography:
  body:
    fontFamily: "Pretendard Variable, Pretendard, Segoe UI Variable Text, Segoe UI, Malgun Gothic, system-ui, sans-serif"
    fontSize: "14px"
    lineHeight: "20px"
  control:
    fontSize: "13px"
    lineHeight: "18px"
  meta:
    fontSize: "12px"
    lineHeight: "16px"
  card-title:
    fontSize: "14px"
    fontWeight: 600
    lineHeight: "20px"
  page-title:
    fontSize: "20px"
    lineHeight: "28px"
    letterSpacing: "-0.025em"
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
  nav-item: "32px"
  control: "32px"
  page-gutter: "24px"
  panel-header: "40px"
  list-row: "28px"
  grid-row: "24px"
  card-padding: "20px"
  card-gap: "16px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    height: "{spacing.control}"
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    height: "{spacing.control}"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.xl}"
    padding: "{spacing.card-padding}"
  input:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
    height: "{spacing.control}"
  nav-item:
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.md}"
    height: "{spacing.nav-item}"
  nav-item-selected:
    textColor: "{colors.ink}"
---

# Design System: uju 대시보드 공통 디자인

이 파일은 ujuboard 와 ujucluster 두 화면이 함께 따르는 모양입니다. 새로 만드는 화면도 따릅니다.
머리의 값이 기준이고, 본문은 그 값을 어디에 쓰는지 적습니다.

값과 부품의 원본은 `web/board-ui`(`@uju/board-ui`) 한 곳입니다. 색·글자·모서리 값은 `web/board-ui/src/styles.css` 에 있고,
사이드바, 설정 창, 버튼, 카드, 표 같은 부품은 `web/board-ui/src` 의 React 부품입니다. 두 화면은 이 부품을 가져다 쓰고 제
모양을 따로 두지 않습니다. 값을 바꾸면 `styles.css` 와 이 파일의 머리를 함께 고칩니다. 한 앱에만 있는 색(ujuboard 의 의존
관계색)은 그 앱의 `frontend/src/index.css` 에 둡니다.

## Overview

**Creative North Star: "낮에는 종이, 밤에는 밤하늘"**

업무용 화면입니다. 사용자는 숫자와 목록을 오래 읽고 같은 동작을 반복합니다. 그래서 모양은 조용하고
정확해야 하며, 개성은 장식이 아니라 간격, 글자 크기, 정렬의 정밀함에서 나옵니다. 라이트 테마는 따뜻한 미색
종이 위에 흰 카드와 남색 잉크, 다크 테마는 푸른 기가 도는 어두운 면에 옅은 남보라입니다. 두 화면은 한 가족처럼
보여야 하고, 한 화면만의 옛 모양을 조심스럽게 남기지 않습니다.

**Key Characteristics:**
- 선과 그림자를 줄이고 여백으로 나눕니다. 카드는 미색 바탕 위의 흰 면이고 테두리 선이 없습니다.
- 강조색은 남색 하나입니다.
- 컨트롤은 높이 32px, 글자 13px 의 한 가지 모양입니다.
- 사이드바, 계정 버튼, 설정 창은 두 화면이 같은 부품입니다.
- 테마는 시스템·라이트·다크 셋이고, 화면 문장은 한국어와 영어 두 벌입니다.

## Colors

미색 종이와 남색 잉크에 상태색을 더한 차분한 팔레트입니다. 다크 값은 머리의 `-dark` 키입니다.

### Primary
- **남색 잉크** (`primary`): 주요 동작 버튼, 선택 표시, 켜진 항목, 링크, 키보드 포커스 고리에만 씁니다.

### Neutral
- **미색 종이** (`page`): 본문과 사이드바의 바탕입니다. 둘은 같은 면이고 1px 경계선 하나로 나뉩니다.
- **흰 카드** (`surface`): 카드, 창, 메뉴, 버튼과 입력 칸, 코드와 표를 읽는 면입니다.
- **눌린 면** (`surface-pressed`): 버튼의 hover, 카드 안의 옅은 채움입니다.
- **hover 채움** (`fill-hover`): 미색 바탕 위에 놓인 것의 hover 입니다.
- **겹치는 채움** (`tray`, 글자색 6%): 어느 면 위에서나 같은 만큼 어두워집니다. 사이드바와 목록에서 고른 항목, 메뉴와 표의
  줄 hover, 세그먼트의 바닥에 씁니다.
- **경계선** (`hairline`): 사이드바와 본문 사이, 패널 사이, 표의 줄 사이의 1px 선입니다. 차트 축은 `input-line` 입니다.
- **글자** (`ink`, `ink-secondary`, `ink-muted`): 본문, 보조 설명, 흐린 라벨 순서입니다.

### 상태색
- **성공** (`success`), **경고** (`warning`), **위험** (`danger`), **안내** (`info`): 상태 배지, 알림 줄, 오류 문장에만 씁니다.
  배지와 알림 줄의 바탕은 그 색을 옅게 섞은 채움입니다.
- ujuboard 의 의존 관계색(`uses` 청록, `usedby` 호박색)은 ujuboard 의 `index.css` 에 있습니다. 의존 패널의 점과 그래프에서
  고른 변수의 이웃에만 씁니다.

### Named Rules
**The One Ink Rule.** 강조색은 한 화면에서 주요 동작 하나, 선택, 포커스에만 씁니다. 사이드바와 목록에서 고른 항목은
강조색이 아니라 `tray` 채움과 중간 굵기 글자로 보입니다.

**The Two Themes Rule.** 새 색은 언제나 라이트와 다크 값을 함께 정합니다.

## Typography

**Body Font:** Pretendard. 글꼴 파일을 앱에 함께 담으므로 글꼴이 없는 PC 에서도 같은 글자로 보입니다.
**Mono Font:** Cascadia Mono (없으면 Consolas)

**Character:** 한글이 고른 산세리프 하나로 모든 글자를 씁니다. 굵기와 크기로 위계를 만들고 글꼴을 섞지 않습니다.
변수 이름, 경로, 코드, 표의 값은 고정폭 글꼴입니다.

### Hierarchy
- **Page title** (20px/28px): 화면의 제목입니다.
- **Body** (14px/20px): ujucluster 의 본문과 카드 제목(600)입니다.
- **Control** (13px/18px): 버튼, 입력 칸, 메뉴, 표, 사이드바 항목, 패널 제목(600)입니다. 목록과 코드가 많은 ujuboard 는 본문도 이
  크기입니다.
- **Meta** (12px/16px): 표의 머리, 보조 정보, 배지, ujuboard 의 값 표입니다. 12px 보다 작은 글자는 쓰지 않습니다(차트 안의
  글자만 11px 까지).

## Layout

왼쪽 사이드바와 오른쪽 본문의 두 칸입니다. 사이드바는 펼친 폭 240px, 접은 폭 60px 이고 접으면 아이콘만
남습니다. 위에서부터 앱 아이콘과 이름(56px 줄), 접기 버튼, 보기 항목(32px, 아이콘 16px), 앱이 넣는 내용,
맨 아래 계정 버튼입니다. 768px 미만에서는 접힌 채로 시작하고, 펼치면 본문 위에 겹쳐 뜹니다.

ujucluster 의 본문은 제목 줄과 그 아래 내용입니다. 제목 줄에는 제목, 그 화면의 조건을 고르는 컨트롤, 오른쪽 끝의 동작
버튼이 있습니다. 좌우 여백은 24px 이고 내용의 폭은 1600px 까지입니다. 카드 사이는 16px, 카드의 안쪽 여백은 20px 입니다.

ujuboard 의 본문은 폭과 높이를 끌어서 바꾸는 패널들입니다. 맨 위에 검색 줄(56px), 맨 아래에 상태 줄(28px)이 있습니다.
패널은 40px 머리(13px 600 제목, 오른쪽에 아이콘 버튼)와 내용이고, 패널 사이는 1px 경계선입니다. 목록의 줄은 28px, 값 표의
줄은 24px 입니다. 그래프는 미색 바탕에, 코드와 표는 흰 면에 놓습니다.

## Elevation & Depth

평평합니다. 깊이는 면의 밝기(미색 바탕 위의 흰 카드)로 나타냅니다. 카드와 컨트롤에는 그림자 대신 글자색을 옅게 섞은
1px 윤곽선(`shadow-card`, `shadow-control`)이 있습니다. 그림자는 떠 있는 것에만 씁니다.

### Shadow Vocabulary
- **card** (`0 0 0 1px rgb(31 31 41 / 0.06)`): 카드입니다.
- **control** (`0 0 0 1px rgb(31 31 41 / 0.13)`): 버튼, 입력 칸처럼 누르거나 적는 것입니다.
- **chip** (윤곽선에 `0 1px 2px` 그림자): 세그먼트에서 고른 칸입니다.
- **float** (`0 0 0 1px rgb(31 31 41 / 0.08), 0 8px 24px -4px rgb(31 31 41 / 0.16)`): 설정 창, 대화 상자, 메뉴, 알림입니다.

### Named Rules
**The Flat Page Rule.** 카드에 그림자와 테두리 선을 더하지 않습니다. 카드 안에 카드를 넣지 않습니다.

## Shapes

모서리는 카드와 창 12px, 메뉴 10px, 버튼과 입력 칸과 사이드바 항목 8px 입니다. 배지는 양끝이 둥근 알약 모양입니다.

## Components

부품은 `@uju/board-ui` 에서 가져옵니다. 같은 일을 하는 부품을 앱에 다시 만들지 않습니다.

### Buttons (`Button`, `IconButton`)
- **기본:** 흰 면에 윤곽선, 높이 32px, 8px 모서리입니다. hover 때 `surface-pressed` 입니다.
- **Primary:** 남색 바탕에 `on-primary` 글자입니다. 한 화면의 주요 동작에만 씁니다.
- **Danger:** 위험색 글자입니다. 지우기처럼 되돌릴 수 없는 동작에 씁니다.
- **Ghost, 아이콘 버튼:** 바탕이 없고 hover 때 `tray` 로 채웁니다. 켜고 끄는 아이콘 버튼은 켜졌을 때 `tray` 채움입니다.
- **Focus:** 강조색 2px 외곽선, 2px 띄움입니다(`:focus-visible`). 마우스로 누를 때는 보이지 않습니다.

### 고르는 컨트롤
- 둘이나 셋 가운데 하나는 `Segmented`, 목록에서 하나는 `SelectMenu` 입니다. 브라우저의 `<select>` 는 쓰지 않습니다.
  ujuboard 의 가운데 패널은 그래프·코드·표를 `Segmented` 로 바꿉니다.

### Cards / Containers (`Card`)
- 흰 면, 12px 모서리, 옅은 윤곽선입니다. 제목은 14px 600 이고 제목 아래에 구분선을 긋지 않습니다.

### Inputs / Fields (`Input`, `Textarea`)
- 흰 면에 윤곽선, 높이 32px, 8px 모서리입니다. 포커스는 버튼과 같은 고리입니다.

### Tables (`Table`)
- 머리는 12px 흐린 글자이고 바탕을 채우지 않습니다. 줄 사이는 1px 경계선이고 세로선은 없습니다. 숫자 열은 오른쪽으로
  맞추고 `tabular-nums` 로 적습니다. 줄을 번갈아 칠하지 않습니다.
- ujuboard 의 값 표와 고치는 표는 줄이 수천 개라 24px 줄에 12px 고정폭 글자로 촘촘하게 적습니다.

### 알림과 창
- 화면 안의 알림 줄은 `Notice`, 입력을 받거나 되묻는 창은 `Dialog` 입니다. 브라우저의 `alert`·`confirm` 은 쓰지 않습니다.
- 버튼의 설명은 `title` 로 적습니다.

### Navigation
- 사이드바 보기 항목은 32px 높이에 아이콘 16px, 글자 13px 입니다. hover 와 선택은 `tray` 채움이고 선택은 중간
  굵기 글자를 더합니다.
- 계정 버튼은 사이드바 맨 아래에 있고, 한 번 누르면 설정 창이 열립니다. 오른쪽의 톱니바퀴가 그 표시입니다.

### 설정 창
- 「일반」 갈래에 테마(시스템·라이트·다크 카드)와 언어(한국어·English)가 있고, 「정보」 갈래가 이어집니다.
  앱은 제 갈래를 더합니다.

### 의존 관계 그래프 (ujuboard)
- 변수는 작고 불투명한 점이고, 이웃이 많을수록 조금 큽니다. 간선은 옅은 무채색 선이며 이웃이 많은 변수의 간선일수록 더
  옅습니다. 화살표는 그리지 않습니다.
- 변수를 고르면 그 변수는 강조색, 그 변수가 쓰는 변수는 `uses`, 그 변수를 쓰는 변수는 `usedby` 색입니다. 나머지는 마우스를
  올린 동안에만 흐려집니다.
- 이름은 이웃이 많은 변수부터 겹치지 않는 만큼만 적고, 확대하면 더 적습니다.

## Do's and Don'ts

### Do:
- **Do** 새 화면을 만들기 전에 지금 있는 화면들을 나란히 놓고 같은 부품과 치수를 씁니다.
- **Do** 새 부품이 두 앱에서 쓰이면 `web/board-ui` 에 둡니다.
- **Do** 아이콘 하나에 뜻 하나를 둡니다. 위아래 화살표는 접고 펴기에만, 톱니바퀴는 설정에만 씁니다.
- **Do** 설정은 추가 클릭 없이 엽니다. 메뉴를 한 번 더 거치게 하지 않습니다.
- **Do** 값은 토큰으로 씁니다. 색 리터럴은 CSS 변수를 못 읽는 캔버스와 차트 팔레트에만 둡니다.

### Don't:
- **Don't** 강조색을 장식이나 넓은 면에 쓰지 않습니다.
- **Don't** 그러데이션, 빛나는 효과, 이모지 라벨, 카드 안의 카드를 쓰지 않습니다.
- **Don't** 구분하려고 선이나 그림자를 더하지 않습니다. 먼저 여백을 넓힙니다.
- **Don't** 한 화면만 다른 사이드바, 다른 모서리, 다른 글자 크기를 두지 않습니다.
- **Don't** 다크 값 없이 색을 더하지 않습니다.
