"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/", label: "工作台" },
  { href: "/new/coverage", label: "研报产出" },
  { href: "/new/verify", label: "观点验证" },
  { href: "/new/refresh", label: "更新判断" },
];

export default function Nav() {
  const pathname = usePathname() || "/";
  return (
    <nav className="nav">
      {LINKS.map((l) => {
        const active = l.href === "/" ? pathname === "/" : pathname.startsWith(l.href);
        return (
          <Link key={l.href} href={l.href} className={active ? "active" : ""}>
            {l.label}
          </Link>
        );
      })}
    </nav>
  );
}
