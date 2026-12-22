import Link from "next/link";
import "./globals.css";
import Nav from "../components/nav";

export const metadata = {
  title: "AI 投研工作台",
  description: "可核验、可追溯、可复算的投研工作台",
};

export default function RootLayout({ children }) {
  return (
    <html lang="zh-CN">
      <body>
        <header className="topbar">
          <Link href="/" className="brand">
            <span className="brand-mark">研</span>
            <span className="brand-text">
              <span className="brand-title">AI 投研工作台</span>
              <span className="brand-sub">DEEP STOCK RESEARCH · MVP</span>
            </span>
          </Link>
          <Nav />
          <div className="topbar-badges">
            <span className="topbar-badge">
              <span className="dot" />
              研究工作台
            </span>
            <span className="topbar-badge amber">初稿需人工复核</span>
          </div>
        </header>
        <main className="container">{children}</main>
        <footer className="footer">
          研究工作底稿 · 事实、情景与缺口分开标注 · 正式交付未通过 Skill 2.4 门禁时仅提供工作底稿
        </footer>
      </body>
    </html>
  );
}
