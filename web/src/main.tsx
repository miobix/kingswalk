import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/public-sans";
import "./styles.css";
import { AboutPage } from "./About";
import { AlarmsPage, PriorityIcon } from "./Alarms";
import { LIST_LIMIT, useLiveAlarms, usePlant } from "./api";

function usePath(): [string, (to: string) => void] {
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    const back = () => setPath(location.pathname);
    addEventListener("popstate", back);
    return () => removeEventListener("popstate", back);
  }, []);
  const navigate = (to: string) => {
    if (to === location.pathname) return;
    history.pushState(null, "", to);
    setPath(to);
    scrollTo(0, 0);
  };
  return [path, navigate];
}

function useNow(ms: number) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

function App() {
  const [path, navigate] = usePath();
  const plant = usePlant();
  const { alarms, live, lastEvent, triageSeen } = useLiveAlarms();
  const now = useNow(1000);
  const about = path === "/about";
  const selected = path.startsWith("/alarm/") ? decodeURIComponent(path.slice("/alarm/".length)) : null;
  const high = alarms.filter((a) => a.priority === "high").length;
  const link = (to: string) => (e: React.MouseEvent) => {
    e.preventDefault();
    navigate(to);
  };
  const ago = lastEvent ? Math.round((now - lastEvent) / 1000) : null;

  useEffect(() => {
    document.title = about ? "KingsWalk: about the plant" : selected ? "KingsWalk: alarm" : "KingsWalk";
  }, [about, selected]);

  return (
    <div className="app">
      <header className="top">
        <div className="brand">KingsWalk</div>
        <nav aria-label="Pages" className="pages">
          <a href="/" aria-current={!about ? "page" : undefined} onClick={link("/")}>Alarms</a>
          <a href="/about" aria-current={about ? "page" : undefined} onClick={link("/about")}>About the plant</a>
        </nav>
        <div className="counts">
          <span>{alarms.length === LIST_LIMIT ? `Newest ${LIST_LIMIT} alarms` : `${alarms.length} open alarms`}</span>
          <span className="tag high n"><PriorityIcon p="high" size={16} />{high} high</span>
          <span className="tag medium n"><PriorityIcon p="medium" size={16} />{alarms.length - high} medium</span>
        </div>
        <div className="live" role="status">
          <span className={`dot ${live}`} aria-hidden="true" />
          {live === "lost" ? "Not receiving data; retrying" : live === "connecting" ? "Connecting" : ago == null ? "Receiving data" : `Receiving data, last event ${ago} s ago`}
        </div>
      </header>
      {about ? <AboutPage plant={plant} /> : plant ? (
        <AlarmsPage alarms={alarms} plant={plant} selected={selected} navigate={navigate} triageSeen={triageSeen} />
      ) : <main className="page"><p>Loading the plant.</p></main>}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
