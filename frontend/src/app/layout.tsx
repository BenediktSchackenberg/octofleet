import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { ClientLayout } from "@/components/ClientLayout";
import { ThemedToaster } from "@/components/ThemeToggle";
import { THEME_INIT_SCRIPT } from "@/lib/theme-init";
import Script from "next/script";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Octofleet", // i18n-ignore: product name
  description: "Open-source endpoint management for Windows & Linux fleets", // i18n-ignore: HTML meta description of a server component, not shown on a page
  icons: {
    icon: "/octofleet-logo.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    // The theme class (light/dark) is set by THEME_INIT_SCRIPT before the first paint, so the
    // server's markup has none and React must not complain about the difference.
    <html lang="de" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased bg-background text-foreground`}
      >
        {/* Runtime API URL (BROWSER_API_URL), must load before lib/api-config.ts runs */}
        <Script src="/runtime-config.js" strategy="beforeInteractive" />
        <ClientLayout>{children}</ClientLayout>
        <ThemedToaster />
      </body>
    </html>
  );
}
