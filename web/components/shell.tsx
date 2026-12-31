"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, type ReactNode, Suspense, useContext } from "react";
import { type AlertCounts, type Me, useApi } from "@/lib/api";
import { ROLES } from "@/lib/format";
import { Problem } from "./ui";

const MeContext = createContext<Me | null>(null);
export function useMe() {
  const me = useContext(MeContext)!;
  return { ...me, can: (permission: string) => me.permissions.includes(permission) };
}

const NAV = [
  { href: "/", label: "Overview", needs: "camera:read" },
  { href: "/live/", label: "Live", needs: "camera:view_live" },
  { href: "/recordings/", label: "Recordings", needs: "footage:view" },
  { href: "/map/", label: "Map", needs: "camera:read" },
  { href: "/alerts/", label: "Alerts", needs: "alert:handle" },
  { href: "/incidents/", label: "Incidents", needs: "alert:handle" },
  { href: "/gods-eye/", label: "God's Eye", needs: "person:search" },
  { href: "/vehicles/", label: "Vehicles", needs: "vehicle:search" },
  { href: "/cameras/", label: "Cameras", needs: "camera:read" },
  { href: "/sites/", label: "Sites", needs: "site:read" },
  { href: "/people/", label: "People", needs: "user:manage" },
  { href: "/activity/", label: "Activity log", needs: "audit:read" },
];

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { data: me, error } = useApi<Me>("/auth/me");
  const alerts = useApi<AlertCounts>(me?.permissions.includes("alert:handle") ? "/alerts/counts" : null, 5000);
  const fresh = alerts.data?.new ?? 0;
  if (!me) return error && error.status !== 401 ? <Problem error={error} /> : null;
  return (
    <MeContext value={me}>
      <a className="skip" href="#main">Skip to content</a>
      <div className="shell">
        <nav aria-label="Main">
          <p className="brand">TRINETRA</p>
          <ul>
            {NAV.filter((n) => me.permissions.includes(n.needs)).map((n) => {
              const here = n.href === "/" ? path === "/" : path.startsWith(n.href);
              return (
                <li key={n.href}>
                  <Link href={n.href} aria-current={here ? "page" : undefined}>
                    {n.label}
                    {n.href === "/alerts/" && fresh > 0 && <span className="count">{fresh}<span className="sr"> new</span></span>}
                  </Link>
                </li>
              );
            })}
          </ul>
          <Link className="me" href="/account/" aria-current={path.startsWith("/account") ? "page" : undefined}>
            <span>{me.user.display_name}</span>
            <small>{ROLES[me.user.role].label}</small>
          </Link>
        </nav>
        <Suspense>{children}</Suspense>
      </div>
    </MeContext>
  );
}
