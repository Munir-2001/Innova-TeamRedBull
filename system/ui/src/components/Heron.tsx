import { useId } from "react";

// "Airone", the heron assistant: a green heron in profile inside a glowing round badge.
// Drawn in SVG (no image file to license). It breathes, blinks, and now and then turns its head;
// it tilts its head back and forth while thinking and hops when happy.
export function Heron({ size = 44, mood = "idle" }: { size?: number; mood?: "idle" | "thinking" | "happy" }) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const id = (name: string) => `heron-${name}-${uid}`;
  return (
    <svg className={`heron ${mood}`} width={size} height={size} viewBox="0 0 100 100" aria-hidden="true">
      <defs>
        <radialGradient id={id("bg")} cx="42%" cy="34%" r="70%">
          <stop offset="0" stopColor="#f3fbf5" />
          <stop offset=".6" stopColor="#cdebd8" />
          <stop offset="1" stopColor="#9fd3b8" />
        </radialGradient>
        <linearGradient id={id("ring")} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#8fd8f0" />
          <stop offset="1" stopColor="#3f7fb0" />
        </linearGradient>
        <linearGradient id={id("wing")} x1="0" y1="0" x2=".4" y2="1">
          <stop offset="0" stopColor="#4fb767" />
          <stop offset="1" stopColor="#1a6a43" />
        </linearGradient>
        <linearGradient id={id("neck")} x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#7cc95f" />
          <stop offset="1" stopColor="#b4e67e" />
        </linearGradient>
        <clipPath id={id("clip")}>
          <circle cx="50" cy="50" r="44" />
        </clipPath>
      </defs>

      {/* badge: soft mint disc with a blue glowing ring */}
      <circle cx="50" cy="50" r="47.5" fill="none" stroke="#9fe3f5" strokeOpacity=".45" strokeWidth="3" className="heron-glow" />
      <circle cx="50" cy="50" r="44" fill={`url(#${id("bg")})`} stroke={`url(#${id("ring")})`} strokeWidth="3" />

      <g className="heron-bird" clipPath={`url(#${id("clip")})`}>
        {/* body + folded wing */}
        <path d="M18 100 C 12 82, 18 62, 34 54 C 45 48, 58 51, 63 60 C 69 72, 64 88, 54 100 Z" fill={`url(#${id("wing")})`} />
        <g className="heron-wing" stroke="#8bd77e" strokeLinecap="round" fill="none" opacity=".85">
          <path d="M28 66 C 37 61, 48 61, 57 66" strokeWidth="1.7" />
          <path d="M25 75 C 35 70, 47 71, 57 77" strokeWidth="1.7" />
          <path d="M24 84 C 33 80, 43 81, 52 88" strokeWidth="1.5" />
          <path d="M24 93 C 31 90, 39 91, 46 97" strokeWidth="1.3" />
        </g>
        {/* breast plumes */}
        <g stroke="#cdeea0" strokeLinecap="round" fill="none">
          <path d="M60 58 C 64 68, 64 78, 60 90" strokeWidth="3.2" />
          <path d="M57 60 C 60 70, 59 80, 55 90" strokeWidth="1.6" opacity=".8" />
        </g>

        {/* neck + head: the part that turns */}
        <g className="heron-head">
          <path d="M58 62 C 67 53, 51 47, 53 38 C 54 33, 58 30.5, 63 29.5" stroke="#3f9a55" strokeWidth="10" strokeLinecap="round" fill="none" />
          <path d="M58 62 C 67 53, 51 47, 53 38 C 54 33, 58 30.5, 63 29.5" stroke={`url(#${id("neck")})`} strokeWidth="7.4" strokeLinecap="round" fill="none" />
          <path d="M60.5 50 l2 1.3 M57.6 44.5 l2 1.2" stroke="#2c7a46" strokeWidth="1.1" strokeLinecap="round" opacity=".6" />
          {/* crest plumes, swept back */}
          <g className="heron-crest" stroke="#1f6d45" strokeLinecap="round" fill="none">
            <path d="M58 24 C 51 22, 44 24.5, 37 30.5" strokeWidth="2.6" />
            <path d="M58 26.5 C 52 25.5, 47 28, 42 33" strokeWidth="1.8" />
          </g>
          <ellipse cx="64" cy="28" rx="8" ry="6.6" fill="#86d062" stroke="#3f9a55" strokeWidth="1.2" />
          <path d="M56.5 25.5 C 59 21, 66 20, 71 23.5 C 66 22.8, 61 23.6, 57.5 27 Z" fill="#1f6d45" />
          {/* long beak */}
          <path d="M70.5 25.8 L 95 22.6 L 71 31 Z" fill="#d8ef6e" stroke="#93b93a" strokeWidth=".9" strokeLinejoin="round" />
          <path d="M71 28.6 L 90 24.6" stroke="#93b93a" strokeWidth=".7" strokeLinecap="round" />
          {/* golden eye that blinks */}
          <g className="heron-eye">
            <circle cx="66.5" cy="26.6" r="2.9" fill="#f2ea8a" />
            <circle cx="66.8" cy="26.6" r="1.9" fill="#10291d" />
            <circle cx="67.5" cy="25.9" r=".7" fill="#fff" />
          </g>
        </g>
      </g>
    </svg>
  );
}
