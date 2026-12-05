import { IsmsChangeRequest } from '../../api/models';

/** Test data for specs: a pending request lowering confidentiality of a crown jewel, made by `alice`. */
export function changeRequest(extra: Partial<IsmsChangeRequest> = {}): IsmsChangeRequest {
  return {
    id: 'cr1',
    asset_id: 'a1',
    asset_name: 'Payroll',
    asset_type_key: 'business_process',
    status: 'pending',
    requested: { confidentiality: 2, integrity: 2, availability: 3, override: false, justification: null },
    before: { confidentiality: 4, integrity: 2, availability: 3 },
    after: { confidentiality: 2, integrity: 2, availability: 3 },
    lowered: ['confidentiality'],
    comment: 'No longer contains salary data',
    requested_by: 'alice',
    requested_by_name: 'Alice',
    requested_at: '2026-12-01T10:00:00Z',
    decided_by: null,
    decided_by_name: null,
    decided_at: null,
    decision_comment: null,
    ...extra,
  };
}
