import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import App from "./App";

it("renders the shell in Italian", () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(screen.getByRole("heading", { level: 1, name: "Oggi" })).toBeInTheDocument();
  expect(fetchMock).not.toHaveBeenCalled();
});
