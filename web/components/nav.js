"use client";

import Link from "next/link";
import { createContext, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import Sidebar from "./sidebar";

export const RunModeContext = createContext(null);

export default function Nav({ children }) {
  const [runMode, setRunMode] = useState(null);
  const [panel, setPanel] = useState("");
  const closeTimer = useRef(null);
  const keepPanel = () => { if (closeTimer.current) clearTimeout(closeTimer.current); };
  const scheduleClose = () => { if (closeTimer.current) clearTimeout(closeTimer.current); closeTimer.current = setTimeout(() => setPanel(""), 220); };
  const path = usePathname();
  useEffect(() => setPanel(""), [path]);
  function switchTheme() {
    const root = document.documentElement;
    const next = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = next;
    try { localStorage.setItem("fin-theme", next); } catch {}
  }
  return <><header className="studio-nav" onKeyDown={e => {if(e.key==="Escape") setPanel("")}}
    onBlur={e => {if(!e.currentTarget.contains(e.relatedTarget)) setPanel("")}}>
    <Link href="/" className="wordmark" aria-label="FINDELTA 投研工作台" onClick={()=>setPanel("")}>
      <img className="brand-mark brand-mark-dark" src="/findelta-interlock-white.svg" alt="FINDELTA" />
      <img className="brand-mark brand-mark-light" src="/findelta-interlock-black.svg" alt="FINDELTA" />
    </Link>
    <nav onMouseLeave={scheduleClose} onMouseEnter={keepPanel}><button className="top-home" onMouseEnter={()=>setPanel("首页")}>首页</button><button className="top-home" onMouseEnter={()=>setPanel("关于产品")}>关于产品</button><button className="top-home" onMouseEnter={()=>setPanel("数据与隐私")}>数据与隐私</button><button className="top-home" onMouseEnter={()=>setPanel("联系我们")}>联系我们</button></nav>
    <button className="theme" onClick={switchTheme} aria-label="切换深浅主题" title="切换深浅主题">
      <svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="1.6">
        <g className="sun"><circle cx="12" cy="12" r="4"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/></g>
        <path className="moon" d="M21 13A9 9 0 0111 3a9 9 0 1010 10Z"/>
      </svg>
    </button>
  </header>
  {panel && panel !== "" && <section className="nav-panel nav-hover-panel" onMouseLeave={scheduleClose} onMouseEnter={keepPanel}><div className="nav-hover-grid"><div><Link href="/" onClick={()=>setPanel("")}>回到首页</Link></div><div><Link href="/about" onClick={()=>setPanel("")}>产品简介</Link></div><div><Link href="/privacy" onClick={()=>setPanel("")}>数据用途说明</Link></div><div className="contact-links"><Link href="/contact/bug" onClick={()=>setPanel("")}>报个Bug</Link><Link href="/contact/join" onClick={()=>setPanel("")}>加入我们</Link></div></div></section>}
  <Sidebar switchTheme={switchTheme} path={path} runMode={runMode}/>
  <RunModeContext.Provider value={setRunMode}>{children}</RunModeContext.Provider>
  </>;
}



