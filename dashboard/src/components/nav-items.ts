import { Activity, Ban, ChartColumn, List, type LucideIcon, Settings, SlidersHorizontal, Sun } from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon };

// Screens are added here as they ship.
export const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Today", icon: Sun },
  { href: "/leads", label: "Leads", icon: List },
  { href: "/performance", label: "Funnel", icon: ChartColumn },
  { href: "/sources", label: "Sources", icon: SlidersHorizontal },
  { href: "/health", label: "Health", icon: Activity },
  { href: "/do-not-contact", label: "Do not contact", icon: Ban },
  { href: "/settings", label: "Settings", icon: Settings },
];
