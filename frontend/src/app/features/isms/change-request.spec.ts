import { isCrownJewel, isOwnRequest, requestActions } from './change-request';
import { changeRequest } from './change-request.fixture';

describe('isCrownJewel', () => {
  it('is true when any effective value is the highest level', () => {
    expect(isCrownJewel({ confidentiality: 1, integrity: 4, availability: null })).toBe(true);
    expect(isCrownJewel({ confidentiality: 3, integrity: 3, availability: 3 })).toBe(false);
    expect(isCrownJewel(null)).toBe(false);
  });
});

describe('requestActions (four-eyes)', () => {
  const both = { approve: true, write: true };

  it('lets a second person with isms:approve decide a pending request', () => {
    expect(requestActions(changeRequest(), 'bob', both)).toEqual({
      showDecide: true,
      canDecide: true,
      canWithdraw: false,
      own: false,
    });
  });

  it('shows but disables approve/reject for the requester, who may withdraw instead', () => {
    expect(requestActions(changeRequest(), 'alice', both)).toEqual({
      showDecide: true,
      canDecide: false,
      canWithdraw: true,
      own: true,
    });
  });

  it('hides approve/reject without isms:approve and withdraw without isms:write', () => {
    expect(requestActions(changeRequest(), 'bob', { approve: false, write: true }).showDecide).toBe(false);
    expect(requestActions(changeRequest(), 'alice', { approve: true, write: false }).canWithdraw).toBe(false);
  });

  it('offers nothing on decided requests', () => {
    for (const status of ['approved', 'rejected', 'withdrawn'] as const) {
      const a = requestActions(changeRequest({ status }), 'alice', both);
      expect(a.showDecide || a.canDecide || a.canWithdraw).toBe(false);
    }
  });

  it('never treats an unknown principal as the requester', () => {
    expect(isOwnRequest(changeRequest({ requested_by: null }), null)).toBe(false);
    expect(isOwnRequest(changeRequest(), undefined)).toBe(false);
  });
});
