import { useCallback, useEffect, useState } from "react";

import { ApiError, type ErrorCode } from "./client";

export type Load<T> =
  | { state: "loading" }
  | { state: "ok"; data: T }
  | { state: "error"; code: ErrorCode };

/**
 * One request per `key`: it runs when the key changes or on `reload()`, never on a re-render.
 * `load` is read when the request starts, so it may be an inline function.
 */
export function useLoad<T>(key: string, load: () => Promise<T>): Load<T> & { reload: () => void } {
  const [turn, setTurn] = useState(0);
  const [result, setResult] = useState<{ id: string; value: Load<T> }>({ id: "", value: { state: "loading" } });
  const id = `${key}#${turn}`;

  useEffect(() => {
    let current = true;
    load().then(
      (data) => {
        if (current) setResult({ id, value: { state: "ok", data } });
      },
      (error: unknown) => {
        if (current) setResult({ id, value: { state: "error", code: error instanceof ApiError ? error.code : "agent_error" } });
      },
    );
    return () => {
      current = false;
    };
    // `load` changes on every render; the key says when the request is another one
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const reload = useCallback(() => setTurn((n) => n + 1), []);
  // a result of an earlier key is not this key's: show loading until its own arrives
  const value: Load<T> = result.id === id ? result.value : { state: "loading" };
  return { ...value, reload };
}
