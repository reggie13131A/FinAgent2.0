import Link from "next/link";
import { useEffect, useState } from "react";

const links = [
  ["/", "工作台", <svg aria-hidden="true" width="20" height="20" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M9 18V42H39V18L24 6L9 18Z" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path d="M19 29V42H29V29H19Z" fill="none" stroke="currentColor" strokeWidth="4" strokeLinejoin="round"/><path d="M9 42H39" stroke="currentColor" strokeWidth="4" strokeLinecap="round"/></svg>],
  ["/new/coverage", "基本面分析", <svg aria-hidden="true" width="20" height="20" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="24" cy="24" r="20" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path fillRule="evenodd" clipRule="evenodd" d="M24 37V44V37Z" fill="none"/><path d="M24 37V44" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path fillRule="evenodd" clipRule="evenodd" d="M36 24H44H36Z" fill="none"/><path d="M36 24H44" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path fillRule="evenodd" clipRule="evenodd" d="M4 24H11H4Z" fill="none"/><path d="M4 24H11" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path fillRule="evenodd" clipRule="evenodd" d="M24 11V4V11Z" fill="none"/><path d="M24 11V4" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/></svg>],
  ["/quant", "量化分析", "M4 20V4 M4 20h16 M8 16l4-6 3 3 5-7"],
  ["/analysis", "综合分析", "M12 3l9 5-9 5-9-5 9-5 M3 13l9 5 9-5 M3 17l9 5 9-5"],
  ["/new/refresh", "近期追踪", "M3 4v6h6 M21 20v-6h-6 M3 10a9 9 0 0 1 16-4 M21 14a9 9 0 0 1-16 4"],
  ["/portfolio", "仓位方案", "M4 7h16v13H4z M9 7V4h6v3 M4 12h16 M10 12v2h4v-2"],
  ["/archives", "研究档案", "M3 4h18v5H3z M5 9v11h14V9 M10 13h4"],
];

function Icon({d}) {
  return <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={d}/></svg>;
}

export default function Sidebar({path, switchTheme, runMode}) {
  const [expanded, setExpanded] = useState(true);
  useEffect(() => {
    const narrow = window.matchMedia("(max-width:1100px)");
    const sync = () => setExpanded(!narrow.matches);
    sync();
    narrow.addEventListener("change", sync);
    return () => narrow.removeEventListener("change", sync);
  }, []);
  const runPaths = { coverage: "/new/coverage", verify: "/analysis", refresh: "/new/refresh" };
  const active = path.startsWith("/runs/") ? runPaths[runMode] :
    path === "/workspace" ? "/new/coverage" : path.startsWith("/cases/") ? "/archives" : path;
  return <aside className={`dashboard-side ${expanded ? "" : "is-collapsed"}`} aria-label="工作台侧栏">
    <div className="side-menu">
      <button className="side-toggle" aria-expanded={expanded} aria-label={expanded ? "收起导航" : "展开导航"} onClick={()=>setExpanded(!expanded)}><Icon d="M3 4h18v16H3z M9 4v16"/><span>导航</span></button>
      <div className="side-body">
        <section>
          <h2>用户</h2>
          <details className="profile-preview">
            <summary>
              <Link href="/profile" className="profile-link" aria-label="个人资料" title="个人资料">
                <span className="profile-icon"><svg aria-hidden="true" width="20" height="20" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><circle cx="24" cy="12" r="8" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/><path d="M42 44C42 34.0589 33.9411 26 24 26C14.0589 26 6 34.0589 6 44" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/></svg></span>
                <span>个人资料<small>未填写</small></span>
              </Link>
              <Icon d="M9 6l6 6-6 6"/>
            </summary>
            <div className="profile-fields profile-stats">
              <div><span>邮箱</span><strong>未绑定</strong></div>
              <div><span>用户 ID</span><strong>user_demo_001</strong></div>
              <div><span>近七天 Token</span><strong>0</strong></div>
              <div><span>账户余额</span><strong>—</strong></div>
              <div><span>缓存命中率</span><strong>—</strong></div>
              <div className="profile-placeholder">模型使用分布<br/><small>图表数据待接入使用统计接口</small></div>
              <div className="profile-placeholder">Token 使用趋势<br/><small>图表数据待接入使用统计接口</small></div>
            </div>
          </details>
        </section>
        <nav aria-label="分析">
          <h2>分析</h2>
          {links.map(([href,title,d])=><Link key={href} href={href} aria-label={title} title={title} aria-current={active===href?"page":undefined}>
            {typeof d === "string" ? <Icon d={d}/> : d}<span>{title}</span>
          </Link>)}
        </nav>
        <section className="side-preferences">
          <h2>设置</h2>
          <Link href="/settings" aria-label="系统设置" title="系统设置"><svg aria-hidden="true" width="20" height="20" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M18.2838 43.1713C14.9327 42.1736 11.9498 40.3213 9.58787 37.867C10.469 36.8227 11 35.4734 11 34.0001C11 30.6864 8.31371 28.0001 5 28.0001C4.79955 28.0001 4.60139 28.01 4.40599 28.0292C4.13979 26.7277 4 25.3803 4 24.0001C4 21.9095 4.32077 19.8938 4.91579 17.9995C4.94381 17.9999 4.97188 18.0001 5 18.0001C8.31371 18.0001 11 15.3138 11 12.0001C11 11.0488 10.7786 10.1493 10.3846 9.35011C12.6975 7.1995 15.5205 5.59002 18.6521 4.72314C19.6444 6.66819 21.6667 8.00013 24 8.00013C26.3333 8.00013 28.3556 6.66819 29.3479 4.72314C32.4795 5.59002 35.3025 7.1995 37.6154 9.35011C37.2214 10.1493 37 11.0488 37 12.0001C37 15.3138 39.6863 18.0001 43 18.0001C43.0281 18.0001 43.0562 17.9999 43.0842 17.9995C43.6792 19.8938 44 21.9095 44 24.0001C44 25.3803 43.8602 26.7277 43.594 28.0292C43.3986 28.01 43.2005 28.0001 43 28.0001C39.6863 28.0001 37 30.6864 37 34.0001C37 35.4734 37.531 36.8227 38.4121 37.867C36.0502 40.3213 33.0673 42.1736 29.7162 43.1713C28.9428 40.752 26.676 39.0001 24 39.0001C21.324 39.0001 19.0572 40.752 18.2838 43.1713Z" fill="none" stroke="currentColor" strokeWidth="4" strokeLinejoin="round"/><path d="M24 31C27.866 31 31 27.866 31 24C31 20.134 27.866 17 24 17C20.134 17 17 20.134 17 24C17 27.866 20.134 31 24 31Z" fill="none" stroke="currentColor" strokeWidth="4" strokeLinejoin="round"/></svg><span>系统设置</span></Link>
        </section>
      </div>
    </div>
  </aside>;
}
