import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { session } from "../api/session";
import { ErrorBoundary } from "./ErrorBoundary";

function Boom({ when }: { when: boolean }) {
  if (when) throw new TypeError("Cannot read properties of null");
  return <p>page content</p>;
}

beforeEach(() => {
  // React reports the caught error on the console; the boundary itself prints nothing
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("a render error never leaves a blank screen", () => {
  it("says so in the page's language, keeps the day and offers a reload", async () => {
    const reload = vi.spyOn(session, "reload").mockImplementation(() => {});
    render(
      <ErrorBoundary lang="en" asOf="2025-12-03" resetKey="today|2025-12-03">
        <Boom when />
      </ErrorBoundary>,
    );
    const box = screen.getByRole("alert");
    expect(box).toHaveTextContent("Something went wrong on this page.");
    expect(box).toHaveTextContent("Reload to try again: the day 03/12/2025 stays selected.");
    expect(box).not.toHaveTextContent("Cannot read properties");
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("another page or day clears the error", () => {
    const { rerender } = render(
      <ErrorBoundary lang="it" asOf="2025-12-03" resetKey="today|2025-12-03">
        <Boom when />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Qualcosa è andato storto in questa pagina.");
    rerender(
      <ErrorBoundary lang="it" asOf="2025-12-02" resetKey="today|2025-12-02">
        <Boom when={false} />
      </ErrorBoundary>,
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("page content")).toBeInTheDocument();
  });

  it("the app-wide boundary takes the language from <html lang> and the day from the link", () => {
    document.documentElement.lang = "en";
    window.location.hash = "#/?as_of=2025-12-03";
    render(
      <ErrorBoundary lang={null} full>
        <Boom when />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Reload to try again: the day 03/12/2025 stays selected.");
    expect(screen.getByRole("alert")).toHaveClass("error-full");
  });
});
