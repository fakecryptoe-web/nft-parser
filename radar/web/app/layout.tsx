import type { Metadata } from 'next';
import Script from 'next/script';
import './style.css';
export const metadata: Metadata = { title: 'FakeCryptoe Radar', description: 'Digital Collectibles Intelligence Platform' };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="en"><head><Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" /></head><body>{children}</body></html>; }
