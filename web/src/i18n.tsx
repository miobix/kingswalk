import { createContext, useContext } from "react";
import { ko } from "./ko";

export type Lang = "en" | "ko";
export type T = (en: string, v?: Record<string, string | number>) => string;

export const LangContext = createContext<Lang>("en");

/** English text is the key; {name} marks a value. A text without a Korean entry shows in English. */
export const translate = (lang: Lang): T => (en, v) => {
  const s = (lang === "ko" ? ko[en] : undefined) ?? en;
  return v ? s.replace(/\{(\w+)\}/g, (_, k) => String(v[k])) : s;
};

export const useLang = () => useContext(LangContext);
export const useT = (): T => translate(useLang());
