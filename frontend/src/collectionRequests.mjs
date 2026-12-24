const PURPOSES = new Set(["savings", "shares", "dues", "loan_repayment"]);

export const collectionPurposes = [
  { value: "savings", label: "Savings" },
  { value: "shares", label: "Shares" },
  { value: "dues", label: "Dues" },
  { value: "loan_repayment", label: "Loan repayment" },
];

export function canCreateCollectionRequests(roles) {
  return roles.includes("officer") || roles.includes("treasurer");
}

export function canReadCollectionRequests(roles) {
  return ["officer", "treasurer", "admin", "auditor"].some((role) => roles.includes(role));
}

/** Exact naira-to-kobo conversion. Commas are display grouping only. */
export function parseNairaAmountToKobo(value) {
  if (typeof value !== "string") {
    throw new TypeError("Enter an amount in naira.");
  }
  const normalized = value.trim().replaceAll(",", "").replaceAll(" ", "");
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) {
    throw new RangeError("Enter an amount with no more than two decimal places.");
  }
  const [nairaText, koboText = ""] = normalized.split(".");
  const kobo = BigInt(nairaText) * 100n + BigInt(koboText.padEnd(2, "0"));
  if (kobo <= 0n || kobo > BigInt(Number.MAX_SAFE_INTEGER)) {
    throw new RangeError("Enter an amount greater than zero within the supported limit.");
  }
  return Number(kobo);
}

export function validateCollectionDraft(draft) {
  if (!canCreateCollectionRequests(draft.roles)) {
    return "Only an officer or treasurer can create a collection request.";
  }
  if (!draft.memberId) return "Choose a member.";
  if (!PURPOSES.has(draft.purpose)) return "Choose a payment purpose.";
  if (draft.purpose === "loan_repayment" && !draft.loanId)
    return "Choose a loan for this repayment.";
  try {
    parseNairaAmountToKobo(draft.amountNaira);
  } catch (error) {
    return error instanceof Error ? error.message : "Enter a valid amount.";
  }
  return null;
}

export function buildCollectionPayload(draft) {
  return {
    member_id: draft.memberId,
    purpose: draft.purpose,
    loan_id: draft.purpose === "loan_repayment" ? draft.loanId : null,
    amount_kobo: parseNairaAmountToKobo(draft.amountNaira),
  };
}

export function collectionStatusLabel(status) {
  const labels = {
    open: "Open",
    paid: "Paid",
    part_paid: "Part paid",
    expired: "Expired",
    failed: "Failed",
  };
  return labels[status] ?? status.replaceAll("_", " ");
}

/** Only the last four characters of a sub-account code are ever shown. */
export function subaccountLast4(code) {
  const trimmed = String(code ?? "").trim();
  return trimmed ? trimmed.slice(-4) : "";
}
