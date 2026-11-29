"use client";

import { useState } from "react";

import { Icon } from "@/components/ui";
import { shopName } from "@/lib/brands";
import {
  addReceiptsToGroup,
  createSplitGroup,
  getSplitBill,
  type SplitGroup,
  type SplitSummary,
} from "@/lib/api";
import { invalidateSpending, invalidateSplits, useGroup, useGroups, useMe } from "@/lib/data";
import { dayLabel } from "@/lib/format";
import { routes } from "@/lib/routes";

import { DemoSheet, Person, ReceiptRow, Ticket, scanMoney, type Receipt } from "./parts";
import { SplitSheet } from "./Split";

/** Tabs you can group expenses on: everything but one-to-one splits,
 *  groups made in Activity first. */
function groupTabs(list: SplitGroup[] | undefined) {
  return (list ?? [])
    .filter((g) => g.kind !== "direct")
    .sort((a, b) => Number(b.kind === "collection") - Number(a.kind === "collection"));
}

/** Your part of one expense on a tab: what's left after the others' shares
 *  when you paid, else your own share. */
function myPart(split: SplitSummary["splits"][number], me: string) {
  if (split.paid_by === me) return split.total - split.shares.reduce((sum, s) => sum + s.amount, 0);
  return split.shares.find((s) => s.member === me)?.amount ?? 0;
}

/** Name the picked expenses as a new group, or put them on one you have. */
export function MakeGroupSheet({
  receiptIds,
  total,
  currency,
  close,
  done,
}: {
  receiptIds: string[];
  total: number;
  currency: string;
  close: () => void;
  /** Saved: open the group, and what to tell the person. */
  done: (groupId: string, message: string) => void;
}) {
  const { data: user } = useMe();
  const groups = groupTabs(useGroups().data);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const count = receiptIds.length;

  async function put(groupId: string, groupName: string) {
    const r = await addReceiptsToGroup(groupId, receiptIds);
    const skipped = [
      r.already_here && `${r.already_here} already there`,
      r.on_another_tab && `${r.on_another_tab} already split on another tab`,
      r.not_found && `${r.not_found} not yours to move`,
    ].filter(Boolean);
    invalidateSplits();
    invalidateSpending();
    done(
      groupId,
      `${r.added} expense${r.added === 1 ? "" : "s"} added to ${groupName}.` +
        (skipped.length ? ` Skipped ${skipped.join(", ")}.` : "")
    );
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const create = () =>
    run(async () => {
      const title = name.trim();
      if (!title) throw new Error("Give the group a name.");
      const group = await createSplitGroup({
        name: title,
        my_name: user?.full_name || user?.email?.split("@")[0] || "Me",
        members: [],
        kind: "collection",
      });
      await put(group.id, group.name);
    });

  return (
    <DemoSheet
      title={`Group ${count} expense${count === 1 ? "" : "s"}`}
      subtitle={`${scanMoney(total, currency)} together. Invite people once it's made; they can change how each one is split.`}
      close={close}
    >
      <label className="block text-[11px] font-bold">
        Name
        <input
          autoFocus
          value={name}
          maxLength={80}
          placeholder="Leavenworth trip"
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !busy && create()}
          className="mt-2 w-full rounded-[15px] border border-black/10 bg-black/[0.035] px-4 py-3.5 text-[13px] outline-none"
        />
      </label>
      <button
        onClick={create}
        disabled={busy || !name.trim()}
        className="mt-4 min-h-12 w-full rounded-full glass-cta text-[13px] font-bold text-white disabled:opacity-50"
      >
        {busy ? "Saving…" : "Create group"}
      </button>
      {groups.length > 0 && (
        <>
          <p className="mt-6 text-[11px] font-bold">Or add to a group you have</p>
          <div className="mt-2 grid gap-2">
            {groups.map((g) => (
              <button
                key={g.id}
                disabled={busy}
                onClick={() => run(() => put(g.id, g.name))}
                className="flex min-h-12 items-center gap-3 rounded-[15px] bg-black/[0.04] px-3 text-left"
              >
                <Icon name="group" size={18} />
                <span className="min-w-0 flex-1 truncate text-[13px] font-semibold">{g.name}</span>
                <span className="text-[11px] text-glass-soft">{g.members.length} people</span>
              </button>
            ))}
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="mt-4 text-[13px] font-semibold text-glass-neg">
          {error}
        </p>
      )}
    </DemoSheet>
  );
}

/** Activity's Groups: pick a group, see its expenses (everyone's), invite
 *  people and change how any expense is split. */
export function GroupsView({
  groupId,
  setGroupId,
  note,
  openTab,
}: {
  groupId: string | null;
  setGroupId: (id: string) => void;
  note?: string;
  openTab?: (groupId: string) => void;
}) {
  const groups = useGroups();
  const tabs = groupTabs(groups.data);
  const current = tabs.find((g) => g.id === groupId) ?? tabs[0];

  if (groups.error)
    return (
      <p role="alert" className="mt-5 rounded-[16px] glass-tint-neg p-4 text-[13px] text-glass-neg">
        Couldn&apos;t load your groups. Check your connection and try again.
      </p>
    );
  if (!groups.data) return null;
  if (!current)
    return (
      <section className="ios-surface mt-5 rounded-[20px] p-5">
        <Icon name="group_add" size={22} />
        <h2 className="mt-2 text-[17px] font-semibold">No groups yet</h2>
        <p className="mt-1 text-[13px] leading-relaxed text-glass-soft">
          In Everything, tap <b>Select expenses</b>, pick the ones that belong together, then{" "}
          <b>Make a group</b>. Invite people and you can both split them however you like.
        </p>
      </section>
    );

  return (
    <>
      <div
        role="radiogroup"
        aria-label="Groups"
        className="mt-4 flex items-center gap-2 overflow-x-auto pb-1"
      >
        {tabs.map((g) => (
          <button
            key={g.id}
            role="radio"
            aria-checked={g.id === current.id}
            onClick={() => setGroupId(g.id)}
            className={`flex min-h-10 shrink-0 items-center gap-2 rounded-full px-3.5 text-[12px] font-bold ${g.id === current.id ? "glass-cta text-white" : "ios-chip"}`}
          >
            {g.name}
          </button>
        ))}
      </div>
      {note && (
        <p
          role="status"
          className="mt-3 rounded-[14px] glass-tint-pos px-4 py-3 text-[12px] font-semibold text-glass-pos"
        >
          {note}
        </p>
      )}
      <GroupDetail key={current.id} group={current} openTab={openTab} />
    </>
  );
}

function GroupDetail({
  group,
  openTab,
}: {
  group: SplitGroup;
  openTab?: (groupId: string) => void;
}) {
  const { data: tab, error } = useGroup(group.id);
  const [shared, setShared] = useState("");
  const [editing, setEditing] = useState<Receipt | null>(null);
  const [opening, setOpening] = useState("");
  const [problem, setProblem] = useState("");

  if (error)
    return (
      <p role="alert" className="mt-4 rounded-[16px] glass-tint-neg p-4 text-[13px] text-glass-neg">
        Couldn&apos;t load {group.name}.
      </p>
    );
  if (!tab) return <div className="mt-4 h-40 animate-pulse rounded-[22px] bg-black/[0.05]" />;

  const currency = tab.currency || "USD";
  const me = tab.members.find((m) => m.id === tab.me)?.name ?? "";
  const expenses = [...tab.splits].sort((a, b) =>
    (b.purchased_at ?? "").localeCompare(a.purchased_at ?? "")
  );
  const yours = expenses.reduce((sum, s) => sum + myPart(s, me), 0);
  const shareUrl = `${window.location.origin}${routes.share(tab.share_code)}`;

  async function invite() {
    try {
      if (navigator.share) {
        await navigator.share({ title: tab!.group_name, url: shareUrl });
        return;
      }
      await navigator.clipboard.writeText(shareUrl);
      setShared("Invite link copied. Anyone who joins can split these with you.");
    } catch (e) {
      if ((e as Error).name !== "AbortError") setShared(`Share this link: ${shareUrl}`);
    }
  }

  // Anyone on the tab can re-split; the bill behind it carries the items.
  async function edit(split: SplitSummary["splits"][number]) {
    setOpening(split.split_id);
    setProblem("");
    try {
      const bill = await getSplitBill(tab!.group_id, split.split_id);
      setEditing({
        id: split.receipt_id,
        merchant: bill.merchant || split.merchant,
        note: "",
        amount: scanMoney(bill.total, bill.currency),
        mine: "",
        icon: "receipt_long",
        tone: "sky",
        date: dayLabel(bill.purchased_at),
        purchasedAt: bill.purchased_at,
        currency: bill.currency,
        total: bill.total,
        subtotal: bill.subtotal ?? undefined,
        tax: bill.tax ?? undefined,
        lineItems: bill.line_items.map((l) => ({ ...l, quantity: 1, unit_price: l.total_price })),
        splitTab: tab!.group_id,
        uploadedByMe: bill.mine,
      });
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setOpening("");
    }
  }

  return (
    <>
      <section className="demo-gloss mt-4 rounded-[22px] p-5 text-white">
        <div className="relative z-10">
          <p className="text-[11px] font-bold uppercase tracking-[.14em] text-white/55">
            {expenses.length} expense{expenses.length === 1 ? "" : "s"} ·{" "}
            {scanMoney(tab.total_spend, currency)}
          </p>
          <h2 className="mt-2 text-[22px] font-semibold tracking-[-.03em]">{tab.group_name}</h2>
          <p className="mt-1 text-[13px] text-white/70">{scanMoney(yours, currency)} yours</p>
          <div className="mt-4 flex items-center gap-3">
            <div className="flex -space-x-2">
              {tab.members.slice(0, 5).map((m) => (
                <span key={m.id} title={m.name} className="rounded-full ring-2 ring-[#0f3d31]">
                  <Person name={m.name} size={30} me={m.id === tab.me} />
                </span>
              ))}
            </div>
            <span className="min-w-0 flex-1 truncate text-[12px] text-white/70">
              {tab.members.length === 1
                ? "Just you so far"
                : tab.members.map((m) => (m.id === tab.me ? "You" : m.name)).join(", ")}
            </span>
          </div>
        </div>
      </section>
      <div className="mt-3 flex gap-2">
        <button
          onClick={invite}
          className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-full glass-cta text-[13px] font-bold text-white"
        >
          <Icon name="person_add" size={17} /> Invite
        </button>
        {openTab && (
          <button
            onClick={() => openTab(tab.group_id)}
            className="ios-chip min-h-11 flex-1 rounded-full text-[13px] font-bold"
          >
            Settle up
          </button>
        )}
      </div>
      {shared && (
        <p
          role="status"
          className="mt-3 break-all rounded-[14px] glass-tint-pos px-4 py-3 text-[12px] font-semibold text-glass-pos"
        >
          {shared}
        </p>
      )}
      {problem && (
        <p role="alert" className="mt-3 text-[13px] font-semibold text-glass-neg">
          {problem}
        </p>
      )}
      {expenses.length > 0 ? (
        <Ticket className="mt-4 rounded-[20px] px-4">
          {expenses.map((s, i) => (
            <div key={s.split_id} className={i ? "ios-divider" : ""}>
              <ReceiptRow
                item={{
                  id: s.receipt_id,
                  merchant: shopName(s.merchant),
                  note: `${dayLabel(s.purchased_at)} · ${s.paid_by === me ? "You" : s.paid_by} paid${opening === s.split_id ? " · Opening…" : ""}`,
                  amount: scanMoney(s.total, s.currency),
                  mine: `${scanMoney(myPart(s, me), s.currency)} yours`,
                  icon: "receipt_long",
                  tone: "sky",
                  date: "",
                }}
                onClick={() => edit(s)}
              />
            </div>
          ))}
        </Ticket>
      ) : (
        <p className="ios-surface mt-4 rounded-[20px] p-4 text-[13px]">
          Nothing in this group yet. Select expenses in Everything to add some.
        </p>
      )}
      {expenses.length > 0 && (
        <p className="mt-2 text-center text-[11px] text-glass-soft">
          Tap an expense to change how it&apos;s split. Everyone in the group can.
        </p>
      )}
      {editing && (
        <DemoSheet
          title={`Split ${shopName(editing.merchant)}`}
          subtitle={`${editing.amount} on ${tab.group_name}`}
          close={() => setEditing(null)}
        >
          <SplitSheet
            receipt={editing}
            close={() => setEditing(null)}
            onSaved={(message) => {
              setEditing(null);
              setShared(message);
              invalidateSplits();
              invalidateSpending();
            }}
          />
        </DemoSheet>
      )}
    </>
  );
}
