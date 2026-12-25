import "./globals.css";
import "./studio.css";
import "./sidebar.css";
import "./portfolio.css";

import Nav from "../components/nav";

export const metadata = {
  title: "AI 投研工作台",
  description: "可核验、可追溯、可复算的投研工作台",
};

export default function RootLayout({ children }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{__html: `try { if(localStorage.getItem('fin-theme')==='light') document.documentElement.dataset.theme='light' } catch {}`}} />
      </head>
      <body>
        <Nav>
          <div className="dashboard-content"><main className="container">{children}</main></div>
        </Nav>
      </body>
    </html>
  );
}
