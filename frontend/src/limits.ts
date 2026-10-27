/** Free-plan limits come back as API errors; api.ts raises LIMIT_EVENT and <LimitUpsell> turns it into an offer. */
export const LIMIT_EVENT = "sekt:limit";
const LIMIT_TEXT = /allowance|limit reached|storage .*full|plan's limit|file too large/i;
export const isPlanLimit = (status: number, message: string) =>
  [400, 413, 415, 429].includes(status) && LIMIT_TEXT.test(message);
