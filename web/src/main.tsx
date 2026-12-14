import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/public-sans";
import "./styles.css";
import { AboutPage } from "./About";
import { AlarmsPage, PriorityIcon } from "./Alarms";
import { LIST_LIMIT, setRecording, useLiveAlarms, usePlant } from "./api";
import type { Alarm } from "./api";
import { alarmsAt, duration, hasFlood, loadDemo, type Demo, type View } from "./demo";
import { DemoBar, useClock } from "./DemoBar";
import { LangContext, useT, type Lang } from "./i18n";
import { STATIC } from "./mode";

type Route = { path: string; params: URLSearchParams; navigate: (to: string) => void; setParam: (k: string, v: string | null) => void };

// Live: the address bar path. Static (GitHub Pages has no server to answer /alarm/...): the part after #, with ?l=&v=&all=.
const readHash = () => {
  const [path, q] = location.hash.slice(1).split("?");
  return { path: path || "/", params: new URLSearchParams(q ?? "") };
};
const withParams = (path: string, p: URLSearchParams) => (p.size ? `${path}?${p}` : path);

function useRoute(): Route {
  const [state, setState] = useState(STATIC ? readHash() : { path: location.pathname, params: new URLSearchParams() });
  useEffect(() => {
    const sync = () => setState(STATIC ? readHash() : { path: location.pathname, params: new URLSearchParams() });
    addEventListener(STATIC ? "hashchange" : "popstate", sync);
    return () => removeEventListener(STATIC ? "hashchange" : "popstate", sync);
  }, []);
  const navigate = (to: string) => {
    if (STATIC) {
      location.hash = withParams(to, state.params);
    } else {
      if (to === location.pathname) return;
      history.pushState(null, "", to);
      setState({ path: to, params: state.params });
    }
    scrollTo(0, 0);
  };
  const setParam = (k: string, v: string | null) => {
    const p = new URLSearchParams(state.params);
    if (v === null) p.delete(k);
    else p.set(k, v);
    location.hash = withParams(state.path, p);
  };
  return { path: state.path, params: state.params, navigate, setParam };
}

function Shell({ alarms, triageSeen, route, bar }: { alarms: Alarm[]; triageSeen: Record<string, number>; route: Route; bar?: React.ReactNode }) {
  const t = useT();
  const { path, navigate } = route;
  const plant = usePlant();
  const about = path === "/about";
  const selected = path.startsWith("/alarm/") ? decodeURIComponent(path.slice("/alarm/".length)) : null;
  const high = alarms.filter((a) => a.priority === "high").length;
  const href = (to: string) => (STATIC ? `#${to}` : to);
  const link = (to: string) => (e: React.MouseEvent) => {
    e.preventDefault();
    navigate(to);
  };

  useEffect(() => {
    document.title = about ? `KingsWalk: ${t("About the plant")}` : selected ? `KingsWalk: ${t("Alarm")}` : "KingsWalk";
  }, [about, selected, t("About the plant")]);

  return (
    <div className="app">
      <header className="top">
        <div className="brand">KingsWalk</div>
        <nav aria-label={t("Pages")} className="pages">
          <a href={href("/")} aria-current={!about ? "page" : undefined} onClick={link("/")}>{t("Alarms")}</a>
          <a href={href("/about")} aria-current={about ? "page" : undefined} onClick={link("/about")}>{t("About the plant")}</a>
        </nav>
        <div className="counts">
          <span>{!STATIC && alarms.length === LIST_LIMIT ? t("Newest {n} alarms", { n: LIST_LIMIT }) : t("{n} open alarms", { n: alarms.length })}</span>
          <span className="tag high n"><PriorityIcon p="high" size={16} />{t("{n} high", { n: high })}</span>
          <span className="tag medium n"><PriorityIcon p="medium" size={16} />{t("{n} medium", { n: alarms.length - high })}</span>
        </div>
      </header>
      {bar}
      {about ? <AboutPage plant={plant} /> : plant ? (
        <AlarmsPage alarms={alarms} plant={plant} selected={selected} navigate={navigate} triageSeen={triageSeen} />
      ) : <main className="page"><p>{t("Loading the plant.")}</p></main>}
    </div>
  );
}

function LiveApp() {
  const route = useRoute();
  const { alarms, triageSeen } = useLiveAlarms();
  return <Shell alarms={alarms} triageSeen={triageSeen} route={route} />;
}

const fetchJson = async (path: string) => {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
};

function DemoApp() {
  const route = useRoute();
  const [demo, setDemo] = useState<Demo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(10);
  const lang: Lang = route.params.get("l") === "ko" ? "ko" : "en";
  const view = (["picks", "flood"].includes(route.params.get("v") ?? "") ? route.params.get("v") : "highlights") as View;
  const full = route.params.get("all") === "1";
  const dur = demo ? duration(demo) : 0;
  const [now, setNow] = useClock(dur, speed, playing);

  useEffect(() => {
    loadDemo(fetchJson).then((d) => {
      setRecording(d);
      setDemo(d);
    }, (e) => setError(String(e)));
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  if (error) return <main className="page"><p>The recording could not be loaded: {error}</p></main>;
  if (!demo) return <main className="page"><p>Loading the recording.</p></main>;
  const alarms = alarmsAt(demo, view, now, full);
  const bar = (
    <DemoBar lang={lang} view={view} full={full} shown={alarms.length} total={alarmsAt(demo, view, Infinity, true).length}
      flood={hasFlood(demo, view)} playing={playing} speed={speed} now={now} duration={dur}
      setLang={(l) => route.setParam("l", l === "en" ? null : l)} setView={(v) => route.setParam("v", v === "highlights" ? null : v)}
      setFull={(f) => route.setParam("all", f ? "1" : null)} setPlaying={setPlaying} setSpeed={setSpeed}
      restart={() => {
        setNow(0);
        setPlaying(true);
      }} />
  );
  return <LangContext.Provider value={lang}><Shell alarms={alarms} triageSeen={{}} route={route} bar={bar} /></LangContext.Provider>;
}

createRoot(document.getElementById("root")!).render(<StrictMode>{STATIC ? <DemoApp /> : <LiveApp />}</StrictMode>);
