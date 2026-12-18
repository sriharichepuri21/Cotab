import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BudgetState } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  CATEGORIES: [],
  createBudget: vi.fn(),
  deleteBudget: vi.fn(),
  updateBudget: vi.fn(),
}));
vi.mock("@/lib/cache", () => ({ invalidate: vi.fn() }));
const data: { budgets: BudgetState[] } = { budgets: [] };
vi.mock("@/lib/data", () => ({ useBudgets: () => ({ data: data.budgets }) }));

import { Budgets } from "./Budgets";

const groceries = (over: Partial<BudgetState>): BudgetState => ({
  budget_id: "b1",
  label: "groceries",
  level: "category",
  target: "groceries",
  period: "monthly",
  limit: 400,
  spent: 200,
  remaining: 200,
  percent_used: 50,
  over_budget: false,
  period_start: "2026-12-01",
  period_end: "2026-12-31",
  thresholds: [80, 100],
  threshold_reached: null,
  elapsed_share: 0.6,
  expected_by_now: 240,
  projected: 333.33,
  pace: "on_pace",
  ...over,
});

afterEach(() => cleanup());

describe("budget pace", () => {
  it("says on pace when spending keeps up with the month", () => {
    data.budgets = [groceries({})];
    render(<Budgets back={vi.fn()} />);
    expect(screen.getByText("Comfortably on pace.")).toBeTruthy();
    expect(screen.getByText("On pace")).toBeTruthy();
    const mark = screen.getByTestId("pace-mark");
    expect(mark.style.left).toBe("60%");
  });

  it("warns early when the month is on course to go over, under the alert", () => {
    // 50% used, but only 30% of the month gone: on course for $666.67.
    data.budgets = [groceries({ elapsed_share: 0.3, projected: 666.67, pace: "ahead" })];
    render(<Budgets back={vi.fn()} />);
    expect(screen.getByText(/On course for \$666\.67/)).toBeTruthy();
    expect(screen.getByText("Ahead of pace")).toBeTruthy();
    expect(screen.queryByText("On pace")).toBeNull();
  });

  it("works without pace fields from an older server", () => {
    data.budgets = [
      groceries({ elapsed_share: undefined, projected: undefined, pace: undefined }),
    ];
    render(<Budgets back={vi.fn()} />);
    expect(screen.getByText("On pace")).toBeTruthy();
    expect(screen.queryByTestId("pace-mark")).toBeNull();
  });
});
