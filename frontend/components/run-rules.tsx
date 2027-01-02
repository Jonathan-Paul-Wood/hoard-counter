"use client";

import { DateInput } from "./occurrence-date";
import { useEffect, useState } from "react";
import { api, Entity, errorMessage, ListResult } from "@/lib/api";
import { Button, ErrorBox, Field, Modal, useApp } from "./ui";

export function RunRules({ onClose }: { onClose: () => void }) {
  const { accounts, notify, refresh } = useApp();
  const [rules, setRules] = useState<Entity[]>([]);
  const [ruleIds, setRuleIds] = useState<string[]>([]);
  const [accountIds, setAccountIds] = useState<string[]>([]);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const items: Entity[] = [];
        for (let page = 1; ; page++) {
          const result = await api<ListResult>(
            `/rules?page=${page}&page_size=500`,
          );
          items.push(...result.items);
          if (items.length >= result.total) break;
        }
        if (active) setRules(items);
      } catch (e) {
        if (active) setError(errorMessage(e));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  const toggle = (ids: string[], id: string, checked: boolean) =>
    checked ? [...ids, id] : ids.filter((value) => value !== id);
  async function run(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api<{ total: number }>("/rules/run", {
        method: "POST",
        body: JSON.stringify({
          rule_ids: ruleIds,
          account_ids: accountIds,
          start,
          end,
        }),
      });
      notify(`Rules updated ${result.total} transactions.`);
      refresh();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Run rules"
      subtitle="Apply selected enabled rules to saved transactions. Dates include both endpoints; leave filters empty to include all transactions."
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form onSubmit={run}>
        <fieldset disabled={busy || loading} className="import-fieldset">
          <legend>Rules</legend>
          {loading && <p>Loading rules…</p>}
          {!loading && !rules.length && <p>No rules available.</p>}
          {rules.map((rule) => (
            <label key={rule.id} className="checkbox-line">
              <input
                type="checkbox"
                disabled={rule.enabled === false}
                checked={ruleIds.includes(rule.id)}
                onChange={(e) =>
                  setRuleIds(toggle(ruleIds, rule.id, e.target.checked))
                }
              />
              {rule.name}
              {rule.enabled === false ? " (disabled)" : ""}
            </label>
          ))}
        </fieldset>
        <fieldset disabled={busy} className="import-fieldset">
          <legend>Transaction scope</legend>
          <div className="form-grid">
            <Field label="From date">
              <DateInput
                value={start}
                max={end || undefined}
                onChange={(nextDate) => setStart(nextDate)}
              />
            </Field>
            <Field label="Through date">
              <DateInput
                value={end}
                min={start || undefined}
                onChange={(nextDate) => setEnd(nextDate)}
              />
            </Field>
          </div>
          <p>Accounts (optional)</p>
          {accounts.map((account: Entity) => (
            <label key={account.id} className="checkbox-line">
              <input
                type="checkbox"
                checked={accountIds.includes(account.id)}
                onChange={(e) =>
                  setAccountIds(
                    toggle(accountIds, account.id, e.target.checked),
                  )
                }
              />
              {account.name}
            </label>
          ))}
        </fieldset>
        <ErrorBox error={error} />
        <div className="modal-footer">
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={onClose}
          >
            Close
          </Button>
          <Button
            type="submit"
            busy={busy}
            disabled={
              loading || !ruleIds.length || !!(start && end && start > end)
            }
          >
            Run rules
          </Button>
        </div>
      </form>
    </Modal>
  );
}
