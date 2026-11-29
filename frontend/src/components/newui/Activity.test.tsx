import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const bulkAction = vi.fn();
const createSavedView = vi.fn();
const createSplitGroup = vi.fn();
const addReceiptsToGroup = vi.fn();
vi.mock("@/lib/api", () => ({
  CATEGORIES: ["groceries", "dining"],
  bulkAction: (...a: unknown[]) => bulkAction(...a),
  createSavedView: (...a: unknown[]) => createSavedView(...a),
  createSplitGroup: (...a: unknown[]) => createSplitGroup(...a),
  addReceiptsToGroup: (...a: unknown[]) => addReceiptsToGroup(...a),
  getSplitBill: vi.fn(),
  deleteSavedView: vi.fn(),
  reviewReceipt: vi.fn(),
}));
vi.mock("@/lib/cache", () => ({ invalidate: vi.fn() }));

const pages = vi.fn();
const receipt = (id: string, merchant: string, total: number, my_share: number | null) => ({
  id,
  merchant,
  total,
  my_share,
  currency: "USD",
  category: "dining",
  status: "reviewed",
  line_items: [],
  purchased_at: null,
});
const ROWS = [
  { ...receipt("a", "Costco", 77.57, 25.86), purchased_at: "2026-11-22T12:00:00+00:00" },
  receipt("b", "Blue Bottle", 11.62, null),
];
const TRIP = {
  id: "g1",
  name: "Leavenworth trip",
  kind: "collection",
  share_code: "abc",
  members: [{ id: "m1", name: "Ada" }],
};
vi.mock("@/lib/data", () => ({
  invalidateSpending: vi.fn(),
  invalidateSplits: vi.fn(),
  useMe: () => ({ data: { id: "u1", full_name: "Ada", email: "ada@example.com" } }),
  useGroups: () => ({ data: [TRIP] }),
  useGroup: () => ({
    data: {
      group_id: "g1",
      group_name: "Leavenworth trip",
      share_code: "abc",
      currency: "USD",
      me: "m1",
      total_spend: 77.57,
      members: [{ id: "m1", name: "Ada" }],
      splits: [
        {
          split_id: "s1",
          receipt_id: "a",
          merchant: "Costco",
          purchased_at: "2026-11-22T12:00:00+00:00",
          currency: "USD",
          total: 77.57,
          mode: "even",
          tax_mode: "pro_rata",
          paid_by: "Ada",
          shares: [],
        },
      ],
    },
  }),
  useInsights: () => ({ data: [] }),
  useSavedViews: () => ({ data: [] }),
  useSummary: () => ({ data: { this_month: { total_spent: 37.48, currency: "USD" } } }),
  useReceiptPages: (f: unknown) => {
    pages(f);
    return { rows: ROWS, total: 2, hasMore: false, loading: false, loadMore: vi.fn() };
  },
}));

import { Activity, rangeDates } from "./Activity";

beforeEach(() => {
  pages.mockReset();
  bulkAction.mockReset();
  createSavedView.mockReset();
  createSplitGroup.mockReset();
  addReceiptsToGroup.mockReset();
});
afterEach(cleanup);

const lastQuery = () => pages.mock.calls.at(-1)?.[0];

describe("Activity", () => {
  it("knows this month and last month", () => {
    const oct24 = new Date(2026, 9, 24);
    expect(rangeDates("this", oct24)).toEqual(["2026-10-01", undefined]);
    expect(rangeDates("last", oct24)).toEqual(["2026-09-01", "2026-09-30"]);
    expect(rangeDates("any", oct24)).toEqual([undefined, undefined]);
  });

  it("lists your receipts and totals your share", () => {
    render(<Activity openReceipt={vi.fn()} />);
    expect(screen.getByText(/2 of 2 expenses · \$37\.48 yours/)).toBeTruthy();
    expect(lastQuery()).toMatchObject({ sort: "date", order: "desc" });
  });

  it("shows each expense's date", () => {
    render(<Activity openReceipt={vi.fn()} />);
    expect(screen.getByText(/Nov 22 · Dining/)).toBeTruthy();
    expect(screen.getByText(/No date · Dining/)).toBeTruthy();
  });

  it("sorts from the chips on top", () => {
    render(<Activity openReceipt={vi.fn()} />);
    const sorts = within(screen.getByRole("radiogroup", { name: "Sort" }));
    fireEvent.click(sorts.getByRole("radio", { name: "Recent uploads" }));
    expect(lastQuery()).toMatchObject({ sort: "created", order: "desc" });
    fireEvent.click(sorts.getByRole("radio", { name: "Low to high" }));
    expect(lastQuery()).toMatchObject({ sort: "amount", order: "asc" });
  });

  it("splits Mine from Shared by whether a receipt is split", () => {
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("radio", { name: "shared" }));
    expect(screen.queryByText("Blue Bottle")).toBeNull();
    expect(screen.getByText("Costco")).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "mine" }));
    expect(screen.queryByText("Costco")).toBeNull();
  });

  it("sends search, category and status to the server", () => {
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Filter" }));
    fireEvent.change(screen.getByPlaceholderText("Store or item"), { target: { value: "milk" } });
    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "dining" } });
    fireEvent.click(screen.getByRole("button", { name: "Needs review" }));
    fireEvent.click(screen.getByRole("button", { name: "Any time" }));
    expect(lastQuery()).toEqual({
      q: "milk",
      category: "dining",
      status: "extracted",
      start_date: undefined,
      end_date: undefined,
      sort: "date",
      order: "desc",
    });
  });

  it("saves the current filters as a named view", async () => {
    createSavedView.mockResolvedValue({});
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Filter" }));
    fireEvent.change(screen.getByPlaceholderText("Store or item"), { target: { value: "milk" } });
    fireEvent.change(screen.getByLabelText("Saved view name"), { target: { value: "Milk runs" } });
    fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    await waitFor(() =>
      expect(createSavedView).toHaveBeenCalledWith(
        "Milk runs",
        expect.objectContaining({ q: "milk" })
      )
    );
  });

  it("categorizes the selected expenses together", async () => {
    bulkAction.mockResolvedValue({});
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Select expenses" }));
    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    fireEvent.click(screen.getByRole("button", { name: "Categorize" }));
    const sheet = screen.getByText("Categorize 2").closest("section")!;
    fireEvent.click(within(sheet).getByRole("button", { name: "Groceries" }));
    await waitFor(() =>
      expect(bulkAction).toHaveBeenCalledWith(["a", "b"], "categorize", "groceries")
    );
  });

  it("deletes the selected expenses only after asking", async () => {
    bulkAction.mockResolvedValue({});
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Select expenses" }));
    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(bulkAction).not.toHaveBeenCalled();
    const sheet = screen.getByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(bulkAction).toHaveBeenCalledWith(["a", "b"], "delete"));
  });

  it("picks expenses one tap at a time instead of opening them", () => {
    const openReceipt = vi.fn();
    render(<Activity openReceipt={openReceipt} />);
    fireEvent.click(screen.getByRole("button", { name: "Select expenses" }));
    expect(screen.getByText("Tap expenses to pick them")).toBeTruthy();
    fireEvent.click(screen.getByText("Costco"));
    expect(openReceipt).not.toHaveBeenCalled();
    expect(screen.getByText("1 selected · $77.57")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    fireEvent.click(screen.getByText("Costco"));
    expect(openReceipt).toHaveBeenCalled();
  });

  it("makes a named group from the picked expenses and opens it", async () => {
    createSplitGroup.mockResolvedValue({ id: "g1", name: "Leavenworth trip" });
    addReceiptsToGroup.mockResolvedValue({
      added: 1,
      already_here: 0,
      on_another_tab: 0,
      not_found: 0,
    });
    render(<Activity openReceipt={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Select expenses" }));
    fireEvent.click(screen.getByText("Costco"));
    fireEvent.click(screen.getByRole("button", { name: /Make a group/ }));
    fireEvent.change(screen.getByPlaceholderText("Leavenworth trip"), {
      target: { value: "Leavenworth trip" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create group" }));
    await waitFor(() => expect(addReceiptsToGroup).toHaveBeenCalledWith("g1", ["a"]));
    expect(createSplitGroup).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Leavenworth trip", kind: "collection", members: [] })
    );
    expect(await screen.findByText("1 expense added to Leavenworth trip.")).toBeTruthy();
    expect(screen.getByRole("radio", { name: "groups" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("button", { name: /Invite/ })).toBeTruthy();
    expect(screen.getByText(/Nov 22 · You paid/)).toBeTruthy();
  });
});
