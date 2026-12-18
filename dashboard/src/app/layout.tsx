import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import "./posting-drafts.css";

export const metadata: Metadata = {
  title: "NexasAiOps | Owner Workspace",
  description: "Authenticated operations dashboard for NexasAiOps. Shared Instagram history, controls and integration health.",
  robots: { index: false, follow: false },
};
export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
