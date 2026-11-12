import { expect, test, type Page } from "@playwright/test";

import { PASSWORD, USERS } from "./users";

/** The synthetic anchor day: 5 announced delays and 40 predicted-late lines. */
const ANCHOR = "2025-06-16";

// No language cookie: the app must start in Italian (the other specs start with the EN cookie).
test.use({ storageState: { cookies: [], origins: [] } });

async function accedi(page: Page) {
  await page.goto("/login");
  await expect(page.locator("html")).toHaveAttribute("lang", "it");
  await page.getByLabel("Email").fill(USERS.planner.email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Accedi" }).click();
  await expect(page.getByRole("navigation", { name: "Principale" })).toBeVisible();
}

function fieldValue(page: Page, label: string) {
  return page.locator("dt", { hasText: new RegExp(`^${label}$`) }).locator("xpath=following-sibling::dd");
}

test.describe("Italian UI by default, English on the toggle", () => {
  test("Today and the event detail are in Italian, with dd/mm/yyyy dates and Italian numbers", async ({ page }) => {
    await accedi(page);
    await page.goto(`/?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Oggi");
    await expect(page.getByText("5 ritardi annunciati, 40 righe previste in ritardo")).toBeVisible();
    await expect(page.getByRole("status")).toContainText("Stai vedendo il 16/06/2025 com'era allora");
    const rows = page.locator("a[data-row]");
    // the emails first, then the first 10 predicted lines; "Mostra tutti (40)" opens the rest
    await expect(page.getByRole("region", { name: /^Email di oggi/ }).getByRole("link")).toHaveCount(5);
    await expect(rows).toHaveCount(15);
    await page.getByRole("button", { name: "Mostra tutti (40)" }).click();
    await expect(rows).toHaveCount(45);
    await expect(page.getByRole("region", { name: /^Previsti in ritardo \(nostra stima\)/ })).toBeVisible();
    await expect(rows.filter({ hasText: "nostra stima" }).first()).toBeVisible();

    await page.getByRole("group", { name: "Fonte" }).getByRole("button", { name: "Annunciato" }).click();
    await expect(rows).toHaveCount(5);
    await expect(rows.first()).toContainText("sollecita + riconferma");
    await rows.first().click();
    await expect(page).toHaveURL(/\/events\/announced-\d+/);
    await expect(page.getByRole("list", { name: "Albero di impatto" })).toBeVisible();
    await expect(page.getByText("Proposta", { exact: true })).toBeVisible();
    await expect(fieldValue(page, "Data originale")).toHaveText(/^\d{2}\/\d{2}\/\d{4}$/);
    await expect(fieldValue(page, "Priorità")).toHaveText(/^\d+(\.\d{3})*,\d{2}$/);
    // the value of the delay: the late customer lines' value, in euro with Italian separators
    await expect(fieldValue(page, "Valore esposto al ritardo")).toHaveText(/^\d{1,3}(\.\d{3})*,\d{2} €$/);

    // the agent's English text is shown in Italian (the API keeps the machine strings)
    const proposal = page.getByRole("region", { name: "Proposta" });
    await expect(proposal).toContainText("2 righe cliente andrebbero in ritardo.");
    await expect(proposal).toContainText("2 righe cliente in ritardo → Alta");
    // the one-line reason (#12): who needs it, when it arrives, the margin including T2
    await expect(proposal.getByTestId("reason-line")).toHaveText(
      /^Serve all'ordine di produzione \S+.* il \d{2}\/\d{2}\/\d{4}, arriva il \d{2}\/\d{2}\/\d{4}, margine cliente −\d+ giorn[oi] \(spedizione \d+ gg inclusa\)\.$/,
    );
    await expect(page.getByTestId("supplier-card")).toContainText("Righe in ritardo > 7 giorni");
    await expect(proposal).toContainText("azione dalla proposta di riferimento: sollecita + riconferma");
    await expect(proposal).not.toContainText("would ship late");
    await expect(fieldValue(page, "Affidabilità del legame")).toHaveText("alta");
    await expect(page.getByRole("list", { name: "Albero di impatto" }).getByText("da distinta montata").first()).toBeVisible();
    await expect(page.getByText("as-built")).toHaveCount(0);

    // the assistant answers in Italian when asked from the Italian UI
    await page.getByRole("button", { name: "Perché questa urgenza?" }).click();
    await expect(page.getByTestId("assistant-source")).toHaveText("Risposta delle regole");
    await expect(page.getByTestId("assistant-answer")).toContainText("Urgenza");
  });

  test("the toggle switches to English, is remembered, and switches back", async ({ page }) => {
    await accedi(page);
    await page.goto(`/events/announced-22?as_of=${ANCHOR}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Evento di ritardo");

    const language = page.getByRole("radiogroup", { name: "Lingua", exact: true });
    await expect(language.getByRole("radio", { name: "Italiano" })).toHaveAttribute("aria-checked", "true");
    await language.getByRole("radio", { name: "English" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Delay event");
    await expect(page.locator("html")).toHaveAttribute("lang", "en");
    await expect(page.getByRole("list", { name: "Impact tree" })).toBeVisible();
    await expect(fieldValue(page, "Priority")).toHaveText(/^\d+(,\d{3})*\.\d{2}$/);
    await expect(fieldValue(page, "Value exposed to the delay")).toHaveText(/^\d{1,3}(,\d{3})*\.\d{2} €$/);
    await expect(page.getByRole("region", { name: "Proposal" })).toContainText("2 customer lines would ship late.");
    await expect(page.getByRole("region", { name: "Proposal" }).getByTestId("reason-line")).toContainText("customer margin −");
    expect((await page.context().cookies()).find((c) => c.name === "innova_lang")?.value).toBe("en");

    await page.reload();
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Today" })).toBeVisible();

    await page.getByRole("radiogroup", { name: "Language", exact: true }).getByRole("radio", { name: "Italiano" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Evento di ritardo");
    await expect(page.locator("html")).toHaveAttribute("lang", "it");
  });
});
