/** Re-mounts on every route change, so each screen arrives with a short rise. */
export default function AppTemplate({ children }: { children: React.ReactNode }) {
  return <div className="animate-rise">{children}</div>;
}
