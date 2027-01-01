import { createContext, useContext } from "react";

/** 설정 창의 분류입니다. */
export type SettingsSection = "general" | "credential" | "about";

/** 설정 창을 여는 함수입니다. 창은 `App` 이 그립니다. */
export const SettingsContext = createContext<(section: SettingsSection) => void>(() => undefined);

export const useOpenSettings = () => useContext(SettingsContext);
