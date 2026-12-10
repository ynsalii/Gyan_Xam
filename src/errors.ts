export type ErrorCode =
  | 'MALFORMED_JSON' | 'MISSING_FIELD' | 'INVALID_FIELD' | 'UNKNOWN_TYPE'
  | 'UNKNOWN_SESSION' | 'UNKNOWN_ACCOUNT' | 'PAYLOAD_MISMATCH' | 'STALE_SEQ'
  | 'COMPILATION_FAILED';

export interface Reply { status: number; body: object }

const STATUS: Partial<Record<ErrorCode, number>> = {
  PAYLOAD_MISMATCH: 409, STALE_SEQ: 409, COMPILATION_FAILED: 422,
};

export const errorReply = (code: ErrorCode): Reply =>
  ({ status: STATUS[code] ?? 400, body: { error: code } });
