import { ChangeEvent } from '../../api/models';

/** Entity type of ISMS four-eyes change requests in the history (`requested`, `approved`, `rejected`, `withdrawn`). */
export const CHANGE_REQUEST_ENTITY = 'isms_change_request';

const DIMENSIONS = ['confidentiality', 'integrity', 'availability'] as const;
export type Dimension = (typeof DIMENSIONS)[number];

export interface LoweredDimension {
  dimension: Dimension;
  old: number | null;
  new: number | null;
}

/** Readable form of a change-request history event. */
export interface ChangeRequestSummary {
  /** Dimensions whose effective value the request lowers (goes down or disappears), with before/after. */
  lowered: LoweredDimension[];
  /** The request asks for an override (supporting asset). */
  override: boolean;
  /** `reason`: the requester's comment (or justification) for `requested`, the decision comment otherwise. */
  comment: string | null;
  /** i18n key of the comment label. */
  commentLabel: 'isms.requestComment' | 'isms.decisionComment';
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function level(value: unknown): number | null {
  return typeof value === 'number' ? value : null;
}

/**
 * Summary of an `isms_change_request` event (diff `{status, requested, before, after}`, see docs/api-contract.md),
 * or null for other events. `lowered` follows the server rule (`approval.lowered`).
 */
export function changeRequestSummary(event: ChangeEvent): ChangeRequestSummary | null {
  if (event.entity_type !== CHANGE_REQUEST_ENTITY) return null;
  const before = record(event.diff?.['before']);
  const after = record(event.diff?.['after']);
  const lowered: LoweredDimension[] = [];
  for (const dimension of DIMENSIONS) {
    const old = level(before[dimension]);
    const next = level(after[dimension]);
    if (old !== null && (next === null || next < old)) lowered.push({ dimension, old, new: next });
  }
  return {
    lowered,
    override: record(event.diff?.['requested'])['override'] === true,
    comment: event.reason?.trim() || null,
    commentLabel: event.action === 'requested' ? 'isms.requestComment' : 'isms.decisionComment',
  };
}

/** i18n key of the action label; change-request actions have their own (`approved` means something else elsewhere). */
export function historyActionKey(event: Pick<ChangeEvent, 'entity_type' | 'action'>): string {
  const action = event.action.replace(/\./g, '_');
  return event.entity_type === CHANGE_REQUEST_ENTITY
    ? `assets.history.changeRequest.${action}`
    : `assets.history.actions.${action}`;
}
