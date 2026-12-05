import { CIA, IsmsChangeRequest } from '../../api/models';

/** Highest level of the protection scale; an asset with it in any dimension is a crown jewel. */
export const CROWN_JEWEL_LEVEL = 4;

/** True when the effective protection contains the highest level in any dimension. */
export function isCrownJewel(effective: CIA | null | undefined): boolean {
  return !!effective && Object.values(effective).some((v) => v === CROWN_JEWEL_LEVEL);
}

/** True when the signed-in principal made the request. */
export function isOwnRequest(request: IsmsChangeRequest, meId: string | null | undefined): boolean {
  return !!meId && request.requested_by === meId;
}

/**
 * What the signed-in principal may do with a request. Approve and reject need `isms:approve` and a
 * second person (separation of duties); withdraw is for the requester with `isms:write`.
 */
export interface RequestActions {
  /** Approve/reject buttons are shown (pending, `isms:approve`). */
  showDecide: boolean;
  /** ...and enabled (not the requester's own request). */
  canDecide: boolean;
  canWithdraw: boolean;
  own: boolean;
}

export function requestActions(
  request: IsmsChangeRequest,
  meId: string | null | undefined,
  perms: { approve: boolean; write: boolean },
): RequestActions {
  const pending = request.status === 'pending';
  const own = isOwnRequest(request, meId);
  return {
    showDecide: pending && perms.approve,
    canDecide: pending && perms.approve && !own,
    canWithdraw: pending && own && perms.write,
    own,
  };
}
