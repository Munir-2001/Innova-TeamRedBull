"use client";

import { useEffect, useState } from "react";

import type { Locale } from "@/lib/i18n/config";

// Iadi's sign-in look (her LoginScreen, 19 Nov 2026): one continuous line through all four wings,
// crossing in the middle each time; the glow travels along it.
const WINGS =
  "M100 108 C 100 84, 126 44, 158 42 C 190 40, 198 70, 182 88 C 166 106, 130 108, 100 108 " +
  "C 76 108, 50 118, 42 138 C 34 160, 52 178, 70 166 C 88 154, 100 134, 100 108 " +
  "C 100 84, 74 44, 42 42 C 10 40, 2 70, 18 88 C 34 106, 70 108, 100 108 " +
  "C 124 108, 150 118, 158 138 C 166 160, 148 178, 130 166 C 112 154, 100 134, 100 108 Z";
const DROP = "M100 6 C 106 15, 111 22, 111 28 a 11 11 0 0 1 -22 0 C 89 22, 94 15, 100 6 Z";

export function GlowingButterfly() {
  return (
    <svg className="login-butterfly" viewBox="-12 -8 224 200" aria-hidden="true">
      <defs>
        <linearGradient id="login-wing" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#f2fff9" />
          <stop offset="1" stopColor="#a6f0cf" />
        </linearGradient>
        <filter id="login-blur" x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="5" />
        </filter>
      </defs>
      <path d={WINGS} className="lb-halo" filter="url(#login-blur)" />
      <path d={WINGS} className="lb-base" stroke="url(#login-wing)" />
      <path d={DROP} className="lb-drop" />
      <path d={WINGS} pathLength={100} className="lb-trace glow" filter="url(#login-blur)" />
      <path d={WINGS} pathLength={100} className="lb-trace core" />
      <path d={WINGS} pathLength={100} className="lb-trace core echo" />
    </svg>
  );
}

const TAGLINES: Record<Locale, string[]> = {
  en: [
    "Ready to put out some fires?",
    "Time to see what your suppliers are really up to.",
    "Delivery dates won't chase themselves.",
    "Let's find out who moved the dates this time.",
  ],
  it: [
    "Pronti a spegnere qualche incendio?",
    "Vediamo cosa combinano davvero i fornitori.",
    "Le date di consegna non si sollecitano da sole.",
    "Scopriamo chi ha spostato le date questa volta.",
  ],
};

/** Her rotating line under the word mark (decoration only: the same lines for every user). */
export function Tagline({ locale }: { locale: Locale }) {
  const lines = TAGLINES[locale];
  const [i, setI] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setI((n) => (n + 1) % lines.length), 4200);
    return () => window.clearInterval(timer);
  }, [lines.length]);
  return (
    <p className="login-tagline" key={`${locale}-${i}`}>
      {lines[i % lines.length]}
    </p>
  );
}
