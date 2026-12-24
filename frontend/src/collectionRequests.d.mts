export type CollectionPurpose = "savings" | "shares" | "dues" | "loan_repayment";
export type CollectionDraft = {
  memberId: string;
  purpose: CollectionPurpose | "";
  loanId: string;
  amountNaira: string;
  roles: string[];
};
export type CollectionPayload = {
  member_id: string;
  purpose: CollectionPurpose;
  loan_id: string | null;
  amount_kobo: number;
};
export const collectionPurposes: { value: CollectionPurpose; label: string }[];
export function canCreateCollectionRequests(roles: string[]): boolean;
export function canReadCollectionRequests(roles: string[]): boolean;
export function parseNairaAmountToKobo(value: string): number;
export function validateCollectionDraft(draft: CollectionDraft): string | null;
export function buildCollectionPayload(draft: CollectionDraft): CollectionPayload;
export function collectionStatusLabel(status: string): string;
export function subaccountLast4(code: string): string;
