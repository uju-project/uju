import { api } from "@/api/client";

/** 보기 파일의 확장자입니다. 파일의 내용은 서버가 만들고 읽습니다. */
export const VIEW_FILE_SUFFIX = ".ujuview";

export const isViewFile = (file: File) => file.name.toLowerCase().endsWith(VIEW_FILE_SUFFIX);

/** 지금 실행 입력과 고른 변수의 보기 파일을 내려받습니다. 파일에 담지 않은 것이 있으면 그 알림을 반환합니다. */
export async function downloadViewFile(variable: string | null): Promise<string | null> {
  const { filename, content, note } = await api.viewFile(variable);
  const url = URL.createObjectURL(new Blob([content], { type: "application/toml" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
  return note;
}
