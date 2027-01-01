declare global {
  interface Window {
    /** 프록시를 거친 요청의 페이지에 서버가 넣습니다(`server/spa.py`). */
    __UJU_READONLY__?: boolean;
  }
}

/** 읽기 전용 화면인지입니다. 실행 탭과 표를 보이지 않습니다. 서버도 계산과 변경 요청을 거절합니다. */
export const READONLY = window.__UJU_READONLY__ === true;
