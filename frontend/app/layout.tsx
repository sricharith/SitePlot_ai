import type { Metadata } from "next";
import "./globals.css";
import "./controls.css";
export const metadata: Metadata = { title: "SitePilot AI | Project workspace", description: "Construction site documentation, evidence and project decisions." };
export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
