import { expect, test, type Page } from "@playwright/test";

const token = "deterministic-e2e-token";
const shots = process.env.SHOTS_DIR;

const RECEIPTS = (
  [
    ["r1", "Potato Corner", 3.75, "dining", "2026-11-22"],
    ["r2", "ParkWhiz", 14.38, "transport", "2026-11-15"],
    ["r3", "Chevron", 52.85, "transport", "2026-11-15"],
  ] as const
).map(([id, merchant, total, category, day]) => ({
  id,
  merchant,
  total,
  subtotal: total,
  tax: 0,
  currency: "USD",
  category,
  status: "reviewed",
  confidence: 1,
  source: "screenshot",
  purchased_at: `${day}T12:00:00+00:00`,
  line_items: [],
}));

/** A fake API that remembers the group made and what was put on it. */
async function signedIn(page: Page) {
  const groups: Array<Record<string, unknown>> = [];
  const onGroup: string[] = [];
  await page.route("http://127.0.0.1:8000/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const cors = {
      "Access-Control-Allow-Origin": request.headers()["origin"] ?? "*",
      "Access-Control-Allow-Credentials": "true",
      "Access-Control-Expose-Headers": "X-Total-Count",
    };
    const reply = (json: unknown) => route.fulfill({ headers: cors, json });
    const path = url.pathname;
    if (path === "/api/v1/auth/me")
      return reply({
        id: "u",
        email: "ada@example.com",
        full_name: "Ada",
        timezone: "UTC",
        intent: "personal",
      });
    if (path === "/api/v1/receipts/")
      return route.fulfill({
        headers: { ...cors, "X-Total-Count": String(RECEIPTS.length) },
        json: RECEIPTS,
      });
    if (path === "/api/v1/splits/groups" && request.method() === "POST") {
      const body = request.postDataJSON();
      const group = {
        id: "g1",
        name: body.name,
        kind: body.kind,
        share_code: "share123",
        share_url: "/s/share123",
        members: [{ id: "m1", name: "Ada", joined: true, account: "u" }],
        is_owner: true,
      };
      groups.push(group);
      return reply(group);
    }
    if (path === "/api/v1/splits/groups") return reply(groups);
    if (path === "/api/v1/splits/groups/g1/receipts") {
      onGroup.push(...request.postDataJSON().receipt_ids);
      return reply({ added: onGroup.length, already_here: 0, on_another_tab: 0, not_found: 0 });
    }
    if (path === "/api/v1/splits/groups/g1/summary") {
      const splits = RECEIPTS.filter((r) => onGroup.includes(r.id)).map((r) => ({
        split_id: `s-${r.id}`,
        receipt_id: r.id,
        merchant: r.merchant,
        purchased_at: r.purchased_at,
        currency: "USD",
        total: r.total,
        mode: "even",
        tax_mode: "pro_rata",
        paid_by: "Ada",
        shares: [],
      }));
      return reply({
        group_id: "g1",
        group_name: groups[0]?.name ?? "",
        kind: "collection",
        share_code: "share123",
        currency: "USD",
        is_owner: true,
        me: "m1",
        members: [{ id: "m1", name: "Ada" }],
        total_spend: splits.reduce((s, x) => s + x.total, 0),
        splits,
        suggested_settlements: [],
      });
    }
    return route.fulfill({ status: 404, headers: cors, json: { detail: "unmocked" } });
  });
  await page.addInitScript((t) => sessionStorage.setItem("rw_token", t), token);
}

const snap = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
};

test("picked expenses become a named group in Activity's Groups", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page);
  await page.goto("/app?tab=activity");
  await page.getByRole("button", { name: "Filter" }).click();
  await page.getByRole("button", { name: "Any time" }).click();
  await page.getByRole("button", { name: /^Show \d+ expenses?/ }).click();
  await expect(page.getByText(/^3 of 3 expenses/)).toBeVisible();

  await page.getByRole("button", { name: "Select expenses" }).click();
  await page.getByText("ParkWhiz").click();
  await page.getByText("Chevron").click();
  await expect(page.getByText("2 selected · $67.23")).toBeVisible();
  await snap(page, "1-selecting");

  await page.getByRole("button", { name: /Make a group/ }).click();
  await page.getByPlaceholder("Leavenworth trip").fill("Leavenworth trip");
  await snap(page, "2-name-sheet");
  await page.getByRole("button", { name: "Create group" }).click();

  await expect(page.getByText("2 expenses added to Leavenworth trip.")).toBeVisible();
  await expect(page.getByRole("radio", { name: "groups" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByText("2 expenses · $67.23")).toBeVisible();
  await expect(page.getByRole("button", { name: /Invite/ })).toBeVisible();
  await snap(page, "3-group");
});
