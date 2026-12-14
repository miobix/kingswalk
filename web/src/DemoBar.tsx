import { useEffect, useState } from "react";
import type { Lang } from "./i18n";
import { useT } from "./i18n";
import type { View } from "./demo";

/** Flood time in seconds: runs while playing, at `speed` times the recording's pace, and stops at the end. */
export function useClock(duration: number, speed: number, playing: boolean) {
  const [now, setNow] = useState(0);
  const done = now >= duration;
  useEffect(() => {
    if (!playing || done) return;
    const id = setInterval(() => setNow((x) => Math.min(duration, x + 0.25 * speed)), 250);
    return () => clearInterval(id);
  }, [playing, speed, duration, done]);
  return [now, setNow] as const;
}

export const SPEEDS = [1, 10, 60];
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

type Props = {
  lang: Lang; view: View; full: boolean; shown: number; total: number;
  flood: boolean; playing: boolean; speed: number; now: number; duration: number;
  setLang: (l: Lang) => void; setView: (v: View) => void; setFull: (f: boolean) => void;
  setPlaying: (p: boolean) => void; setSpeed: (s: number) => void; restart: () => void;
};

export function DemoBar(p: Props) {
  const t = useT();
  return (
    <div className="demo-bar" role="region" aria-label={t("Recorded demo")}>
      <span className="demo-note">{t("Recorded demo: everything here was recorded from real runs; nothing is live.")}</span>
      <label>{t("View")}
        <select value={p.view} onChange={(e) => p.setView(e.target.value as View)}>
          <option value="highlights">{t("Highlights")}</option>
          <option value="picks">{t("Hand-picked cases")}</option>
          <option value="flood">{t("Flood replay")}</option>
        </select>
      </label>
      <label className="check"><input type="checkbox" checked={p.full} onChange={(e) => p.setFull(e.target.checked)} />
        {t("Show every alarm ({n})", { n: p.total })}</label>
      {p.flood && (
        <span className="replay">
          <button className="btn" onClick={() => (p.now >= p.duration ? p.restart() : p.setPlaying(!p.playing))}>{t(p.playing && p.now < p.duration ? "Pause" : "Play")}</button>
          <button className="btn" onClick={p.restart}>{t("Restart")}</button>
          <label>{t("Speed")}
            <select value={p.speed} onChange={(e) => p.setSpeed(Number(e.target.value))}>
              {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
            </select>
          </label>
          <span className="n">{t("Flood time {now} of {total}", { now: mmss(p.now), total: mmss(p.duration) })}</span>
        </span>
      )}
      <span className="lang" role="group" aria-label={t("Language")}>
        <button className={p.lang === "en" ? "btn on" : "btn"} aria-pressed={p.lang === "en"} onClick={() => p.setLang("en")} lang="en">English</button>
        <button className={p.lang === "ko" ? "btn on" : "btn"} aria-pressed={p.lang === "ko"} onClick={() => p.setLang("ko")} lang="ko">한국어</button>
      </span>
    </div>
  );
}
