import type { StatementTransaction } from "./generated";

export const bulkFields = {
  date: "Date",
  description: "Description",
  type: "Type",
  source_account_id: "Source account",
  destination_account_id: "Destination account",
  amount: "Amount",
  currency: "Currency",
  destination_amount: "Destination amount",
  destination_currency: "Destination currency",
  category_id: "Category",
  tag_ids: "Tags",
  notes: "Notes",
  is_refund: "Refund",
  investment_fee: "Investment fee",
  budget_id: "Budget",
  subscription_id: "Subscription",
  subscription_date: "Subscription occurrence",
} satisfies Record<keyof StatementTransaction, string>;
