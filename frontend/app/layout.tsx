import type { Metadata } from "next";
import "./style.css";

export const metadata: Metadata = { title: "Olaf Control Center", description: "Local conversation control" };
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
