import { useId } from "react";

// "Farfalla", the butterfly assistant: soft, rounded green wings with leaf veins and the Innova
// droplet above. The wings flutter (faster while thinking) and the whole butterfly bobs when happy.
export function ButterflyBot({ size = 44, mood = "idle" }: { size?: number; mood?: "idle" | "thinking" | "happy" }) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const id = (name: string) => `bfly-${name}-${uid}`;

  const wing = (
    <>
      {/* upper wing */}
      <path
        d="M48 49 C 41 29, 25 15, 12 21 C 1 27, 4 44, 17 51 C 27 56, 40 54, 48 51 Z"
        fill={`url(#${id("upper")})`}
        stroke="#1d7f67"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path d="M44 47 C 37 33, 26 24, 15 27 C 9 30, 10 41, 19 46 C 27 50, 37 50, 44 48 Z" fill="#9ce6bf" opacity=".28" />
      {/* lower wing */}
      <path
        d="M48 55 C 38 56, 24 60, 20 72 C 17 82, 26 89, 35 84 C 43 79, 46 66, 49 58 Z"
        fill={`url(#${id("lower")})`}
        stroke="#1d7f67"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      {/* leaf veins */}
      <g stroke="#c9f3dc" strokeLinecap="round" fill="none" opacity=".75">
        <path d="M46 49 C 37 41, 27 33, 16 29" strokeWidth="1.2" />
        <path d="M37 44 C 33 39, 31 34, 29 29" strokeWidth=".9" />
        <path d="M30 39 C 26 40, 22 41, 16 41" strokeWidth=".9" />
        <path d="M46 57 C 40 64, 33 72, 28 80" strokeWidth="1.1" />
        <path d="M38 65 C 34 66, 29 68, 24 72" strokeWidth=".8" />
      </g>
    </>
  );

  return (
    <svg className={`bfly ${mood}`} width={size} height={size} viewBox="0 0 100 100" aria-hidden="true">
      <defs>
        <radialGradient id={id("upper")} cx="62%" cy="58%" r="70%">
          <stop offset="0" stopColor="#7fdcab" />
          <stop offset=".55" stopColor="#3fb38a" />
          <stop offset="1" stopColor="#23866d" />
        </radialGradient>
        <radialGradient id={id("lower")} cx="70%" cy="30%" r="80%">
          <stop offset="0" stopColor="#6fd3a2" />
          <stop offset="1" stopColor="#2a8f73" />
        </radialGradient>
        <radialGradient id={id("drop")} cx="40%" cy="35%" r="70%">
          <stop offset="0" stopColor="#8be7c6" />
          <stop offset="1" stopColor="#2a9e85" />
        </radialGradient>
      </defs>

      <g className="bfly-body">
        <g className="bfly-wing left">{wing}</g>
        <g className="bfly-wing right">
          <g transform="translate(100 0) scale(-1 1)">{wing}</g>
        </g>
        {/* S-shaped body, like the logo */}
        <path d="M55 33 C 49 45, 53 57, 49 69 C 47 75, 45 80, 43 85" stroke="#1d6f5a" strokeWidth="4.4" strokeLinecap="round" fill="none" />
        <path d="M55 33 C 49 45, 53 57, 49 69 C 47 75, 45 80, 43 85" stroke="#5ccfa1" strokeWidth="1.8" strokeLinecap="round" fill="none" />
        {/* droplet */}
        <g className="bfly-drop">
          <path d="M50 6 C 54.5 12, 57.5 16.5, 57.5 20.5 a 7.5 7.5 0 0 1 -15 0 C 42.5 16.5, 45.5 12, 50 6 Z" fill={`url(#${id("drop")})`} stroke="#1d7f67" strokeWidth="1.2" />
          <path d="M50 13 C 52 16, 53.3 18, 53.3 20 a 3.3 3.3 0 0 1 -6.6 0 C 46.7 18, 48 16, 50 13 Z" fill="#c9f3dc" opacity=".55" />
        </g>
      </g>
    </svg>
  );
}
